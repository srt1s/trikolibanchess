"""Threaded UCI wrapper for Stockfish with MultiPV and threat detection."""

from __future__ import annotations

import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

import chess

_SCORE_RE = re.compile(r"\bscore\s+(cp|mate)\s+(-?\d+)")
_MULTIPV_RE = re.compile(r"\bmultipv\s+(\d+)")
_DEPTH_RE = re.compile(r"\bdepth\s+(\d+)")
_PV_RE = re.compile(r"\bpv\s+(.+)$")


@dataclass
class EngineLine:
    """Single MultiPV candidate line returned by Stockfish."""

    multipv: int
    uci_move: str
    score_cp: Optional[int] = None  # White's perspective centipawns
    mate_in: Optional[int] = None   # White's perspective mate in N
    depth: int = 0
    pv: List[str] = field(default_factory=list)

    @property
    def best_move(self) -> Optional[chess.Move]:
        try:
            return chess.Move.from_uci(self.uci_move)
        except ValueError:
            return None

    def normalized_cp(self) -> int:
        """Numeric score in centipawns (White perspective) for sorting/eval bar."""
        if self.mate_in is not None:
            sign = 1 if self.mate_in > 0 else -1
            return sign * (10000 - min(99, abs(self.mate_in)) * 10)
        return self.score_cp if self.score_cp is not None else 0

    def display_eval(self) -> str:
        """Human-readable eval string from White's perspective (+1.4, -0.5, M3)."""
        if self.mate_in is not None:
            prefix = "+" if self.mate_in > 0 else "-"
            return f"{prefix}M{abs(self.mate_in)}"
        if self.score_cp is None:
            return "0.0"
        val = self.score_cp / 100.0
        if abs(val) < 0.05:
            return "0.0"
        return f"{val:+.1f}"


@dataclass
class AnalysisResult:
    """Complete analysis output for a board position."""

    fen: str
    lines: List[EngineLine]
    threat_uci: Optional[str] = None
    threat_score_cp: Optional[int] = None
    threat_mate_in: Optional[int] = None
    depth: int = 0
    is_final: bool = False


def _is_stockfish_supported(board: chess.Board) -> bool:
    """Checks standard chess legality plus Stockfish 19 promotion/piece-count limits."""
    if not board.is_valid():
        return False
    for color in (chess.WHITE, chess.BLACK):
        kings = len(board.pieces(chess.KING, color))
        pawns = len(board.pieces(chess.PAWN, color))
        queens = len(board.pieces(chess.QUEEN, color))
        rooks = len(board.pieces(chess.ROOK, color))
        bishops = len(board.pieces(chess.BISHOP, color))
        knights = len(board.pieces(chess.KNIGHT, color))
        if kings != 1 or pawns > 8:
            return False
        total = kings + pawns + queens + rooks + bishops + knights
        if total > 16:
            return False
        extra = (
            max(0, queens - 1)
            + max(0, rooks - 2)
            + max(0, bishops - 2)
            + max(0, knights - 2)
        )
        if extra > (8 - pawns):
            return False
    return True


class StockfishEngine:
    """Manages a persistent Stockfish UCI process on a background worker thread."""

    def __init__(
        self,
        executable_path: str,
        threads: int = 4,
        hash_mb: int = 128,
        on_result: Optional[Callable[[AnalysisResult], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        diag=None,
    ) -> None:
        self.executable_path = executable_path
        self.threads = max(1, int(threads))
        self.hash_mb = max(16, int(hash_mb))
        self.on_result = on_result
        self.on_error = on_error
        self.diag = diag

        self._proc: Optional[subprocess.Popen[str]] = None
        self._lock = threading.Lock()
        self._request_queue: "queue.Queue[Optional[dict]]" = queue.Queue()
        self._worker_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._cancel_current = threading.Event()
        self._searching = False
        self._latest_request_id = 0
        self._restarts_attempted = 0
        self._last_restart_time = 0.0

    def start(self) -> bool:
        if not self._spawn_process():
            return False
        self._stop_event.clear()
        self._worker_thread = threading.Thread(
            target=self._worker_loop, name="StockfishWorker", daemon=True
        )
        self._worker_thread.start()
        return True

    def _spawn_process(self) -> bool:
        exe = Path(self.executable_path)
        if not exe.is_file():
            if self.on_error:
                self.on_error(f"Stockfish bulunamadı: {self.executable_path}")
            return False

        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                [str(exe)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creation_flags,
            )
        except OSError as exc:
            if self.on_error:
                self.on_error(f"Stockfish başlatılamadı: {exc}")
            return False

        with self._lock:
            self._proc = proc
            self._searching = False

        self._send("uci")
        if not self._wait_for("uciok", timeout=5.0):
            if self.on_error:
                self.on_error("Stockfish UCI yanıt vermedi.")
            self._kill_proc()
            return False

        self._send(f"setoption name Threads value {self.threads}")
        self._send(f"setoption name Hash value {self.hash_mb}")
        self._send("isready")
        self._wait_for("readyok", timeout=5.0)
        if self.diag is not None:
            self.diag.engine_pid = proc.pid
            self.diag.log("ENGINE", "Stockfish baslatildi", pid=proc.pid, threads=self.threads)
        return True

    def _kill_proc(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._searching = False
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.write("quit\n")
                    proc.stdin.flush()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def stop(self) -> None:
        self._stop_event.set()
        self._cancel_current.set()
        self._send_stop_if_searching()
        self._request_queue.put(None)
        self._kill_proc()

    def update_options(self, threads: int, hash_mb: int) -> None:
        self.threads = max(1, int(threads))
        self.hash_mb = max(16, int(hash_mb))
        self._send(f"setoption name Threads value {self.threads}")
        self._send(f"setoption name Hash value {self.hash_mb}")

    def analyze(
        self,
        fen: str,
        movetime_ms: int = 750,
        multipv: int = 3,
        check_threat: bool = True,
    ) -> None:
        """Queues a new analysis request, cancelling any older queued/running search."""
        self._latest_request_id += 1
        req_id = self._latest_request_id
        self._cancel_current.set()
        self._send_stop_if_searching()

        while True:
            try:
                item = self._request_queue.get_nowait()
                if item is None:
                    self._request_queue.put(None)
                    break
            except queue.Empty:
                break
        self._request_queue.put(
            {
                "id": req_id,
                "fen": fen,
                "movetime_ms": max(150, int(movetime_ms)),
                "multipv": max(1, min(5, int(multipv))),
                "check_threat": bool(check_threat),
            }
        )

    def _send(self, cmd: str) -> None:
        with self._lock:
            if self._proc and self._proc.stdin:
                try:
                    self._proc.stdin.write(cmd + "\n")
                    self._proc.stdin.flush()
                except OSError:
                    pass

    def _send_stop_if_searching(self) -> None:
        with self._lock:
            if self._searching and self._proc and self._proc.stdin:
                try:
                    self._proc.stdin.write("stop\n")
                    self._proc.stdin.flush()
                except OSError:
                    pass

    def _wait_for(self, token: str, timeout: float = 5.0) -> bool:
        proc = self._proc
        if not proc or not proc.stdout:
            return False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                return False
            if line.strip() == token:
                return True
        return False

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            req = self._request_queue.get()
            if req is None or self._stop_event.is_set():
                break
            if req["id"] != self._latest_request_id:
                continue

            # Auto-restart engine if the subprocess crashed unexpectedly (reset burst counter after 15s calm)
            if self._proc is None or self._proc.poll() is not None:
                now = time.monotonic()
                if now - self._last_restart_time > 15.0:
                    self._restarts_attempted = 0
                if self._restarts_attempted < 3:
                    self._restarts_attempted += 1
                    self._last_restart_time = now
                    if self.diag is not None:
                        self.diag.engine_restarts = self._restarts_attempted
                        self.diag.log("ENGINE", "Stockfish yeniden baslatiliyor", attempt=self._restarts_attempted)
                    self._kill_proc()
                    if not self._spawn_process():
                        continue
                else:
                    continue

            self._cancel_current.clear()
            try:
                self._run_single_analysis(req)
            except Exception as exc:
                if self.diag is not None:
                    self.diag.log("ENGINE_ERR", str(exc), fen=req.get("fen", ""))
                with self._lock:
                    self._searching = False

    def _run_single_analysis(self, req: dict) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            return
        fen: str = req["fen"]
        movetime_ms: int = req["movetime_ms"]
        multipv: int = req["multipv"]
        check_threat: bool = req["check_threat"]
        req_id: int = req["id"]

        try:
            board = chess.Board(fen)
        except ValueError:
            return
        if not _is_stockfish_supported(board) or board.is_game_over():
            if self.diag is not None and not _is_stockfish_supported(board):
                self.diag.log("ENGINE_SKIP", "Stockfish icin gecersiz/desteklenmeyen FEN atlandi", fen=fen)
            result = AnalysisResult(fen=fen, lines=[], is_final=True)
            if self.on_result:
                self.on_result(result)
            return

        legal_count = board.legal_moves.count()
        effective_multipv = min(multipv, max(1, legal_count))
        turn_sign = 1 if board.turn == chess.WHITE else -1

        t_start = time.perf_counter()
        self._send(f"setoption name MultiPV value {effective_multipv}")
        self._send(f"position fen {fen}")
        with self._lock:
            if self._cancel_current.is_set() or req_id != self._latest_request_id:
                return
            self._searching = True
            if self._proc and self._proc.stdin:
                try:
                    self._proc.stdin.write(f"go movetime {movetime_ms}\n")
                    self._proc.stdin.flush()
                except OSError:
                    self._searching = False
                    return

        lines_by_pv: dict[int, EngineLine] = {}
        max_depth = 0
        last_emit = 0.0

        while not self._stop_event.is_set():
            raw_line = proc.stdout.readline()
            if not raw_line:
                with self._lock:
                    self._searching = False
                if not self._stop_event.is_set() and self.on_error:
                    self.on_error("Stockfish beklenmedik şekilde kapandı, yeniden başlatılıyor...")
                return
            text = raw_line.strip()
            if text.startswith("info string CRITICAL ERROR"):
                if self.diag is not None:
                    self.diag.log("ENGINE_CRITICAL", text, fen=fen)
                break
            if text.startswith("bestmove"):
                break
            if not text.startswith("info "):
                continue
            # Ignore aspiration fail-low/fail-high bounds so eval doesn't spike falsely
            if " lowerbound " in text or " upperbound " in text:
                continue

            pv_match = _PV_RE.search(text)
            score_match = _SCORE_RE.search(text)
            if not pv_match or not score_match:
                continue

            pv_tokens = pv_match.group(1).split()
            if not pv_tokens:
                continue

            pv_idx = 1
            mpv_match = _MULTIPV_RE.search(text)
            if mpv_match:
                pv_idx = int(mpv_match.group(1))

            depth = 0
            d_match = _DEPTH_RE.search(text)
            if d_match:
                depth = int(d_match.group(1))
                max_depth = max(max_depth, depth)

            kind, val_str = score_match.group(1), score_match.group(2)
            val = int(val_str) * turn_sign  # Convert to White's perspective
            score_cp = val if kind == "cp" else None
            mate_in = val if kind == "mate" else None

            lines_by_pv[pv_idx] = EngineLine(
                multipv=pv_idx,
                uci_move=pv_tokens[0],
                score_cp=score_cp,
                mate_in=mate_in,
                depth=depth,
                pv=pv_tokens,
            )

            now = time.monotonic()
            if (
                req_id == self._latest_request_id
                and not self._cancel_current.is_set()
                and (now - last_emit) >= 0.16
                and 1 in lines_by_pv
            ):
                last_emit = now
                ordered = [lines_by_pv[k] for k in sorted(lines_by_pv)]
                if self.on_result:
                    self.on_result(
                        AnalysisResult(
                            fen=fen,
                            lines=ordered,
                            depth=max_depth,
                            is_final=False,
                        )
                    )

        with self._lock:
            self._searching = False

        if req_id != self._latest_request_id or self._cancel_current.is_set():
            return

        ordered = [lines_by_pv[k] for k in sorted(lines_by_pv)]

        threat_uci = None
        threat_cp = None
        threat_mate = None
        if check_threat and ordered and not board.is_check():
            threat = self._detect_threat(board, movetime_ms=150)
            if threat is not None:
                threat_uci, threat_cp, threat_mate = threat

        if req_id != self._latest_request_id or self._cancel_current.is_set():
            return

        self._restarts_attempted = 0
        if self.diag is not None:
            elapsed_ms = (time.perf_counter() - t_start) * 1000.0
            self.diag.last_engine_ms = elapsed_ms
            self.diag.last_engine_depth = max_depth
            top_mv = ordered[0].uci_move if ordered else "none"
            self.diag.log("ENGINE", "Analiz bitti", best=top_mv, depth=max_depth, ms=round(elapsed_ms, 0))

        if self.on_result:
            self.on_result(
                AnalysisResult(
                    fen=fen,
                    lines=ordered,
                    threat_uci=threat_uci,
                    threat_score_cp=threat_cp,
                    threat_mate_in=threat_mate,
                    depth=max_depth,
                    is_final=True,
                )
            )

    def _detect_threat(
        self, board: chess.Board, movetime_ms: int = 150
    ) -> Optional[tuple[str, Optional[int], Optional[int]]]:
        """Checks opponent's best immediate threat via a null-move search."""
        proc = self._proc
        if not proc or not proc.stdout or board.is_check():
            return None

        flipped = board.copy(stack=False)
        flipped.turn = not board.turn
        flipped.ep_square = None
        if not _is_stockfish_supported(flipped) or flipped.is_game_over():
            return None

        opp_sign = 1 if flipped.turn == chess.WHITE else -1
        self._send("setoption name MultiPV value 1")
        self._send(f"position fen {flipped.fen()}")
        with self._lock:
            if self._cancel_current.is_set():
                return None
            self._searching = True
            if self._proc and self._proc.stdin:
                try:
                    self._proc.stdin.write(f"go movetime {movetime_ms}\n")
                    self._proc.stdin.flush()
                except OSError:
                    self._searching = False
                    return None

        best_uci: Optional[str] = None
        best_cp: Optional[int] = None
        best_mate: Optional[int] = None

        while not self._stop_event.is_set():
            raw_line = proc.stdout.readline()
            if not raw_line:
                break
            text = raw_line.strip()
            if text.startswith("info string CRITICAL ERROR"):
                if self.diag is not None:
                    self.diag.log("ENGINE_CRITICAL", text, fen=fen)
                break
            if text.startswith("bestmove"):
                parts = text.split()
                if len(parts) >= 2 and parts[1] != "(none)":
                    best_uci = parts[1]
                break
            if text.startswith("info ") and " lowerbound " not in text and " upperbound " not in text:
                s_match = _SCORE_RE.search(text)
                p_match = _PV_RE.search(text)
                if s_match and p_match:
                    kind, val_str = s_match.group(1), s_match.group(2)
                    val = int(val_str) * opp_sign
                    best_cp = val if kind == "cp" else None
                    best_mate = val if kind == "mate" else None

        with self._lock:
            self._searching = False

        if self._cancel_current.is_set() or best_uci is None:
            return None
        return best_uci, best_cp, best_mate

"""Screen-based chessboard watcher and differential legal-move detector."""

from __future__ import annotations

import threading
import time
from typing import Callable, List, Optional, Set, Tuple

import chess
import cv2
import mss
import numpy as np

from config import BoardRegion


def _affected_squares(board: chess.Board, move: chess.Move) -> Set[int]:
    """Returns the set of 64-board squares visually modified by a legal move."""
    squares = {move.from_square, move.to_square}
    if board.is_en_passant(move):
        ep_rank = chess.square_rank(move.from_square)
        ep_file = chess.square_file(move.to_square)
        squares.add(chess.square(ep_file, ep_rank))
    elif board.is_castling(move):
        rank = chess.square_rank(move.from_square)
        if chess.square_file(move.to_square) == 6:  # Kingside
            squares.add(chess.square(7, rank))
            squares.add(chess.square(5, rank))
        else:  # Queenside
            squares.add(chess.square(0, rank))
            squares.add(chess.square(3, rank))
    return squares


def _extract_square_features(
    bgr_board: np.ndarray, player_color: str
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Extracts per-square BGR, grayscale, edge-magnitude, and inner std-dev arrays."""
    h, w = bgr_board.shape[:2]
    sq_h = h / 8.0
    sq_w = w / 8.0

    bgr_patches = np.empty((64, 24, 24, 3), dtype=np.float32)
    gray_patches = np.empty((64, 24, 24), dtype=np.float32)
    edge_patches = np.empty((64, 24, 24), dtype=np.float32)
    inner_stds = np.empty(64, dtype=np.float32)

    gray_full = cv2.cvtColor(bgr_board, cv2.COLOR_BGR2GRAY)

    for row in range(8):
        y0 = int(round((row + 0.20) * sq_h))
        y1 = int(round((row + 0.80) * sq_h))
        y1 = max(y0 + 4, min(h, y1))
        for col in range(8):
            x0 = int(round((col + 0.20) * sq_w))
            x1 = int(round((col + 0.80) * sq_w))
            x1 = max(x0 + 4, min(w, x1))

            if player_color == "white":
                rank = 7 - row
                file_idx = col
            else:
                rank = row
                file_idx = 7 - col
            sq = chess.square(file_idx, rank)

            patch_bgr = bgr_board[y0:y1, x0:x1]
            patch_gray = gray_full[y0:y1, x0:x1]

            res_bgr = cv2.resize(patch_bgr, (24, 24), interpolation=cv2.INTER_AREA).astype(
                np.float32
            )
            res_gray = cv2.resize(patch_gray, (24, 24), interpolation=cv2.INTER_AREA).astype(
                np.float32
            )
            gx = cv2.Sobel(res_gray, cv2.CV_32F, 1, 0, ksize=3)
            gy = cv2.Sobel(res_gray, cv2.CV_32F, 0, 1, ksize=3)
            edge = np.hypot(gx, gy)

            bgr_patches[sq] = res_bgr
            gray_patches[sq] = res_gray
            edge_patches[sq] = edge
            inner_stds[sq] = float(np.std(res_gray))

    return bgr_patches, gray_patches, edge_patches, inner_stds


def _looks_like_starting_position(inner_stds: np.ndarray) -> bool:
    """Strict heuristic: all ranks 3-6 empty and nearly all ranks 1-2 & 7-8 occupied."""
    empty_stds = [
        inner_stds[chess.square(f, r)] for r in (2, 3, 4, 5) for f in range(8)
    ]
    piece_stds = [
        inner_stds[chess.square(f, r)] for r in (0, 1, 6, 7) for f in range(8)
    ]
    empty_med = float(np.median(empty_stds))
    piece_med = float(np.median(piece_stds))
    if piece_med < empty_med + 14.0:
        return False
    empty_ok = sum(1 for v in empty_stds if v < empty_med + 9.0) >= 31
    piece_ok = sum(1 for v in piece_stds if v > empty_med + 10.0) >= 30
    return empty_ok and piece_ok


def _guess_bottom_color(bgr_board: np.ndarray) -> Optional[str]:
    """Guesses whether White ('white') or Black ('black') is at the bottom on start."""
    h, w = bgr_board.shape[:2]
    gray = cv2.cvtColor(bgr_board, cv2.COLOR_BGR2GRAY)
    sq_h = h / 8.0
    sq_w = w / 8.0

    def rank_pair_brightness(rows: Tuple[int, int]) -> float:
        vals: List[float] = []
        for row in rows:
            y0 = int(round((row + 0.25) * sq_h))
            y1 = int(round((row + 0.75) * sq_h))
            for col in range(8):
                x0 = int(round((col + 0.25) * sq_w))
                x1 = int(round((col + 0.75) * sq_w))
                patch = gray[y0:y1, x0:x1]
                if patch.size == 0:
                    continue
                p90 = float(np.percentile(patch, 90))
                p10 = float(np.percentile(patch, 10))
                vals.append(p90 + p10)
        return float(np.mean(vals)) if vals else 0.0

    top_score = rank_pair_brightness((0, 1))
    bot_score = rank_pair_brightness((6, 7))
    if abs(bot_score - top_score) < 18.0:
        return None
    return "white" if bot_score > top_score else "black"


def grab_board_frame(region: BoardRegion) -> Optional[np.ndarray]:
    """Grabs a single BGR frame of the calibrated chessboard region."""
    if region.phys_width < 80 or region.phys_height < 80:
        return None
    monitor = {
        "left": int(region.phys_left),
        "top": int(region.phys_top),
        "width": int(region.phys_width),
        "height": int(region.phys_height),
    }
    try:
        with mss.MSS() as sct:
            raw = sct.grab(monitor)
        return np.asarray(raw, dtype=np.uint8)[:, :, :3].copy()
    except Exception:
        return None


def _compute_square_diffs(
    curr_bgr: np.ndarray,
    curr_gray: np.ndarray,
    curr_edge: np.ndarray,
    base_bgr: np.ndarray,
    base_gray: np.ndarray,
    base_edge: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Computes per-square combined, edge, gray, and BGR diff arrays (64,)."""
    # Compensate for global brightness/Night-Light/focus dimming shifts across the screen
    gray_delta = curr_gray - base_gray
    gray_shift = float(np.median(gray_delta))
    bgr_delta = curr_bgr - base_bgr
    bgr_shift = np.median(bgr_delta, axis=(0, 1, 2))

    edge_diff = np.mean(np.abs(curr_edge - base_edge), axis=(1, 2)) / 4.0
    gray_diff = np.mean(np.abs(gray_delta - gray_shift), axis=(1, 2))
    bgr_diff = np.mean(np.abs(bgr_delta - bgr_shift[None, None, None, :]), axis=(1, 2, 3))
    combined = 0.45 * edge_diff + 0.30 * bgr_diff + 0.25 * gray_diff
    return combined, edge_diff, gray_diff, bgr_diff


class BoardWatcher:
    """Watches the calibrated screen region and emits detected legal moves."""

    def __init__(
        self,
        on_moves_detected: Callable[[List[chess.Move]], None],
        on_new_game_detected: Optional[Callable[[Optional[str]], None]] = None,
        on_status: Optional[Callable[[str, str], None]] = None,  # (kind, message)
        diag=None,
    ) -> None:
        self.on_moves_detected = on_moves_detected
        self.on_new_game_detected = on_new_game_detected
        self.on_status = on_status
        self.diag = diag

        self._lock = threading.Lock()
        self._region: Optional[BoardRegion] = None
        self._player_color: str = "white"
        self._board: chess.Board = chess.Board()
        self._enabled: bool = True
        self._auto_reset: bool = True

        self._baseline_frame: Optional[np.ndarray] = None
        self._baseline_bgr: Optional[np.ndarray] = None
        self._baseline_gray: Optional[np.ndarray] = None
        self._baseline_edge: Optional[np.ndarray] = None
        self._pending_gray: Optional[np.ndarray] = None
        self._pending_edge: Optional[np.ndarray] = None
        self._stable_ticks: int = 0
        self._unmatched_ticks: int = 0
        self._occluded_ticks: int = 0
        self._reset_confirm_ticks: int = 0
        self._last_status_kind: str = ""
        self._reset_cooldown_until: float = 0.0
        self._last_commit_time: float = 0.0
        self._last_commit_squares: Set[int] = set()

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._watch_loop, name="BoardWatcher", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def configure(
        self,
        region: Optional[BoardRegion],
        player_color: str,
        enabled: bool,
        auto_reset: bool,
    ) -> None:
        with self._lock:
            region_changed = region != self._region or player_color != self._player_color
            self._region = region
            self._player_color = player_color
            self._enabled = enabled
            self._auto_reset = auto_reset
            if region_changed:
                self._reset_baseline_locked()

    def sync_board(self, board: chess.Board, reset_baseline: bool = True) -> None:
        with self._lock:
            self._board = board.copy(stack=True)
            self._unmatched_ticks = 0
            if reset_baseline:
                self._reset_baseline_locked()

    def capture_baseline_now(self) -> None:
        with self._lock:
            self._reset_baseline_locked()

    def _reset_baseline_locked(self) -> None:
        self._baseline_frame = None
        self._baseline_bgr = None
        self._baseline_gray = None
        self._baseline_edge = None
        self._pending_gray = None
        self._pending_edge = None
        self._stable_ticks = 0
        self._unmatched_ticks = 0
        self._occluded_ticks = 0
        self._reset_confirm_ticks = 0
        self._last_status_kind = ""
        self._last_commit_time = 0.0
        self._last_commit_squares = set()

    def _emit_status(self, kind: str, msg: str) -> None:
        if kind == self._last_status_kind:
            return
        self._last_status_kind = kind
        if self.on_status:
            self.on_status(kind, msg)

    def _watch_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                with mss.MSS() as sct:
                    self._watch_inner_loop(sct)
            except Exception as exc:
                if self.diag is not None:
                    self.diag.log("WATCHER_ERR", str(exc))
                time.sleep(0.5)

    def _watch_inner_loop(self, sct: "mss.base.MSSBase") -> None:
        while not self._stop_event.is_set():
            time.sleep(0.11)
            with self._lock:
                region = self._region
                enabled = self._enabled
                color = self._player_color
                board_copy = self._board.copy(stack=True)
                auto_reset = self._auto_reset

            if not enabled or region is None:
                continue
            if region.phys_width < 80 or region.phys_height < 80:
                continue

            monitor = {
                "left": int(region.phys_left),
                "top": int(region.phys_top),
                "width": int(region.phys_width),
                "height": int(region.phys_height),
            }
            try:
                raw = sct.grab(monitor)
            except Exception:
                continue

            t0 = time.perf_counter()
            frame = np.asarray(raw, dtype=np.uint8)[:, :, :3].copy()
            curr_bgr, curr_gray, curr_edge, curr_stds = _extract_square_features(
                frame, color
            )

            with self._lock:
                    if self._baseline_gray is None or self._baseline_edge is None or self._baseline_bgr is None:
                        self._baseline_frame = frame
                        self._baseline_bgr = curr_bgr
                        self._baseline_gray = curr_gray
                        self._baseline_edge = curr_edge
                        self._pending_gray = None
                        self._pending_edge = None
                        self._stable_ticks = 0
                        self._unmatched_ticks = 0
                        self._emit_status("ok", "Canlı İzleme")
                        if self.diag is not None:
                            self.diag.update_frames(frame, frame)
                            self.diag.log("WATCHER", "Yeni taban goruntu alindi", ply=board_copy.ply(), color=color)
                        continue

                    combined, norm_edge, gray_diff, bgr_diff = _compute_square_diffs(
                        curr_bgr,
                        curr_gray,
                        curr_edge,
                        self._baseline_bgr,
                        self._baseline_gray,
                        self._baseline_edge,
                    )
                    if self.diag is not None:
                        self.diag.watcher_fps_ms = (time.perf_counter() - t0) * 1000.0
                        self.diag.update_frames(
                            None, frame, combined, norm_edge, gray_diff, bgr_diff
                        )

                    if float(np.max(combined)) < 8.5:
                        self._pending_gray = None
                        self._pending_edge = None
                        self._stable_ticks = 0
                        self._unmatched_ticks = 0
                        self._occluded_ticks = 0
                        self._emit_status("ok", "Canlı İzleme")
                        continue

                    # Wait for Chess.com slide animation/drag to settle across all squares (~220ms)
                    if self._pending_gray is not None and self._pending_edge is not None:
                        max_inter_gray = float(np.max(np.abs(curr_gray - self._pending_gray)))
                        max_inter_edge = float(np.max(np.abs(curr_edge - self._pending_edge)))
                        if max_inter_gray < 2.5 and max_inter_edge < 5.0:
                            self._stable_ticks += 1
                        else:
                            self._stable_ticks = 0
                    else:
                        self._stable_ticks = 0

                    self._pending_gray = curr_gray
                    self._pending_edge = curr_edge

                    if self._stable_ticks < 2:
                        continue

                    # 1. Check if a full new game reset happened (requires 2 confirmations)
                    changed_count = int(np.sum(combined > 9.0))
                    if (
                        auto_reset
                        and board_copy.ply() >= 6
                        and changed_count >= 12
                        and time.monotonic() > self._reset_cooldown_until
                        and _looks_like_starting_position(curr_stds)
                    ):
                        self._reset_confirm_ticks += 1
                        if self._reset_confirm_ticks < 2:
                            continue
                        self._reset_confirm_ticks = 0
                        guessed_color = _guess_bottom_color(frame)
                        effective_color = guessed_color or color
                        if guessed_color and guessed_color != color:
                            curr_bgr, curr_gray, curr_edge, curr_stds = (
                                _extract_square_features(frame, effective_color)
                            )
                            self._player_color = effective_color
                        self._board = chess.Board()
                        self._baseline_frame = frame
                        self._baseline_bgr = curr_bgr
                        self._baseline_gray = curr_gray
                        self._baseline_edge = curr_edge
                        self._pending_gray = None
                        self._pending_edge = None
                        self._stable_ticks = 0
                        self._unmatched_ticks = 0
                        self._last_commit_time = 0.0
                        self._last_commit_squares = set()
                        self._reset_cooldown_until = time.monotonic() + 2.0
                        self._emit_status("ok", "Canlı İzleme")
                        if self.diag is not None:
                            self.diag.update_frames(frame, frame)
                            self.diag.log(
                                "WATCHER",
                                "Otomatik yeni oyun sifirlama",
                                changed=changed_count,
                                guessed_color=guessed_color,
                            )
                        if self.on_new_game_detected:
                            self.on_new_game_detected(guessed_color)
                        continue
                    self._reset_confirm_ticks = 0

                    # 2. Ignore popups/windows covering or shifting the board (require sustained occlusion)
                    if changed_count > 22:
                        self._stable_ticks = 0
                        self._occluded_ticks += 1
                        if self._occluded_ticks >= 6:
                            self._emit_status("occluded", "Tahta Örtülü/Kaymış")
                            if self._occluded_ticks == 6 and self.diag is not None:
                                self.diag.capture_anomaly(f"Tahta ortulu/kaymis (changed={changed_count})", frame)
                                self.diag.log("WATCHER", "Tahta ortulu/kaymis", changed=changed_count, max_diff=round(float(np.max(combined)), 1))
                        continue
                    self._occluded_ticks = 0

                    # 3. Match 1-ply (or 2-ply) legal moves against our current board
                    last_mv = board_copy.peek() if board_copy.move_stack else None
                    recent_commit = bool(
                        last_mv is not None
                        and (time.monotonic() - self._last_commit_time) <= 2.5
                    )
                    matched = self._match_legal_moves(
                        board_copy, combined, norm_edge, last_mv, recent_commit=recent_commit
                    )
                    if matched:
                        commit_squares: Set[int] = set()
                        for mv in matched:
                            if mv in self._board.legal_moves:
                                commit_squares |= _affected_squares(self._board, mv)
                                self._board.push(mv)
                        self._last_commit_squares = commit_squares
                        self._last_commit_time = time.monotonic()
                        self._baseline_frame = frame
                        self._baseline_bgr = curr_bgr
                        self._baseline_gray = curr_gray
                        self._baseline_edge = curr_edge
                        self._pending_gray = None
                        self._pending_edge = None
                        self._stable_ticks = 0
                        self._unmatched_ticks = 0
                        self._emit_status("ok", "Canlı İzleme")
                        if self.diag is not None:
                            uci_str = "+".join(m.uci() for m in matched)
                            top_sqs = sorted(range(64), key=lambda s: float(combined[s]), reverse=True)[:4]
                            top_info = " ".join(f"{chess.square_name(s)}:{combined[s]:.1f}" for s in top_sqs)
                            self.diag.update_frames(frame, frame)
                            self.diag.last_match_summary = f"{uci_str} (ply={self._board.ply()}, {top_info})"
                            self.diag.log("WATCHER", "Hamle algilandi", move=uci_str, ply=self._board.ply(), changed=changed_count, top=top_info)
                        self.on_moves_detected(matched)
                    else:
                        # If only the just-committed move squares kept settling (animation tail / highlight), refresh baseline
                        commit_sqs = self._last_commit_squares or (
                            {last_mv.from_square, last_mv.to_square} if last_mv is not None else set()
                        )
                        outside_commit_max = max(
                            (float(combined[s]) for s in range(64) if s not in commit_sqs),
                            default=0.0,
                        )
                        if recent_commit and commit_sqs and outside_commit_max < 6.5:
                            self._baseline_frame = frame
                            self._baseline_bgr = curr_bgr
                            self._baseline_gray = curr_gray
                            self._baseline_edge = curr_edge
                            self._pending_gray = None
                            self._pending_edge = None
                            self._stable_ticks = 0
                            self._unmatched_ticks = 0
                            self._emit_status("ok", "Canlı İzleme")
                            if self.diag is not None:
                                self.diag.update_frames(frame, frame)
                                self.diag.log(
                                    "WATCHER",
                                    "Animasyon sonu taban guncellendi",
                                    squares=",".join(chess.square_name(s) for s in sorted(commit_sqs)),
                                )
                            continue

                        # Ignore Chess.com click selection / legal-move dots when no piece actually moved
                        if float(np.max(norm_edge)) < 8.0 and changed_count <= 2:
                            self._unmatched_ticks = 0
                            continue
                        self._unmatched_ticks += 1
                        if self.diag is not None and self._unmatched_ticks in (2, 8):
                            diag_reason = self._explain_unmatched(board_copy, combined, norm_edge, last_mv)
                            self.diag.last_unmatched_summary = diag_reason
                            self.diag.log("WATCHER", "Eslesmeyen degisim", tick=self._unmatched_ticks, changed=changed_count, detail=diag_reason)
                            if self._unmatched_ticks == 8:
                                self.diag.capture_anomaly(
                                    f"Senkron bozuldu: {diag_reason}",
                                    frame,
                                    board=board_copy,
                                    player_color=color,
                                    is_desync=True,
                                )
                        if self._unmatched_ticks >= 8 and changed_count >= 2:
                            self._emit_status("desync", "Senkron Kontrol Et")

    def _score_move_candidate(
        self,
        combined_diff: np.ndarray,
        outside_diff: np.ndarray,
        aff: Set[int],
        ignored_extra: Set[int],
        min_sq_thresh: float,
    ) -> Optional[float]:
        """Scores a candidate affected-square set without crushing recaptures inside `aff`."""
        min_in = min(float(combined_diff[s]) for s in aff)
        if min_in < min_sq_thresh:
            return None
        avg_in = sum(float(combined_diff[s]) for s in aff) / len(aff)
        ignored = aff | ignored_extra
        outside_vals = [float(outside_diff[s]) for s in range(64) if s not in ignored]
        outside_vals.sort(reverse=True)
        outside_penalty = sum(outside_vals[:2]) * 0.85
        return avg_in - outside_penalty

    def _match_legal_moves(
        self,
        board: chess.Board,
        combined_diff: np.ndarray,
        edge_diff: np.ndarray,
        prev_move: Optional[chess.Move],
        recent_commit: bool = False,
    ) -> Optional[List[chess.Move]]:
        """Finds the 1-ply (or 2-ply) legal move(s) best explaining changed squares."""
        prev_squares = (
            {prev_move.from_square, prev_move.to_square} if prev_move else set()
        )
        # Only discount pure highlight fades (or recent animation tails) when evaluating *outside* penalty,
        # NEVER crush squares belonging to a candidate move (critical for recaptures!).
        outside_diff = combined_diff.copy()
        for sq in prev_squares:
            if edge_diff[sq] < 6.0 or recent_commit:
                outside_diff[sq] *= 0.25

        best_1ply: Optional[chess.Move] = None
        best_1ply_score = -1e9

        for mv in board.legal_moves:
            if mv.promotion and mv.promotion != chess.QUEEN:
                continue
            aff = _affected_squares(board, mv)
            # Guard against Chess.com promotion popup covering 4+ squares before user picks piece
            if mv.promotion is not None and int(np.sum(outside_diff > 9.0)) >= 4:
                continue
            extra: Set[int] = set()
            if board.gives_check(mv):
                opp_king = board.king(not board.turn)
                if opp_king is not None:
                    extra.add(opp_king)

            score = self._score_move_candidate(
                combined_diff, outside_diff, aff, extra, min_sq_thresh=6.5
            )
            if score is not None and score > best_1ply_score:
                best_1ply_score = score
                best_1ply = mv

        if best_1ply is not None and best_1ply_score > 5.5:
            return [best_1ply]

        # 2-ply fallback (e.g. instant premove or missed frame between two moves)
        changed_top = int(np.sum(outside_diff > 7.5))
        if 2 <= changed_top <= 7:
            best_2ply: Optional[List[chess.Move]] = None
            best_2ply_score = -1e9
            candidate_m1 = [
                m
                for m in board.legal_moves
                if (not m.promotion or m.promotion == chess.QUEEN)
                and combined_diff[m.from_square] > 6.0
            ]
            for m1 in candidate_m1:
                aff1 = _affected_squares(board, m1)
                b2 = board.copy(stack=False)
                b2.push(m1)
                for m2 in b2.legal_moves:
                    if m2.promotion and m2.promotion != chess.QUEEN:
                        continue
                    # Do not combine an unrelated 1-ply move with a phantom reversal of prev_move caused by animation tail
                    if (
                        recent_commit
                        and prev_move is not None
                        and m2.from_square == prev_move.to_square
                        and m2.to_square == prev_move.from_square
                        and not ({m1.from_square, m1.to_square} & prev_squares)
                    ):
                        continue
                    aff = aff1 | _affected_squares(b2, m2)
                    if combined_diff[m2.to_square] < 6.0 and m2.to_square != m1.from_square:
                        continue
                    extra2: Set[int] = set()
                    if b2.gives_check(m2):
                        opp_king = b2.king(not b2.turn)
                        if opp_king is not None:
                            extra2.add(opp_king)
                    score = self._score_move_candidate(
                        combined_diff, outside_diff, aff, extra2, min_sq_thresh=6.0
                    )
                    if score is not None and score > best_2ply_score:
                        best_2ply_score = score
                        best_2ply = [m1, m2]

            if best_2ply is not None and best_2ply_score > 7.0:
                return best_2ply

        return None

    def _explain_unmatched(
        self,
        board: chess.Board,
        combined_diff: np.ndarray,
        edge_diff: np.ndarray,
        prev_move: Optional[chess.Move],
    ) -> str:
        """Explains top changed squares and why the closest legal move was rejected."""
        top_sqs = sorted(range(64), key=lambda s: float(combined_diff[s]), reverse=True)[:4]
        sq_txt = " ".join(f"{chess.square_name(s)}={combined_diff[s]:.1f}" for s in top_sqs)
        best_mv = None
        best_raw = -1e9
        best_why = ""
        for mv in board.legal_moves:
            if mv.promotion and mv.promotion != chess.QUEEN:
                continue
            aff = _affected_squares(board, mv)
            avg_in = sum(float(combined_diff[s]) for s in aff) / len(aff)
            min_in = min(float(combined_diff[s]) for s in aff)
            out_vals = sorted([float(combined_diff[s]) for s in range(64) if s not in aff], reverse=True)
            pen = sum(out_vals[:2]) * 0.85
            score = avg_in - pen
            if score > best_raw:
                best_raw = score
                best_mv = mv
                best_why = f"min={min_in:.1f}, avg={avg_in:.1f}, pen={pen:.1f}, score={score:.1f}"
        mv_txt = f"{best_mv.uci()}({best_why})" if best_mv else "none"
        return f"squares=[{sq_txt}] closest={mv_txt}"

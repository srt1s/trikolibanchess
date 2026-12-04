"""Detailed diagnostics, anomaly capture, visual diff renderer, and Troubleshoot UI."""

from __future__ import annotations

import os
import platform
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

import chess
import cv2
import numpy as np
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont, QImage, QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QApplication,
)

from config import APP_DIR, CoachConfig
from overlay_widgets import exclude_window_from_capture


@dataclass
class DiagEvent:
    timestamp: str
    category: str
    message: str
    details: Dict[str, Any] = field(default_factory=dict)

    def format_line(self) -> str:
        if not self.details:
            return f"[{self.timestamp}] [{self.category}] {self.message}"
        kv = ", ".join(f"{k}={v}" for k, v in self.details.items())
        return f"[{self.timestamp}] [{self.category}] {self.message} | {kv}"


class DiagnosticsStore:
    """Thread-safe ring buffer of watcher/engine events with automatic disk logging."""

    def __init__(self, maxlen: int = 150) -> None:
        self._lock = threading.Lock()
        self._events: Deque[DiagEvent] = deque(maxlen=maxlen)
        self.baseline_frame: Optional[np.ndarray] = None
        self.latest_frame: Optional[np.ndarray] = None
        self.latest_combined: Optional[np.ndarray] = None
        self.latest_edge: Optional[np.ndarray] = None
        self.latest_gray: Optional[np.ndarray] = None
        self.latest_bgr: Optional[np.ndarray] = None
        self.last_match_summary: str = "Henüz hamle algılanmadı."
        self.last_unmatched_summary: str = "Yok"
        self.anomaly_snapshot: Optional[np.ndarray] = None
        self.anomaly_note: str = ""
        self.watcher_fps_ms: float = 0.0
        self.engine_pid: Optional[int] = None
        self.engine_restarts: int = 0
        self.last_engine_ms: float = 0.0
        self.last_engine_depth: int = 0

        self._diag_dir = APP_DIR / "diagnostics"
        self._log_file = self._diag_dir / "latest.log"
        try:
            self._diag_dir.mkdir(parents=True, exist_ok=True)
            self._log_file.write_text(
                f"=== Session started {datetime.now().isoformat(timespec='seconds')} ===\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    def log(self, category: str, message: str, **details: Any) -> None:
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        ev = DiagEvent(timestamp=ts, category=category, message=message, details=details)
        line = ev.format_line()
        with self._lock:
            self._events.append(ev)
            try:
                with self._log_file.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass

    def update_frames(
        self,
        baseline_frame: Optional[np.ndarray],
        latest_frame: Optional[np.ndarray],
        combined: Optional[np.ndarray] = None,
        edge: Optional[np.ndarray] = None,
        gray: Optional[np.ndarray] = None,
        bgr: Optional[np.ndarray] = None,
    ) -> None:
        with self._lock:
            if baseline_frame is not None:
                self.baseline_frame = baseline_frame.copy()
            if latest_frame is not None:
                self.latest_frame = latest_frame.copy()
            if combined is not None:
                self.latest_combined = combined.copy()
            if edge is not None:
                self.latest_edge = edge.copy()
            if gray is not None:
                self.latest_gray = gray.copy()
            if bgr is not None:
                self.latest_bgr = bgr.copy()

    def capture_anomaly(
        self, note: str, frame: Optional[np.ndarray], board: Optional[chess.Board] = None, player_color: str = "white", is_desync: bool = False
    ) -> None:
        with self._lock:
            self.anomaly_note = f"[{datetime.now().strftime('%H:%M:%S')}] {note}"
            if frame is not None:
                self.anomaly_snapshot = frame.copy()
                try:
                    self._diag_dir.mkdir(parents=True, exist_ok=True)
                    fname = "last_desync.png" if is_desync else "last_anomaly.png"
                    cv2.imwrite(str(self._diag_dir / fname), frame)
                except OSError:
                    pass
        if is_desync and board is not None:
            comp = self.build_comparison_image(board, player_color)
            if comp is not None:
                try:
                    self._diag_dir.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(self._diag_dir / "last_desync_comparison.png"), comp)
                except OSError:
                    pass

    def get_events_text(self) -> str:
        with self._lock:
            return "\n".join(ev.format_line() for ev in reversed(self._events))

    def build_comparison_image(
        self, board: chess.Board, player_color: str
    ) -> Optional[np.ndarray]:
        """Builds a 3-panel visual image: Baseline | Current + Diff Heatmap | Expected Board."""
        with self._lock:
            base = self.baseline_frame.copy() if self.baseline_frame is not None else None
            curr = self.latest_frame.copy() if self.latest_frame is not None else None
            comb = self.latest_combined.copy() if self.latest_combined is not None else None

        size = 280
        panels: List[np.ndarray] = []

        def prep_panel(img: Optional[np.ndarray], title: str) -> np.ndarray:
            canvas = np.full((size + 28, size, 3), 20, dtype=np.uint8)
            if img is not None:
                resized = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
                canvas[28:, :] = resized
            else:
                cv2.putText(
                    canvas,
                    "Goruntu yok",
                    (60, size // 2 + 20),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    (148, 163, 184),
                    1,
                )
            cv2.putText(
                canvas,
                title,
                (8, 19),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.52,
                (226, 232, 240),
                1,
                cv2.LINE_AA,
            )
            return canvas

        panels.append(prep_panel(base, "1. Taban (Baseline)"))

        curr_panel = prep_panel(curr, "2. Anlik Ekran + Fark")
        if comb is not None:
            sq = size / 8.0
            for sq_idx in range(64):
                val = float(comb[sq_idx])
                if val < 4.5:
                    continue
                f = chess.square_file(sq_idx)
                r = chess.square_rank(sq_idx)
                col = f if player_color == "white" else 7 - f
                row = 7 - r if player_color == "white" else r
                x0 = int(col * sq)
                y0 = int(28 + row * sq)
                x1 = int((col + 1) * sq)
                y1 = int(28 + (row + 1) * sq)
                color = (0, 0, 255) if val >= 9.0 else (0, 180, 255)
                cv2.rectangle(curr_panel, (x0 + 1, y0 + 1), (x1 - 1, y1 - 1), color, 2)
                cv2.putText(
                    curr_panel,
                    f"{val:.0f}",
                    (x0 + 4, y0 + 16),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.42,
                    color,
                    1,
                    cv2.LINE_AA,
                )
        panels.append(curr_panel)

        # Panel 3: Expected internal board schematic
        exp_img = np.zeros((size, size, 3), dtype=np.uint8)
        sq = size / 8.0
        for row in range(8):
            for col in range(8):
                sq_idx = (
                    chess.square(col, 7 - row)
                    if player_color == "white"
                    else chess.square(7 - col, row)
                )
                light = (chess.square_file(sq_idx) + chess.square_rank(sq_idx)) % 2 == 1
                bg = (220, 230, 210) if light else (95, 130, 75)
                x0, y0 = int(col * sq), int(row * sq)
                x1, y1 = int((col + 1) * sq), int((row + 1) * sq)
                exp_img[y0:y1, x0:x1] = bg
                piece = board.piece_at(sq_idx)
                if piece is not None:
                    txt = piece.symbol()
                    col_txt = (255, 255, 255) if piece.color == chess.WHITE else (20, 20, 20)
                    outline = (20, 20, 20) if piece.color == chess.WHITE else (230, 230, 230)
                    pos = (x0 + int(sq * 0.28), y0 + int(sq * 0.70))
                    cv2.putText(exp_img, txt, pos, cv2.FONT_HERSHEY_SIMPLEX, 0.72, outline, 3, cv2.LINE_AA)
                    cv2.putText(exp_img, txt, pos, cv2.FONT_HERSHEY_SIMPLEX, 0.72, col_txt, 1, cv2.LINE_AA)

        panels.append(prep_panel(exp_img, "3. Programin Bildigi Tahta"))
        return np.hstack(panels)

    def build_text_report(self, cfg: CoachConfig, board: chess.Board) -> str:
        with self._lock:
            events_copy = list(self._events)
            comb = self.latest_combined.copy() if self.latest_combined is not None else None
            edge = self.latest_edge.copy() if self.latest_edge is not None else None
            gray = self.latest_gray.copy() if self.latest_gray is not None else None
            bgr = self.latest_bgr.copy() if self.latest_bgr is not None else None
            last_match = self.last_match_summary
            last_unmatched = self.last_unmatched_summary
            anomaly = self.anomaly_note
            fps_ms = self.watcher_fps_ms
            sf_pid = self.engine_pid
            sf_restarts = self.engine_restarts
            sf_ms = self.last_engine_ms
            sf_depth = self.last_engine_depth

        top_diffs = "Yok"
        if comb is not None:
            ranked = sorted(range(64), key=lambda s: float(comb[s]), reverse=True)[:8]
            parts = []
            for s in ranked:
                if float(comb[s]) < 2.0:
                    continue
                e = float(edge[s]) if edge is not None else 0.0
                g = float(gray[s]) if gray is not None else 0.0
                b = float(bgr[s]) if bgr is not None else 0.0
                parts.append(
                    f"{chess.square_name(s)}(comb={comb[s]:.1f}, edge={e:.1f}, gray={g:.1f}, bgr={b:.1f})"
                )
            if parts:
                top_diffs = ", ".join(parts)

        reg = cfg.board_region
        reg_str = (
            f"logical=({reg.left},{reg.top},{reg.width}x{reg.height}) "
            f"phys=({reg.phys_left},{reg.phys_top},{reg.phys_width}x{reg.phys_height})"
            if reg
            else "NONE"
        )
        moves_uci = " ".join(m.uci() for m in board.move_stack) or "(baslangic)"

        lines = [
            "=== trikolibanchess TROUBLESHOOT RAPORU ===",
            f"Zaman: {datetime.now().isoformat(timespec='seconds')}",
            f"OS: {platform.platform()} | Python: {platform.python_version()}",
            f"Tahta Alani: {reg_str}",
            f"Oyuncu Rengi: {cfg.player_color} | Canli Izleme: {cfg.auto_detect_moves} | Oto Yeni Oyun: {cfg.auto_reset_new_game}",
            f"Stockfish: path={cfg.stockfish_path} | PID={sf_pid} | Restarts={sf_restarts} | Son Analiz={sf_ms:.0f}ms depth={sf_depth}",
            f"Watcher Dongu Suresi: {fps_ms:.1f}ms",
            f"Aktif FEN: {board.fen()}",
            f"Hamleler ({board.ply()} ply): {moves_uci}",
            f"Son Eslesen Hamle: {last_match}",
            f"Son Eslesmeyen Kareler: {last_unmatched}",
            f"Son Anomali: {anomaly or 'Yok'}",
            f"En Cok Degisen Kareler: {top_diffs}",
            "",
            "--- SON OLAY GUNLUGU (En yeni altta) ---",
            *(ev.format_line() for ev in events_copy),
        ]
        return "\n".join(lines)

    def save_bundle(self, cfg: CoachConfig, board: chess.Board) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_dir = APP_DIR / "diagnostics" / f"troubleshoot_{stamp}"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "report.txt").write_text(
            self.build_text_report(cfg, board), encoding="utf-8"
        )
        comp = self.build_comparison_image(board, cfg.player_color)
        if comp is not None:
            cv2.imwrite(str(out_dir / "comparison.png"), comp)
        with self._lock:
            anom = self.anomaly_snapshot.copy() if self.anomaly_snapshot is not None else None
        if anom is not None:
            cv2.imwrite(str(out_dir / "last_anomaly.png"), anom)
        return out_dir


class TroubleshootDialog(QDialog):
    """Live diagnostic inspector showing visual frame diffs, logs, and one-click export."""

    def __init__(
        self,
        parent,
        store: DiagnosticsStore,
        get_cfg_and_board,
        on_scan_midgame,
        on_resync_baseline,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.get_cfg_and_board = get_cfg_and_board
        self.on_scan_midgame = on_scan_midgame
        self.on_resync_baseline = on_resync_baseline

        self.setWindowTitle("trikolibanchess — Sorun Giderme (Troubleshoot)")
        self.setMinimumSize(880, 620)
        self.setStyleSheet(
            "QDialog { background:#0b1120; color:#e2e8f0; }"
            "QPushButton { background:#1e293b; color:#e2e8f0; border:1px solid #334155;"
            " border-radius:6px; padding:6px 10px; font-size:8.5pt; font-weight:600; }"
            "QPushButton:hover { background:#293548; }"
            "QTextEdit { background:#0f172a; color:#cbd5e1; border:1px solid #1e293b;"
            " border-radius:8px; font-family:Consolas; font-size:8.5pt; }"
        )

        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        self.lbl_summary = QLabel("")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet("color:#94a3b8; font-size:8.5pt;")
        lay.addWidget(self.lbl_summary)

        self.lbl_image = QLabel("Görüntü bekleniyor...")
        self.lbl_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_image.setFixedHeight(312)
        self.lbl_image.setStyleSheet("background:#0f172a; border:1px solid #1e293b; border-radius:8px;")
        lay.addWidget(self.lbl_image)

        self.txt_report = QTextEdit()
        self.txt_report.setReadOnly(True)
        lay.addWidget(self.txt_report, 1)

        btn_row = QHBoxLayout()
        btn_refresh = QPushButton("🔄 Yenile")
        btn_refresh.clicked.connect(self.refresh)
        btn_row.addWidget(btn_refresh)

        btn_copy = QPushButton("📋 Raporu Kopyala")
        btn_copy.clicked.connect(self._copy_report)
        btn_row.addWidget(btn_copy)

        btn_save = QPushButton("💾 Tanı Klasörüne Kaydet")
        btn_save.clicked.connect(self._save_bundle)
        btn_row.addWidget(btn_save)

        btn_scan = QPushButton("🔍 Orta Oyun Tara")
        btn_scan.clicked.connect(lambda: (self.on_scan_midgame(), self.refresh()))
        btn_row.addWidget(btn_scan)

        btn_base = QPushButton("📷 Tabanı Yenile")
        btn_base.clicked.connect(lambda: (self.on_resync_baseline(), self.refresh()))
        btn_row.addWidget(btn_base)

        btn_close = QPushButton("Kapat")
        btn_close.clicked.connect(self.close)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(1000)
        self.refresh()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        exclude_window_from_capture(self)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._timer.stop()
        super().closeEvent(event)

    def refresh(self) -> None:
        cfg, board = self.get_cfg_and_board()
        comp = self.store.build_comparison_image(board, cfg.player_color)
        if comp is not None:
            rgb = cv2.cvtColor(comp, cv2.COLOR_BGR2RGB)
            h, w, ch = rgb.shape
            qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
            pix = QPixmap.fromImage(qimg).scaled(
                self.lbl_image.width() or 840,
                308,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.lbl_image.setPixmap(pix)

        self.lbl_summary.setText(
            f"Son eşleşme: {self.store.last_match_summary}  •  "
            f"Son hata/eşleşmeme: {self.store.last_unmatched_summary}"
        )
        sb = self.txt_report.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 10
        self.txt_report.setPlainText(self.store.build_text_report(cfg, board))
        if at_bottom:
            sb.setValue(sb.maximum())

    def _copy_report(self) -> None:
        cfg, board = self.get_cfg_and_board()
        QApplication.clipboard().setText(self.store.build_text_report(cfg, board))
        QMessageBox.information(self, "Kopyalandı", "Detaylı teşhis raporu panoya kopyalandı.")

    def _save_bundle(self) -> None:
        cfg, board = self.get_cfg_and_board()
        out_dir = self.store.save_bundle(cfg, board)
        try:
            os.startfile(str(out_dir))
        except OSError:
            pass
        QMessageBox.information(self, "Kaydedildi", f"Rapor ve görseller kaydedildi:\n{out_dir}")

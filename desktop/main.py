"""Main Chess Coach Overlay application window and controller."""

from __future__ import annotations

import ctypes
import faulthandler
import io
import sys
import threading
from ctypes import wintypes
from typing import List, Optional, Tuple

import chess
import chess.pgn
from PyQt6.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QGuiApplication, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from board_scanner import scan_board_from_frame
from board_watcher import (
    BoardWatcher,
    _extract_square_features,
    _guess_bottom_color,
    _looks_like_starting_position,
    grab_board_frame,
)
from coach import CoachFeedback, build_coach_feedback
from config import APP_DIR, BoardRegion, CoachConfig
from engine import AnalysisResult, StockfishEngine
from overlay_widgets import (
    BoardOverlay,
    EvalBarWidget,
    MiniBoardWidget,
    RegionSelectorOverlay,
    exclude_window_from_capture,
)
from troubleshoot import DiagnosticsStore, TroubleshootDialog

WM_HOTKEY = 0x0312
HOTKEY_TOGGLE_ARROWS = 1001   # F8
HOTKEY_SELECT_BOARD = 1002    # F9
HOTKEY_NEW_GAME = 1003        # F10
HOTKEY_TOGGLE_OVERLAY = 1004  # Insert
VK_F8 = 0x77
VK_F9 = 0x78
VK_F10 = 0x79
VK_INSERT = 0x2D


STYLESHEET = """
QWidget#CoachRoot {
    background-color: #0b1120;
    border: 1px solid #1e293b;
    border-radius: 14px;
    color: #e2e8f0;
    font-family: "Segoe UI";
}
QFrame#Card {
    background-color: #111b2e;
    border: 1px solid #1e293b;
    border-radius: 10px;
}
QFrame#ThreatCard {
    background-color: #2a1218;
    border: 1px solid #7f1d1d;
    border-radius: 8px;
}
QPushButton {
    background-color: #1e293b;
    color: #e2e8f0;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 5px 9px;
    font-size: 8.5pt;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #293548;
    border-color: #475569;
}
QPushButton:pressed {
    background-color: #0f172a;
}
QPushButton#PrimaryBtn {
    background-color: #059669;
    border-color: #10b981;
    color: #ffffff;
}
QPushButton#PrimaryBtn:hover {
    background-color: #10b981;
}
QPushButton#ActiveToggle {
    background-color: #0f3d33;
    border-color: #10b981;
    color: #6ee7b7;
}
QPushButton#IconBtn {
    background-color: transparent;
    border: none;
    color: #94a3b8;
    font-size: 10pt;
    padding: 2px 7px;
}
QPushButton#IconBtn:hover {
    color: #f8fafc;
    background-color: #1e293b;
    border-radius: 5px;
}
QComboBox {
    background-color: #1e293b;
    color: #e2e8f0;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 8.5pt;
}
QCheckBox {
    color: #cbd5e1;
    font-size: 8.5pt;
    spacing: 6px;
}
QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border-radius: 4px;
    border: 1px solid #475569;
    background: #0f172a;
}
QCheckBox::indicator:checked {
    background: #10b981;
    border-color: #10b981;
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollBar:vertical {
    background: transparent;
    width: 5px;
    margin: 2px 0;
}
QScrollBar::handle:vertical {
    background: #334155;
    border-radius: 2px;
    min-height: 20px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QSlider::groove:horizontal {
    height: 4px;
    background: #1e293b;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #10b981;
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}
"""


class CoachWindow(QWidget):
    """Floating sidekick panel synced with screen overlay and Stockfish."""

    analysis_received = pyqtSignal(object)     # AnalysisResult
    engine_error_sig = pyqtSignal(str)
    moves_detected_sig = pyqtSignal(object)    # List[chess.Move]
    new_game_detected_sig = pyqtSignal(object) # Optional[str] guessed player color
    watcher_status_sig = pyqtSignal(str, str)  # (kind, message)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("CoachRoot")
        self.setWindowTitle("trikolibanchess")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setStyleSheet(STYLESHEET)

        screen = QGuiApplication.primaryScreen()
        avail_h = screen.availableGeometry().height() if screen else 900
        self.setFixedSize(376, min(736, max(520, avail_h - 48)))

        self.cfg = CoachConfig.load()
        self.board = chess.Board()
        self.eval_history: List[Optional[int]] = []
        self.last_eval_cp: Optional[int] = None
        self.last_mover_was_white: Optional[bool] = None
        self.latest_feedback: Optional[CoachFeedback] = None
        self._last_threat_uci: Optional[str] = None
        self._drag_pos: Optional[QPoint] = None
        self._selector: Optional[RegionSelectorOverlay] = None
        self._troubleshoot_dlg: Optional[TroubleshootDialog] = None
        self._overlay_visible: bool = True
        self.diag = DiagnosticsStore()

        self.board_overlay = BoardOverlay()

        self.engine = StockfishEngine(
            executable_path=self.cfg.stockfish_path,
            threads=self.cfg.threads,
            hash_mb=self.cfg.hash_mb,
            on_result=lambda res: self.analysis_received.emit(res),
            on_error=lambda msg: self.engine_error_sig.emit(msg),
            diag=self.diag,
        )
        self.watcher = BoardWatcher(
            on_moves_detected=lambda mvs: self.moves_detected_sig.emit(mvs),
            on_new_game_detected=lambda col: self.new_game_detected_sig.emit(col),
            on_status=lambda kind, msg: self.watcher_status_sig.emit(kind, msg),
            diag=self.diag,
        )

        self.analysis_received.connect(self._on_analysis_result)
        self.engine_error_sig.connect(self._on_engine_error)
        self.moves_detected_sig.connect(self._on_moves_detected)
        self.new_game_detected_sig.connect(self._on_auto_new_game)
        self.watcher_status_sig.connect(self._on_watcher_status)

        self._build_ui()
        self._setup_tray()
        self._restore_position()
        self._start_services()

    def _setup_tray(self) -> None:
        """Creates a system tray icon so hiding via Insert never exits the app."""
        self._tray: Optional[QSystemTrayIcon] = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        pix = QPixmap(32, 32)
        pix.fill(QColor("#0b1120"))
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(QColor("#10b981"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(2, 2, 28, 28, 7, 7)
        p.setPen(QColor("#0b1120"))
        p.setFont(QFont("Segoe UI Symbol", 16, QFont.Weight.Bold))
        p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "♟")
        p.end()

        tray = QSystemTrayIcon(QIcon(pix), self)
        tray.setToolTip("trikolibanchess (Göster/Gizle: Insert)")
        menu = QMenu(self)
        act_toggle = QAction("Göster / Gizle (Insert)", self)
        act_toggle.triggered.connect(self.toggle_all_overlay)
        menu.addAction(act_toggle)
        act_diag = QAction("Sorun Gider", self)
        act_diag.triggered.connect(self.open_troubleshoot)
        menu.addAction(act_diag)
        menu.addSeparator()
        act_quit = QAction("Çıkış", self)
        act_quit.triggered.connect(self.close)
        menu.addAction(act_quit)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self.toggle_all_overlay()
            if reason == QSystemTrayIcon.ActivationReason.Trigger
            else None
        )
        tray.show()
        self._tray = tray

    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(8, 8, 10, 10)
        outer.setSpacing(8)

        # Left evaluation bar
        self.eval_bar = EvalBarWidget()
        outer.addWidget(self.eval_bar)

        main_col = QVBoxLayout()
        main_col.setContentsMargins(0, 0, 0, 0)
        main_col.setSpacing(6)
        outer.addLayout(main_col, 1)

        # Title / Drag bar (pinned at top)
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        title_lbl = QLabel("♟ trikolibanchess")
        title_lbl.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        title_lbl.setStyleSheet("color: #f8fafc;")
        title_row.addWidget(title_lbl)

        self.status_pill = QLabel("Başlatılıyor")
        self.status_pill.setStyleSheet(
            "background:#0f3d33; color:#6ee7b7; border-radius:9px;"
            "padding:2px 8px; font-size:7.5pt; font-weight:600;"
        )
        title_row.addWidget(self.status_pill)
        title_row.addStretch()

        min_btn = QPushButton("—")
        min_btn.setObjectName("IconBtn")
        min_btn.setToolTip("Küçült")
        min_btn.clicked.connect(self.showMinimized)
        title_row.addWidget(min_btn)

        close_btn = QPushButton("✕")
        close_btn.setObjectName("IconBtn")
        close_btn.setToolTip("Kapat")
        close_btn.clicked.connect(self.close)
        title_row.addWidget(close_btn)
        main_col.addLayout(title_row)

        # Calibration & side controls (pinned)
        top_controls = QHBoxLayout()
        top_controls.setSpacing(6)

        self.btn_calibrate = QPushButton("🎯 Tahtayı Seç (F9)")
        self.btn_calibrate.setObjectName("PrimaryBtn")
        self.btn_calibrate.clicked.connect(self.start_calibration)
        top_controls.addWidget(self.btn_calibrate, 2)

        self.btn_color = QPushButton()
        self.btn_color.clicked.connect(self.toggle_player_color)
        top_controls.addWidget(self.btn_color, 1)

        main_col.addLayout(top_controls)

        # Second control row: Arrows & Pause (pinned)
        toggle_row = QHBoxLayout()
        toggle_row.setSpacing(6)

        self.btn_arrows = QPushButton("👁 Oklar Açık (F8)")
        self.btn_arrows.clicked.connect(self.toggle_arrows)
        toggle_row.addWidget(self.btn_arrows)

        self.btn_watch = QPushButton("▶ Canlı İzle")
        self.btn_watch.clicked.connect(self.toggle_watching)
        toggle_row.addWidget(self.btn_watch)
        main_col.addLayout(toggle_row)

        # Scrollable body prevents Windows geometry jumps mid-game
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body_widget = QWidget()
        body_widget.setStyleSheet("background: transparent;")
        body_col = QVBoxLayout(body_widget)
        body_col.setContentsMargins(0, 0, 2, 0)
        body_col.setSpacing(7)
        scroll.setWidget(body_widget)
        main_col.addWidget(scroll, 1)

        # Advice card
        advice_card = QFrame()
        advice_card.setObjectName("Card")
        advice_lay = QVBoxLayout(advice_card)
        advice_lay.setContentsMargins(10, 8, 10, 8)
        advice_lay.setSpacing(5)

        head_row = QHBoxLayout()
        self.lbl_turn = QLabel("Sıra: Beyaz")
        self.lbl_turn.setStyleSheet("color:#94a3b8; font-size:8.5pt; font-weight:600;")
        head_row.addWidget(self.lbl_turn)
        head_row.addStretch()

        self.lbl_last_badge = QLabel("")
        self.lbl_last_badge.setVisible(False)
        head_row.addWidget(self.lbl_last_badge)
        advice_lay.addLayout(head_row)

        move_row = QHBoxLayout()
        self.lbl_best_move = QLabel("—")
        self.lbl_best_move.setFont(QFont("Segoe UI", 15, QFont.Weight.Bold))
        self.lbl_best_move.setStyleSheet("color:#34d399;")
        move_row.addWidget(self.lbl_best_move)

        self.lbl_eval = QLabel("0.0")
        self.lbl_eval.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        self.lbl_eval.setStyleSheet(
            "background:#1e293b; color:#f8fafc; border-radius:6px; padding:2px 8px;"
        )
        move_row.addStretch()
        move_row.addWidget(self.lbl_eval)
        advice_lay.addLayout(move_row)

        self.lbl_summary = QLabel("Tahtayı seçerek analizi başlatabilir veya aşağıdaki mini tahtayı kullanabilirsin.")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet("color:#cbd5e1; font-size:8.5pt;")
        advice_lay.addWidget(self.lbl_summary)

        self.lbl_reasons = QLabel("")
        self.lbl_reasons.setWordWrap(True)
        self.lbl_reasons.setStyleSheet("color:#94a3b8; font-size:8.5pt;")
        advice_lay.addWidget(self.lbl_reasons)
        body_col.addWidget(advice_card)

        # Threat alert banner
        self.threat_card = QFrame()
        self.threat_card.setObjectName("ThreatCard")
        threat_lay = QHBoxLayout(self.threat_card)
        threat_lay.setContentsMargins(9, 6, 9, 6)
        self.lbl_threat = QLabel("")
        self.lbl_threat.setWordWrap(True)
        self.lbl_threat.setStyleSheet("color:#fca5a5; font-size:8.5pt; font-weight:600;")
        threat_lay.addWidget(self.lbl_threat)
        self.threat_card.setVisible(False)
        body_col.addWidget(self.threat_card)

        # Mini board + position tools
        board_card = QFrame()
        board_card.setObjectName("Card")
        board_lay = QVBoxLayout(board_card)
        board_lay.setContentsMargins(8, 8, 8, 8)
        board_lay.setSpacing(6)

        board_head = QHBoxLayout()
        mb_title = QLabel("Canlı Tahta Senkronu")
        mb_title.setStyleSheet("color:#94a3b8; font-size:7.5pt; font-weight:700;")
        board_head.addWidget(mb_title)
        board_head.addStretch()

        self.btn_toggle_miniboard = QPushButton("Gizle")
        self.btn_toggle_miniboard.setStyleSheet("padding:2px 8px; font-size:7.5pt;")
        self.btn_toggle_miniboard.clicked.connect(self._toggle_miniboard)
        board_head.addWidget(self.btn_toggle_miniboard)
        board_lay.addLayout(board_head)

        self.mini_board = MiniBoardWidget()
        self.mini_board.manual_move_played.connect(self._on_manual_mini_move)
        mb_center = QHBoxLayout()
        mb_center.addStretch()
        mb_center.addWidget(self.mini_board)
        mb_center.addStretch()
        board_lay.addLayout(mb_center)

        self.lbl_history = QLabel("Hamle geçmişi: —")
        self.lbl_history.setWordWrap(True)
        self.lbl_history.setStyleSheet("color:#94a3b8; font-size:7.5pt;")
        board_lay.addWidget(self.lbl_history)

        pos_btns = QHBoxLayout()
        pos_btns.setSpacing(4)
        btn_undo = QPushButton("↶ Geri Al")
        btn_undo.clicked.connect(self.undo_move)
        pos_btns.addWidget(btn_undo)

        btn_new = QPushButton("🔄 Yeni (F10)")
        btn_new.clicked.connect(self.reset_new_game)
        pos_btns.addWidget(btn_new)

        btn_fen = QPushButton("📋 FEN/PGN")
        btn_fen.clicked.connect(self.prompt_load_fen_pgn)
        pos_btns.addWidget(btn_fen)

        btn_resync = QPushButton("📷 Taban")
        btn_resync.setToolTip("Mevcut ekran görüntüsünü yeni referans olarak al")
        btn_resync.clicked.connect(self._resync_baseline)
        pos_btns.addWidget(btn_resync)
        board_lay.addLayout(pos_btns)

        scan_btns = QHBoxLayout()
        scan_btns.setSpacing(4)
        btn_scan = QPushButton("🔍 Pozisyonu Tara (Orta Oyun)")
        btn_scan.setToolTip("Ekrandaki mevcut taş dizilimini okuyup aktif konuma senkronlar")
        btn_scan.clicked.connect(lambda: self.scan_screen_position(auto_only_if_nonstart=False))
        scan_btns.addWidget(btn_scan, 2)

        btn_turn = QPushButton("⚡ Sıra Değiştir")
        btn_turn.setToolTip("Hamle sırasını Beyaz/Siyah arasında çevir")
        btn_turn.clicked.connect(self.flip_turn)
        scan_btns.addWidget(btn_turn, 1)
        board_lay.addLayout(scan_btns)
        body_col.addWidget(board_card)

        # Settings card
        cfg_card = QFrame()
        cfg_card.setObjectName("Card")
        cfg_lay = QVBoxLayout(cfg_card)
        cfg_lay.setContentsMargins(10, 7, 10, 7)
        cfg_lay.setSpacing(5)

        speed_row = QHBoxLayout()
        speed_lbl = QLabel("Analiz Hızı:")
        speed_lbl.setStyleSheet("color:#94a3b8; font-size:8.5pt;")
        speed_row.addWidget(speed_lbl)
        self.combo_speed = QComboBox()
        self.combo_speed.addItem("Hızlı (0.35s)", 350)
        self.combo_speed.addItem("Dengeli (0.75s)", 750)
        self.combo_speed.addItem("Derin (1.50s)", 1500)
        self.combo_speed.addItem("Çok Derin (2.50s)", 2500)
        idx = self.combo_speed.findData(self.cfg.movetime_ms)
        self.combo_speed.setCurrentIndex(idx if idx >= 0 else 1)
        self.combo_speed.currentIndexChanged.connect(self._on_speed_changed)
        speed_row.addWidget(self.combo_speed, 1)

        btn_sf = QPushButton("⚙ Motor")
        btn_sf.setToolTip("Stockfish .exe yolunu seç")
        btn_sf.clicked.connect(self._pick_stockfish)
        speed_row.addWidget(btn_sf)
        cfg_lay.addLayout(speed_row)

        chk_row = QHBoxLayout()
        self.chk_threat = QCheckBox("Tehdit Oku")
        self.chk_threat.setChecked(self.cfg.show_threat_arrow)
        self.chk_threat.toggled.connect(self._on_visual_opts_changed)
        chk_row.addWidget(self.chk_threat)

        self.chk_secondary = QCheckBox("Alternatif Oklar")
        self.chk_secondary.setChecked(self.cfg.show_secondary_arrows)
        self.chk_secondary.toggled.connect(self._on_visual_opts_changed)
        chk_row.addWidget(self.chk_secondary)
        cfg_lay.addLayout(chk_row)

        op_row = QHBoxLayout()
        op_lbl = QLabel("Ok Şeffaflığı:")
        op_lbl.setStyleSheet("color:#94a3b8; font-size:7.5pt;")
        op_row.addWidget(op_lbl)
        self.slider_opacity = QSlider(Qt.Orientation.Horizontal)
        self.slider_opacity.setRange(25, 100)
        self.slider_opacity.setValue(int(self.cfg.overlay_opacity * 100))
        self.slider_opacity.valueChanged.connect(self._on_visual_opts_changed)
        op_row.addWidget(self.slider_opacity, 1)
        cfg_lay.addLayout(op_row)

        btn_troubleshoot = QPushButton("🛠 Sorun Gider / Teşhis (Troubleshoot)")
        btn_troubleshoot.setToolTip("Canlı ekran fark haritasını, olay günlüğünü ve hata raporunu aç")
        btn_troubleshoot.clicked.connect(self.open_troubleshoot)
        cfg_lay.addWidget(btn_troubleshoot)

        body_col.addWidget(cfg_card)
        body_col.addStretch()
        self._refresh_toggle_buttons()

    def _start_services(self) -> None:
        ok = self.engine.start()
        if ok:
            self._set_status("Stockfish Hazır", "#0f3d33", "#6ee7b7")
        else:
            self._set_status("Motor Hatası", "#450a0a", "#fca5a5")

        if self.cfg.board_region is not None:
            self.board_overlay.set_region(self.cfg.board_region)
            wda_ok = exclude_window_from_capture(self.board_overlay)
            self.diag.log("UI", "Overlay WDA durumu", excluded_from_capture=wda_ok)
        self._sync_watcher_config()
        self.watcher.start()
        self._refresh_board_ui_and_analyze()
        if self.cfg.board_region is not None:
            QTimer.singleShot(450, lambda: self.scan_screen_position(auto_only_if_nonstart=True))

    def _register_hotkeys(self) -> None:
        try:
            hwnd = int(self.winId())
            u32 = ctypes.windll.user32
            u32.RegisterHotKey(hwnd, HOTKEY_TOGGLE_ARROWS, 0, VK_F8)
            u32.RegisterHotKey(hwnd, HOTKEY_SELECT_BOARD, 0, VK_F9)
            u32.RegisterHotKey(hwnd, HOTKEY_NEW_GAME, 0, VK_F10)
            u32.RegisterHotKey(hwnd, HOTKEY_TOGGLE_OVERLAY, 0, VK_INSERT)
        except Exception:
            pass

    def _unregister_hotkeys(self) -> None:
        try:
            hwnd = int(self.winId())
            u32 = ctypes.windll.user32
            for hk in (
                HOTKEY_TOGGLE_ARROWS,
                HOTKEY_SELECT_BOARD,
                HOTKEY_NEW_GAME,
                HOTKEY_TOGGLE_OVERLAY,
            ):
                u32.UnregisterHotKey(hwnd, hk)
        except Exception:
            pass

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._register_hotkeys()

    def nativeEvent(self, eventType, message):  # type: ignore[override]
        if eventType == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                hk_id = msg.wParam
                if hk_id == HOTKEY_TOGGLE_ARROWS:
                    self.toggle_arrows()
                    return True, 0
                if hk_id == HOTKEY_SELECT_BOARD:
                    self.start_calibration()
                    return True, 0
                if hk_id == HOTKEY_NEW_GAME:
                    self.reset_new_game()
                    return True, 0
                if hk_id == HOTKEY_TOGGLE_OVERLAY:
                    self.toggle_all_overlay()
                    return True, 0
        return False, 0

    def _restore_position(self) -> None:
        if self.cfg.panel_x is not None and self.cfg.panel_y is not None:
            self.move(self.cfg.panel_x, self.cfg.panel_y)
        elif self.cfg.board_region is not None:
            self._snap_next_to_board(self.cfg.board_region)
        else:
            screen = QGuiApplication.primaryScreen()
            if screen:
                ag = screen.availableGeometry()
                self.move(ag.right() - self.width() - 24, ag.top() + 40)

    def _snap_next_to_board(self, region: BoardRegion) -> None:
        screen = QGuiApplication.screenAt(QPoint(region.left, region.top)) or QGuiApplication.primaryScreen()
        if not screen:
            return
        ag = screen.availableGeometry()
        right_x = region.left + region.width + 14
        if right_x + self.width() <= ag.right():
            x = right_x
        else:
            x = max(ag.left() + 8, region.left - self.width() - 14)
        y = max(ag.top() + 8, min(region.top, ag.bottom() - self.height() - 8))
        self.move(x, y)

    def _set_status(self, text: str, bg: str, fg: str) -> None:
        self.status_pill.setText(text)
        self.status_pill.setStyleSheet(
            f"background:{bg}; color:{fg}; border-radius:9px;"
            "padding:2px 8px; font-size:7.5pt; font-weight:600;"
        )

    def _refresh_toggle_buttons(self) -> None:
        if self.cfg.player_color == "white":
            self.btn_color.setText("⬜ Beyazım")
        else:
            self.btn_color.setText("⬛ Siyahım")

        if self.cfg.show_arrows:
            self.btn_arrows.setText("👁 Oklar Açık (F8)")
            self.btn_arrows.setObjectName("ActiveToggle")
        else:
            self.btn_arrows.setText("🙈 Oklar Gizli (F8)")
            self.btn_arrows.setObjectName("")

        if self.cfg.board_region is None:
            self.btn_watch.setText("⏸ Tahta Seçilmedi")
            self.btn_watch.setObjectName("")
        elif self.cfg.auto_detect_moves:
            self.btn_watch.setText("▶ Canlı İzliyor")
            self.btn_watch.setObjectName("ActiveToggle")
        else:
            self.btn_watch.setText("⏸ İzleme Durdu")
            self.btn_watch.setObjectName("")

        for btn in (self.btn_arrows, self.btn_watch):
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _sync_watcher_config(self) -> None:
        self.watcher.configure(
            region=self.cfg.board_region,
            player_color=self.cfg.player_color,
            enabled=self.cfg.auto_detect_moves and self.cfg.board_region is not None,
            auto_reset=self.cfg.auto_reset_new_game,
        )
        if self.cfg.board_region is None:
            self._set_status("Tahta Seç", "#3f2e08", "#fde68a")
        elif self.cfg.auto_detect_moves:
            self._set_status("Canlı İzleme", "#0f3d33", "#6ee7b7")
        else:
            self._set_status("Duraklatıldı", "#1e293b", "#cbd5e1")

    def start_calibration(self) -> None:
        if self._selector is not None:
            self._selector.close()
        self.board_overlay.hide()
        self._selector = RegionSelectorOverlay(player_color=self.cfg.player_color)
        self._selector.region_selected.connect(self._on_region_selected)
        self._selector.cancelled.connect(self._on_calibration_cancelled)
        self._selector.show()

    def _on_region_selected(self, region: BoardRegion) -> None:
        self.cfg.board_region = region
        self.cfg.save()
        self.board_overlay.set_region(region)
        wda_ok = exclude_window_from_capture(self.board_overlay)
        self.diag.log("UI", "Tahta kalibre edildi", wda_excluded=wda_ok, w=region.width, h=region.height)
        self._snap_next_to_board(region)
        self.watcher.sync_board(self.board, reset_baseline=True)
        self._sync_watcher_config()
        self._refresh_toggle_buttons()
        self._refresh_board_ui_and_analyze()
        QTimer.singleShot(140, lambda: self.scan_screen_position(auto_only_if_nonstart=True))

    def flip_turn(self) -> None:
        self.board.turn = not self.board.turn
        self.eval_history.clear()
        self.last_eval_cp = None
        self.last_mover_was_white = None
        self.watcher.sync_board(self.board, reset_baseline=True)
        self._refresh_board_ui_and_analyze()

    def scan_screen_position(self, auto_only_if_nonstart: bool = False) -> None:
        region = self.cfg.board_region
        if region is None:
            return
        frame = grab_board_frame(region)
        if frame is None:
            return
        _, _, _, stds = _extract_square_features(frame, self.cfg.player_color)
        if _looks_like_starting_position(stds):
            guessed = _guess_bottom_color(frame)
            if guessed in ("white", "black") and guessed != self.cfg.player_color:
                self.cfg.player_color = guessed
                self.cfg.save()
                self._refresh_toggle_buttons()
                self._sync_watcher_config()
            if auto_only_if_nonstart and (self.board.ply() > 0 or self.board.fen() != chess.STARTING_FEN):
                self.reset_new_game()
            elif not auto_only_if_nonstart:
                self.reset_new_game()
                self.lbl_summary.setText("Başlangıç konumu algılandı.")
            return

        default_turn = chess.WHITE if self.cfg.player_color == "white" else chess.BLACK
        scanned = scan_board_from_frame(frame, self.cfg.player_color, default_turn=default_turn)
        if scanned is None:
            if not auto_only_if_nonstart:
                self.lbl_summary.setText("Tahta taranamadı; tahta bölgesinin tam oturduğundan emin ol.")
            return

        self.board = scanned.board
        self.eval_history.clear()
        self.last_eval_cp = None
        self.last_mover_was_white = None
        self.watcher.sync_board(self.board, reset_baseline=True)
        self._refresh_board_ui_and_analyze()
        turn_hint = "son hamle vurgusundan" if scanned.detected_turn_from_highlight else "varsayılan sıradan"
        self.diag.log(
            "SCANNER",
            "Orta oyun pozisyonu tarandi",
            pieces=scanned.occupied_count,
            turn=("w" if self.board.turn == chess.WHITE else "b"),
            from_hl=scanned.detected_turn_from_highlight,
            fen=self.board.fen(),
        )
        self.lbl_summary.setText(
            f"Orta oyun pozisyonu tarandı ({scanned.occupied_count} taş, sıra {turn_hint})."
        )

    def toggle_all_overlay(self) -> None:
        """Insert hotkey: toggles both floating panel and board arrow overlay visibility."""
        self._overlay_visible = not self._overlay_visible
        if self._overlay_visible:
            self.show()
            if self.cfg.board_region is not None and self.cfg.show_arrows:
                self.board_overlay.show()
                exclude_window_from_capture(self.board_overlay)
            self.diag.log("UI", "Overlay acildi (Insert)")
        else:
            self.board_overlay.hide()
            self.hide()
            self.diag.log("UI", "Overlay gizlendi (Insert)")

    def _on_calibration_cancelled(self) -> None:
        if self.cfg.board_region is not None and self.cfg.show_arrows:
            self.board_overlay.show()

    def toggle_player_color(self) -> None:
        self.cfg.player_color = "black" if self.cfg.player_color == "white" else "white"
        self.cfg.save()
        self._refresh_toggle_buttons()
        self._sync_watcher_config()
        self._refresh_board_ui_and_analyze()

    def toggle_arrows(self) -> None:
        self.cfg.show_arrows = not self.cfg.show_arrows
        self.cfg.save()
        self._refresh_toggle_buttons()
        self._push_overlay_update()

    def toggle_watching(self) -> None:
        self.cfg.auto_detect_moves = not self.cfg.auto_detect_moves
        self.cfg.save()
        self._refresh_toggle_buttons()
        self._sync_watcher_config()
        if self.cfg.auto_detect_moves:
            self.watcher.capture_baseline_now()

    def _toggle_miniboard(self) -> None:
        vis = not self.mini_board.isVisible()
        self.mini_board.setVisible(vis)
        self.btn_toggle_miniboard.setText("Gizle" if vis else "Göster")

    def _on_speed_changed(self) -> None:
        ms = self.combo_speed.currentData()
        if isinstance(ms, int):
            self.cfg.movetime_ms = ms
            self.cfg.save()
            self._trigger_analysis()

    def _on_visual_opts_changed(self) -> None:
        self.cfg.show_threat_arrow = self.chk_threat.isChecked()
        self.cfg.show_secondary_arrows = self.chk_secondary.isChecked()
        self.cfg.overlay_opacity = self.slider_opacity.value() / 100.0
        self.cfg.save()
        self._push_overlay_update()

    def _pick_stockfish(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Stockfish Executable Seç",
            self.cfg.stockfish_path,
            "Executable (*.exe);;All Files (*.*)",
        )
        if path:
            self.cfg.stockfish_path = path
            self.cfg.save()
            self.engine.stop()
            self.engine.executable_path = path
            if self.engine.start():
                self._set_status("Stockfish Hazır", "#0f3d33", "#6ee7b7")
                self._trigger_analysis()

    def _resync_baseline(self) -> None:
        self.diag.log("UI", "Taban manuel yenilendi")
        self.watcher.capture_baseline_now()
        self.lbl_summary.setText("Ekran referansı yenilendi. Sıradaki hamle bekleniyor.")

    def open_troubleshoot(self) -> None:
        if self._troubleshoot_dlg is None:
            self._troubleshoot_dlg = TroubleshootDialog(
                parent=self,
                store=self.diag,
                get_cfg_and_board=lambda: (self.cfg, self.board),
                on_scan_midgame=lambda: self.scan_screen_position(auto_only_if_nonstart=False),
                on_resync_baseline=self._resync_baseline,
            )
        self._troubleshoot_dlg.show()
        self._troubleshoot_dlg.raise_()
        self._troubleshoot_dlg.activateWindow()
        self._troubleshoot_dlg.refresh()

    def reset_new_game(self) -> None:
        self.board = chess.Board()
        self.eval_history.clear()
        self.last_eval_cp = None
        self.last_mover_was_white = None
        self.watcher.sync_board(self.board, reset_baseline=True)
        self._refresh_board_ui_and_analyze()

    def undo_move(self) -> None:
        if not self.board.move_stack:
            return
        self.board.pop()
        if self.eval_history:
            self.eval_history.pop()
        self.last_eval_cp = self.eval_history[-1] if self.eval_history else None
        self.last_mover_was_white = None
        self.watcher.sync_board(self.board, reset_baseline=True)
        self._refresh_board_ui_and_analyze()

    def prompt_load_fen_pgn(self) -> None:
        text, ok = QInputDialog.getMultiLineText(
            self,
            "FEN veya PGN Yükle",
            "Pozisyon için FEN veya hamle listesi (PGN) yapıştırın:",
            self.board.fen(),
        )
        if not ok or not text.strip():
            return
        raw = text.strip()
        try:
            new_board = chess.Board(raw)
        except ValueError:
            # Try parsing as PGN
            try:
                game = chess.pgn.read_game(io.StringIO(raw))
                if game is None:
                    raise ValueError("Geçersiz PGN")
                new_board = game.board()
                for mv in game.mainline_moves():
                    new_board.push(mv)
            except Exception:
                QMessageBox.warning(self, "Geçersiz Girdi", "Geçerli bir FEN veya PGN algılanamadı.")
                return

        self.board = new_board
        self.eval_history.clear()
        self.last_eval_cp = None
        self.last_mover_was_white = None
        self.watcher.sync_board(self.board, reset_baseline=True)
        self._refresh_board_ui_and_analyze()

    def _on_manual_mini_move(self, move: chess.Move) -> None:
        if move not in self.board.legal_moves:
            return
        self._apply_moves([move], from_watcher=False)

    def _on_moves_detected(self, moves: List[chess.Move]) -> None:
        self._apply_moves(moves, from_watcher=True)

    def _on_auto_new_game(self, guessed_color: Optional[str]) -> None:
        if guessed_color in ("white", "black") and guessed_color != self.cfg.player_color:
            self.cfg.player_color = guessed_color
            self.cfg.save()
            self._refresh_toggle_buttons()
        self.board = chess.Board()
        self.eval_history.clear()
        self.last_eval_cp = None
        self.last_mover_was_white = None
        self.watcher.sync_board(self.board, reset_baseline=False)
        self._refresh_board_ui_and_analyze()
        color_tr = "Beyaz" if self.cfg.player_color == "white" else "Siyah"
        self.lbl_summary.setText(f"Yeni oyun algılandı ({color_tr})! Tahta başlangıca sıfırlandı.")

    def _on_watcher_status(self, kind: str, msg: str) -> None:
        if not self.cfg.auto_detect_moves or self.cfg.board_region is None:
            return
        if kind == "ok":
            self._set_status(msg, "#0f3d33", "#6ee7b7")
        elif kind == "occluded":
            self._set_status(msg, "#3f2e08", "#fde68a")
        elif kind == "desync":
            self._set_status(msg, "#450a0a", "#fca5a5")

    def _apply_moves(self, moves: List[chess.Move], from_watcher: bool) -> None:
        applied = False
        desynced = False
        for mv in moves:
            if mv in self.board.legal_moves:
                if self.latest_feedback is not None:
                    self.eval_history.append(self.latest_feedback.eval_cp)
                    self.last_eval_cp = self.latest_feedback.eval_cp
                else:
                    self.eval_history.append(None)
                self.last_mover_was_white = self.board.turn == chess.WHITE
                self.board.push(mv)
                applied = True
            else:
                desynced = True
                break

        if not applied and not desynced:
            return

        if not from_watcher or desynced:
            self.watcher.sync_board(self.board, reset_baseline=True)

        if applied:
            self._refresh_board_ui_and_analyze()

    def _format_recent_history(self) -> str:
        if not self.board.move_stack:
            return "Hamle geçmişi: Başlangıç"
        temp = self.board.root()
        tokens: List[str] = []
        for mv in self.board.move_stack:
            if temp.turn == chess.WHITE:
                tokens.append(f"{temp.fullmove_number}.{temp.san(mv)}")
            else:
                if not tokens:
                    tokens.append(f"{temp.fullmove_number}...{temp.san(mv)}")
                else:
                    tokens.append(temp.san(mv))
            temp.push(mv)
        recent = " ".join(tokens[-8:])
        prefix = "... " if len(tokens) > 8 else ""
        return f"Son hamleler: {prefix}{recent}"

    def _refresh_board_ui_and_analyze(self) -> None:
        turn_str = "Beyaz" if self.board.turn == chess.WHITE else "Siyah"
        mine = (
            (self.board.turn == chess.WHITE and self.cfg.player_color == "white")
            or (self.board.turn == chess.BLACK and self.cfg.player_color == "black")
        )
        who = "(Senin Sıran)" if mine else "(Rakibin Sırası)"
        self.lbl_turn.setText(f"Hamle {self.board.fullmove_number} • Sıra: {turn_str} {who}")
        self.lbl_history.setText(self._format_recent_history())
        self.mini_board.set_state(self.board, self.cfg.player_color, None)
        self._trigger_analysis()

    def _trigger_analysis(self) -> None:
        self.engine.analyze(
            fen=self.board.fen(),
            movetime_ms=self.cfg.movetime_ms,
            multipv=self.cfg.multipv,
            check_threat=True,
        )

    def _on_engine_error(self, msg: str) -> None:
        self._set_status("Motor Hatası", "#450a0a", "#fca5a5")
        self.lbl_summary.setText(msg)

    def _on_analysis_result(self, result: AnalysisResult) -> None:
        if result.fen != self.board.fen():
            return

        feedback = build_coach_feedback(
            board=self.board,
            result=result,
            player_color=self.cfg.player_color,
            prev_eval_cp=self.last_eval_cp,
            last_move_was_white=self.last_mover_was_white,
        )
        self.latest_feedback = feedback

        self.lbl_best_move.setText(feedback.headline_move)
        self.lbl_eval.setText(feedback.eval_text)
        self.eval_bar.set_eval(feedback.eval_cp, feedback.eval_text, self.cfg.player_color)
        self.lbl_summary.setText(feedback.summary)

        if feedback.reasons:
            self.lbl_reasons.setText("• " + "\n• ".join(feedback.reasons))
        else:
            self.lbl_reasons.setText("")

        if feedback.last_move_badge:
            badge_text, badge_color = feedback.last_move_badge
            self.lbl_last_badge.setText(badge_text)
            self.lbl_last_badge.setStyleSheet(
                f"color:{badge_color}; font-size:7.5pt; font-weight:700;"
            )
            self.lbl_last_badge.setVisible(True)
        else:
            self.lbl_last_badge.setVisible(False)

        # Text threat warnings are intentionally disabled per user preference
        self.threat_card.setVisible(False)

        best_arrow: Optional[Tuple[int, int]] = None
        if feedback.best_from_sq is not None and feedback.best_to_sq is not None:
            best_arrow = (feedback.best_from_sq, feedback.best_to_sq)
        self.mini_board.set_state(self.board, self.cfg.player_color, best_arrow)
        self._last_threat_uci = result.threat_uci
        self._push_overlay_update()

    def _push_overlay_update(self) -> None:
        fb = self.latest_feedback
        candidates = fb.candidates if fb else []

        threat_pair: Optional[Tuple[int, int]] = None
        if self._last_threat_uci:
            try:
                tmv = chess.Move.from_uci(self._last_threat_uci)
                threat_pair = (tmv.from_square, tmv.to_square)
            except ValueError:
                threat_pair = None

        self.board_overlay.update_state(
            player_color=self.cfg.player_color,
            candidates=candidates,
            threat_move=threat_pair,
            show_arrows=self.cfg.show_arrows and self._overlay_visible,
            show_secondary=self.cfg.show_secondary_arrows,
            show_threat=self.cfg.show_threat_arrow,
            show_label=self.cfg.show_square_labels,
            opacity=self.cfg.overlay_opacity,
        )

    # Frameless window dragging
    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_pos is not None:
            self._drag_pos = None
            self.cfg.panel_x = self.x()
            self.cfg.panel_y = self.y()
            self.cfg.save()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._unregister_hotkeys()
        self.cfg.panel_x = self.x()
        self.cfg.panel_y = self.y()
        self.cfg.save()
        self.watcher.stop()
        self.engine.stop()
        if self._troubleshoot_dlg is not None:
            self._troubleshoot_dlg.close()
        self.board_overlay.close()
        if getattr(self, "_tray", None) is not None:
            self._tray.hide()
        super().closeEvent(event)
        app = QApplication.instance()
        if app is not None:
            app.quit()


def main() -> int:
    diag_dir = APP_DIR / "diagnostics"
    crash_fh = None
    try:
        diag_dir.mkdir(parents=True, exist_ok=True)
        crash_fh = open(diag_dir / "crash.log", "w", encoding="utf-8")
        faulthandler.enable(file=crash_fh, all_threads=True)
    except OSError:
        crash_fh = None

    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 9))
    app.setQuitOnLastWindowClosed(False)
    win = CoachWindow()

    def _excepthook(exc_type, exc_val, exc_tb) -> None:
        import traceback
        tb_txt = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
        win.diag.log("CRASH", str(exc_val), trace=tb_txt.replace("\n", " | "))
        sys.__excepthook__(exc_type, exc_val, exc_tb)

    def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
        import traceback
        tb_txt = "".join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
        )
        win.diag.log("THREAD_CRASH", str(args.exc_value), thread=args.thread.name if args.thread else "?", trace=tb_txt.replace("\n", " | "))

    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    win.show()
    try:
        return app.exec()
    finally:
        if crash_fh is not None:
            try:
                crash_fh.close()
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())

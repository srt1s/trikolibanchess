"""Transparent board overlay, region calibration selector, eval bar, and mini-board."""

from __future__ import annotations

import ctypes
import math
from typing import List, Optional, Tuple

import chess
from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PyQt6.QtWidgets import QWidget

from coach import CandidateDisplay, PIECE_SYMBOLS_UNICODE
from config import BoardRegion

WDA_EXCLUDEFROMCAPTURE = 0x00000011


def exclude_window_from_capture(widget: QWidget) -> bool:
    """Hides the overlay window from screen capture (Windows 10 2004+ / 11)."""
    try:
        hwnd = int(widget.winId())
        user32 = ctypes.windll.user32
        ok = bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
        return ok
    except Exception:
        return False


def _square_center(
    sq: int, width: float, height: float, player_color: str
) -> QPointF:
    file_idx = chess.square_file(sq)
    rank_idx = chess.square_rank(sq)
    if player_color == "white":
        col = file_idx
        row = 7 - rank_idx
    else:
        col = 7 - file_idx
        row = rank_idx
    sq_w = width / 8.0
    sq_h = height / 8.0
    return QPointF((col + 0.5) * sq_w, (row + 0.5) * sq_h)


def _draw_arrow(
    painter: QPainter,
    start: QPointF,
    end: QPointF,
    color: QColor,
    shaft_width: float,
    head_len: float,
    dashed: bool = False,
    glow: bool = False,
) -> None:
    dx = end.x() - start.x()
    dy = end.y() - start.y()
    dist = math.hypot(dx, dy)
    if dist < 8.0:
        return

    ux = dx / dist
    uy = dy / dist
    px = -uy
    py = ux

    # Shorten start/end slightly so arrows sit neatly inside square centers
    s = QPointF(start.x() + ux * (shaft_width * 0.5), start.y() + uy * (shaft_width * 0.5))
    tip = QPointF(end.x() - ux * (shaft_width * 0.25), end.y() - uy * (shaft_width * 0.25))
    neck = QPointF(tip.x() - ux * head_len, tip.y() - uy * head_len)

    if glow:
        glow_color = QColor(color.red(), color.green(), color.blue(), 65)
        glow_pen = QPen(glow_color, shaft_width * 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(glow_pen)
        painter.drawLine(s, neck)

    pen_style = Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine
    pen = QPen(color, shaft_width, pen_style, Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawLine(s, neck)

    # Arrowhead triangle
    half_head = head_len * 0.58
    left_pt = QPointF(neck.x() + px * half_head, neck.y() + py * half_head)
    right_pt = QPointF(neck.x() - px * half_head, neck.y() - py * half_head)
    poly = QPolygonF([tip, left_pt, right_pt])
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(color))
    painter.drawPolygon(poly)


class RegionSelectorOverlay(QWidget):
    """Fullscreen drag-to-calibrate widget with live 8x8 chess grid preview."""

    region_selected = pyqtSignal(object)  # emits BoardRegion
    cancelled = pyqtSignal()

    def __init__(self, player_color: str = "white") -> None:
        super().__init__()
        self.player_color = player_color
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        screen = QGuiApplication.primaryScreen()
        vrect = screen.virtualGeometry() if screen is not None else QRect(0, 0, 1920, 1080)
        self.setGeometry(vrect)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self.activateWindow()
        self.setFocus()

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            self.close()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
            self.close()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._origin is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None:
            end = event.position().toPoint()
            rect = QRect(self._origin, end).normalized()
            self._origin = None
            self._current = None
            if rect.width() >= 120 and rect.height() >= 120:
                global_tl = self.mapToGlobal(rect.topLeft())
                global_rect = QRect(global_tl, rect.size())
                region = self._to_board_region(global_rect)
                self.region_selected.emit(region)
                self.close()
            else:
                self.update()

    @staticmethod
    def _to_board_region(global_rect: QRect) -> BoardRegion:
        center = global_rect.center()
        screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen else 1.0
        if screen is not None:
            sg = screen.geometry()
            # Map relative to screen top-left in case of scaled displays
            phys_x = int(round(sg.left() * dpr + (global_rect.left() - sg.left()) * dpr))
            phys_y = int(round(sg.top() * dpr + (global_rect.top() - sg.top()) * dpr))
        else:
            phys_x = int(round(global_rect.left() * dpr))
            phys_y = int(round(global_rect.top() * dpr))
        phys_w = int(round(global_rect.width() * dpr))
        phys_h = int(round(global_rect.height() * dpr))
        return BoardRegion(
            left=global_rect.left(),
            top=global_rect.top(),
            width=global_rect.width(),
            height=global_rect.height(),
            phys_left=phys_x,
            phys_top=phys_y,
            phys_width=phys_w,
            phys_height=phys_h,
        )

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        full_path = QPainterPath()
        full_path.addRect(QRectF(self.rect()))

        sel_rect: Optional[QRect] = None
        if self._origin is not None and self._current is not None:
            sel_rect = QRect(self._origin, self._current).normalized()
            if sel_rect.width() > 4 and sel_rect.height() > 4:
                cut = QPainterPath()
                cut.addRect(QRectF(sel_rect))
                full_path = full_path.subtracted(cut)

        painter.fillPath(full_path, QColor(9, 13, 24, 150))

        # Banner instructions
        banner = QRectF(self.width() / 2 - 290, 24, 580, 52)
        painter.setBrush(QColor(15, 23, 42, 235))
        painter.setPen(QPen(QColor(16, 185, 129, 200), 1.5))
        painter.drawRoundedRect(banner, 10, 10)
        painter.setPen(QColor(248, 250, 252))
        painter.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
        painter.drawText(
            banner,
            Qt.AlignmentFlag.AlignCenter,
            "Satranç tahtasının sol üstünden sağ altına sürükleyin  •  İptal: ESC",
        )

        if sel_rect is not None and sel_rect.width() > 16 and sel_rect.height() > 16:
            painter.setPen(QPen(QColor(16, 185, 129, 240), 2.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(sel_rect)

            # 8x8 alignment grid
            grid_pen = QPen(QColor(56, 189, 248, 165), 1.0)
            painter.setPen(grid_pen)
            sw = sel_rect.width() / 8.0
            sh = sel_rect.height() / 8.0
            for i in range(1, 8):
                x = sel_rect.left() + i * sw
                y = sel_rect.top() + i * sh
                painter.drawLine(QPointF(x, sel_rect.top()), QPointF(x, sel_rect.bottom()))
                painter.drawLine(QPointF(sel_rect.left(), y), QPointF(sel_rect.right(), y))

            # Corner labels (a1/h8 hint)
            painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            painter.setPen(QColor(250, 204, 21))
            tl_lbl = "a8" if self.player_color == "white" else "h1"
            br_lbl = "h1" if self.player_color == "white" else "a8"
            painter.drawText(sel_rect.left() + 6, sel_rect.top() + 16, tl_lbl)
            painter.drawText(sel_rect.right() - 22, sel_rect.bottom() - 6, br_lbl)


class BoardOverlay(QWidget):
    """Transparent click-through overlay drawn directly on top of the chessboard."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._region: Optional[BoardRegion] = None
        self._player_color: str = "white"
        self._candidates: List[CandidateDisplay] = []
        self._threat_move: Optional[Tuple[int, int]] = None
        self._show_arrows: bool = True
        self._show_secondary: bool = True
        self._show_threat: bool = True
        self._show_label: bool = True
        self._opacity: float = 0.90

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        exclude_window_from_capture(self)

    def set_region(self, region: Optional[BoardRegion]) -> None:
        self._region = region
        if region is None:
            self.hide()
            return
        self.setGeometry(region.left, region.top, region.width, region.height)
        if self._show_arrows:
            self.show()
            exclude_window_from_capture(self)
        self.update()

    def update_state(
        self,
        player_color: str,
        candidates: List[CandidateDisplay],
        threat_move: Optional[Tuple[int, int]],
        show_arrows: bool,
        show_secondary: bool,
        show_threat: bool,
        show_label: bool,
        opacity: float,
    ) -> None:
        self._player_color = player_color
        self._candidates = candidates
        self._threat_move = threat_move
        self._show_arrows = show_arrows
        self._show_secondary = show_secondary
        self._show_threat = show_threat
        self._show_label = show_label
        self._opacity = max(0.2, min(1.0, opacity))

        if self._region is not None and self._show_arrows:
            if not self.isVisible():
                self.show()
                exclude_window_from_capture(self)
        else:
            self.hide()
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        if not self._show_arrows or self._region is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(self._opacity)

        w = float(self.width())
        h = float(self.height())
        sq_size = min(w, h) / 8.0

        # Subtle corner markers so user sees the calibrated region is active
        corner_len = max(10.0, sq_size * 0.25)
        corner_pen = QPen(QColor(16, 185, 129, 130), 2.0)
        painter.setPen(corner_pen)
        # TL, TR, BL, BR
        painter.drawLine(QPointF(1, 1), QPointF(corner_len, 1))
        painter.drawLine(QPointF(1, 1), QPointF(1, corner_len))
        painter.drawLine(QPointF(w - corner_len, 1), QPointF(w - 1, 1))
        painter.drawLine(QPointF(w - 1, 1), QPointF(w - 1, corner_len))
        painter.drawLine(QPointF(1, h - 1), QPointF(corner_len, h - 1))
        painter.drawLine(QPointF(1, h - corner_len), QPointF(1, h - 1))
        painter.drawLine(QPointF(w - corner_len, h - 1), QPointF(w - 1, h - 1))
        painter.drawLine(QPointF(w - 1, h - corner_len), QPointF(w - 1, h - 1))

        # 1. Opponent threat arrow (crimson dashed)
        if self._show_threat and self._threat_move is not None:
            t_from, t_to = self._threat_move
            p1 = _square_center(t_from, w, h, self._player_color)
            p2 = _square_center(t_to, w, h, self._player_color)
            _draw_arrow(
                painter,
                p1,
                p2,
                QColor(239, 68, 68, 180),
                shaft_width=max(3.5, sq_size * 0.09),
                head_len=max(12.0, sq_size * 0.28),
                dashed=True,
                glow=False,
            )

        # 2. Candidate #2 and #3 arrows
        if self._show_secondary and len(self._candidates) > 1:
            sec_colors = [
                QColor(56, 189, 248, 155),  # #2 sky blue
                QColor(245, 158, 11, 135),  # #3 amber
            ]
            for idx, cand in enumerate(self._candidates[1:3]):
                p1 = _square_center(cand.from_sq, w, h, self._player_color)
                p2 = _square_center(cand.to_sq, w, h, self._player_color)
                _draw_arrow(
                    painter,
                    p1,
                    p2,
                    sec_colors[idx],
                    shaft_width=max(4.5, sq_size * 0.11),
                    head_len=max(14.0, sq_size * 0.30),
                    dashed=False,
                    glow=False,
                )

        # 3. Best move arrow (#1)
        if self._candidates:
            best = self._candidates[0]
            p1 = _square_center(best.from_sq, w, h, self._player_color)
            p2 = _square_center(best.to_sq, w, h, self._player_color)

            # Soft highlight ring on origin & destination squares
            ring_r = sq_size * 0.40
            painter.setBrush(QColor(16, 185, 129, 32))
            painter.setPen(QPen(QColor(16, 185, 129, 170), 2.2))
            painter.drawEllipse(p2, ring_r, ring_r)

            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(16, 185, 129, 110), 1.6))
            painter.drawEllipse(p1, sq_size * 0.30, sq_size * 0.30)

            _draw_arrow(
                painter,
                p1,
                p2,
                QColor(16, 215, 145, 235),
                shaft_width=max(7.0, sq_size * 0.17),
                head_len=max(18.0, sq_size * 0.38),
                dashed=False,
                glow=True,
            )

            # Pill label on target square
            if self._show_label:
                lbl_w = max(56.0, sq_size * 0.88)
                lbl_h = 20.0
                lx = max(4.0, min(w - lbl_w - 4.0, p2.x() - lbl_w / 2.0))
                ly = max(4.0, min(h - lbl_h - 4.0, p2.y() - sq_size * 0.48))
                pill = QRectF(lx, ly, lbl_w, lbl_h)
                painter.setBrush(QColor(10, 18, 32, 225))
                painter.setPen(QPen(QColor(16, 215, 145, 220), 1.3))
                painter.drawRoundedRect(pill, 6.0, 6.0)
                painter.setPen(QColor(236, 253, 245))
                painter.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
                painter.drawText(
                    pill,
                    Qt.AlignmentFlag.AlignCenter,
                    f"{best.headline} ({best.eval_text})",
                )


class EvalBarWidget(QWidget):
    """Vertical evaluation bar showing White vs Black advantage."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedWidth(28)
        self._eval_cp: int = 0
        self._eval_text: str = "0.0"
        self._flipped: bool = False

    def set_eval(self, eval_cp: int, eval_text: str, player_color: str) -> None:
        self._eval_cp = eval_cp
        self._eval_text = eval_text
        self._flipped = player_color == "black"
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)

        # Sigmoid mapping from centipawns to [0.05, 0.95]
        clamped = max(-1200, min(1200, self._eval_cp))
        white_ratio = 1.0 / (1.0 + math.exp(-0.004 * clamped))
        white_ratio = max(0.05, min(0.95, white_ratio))

        path = QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        painter.setClipPath(path)

        # Dark background (Black)
        painter.fillRect(rect, QColor("#1e293b"))

        white_h = rect.height() * white_ratio
        if not self._flipped:
            # White on bottom
            w_rect = QRectF(rect.left(), rect.bottom() - white_h, rect.width(), white_h)
        else:
            # White on top when playing Black
            w_rect = QRectF(rect.left(), rect.top(), rect.width(), white_h)
        painter.fillRect(w_rect, QColor("#e2e8f0"))

        painter.setClipping(False)
        painter.setPen(QPen(QColor("#334155"), 1.0))
        painter.drawRoundedRect(rect, 6, 6)

        # Eval text at bottom/top
        painter.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
        if (self._eval_cp >= 0 and not self._flipped) or (self._eval_cp < 0 and self._flipped):
            painter.setPen(QColor("#0f172a"))
            txt_rect = QRectF(rect.left(), rect.bottom() - 20, rect.width(), 18)
        else:
            painter.setPen(QColor("#f8fafc"))
            txt_rect = QRectF(rect.left(), rect.top() + 2, rect.width(), 18)
        painter.drawText(txt_rect, Qt.AlignmentFlag.AlignCenter, self._eval_text)


class MiniBoardWidget(QWidget):
    """Interactive compact chessboard for verifying sync and exploring moves."""

    manual_move_played = pyqtSignal(object)  # emits chess.Move

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(232, 232)
        self._board = chess.Board()
        self._player_color = "white"
        self._best_arrow: Optional[Tuple[int, int]] = None
        self._selected_sq: Optional[int] = None

    def set_state(
        self,
        board: chess.Board,
        player_color: str,
        best_arrow: Optional[Tuple[int, int]],
    ) -> None:
        self._board = board.copy(stack=True)
        self._player_color = player_color
        self._best_arrow = best_arrow
        if self._selected_sq is not None:
            p = self._board.piece_at(self._selected_sq)
            if p is None or p.color != self._board.turn:
                self._selected_sq = None
        self.update()

    def _pos_to_square(self, pos: QPointF) -> Optional[int]:
        sq_w = self.width() / 8.0
        sq_h = self.height() / 8.0
        col = int(pos.x() // sq_w)
        row = int(pos.y() // sq_h)
        if not (0 <= col < 8 and 0 <= row < 8):
            return None
        if self._player_color == "white":
            return chess.square(col, 7 - row)
        return chess.square(7 - col, row)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            self._selected_sq = None
            self.update()
            return

        sq = self._pos_to_square(event.position())
        if sq is None:
            return

        if self._selected_sq is not None and sq != self._selected_sq:
            # Try playing legal move
            mv = chess.Move(self._selected_sq, sq)
            promo_mv = chess.Move(self._selected_sq, sq, promotion=chess.QUEEN)
            if promo_mv in self._board.legal_moves:
                self._selected_sq = None
                self.manual_move_played.emit(promo_mv)
                return
            if mv in self._board.legal_moves:
                self._selected_sq = None
                self.manual_move_played.emit(mv)
                return

        piece = self._board.piece_at(sq)
        if piece is not None and piece.color == self._board.turn:
            self._selected_sq = sq
        else:
            self._selected_sq = None
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        sq_w = w / 8.0
        sq_h = h / 8.0

        last_mv = self._board.peek() if self._board.move_stack else None
        legal_targets = set()
        if self._selected_sq is not None:
            for m in self._board.legal_moves:
                if m.from_square == self._selected_sq:
                    legal_targets.add(m.to_square)

        light_sq = QColor("#cbd5e1")
        dark_sq = QColor("#475569")

        piece_font = QFont("Segoe UI Symbol", int(sq_h * 0.62))
        painter.setFont(piece_font)

        for row in range(8):
            for col in range(8):
                if self._player_color == "white":
                    sq = chess.square(col, 7 - row)
                else:
                    sq = chess.square(7 - col, row)

                is_light = (chess.square_file(sq) + chess.square_rank(sq)) % 2 == 1
                rect = QRectF(col * sq_w, row * sq_h, sq_w, sq_h)
                painter.fillRect(rect, light_sq if is_light else dark_sq)

                if last_mv and sq in (last_mv.from_square, last_mv.to_square):
                    painter.fillRect(rect, QColor(250, 204, 21, 90))
                if self._selected_sq == sq:
                    painter.fillRect(rect, QColor(16, 185, 129, 120))

                if sq in legal_targets:
                    painter.setBrush(QColor(16, 185, 129, 160))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawEllipse(rect.center(), sq_w * 0.16, sq_h * 0.16)

                piece = self._board.piece_at(sq)
                if piece is not None:
                    sym = PIECE_SYMBOLS_UNICODE[(piece.piece_type, piece.color)]
                    if piece.color == chess.WHITE:
                        painter.setPen(QColor("#ffffff"))
                    else:
                        painter.setPen(QColor("#0f172a"))
                    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, sym)

        if self._best_arrow is not None:
            p1 = _square_center(self._best_arrow[0], w, h, self._player_color)
            p2 = _square_center(self._best_arrow[1], w, h, self._player_color)
            _draw_arrow(
                painter,
                p1,
                p2,
                QColor(16, 185, 129, 195),
                shaft_width=3.2,
                head_len=8.5,
            )

        painter.setPen(QPen(QColor("#334155"), 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(0.5, 0.5, w - 1, h - 1))

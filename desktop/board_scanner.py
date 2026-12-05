"""Visual mid-game chessboard scanner (reconstructs FEN from a screen capture)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import chess
import chess.svg
import cv2
import numpy as np
from PyQt6.QtCore import QByteArray, Qt
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer


@dataclass
class ScanResult:
    """Result of visually scanning an 8x8 chessboard image."""

    board: chess.Board
    occupied_count: int
    detected_turn_from_highlight: bool


def _render_svg_piece_mask(piece: chess.Piece, size: int = 48) -> np.ndarray:
    """Renders a python-chess SVG piece into a normalized 32x32 binary silhouette mask."""
    svg_str = chess.svg.piece(piece, size=size)
    renderer = QSvgRenderer(QByteArray(svg_str.encode("utf-8")))
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    renderer.render(painter)
    painter.end()

    ptr = img.bits()
    ptr.setsize(size * size * 4)
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape((size, size, 4))
    alpha = (arr[:, :, 3] > 80).astype(np.uint8)
    return _crop_and_resize_mask(alpha, 32)


def _crop_and_resize_mask(mask: np.ndarray, target: int = 32) -> np.ndarray:
    """Crops mask tightly to its foreground bounding box and pads to a square."""
    ys, xs = np.where(mask > 0)
    if len(ys) == 0:
        return np.zeros((target, target), dtype=np.float32)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    crop = mask[y0:y1, x0:x1]
    ch, cw = crop.shape
    side = max(ch, cw)
    pad = np.zeros((side, side), dtype=np.uint8)
    oy = (side - ch) // 2
    ox = (side - cw) // 2
    pad[oy : oy + ch, ox : ox + cw] = crop
    resized = cv2.resize(pad * 255, (target, target), interpolation=cv2.INTER_AREA)
    return (resized > 110).astype(np.float32)


_TEMPLATE_CACHE: Dict[chess.PieceType, np.ndarray] = {}


def _get_piece_templates() -> Dict[chess.PieceType, np.ndarray]:
    if not _TEMPLATE_CACHE:
        for pt in (
            chess.PAWN,
            chess.KNIGHT,
            chess.BISHOP,
            chess.ROOK,
            chess.QUEEN,
            chess.KING,
        ):
            _TEMPLATE_CACHE[pt] = _render_svg_piece_mask(chess.Piece(pt, chess.WHITE))
    return _TEMPLATE_CACHE


def _estimate_tile_colors(
    bgr: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Estimates light/dark background tile BGRs and per-square corner colors."""
    h, w = bgr.shape[:2]
    sq_h = h / 8.0
    sq_w = w / 8.0

    corner_bgrs = np.zeros((8, 8, 3), dtype=np.float32)
    light_samples = []
    dark_samples = []

    for row in range(8):
        # Sample top-right margin of each square (avoids left/bottom coordinate labels & center piece)
        y0 = max(0, int(round((row + 0.05) * sq_h)))
        y1 = max(y0 + 2, int(round((row + 0.14) * sq_h)))
        for col in range(8):
            x0 = max(0, int(round((col + 0.84) * sq_w)))
            x1 = min(w, max(x0 + 2, int(round((col + 0.94) * sq_w))))
            patch = bgr[y0:y1, x0:x1].reshape(-1, 3)
            med = np.median(patch, axis=0).astype(np.float32)
            corner_bgrs[row, col] = med
            if (row + col) % 2 == 0:
                light_samples.append(med)
            else:
                dark_samples.append(med)

    light_bgr = np.median(np.array(light_samples), axis=0)
    dark_bgr = np.median(np.array(dark_samples), axis=0)

    highlighted = np.zeros((8, 8), dtype=bool)
    for row in range(8):
        for col in range(8):
            ref = light_bgr if (row + col) % 2 == 0 else dark_bgr
            if float(np.linalg.norm(corner_bgrs[row, col] - ref)) > 18.0:
                highlighted[row, col] = True

    return light_bgr, dark_bgr, corner_bgrs, highlighted


def _extract_fg_mask_and_luma(
    sq_bgr: np.ndarray, bg_bgr: np.ndarray
) -> Tuple[np.ndarray, float, float, float]:
    """Returns tightly cropped 32x32 mask, fg area ratio, bbox height ratio, and interior luma."""
    sh, sw = sq_bgr.shape[:2]
    pad_y = max(2, int(sh * 0.06))
    pad_x = max(2, int(sw * 0.06))
    inner = sq_bgr[pad_y : sh - pad_y, pad_x : sw - pad_x].astype(np.float32)

    diff = np.linalg.norm(inner - bg_bgr[None, None, :], axis=2)
    mask = (diff > 24.0).astype(np.uint8)
    kernel = np.ones((3, 3), dtype=np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    # Keep only main piece contour(s) to drop corner coordinate digits (1-8 / a-h),
    # and fill interior holes so White pieces on White squares become solid masks.
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(mask)
    if cnts:
        max_area = max(cv2.contourArea(cnt) for cnt in cnts)
        for cnt in cnts:
            if cv2.contourArea(cnt) >= max(25.0, max_area * 0.35):
                cv2.drawContours(filled, [cnt], -1, 1, thickness=-1)
    mask = cv2.morphologyEx(filled, cv2.MORPH_OPEN, kernel)

    fg_area = float(np.sum(mask)) / float(mask.size)
    ys, xs = np.where(mask > 0)
    if len(ys) == 0:
        return np.zeros((32, 32), dtype=np.float32), 0.0, 0.0, 0.0

    bbox_h = float(ys.max() - ys.min() + 1) / float(mask.shape[0])
    bbox_w = float(xs.max() - xs.min() + 1) / float(mask.shape[1])
    if fg_area < 0.068 or bbox_h < 0.28 or bbox_w < 0.20:
        return np.zeros((32, 32), dtype=np.float32), 0.0, 0.0, 0.0

    # Erode foreground mask so dark outer outline doesn't darken White piece interiors
    eroded = cv2.erode(mask, kernel, iterations=1)
    sample_mask = eroded if np.sum(eroded) >= 15 else mask
    gray = cv2.cvtColor(inner.astype(np.uint8), cv2.COLOR_BGR2GRAY)
    fg_pixels = gray[sample_mask > 0]
    p70_luma = float(np.percentile(fg_pixels, 70)) if fg_pixels.size > 0 else 128.0

    norm_mask = _crop_and_resize_mask(mask, 32)
    return norm_mask, fg_area, bbox_h, p70_luma


def _score_piece_types(
    norm_mask: np.ndarray,
    fg_area: float,
    bbox_h: float,
    max_board_h: float,
    templates: Dict[chess.PieceType, np.ndarray],
) -> Dict[chess.PieceType, float]:
    """Combines template correlation with board-relative invariant silhouette priors."""
    scores: Dict[chess.PieceType, float] = {}

    for pt, tmpl in templates.items():
        inter = float(np.sum((norm_mask > 0.5) & (tmpl > 0.5)))
        union = float(np.sum((norm_mask > 0.5) | (tmpl > 0.5)))
        iou = inter / union if union > 0 else 0.0
        corr = float(cv2.matchTemplate(norm_mask, tmpl, cv2.TM_CCOEFF_NORMED)[0, 0])
        scores[pt] = 0.55 * iou + 0.45 * max(-1.0, corr)

    asym = float(np.mean(np.abs(norm_mask - np.fliplr(norm_mask))))
    very_top = norm_mask[0:4, :]
    vt_cols = np.where(np.max(very_top, axis=0) > 0.5)[0]
    very_top_width = (float(vt_cols.max() - vt_cols.min() + 1) / 32.0) if len(vt_cols) > 0 else 0.0

    top_band = norm_mask[1:8, :]
    top_cols = np.where(np.max(top_band, axis=0) > 0.5)[0]
    top_width = (float(top_cols.max() - top_cols.min() + 1) / 32.0) if len(top_cols) > 0 else 0.0

    # Knight is the only strongly asymmetric piece; mild shading on Neo sprites can give ~0.13-0.17
    if asym >= 0.21:
        scores[chess.KNIGHT] += 0.22
    elif asym >= 0.16:
        scores[chess.KNIGHT] += 0.06
    else:
        scores[chess.KNIGHT] -= 0.16

    # Pawns are noticeably shorter & smaller area than major/minor pieces
    rel_h = bbox_h / max(0.01, max_board_h)
    if fg_area < 0.355 and rel_h < 0.92 and asym < 0.18:
        scores[chess.PAWN] += 0.16
    elif fg_area >= 0.37 or rel_h >= 0.94:
        scores[chess.PAWN] -= 0.18

    if very_top_width > 0.45 and top_width > 0.50 and asym < 0.19:
        scores[chess.ROOK] += 0.08
    if top_width > 0.56 and very_top_width >= 0.34 and fg_area > 0.42:
        scores[chess.QUEEN] += 0.08
    if very_top_width <= 0.34 and asym < 0.19 and fg_area >= 0.40:
        scores[chess.KING] += 0.06

    return scores


def scan_board_from_frame(
    bgr_board: np.ndarray,
    player_color: str,
    default_turn: chess.Color = chess.WHITE,
) -> Optional[ScanResult]:
    """Reconstructs a valid chess.Board from an 8x8 BGR screenshot."""
    h, w = bgr_board.shape[:2]
    if h < 120 or w < 120:
        return None

    templates = _get_piece_templates()
    light_bgr, dark_bgr, corner_bgrs, highlighted = _estimate_tile_colors(bgr_board)
    if float(np.linalg.norm(light_bgr - dark_bgr)) < 15.0:
        return None
    sq_h = h / 8.0
    sq_w = w / 8.0

    occupied: list[dict] = []
    for row in range(8):
        y0 = int(round(row * sq_h))
        y1 = int(round((row + 1) * sq_h))
        for col in range(8):
            x0 = int(round(col * sq_w))
            x1 = int(round((col + 1) * sq_w))
            sq_bgr = bgr_board[y0:y1, x0:x1]
            bg = corner_bgrs[row, col] if highlighted[row, col] else (
                light_bgr if (row + col) % 2 == 0 else dark_bgr
            )
            norm_mask, fg_area, bbox_h, p70_luma = _extract_fg_mask_and_luma(sq_bgr, bg)
            if fg_area <= 0.0:
                continue

            if player_color == "white":
                rank = 7 - row
                file_idx = col
            else:
                rank = row
                file_idx = 7 - col
            sq = chess.square(file_idx, rank)
            occupied.append(
                {
                    "sq": sq,
                    "row": row,
                    "col": col,
                    "rank": rank,
                    "luma": p70_luma,
                    "bbox_h": bbox_h,
                    "fg_area": fg_area,
                    "norm_mask": norm_mask,
                    "highlighted": bool(highlighted[row, col]),
                }
            )

    if len(occupied) < 2 or len(occupied) > 32:
        return None

    max_board_h = max(it["bbox_h"] for it in occupied)
    for it in occupied:
        it["scores"] = _score_piece_types(
            it["norm_mask"], it["fg_area"], it["bbox_h"], max_board_h, templates
        )

    # Split White vs Black pieces dynamically by largest gap in interior luminance
    lumas = sorted(item["luma"] for item in occupied)
    split_thresh = 135.0
    if len(lumas) >= 2:
        max_gap = 0.0
        for i in range(len(lumas) - 1):
            gap = lumas[i + 1] - lumas[i]
            if gap > max_gap:
                max_gap = gap
                split_thresh = 0.5 * (lumas[i] + lumas[i + 1])
        if max_gap < 30.0:
            split_thresh = 135.0

    for item in occupied:
        item["color"] = chess.WHITE if item["luma"] >= split_thresh else chess.BLACK

    whites = [it for it in occupied if it["color"] == chess.WHITE]
    blacks = [it for it in occupied if it["color"] == chess.BLACK]
    if not whites or not blacks or len(whites) > 16 or len(blacks) > 16:
        return None

    board = chess.Board(None)
    board.clear()

    # Enforce exactly 1 King per side and Stockfish-valid piece counts via promotion conservation
    base_caps = {
        chess.QUEEN: 1,
        chess.ROOK: 2,
        chess.BISHOP: 2,
        chess.KNIGHT: 2,
    }
    for side_items, side_color in ((whites, chess.WHITE), (blacks, chess.BLACK)):
        king_item = max(
            side_items,
            key=lambda it: it["scores"][chess.KING] + 0.5 * it["bbox_h"],
        )
        king_item["assigned"] = chess.KING
        board.set_piece_at(king_item["sq"], chess.Piece(chess.KING, side_color))

        others = [it for it in side_items if it is not king_item]
        pawn_candidates = []
        non_pawns = []
        for it in others:
            allowed = [chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT]
            if it["rank"] not in (0, 7):
                allowed.append(chess.PAWN)
            best_pt = max(allowed, key=lambda pt: it["scores"][pt])
            if best_pt == chess.PAWN:
                pawn_candidates.append(it)
            else:
                non_pawns.append(it)

        # Cap pawns at 8; overflow goes to piece classification
        if len(pawn_candidates) > 8:
            pawn_candidates.sort(key=lambda it: it["scores"][chess.PAWN], reverse=True)
            non_pawns.extend(pawn_candidates[8:])
            pawn_candidates = pawn_candidates[:8]

        for it in pawn_candidates:
            board.set_piece_at(it["sq"], chess.Piece(chess.PAWN, side_color))

        promotions_left = max(0, 8 - len(pawn_candidates))
        used = {pt: 0 for pt in base_caps}
        non_pawns.sort(
            key=lambda it: sorted(
                (it["scores"][pt] for pt in base_caps), reverse=True
            )[0]
            - sorted((it["scores"][pt] for pt in base_caps), reverse=True)[1],
            reverse=True,
        )
        for it in non_pawns:
            ranked_pts = sorted(base_caps, key=lambda pt: it["scores"][pt], reverse=True)
            chosen: Optional[chess.PieceType] = None
            top_pt = ranked_pts[0]
            if used[top_pt] < base_caps[top_pt]:
                chosen = top_pt
            elif promotions_left > 0:
                chosen = top_pt
                promotions_left -= 1
            else:
                for pt in ranked_pts:
                    if used[pt] < base_caps[pt]:
                        chosen = pt
                        break
                if chosen is None:
                    chosen = top_pt
            used[chosen] += 1
            board.set_piece_at(it["sq"], chess.Piece(chosen, side_color))

    # Infer whose turn it is from highlighted last-move square(s) (handles normal moves + castling)
    highlighted_occ = [it for it in occupied if it["highlighted"]]
    hl_colors = {it["color"] for it in highlighted_occ}
    detected_turn = False
    if len(hl_colors) == 1:
        mover_color = next(iter(hl_colors))
        board.turn = not mover_color
        detected_turn = True
    else:
        board.turn = default_turn

    # Set plausible castling rights if Kings/Rooks are still on starting squares
    cr = ""
    if board.piece_at(chess.E1) == chess.Piece(chess.KING, chess.WHITE):
        if board.piece_at(chess.H1) == chess.Piece(chess.ROOK, chess.WHITE):
            cr += "K"
        if board.piece_at(chess.A1) == chess.Piece(chess.ROOK, chess.WHITE):
            cr += "Q"
    if board.piece_at(chess.E8) == chess.Piece(chess.KING, chess.BLACK):
        if board.piece_at(chess.H8) == chess.Piece(chess.ROOK, chess.BLACK):
            cr += "k"
        if board.piece_at(chess.A8) == chess.Piece(chess.ROOK, chess.BLACK):
            cr += "q"
    board.set_castling_fen(cr or "-")

    # If the side NOT to move is currently in check (illegal FEN), flip turn
    if board.was_into_check():
        board.turn = not board.turn

    if not board.is_valid():
        board.set_castling_fen("-")
        if not board.is_valid():
            return None

    return ScanResult(
        board=board,
        occupied_count=len(occupied),
        detected_turn_from_highlight=detected_turn,
    )

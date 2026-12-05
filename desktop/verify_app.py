"""Automated verification tests for StockfishEngine, Turkish Coach, BoardWatcher, and Qt UI."""

from __future__ import annotations

import threading
import time

import chess
import chess.svg
import numpy as np
from PyQt6.QtCore import QByteArray, Qt
from PyQt6.QtGui import QFont, QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QApplication

from board_scanner import scan_board_from_frame
from board_watcher import (
    BoardWatcher,
    _compute_square_diffs,
    _extract_square_features,
    _guess_bottom_color,
)
from coach import build_coach_feedback
from config import BoardRegion, DEFAULT_STOCKFISH_PATH
from engine import StockfishEngine
from main import CoachWindow
from overlay_widgets import RegionSelectorOverlay


def render_board(
    board: chess.Board,
    highlight: set[int] | None = None,
    same_shape: bool = False,
) -> np.ndarray:
    img = np.zeros((320, 320, 3), dtype=np.uint8)
    for r in range(8):
        for c in range(8):
            sq = chess.square(c, 7 - r)
            light = (chess.square_file(sq) + chess.square_rank(sq)) % 2 == 1
            col = (235, 236, 208) if light else (115, 149, 82)
            if highlight and sq in highlight:
                col = (186, 202, 43)  # Chess.com yellow-green highlight
            y0, y1 = r * 40, (r + 1) * 40
            x0, x1 = c * 40, (c + 1) * 40
            img[y0:y1, x0:x1] = col
            p = board.piece_at(sq)
            if p:
                pcol = (248, 248, 248) if p.color == chess.WHITE else (38, 38, 38)
                pad = 10 if same_shape else (8 if p.piece_type in (chess.QUEEN, chess.ROOK) else 11)
                img[y0 + pad : y1 - pad, x0 + pad : x1 - pad] = pcol
    return img


def test_engine_and_rapid_cancel() -> None:
    results = []
    done = threading.Event()

    def on_res(r):
        if r.is_final:
            results.append(r)
            done.set()

    eng = StockfishEngine(DEFAULT_STOCKFISH_PATH, threads=2, on_result=on_res)
    assert eng.start(), "Stockfish failed to start"

    # Sending an illegal FEN (>32 pieces or Stockfish-unsupported 6-knight-with-8-pawns) must NOT crash Stockfish
    for bad_fen in (
        "RNBKQBNR/PPPNBPPP/Q1QnP1Q1/8/3r4/3nq3/pppnQppp/nnnknnnr b - - 0 1",
        "rnbqkbnr/pp1ppppp/8/2p5/4P3/8/PPPP1PPP/RNNNKNNN w Qkq - 0 1",
    ):
        eng.analyze(bad_fen, movetime_ms=200)
        time.sleep(0.15)
        assert eng._restarts_attempted == 0, f"Stockfish crashed on unsupported FEN: {bad_fen}"

    # Rapidly fire 5 positions in 30ms to test cancellation & thread safety
    b = chess.Board()
    for uci in ("e2e4", "e7e5", "g1f3", "b8c6"):
        b.push(chess.Move.from_uci(uci))
        eng.analyze(b.fen(), movetime_ms=300, multipv=3, check_threat=True)
        time.sleep(0.01)

    fen = "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4"
    board = chess.Board(fen)
    done.clear()
    eng.analyze(fen, movetime_ms=350, multipv=3, check_threat=True)
    assert done.wait(5.0), "Engine timed out after rapid cancellations"
    res = results[-1]
    assert res.fen == fen, f"Stale FEN returned: {res.fen}"
    assert len(res.lines) == 3, f"Expected 3 lines, got {len(res.lines)}"
    assert res.lines[0].uci_move == "h5f7", f"Expected h5f7 mate, got {res.lines[0].uci_move}"
    fb = build_coach_feedback(board, res, "white", prev_eval_cp=40, last_move_was_white=False)
    print("Coach headline:", fb.headline_move, "| eval:", fb.eval_text)
    eng.stop()


def test_board_watcher() -> None:
    watcher = BoardWatcher(lambda mvs: None)

    b0 = chess.Board()
    img0 = render_board(b0)
    b0_bgr, b0_g, b0_e, _ = _extract_square_features(img0, "white")

    b1 = b0.copy()
    m1 = chess.Move.from_uci("e2e4")
    b1.push(m1)
    img1 = render_board(b1, highlight={chess.E2, chess.E4})
    b1_bgr, b1_g, b1_e, _ = _extract_square_features(img1, "white")
    comb1, ne1, _, _ = _compute_square_diffs(b1_bgr, b1_g, b1_e, b0_bgr, b0_g, b0_e)
    assert watcher._match_legal_moves(b0, comb1, ne1, None) == [m1]

    # 2nd move with highlight fade
    b2 = b1.copy()
    m2 = chess.Move.from_uci("e7e5")
    b2.push(m2)
    img2 = render_board(b2, highlight={chess.E7, chess.E5})
    b2_bgr, b2_g, b2_e, _ = _extract_square_features(img2, "white")
    comb2, ne2, _, _ = _compute_square_diffs(b2_bgr, b2_g, b2_e, b1_bgr, b1_g, b1_e)
    assert watcher._match_legal_moves(b1, comb2, ne2, m1) == [m2]
    print("BoardWatcher 1-ply + highlight fade OK")

    # Test same-square recapture with identical piece shape (e.g. Rxe8+ -> Rxe8)!
    recap_b0 = chess.Board("r3k3/8/8/8/8/8/8/4R2K w q - 0 1")
    r_img0 = render_board(recap_b0, same_shape=True)
    r0_bgr, r0_g, r0_e, _ = _extract_square_features(r_img0, "white")

    recap_m1 = chess.Move.from_uci("e1e8")  # White plays Re8+ (empty square? test Re7 -> Rxe8 or a8 vs e8)
    # Put black queen/rook on e8 first so it's a true Rxe8+ -> Rxe8 exchange!
    recap_b0 = chess.Board("r3r2k/8/8/8/8/8/8/4R2K w - - 0 1")
    r_img0 = render_board(recap_b0, same_shape=True)
    r0_bgr, r0_g, r0_e, _ = _extract_square_features(r_img0, "white")
    recap_b1 = recap_b0.copy()
    recap_b1.push(recap_m1)
    r_img1 = render_board(recap_b1, highlight={chess.E1, chess.E8}, same_shape=True)
    r1_bgr, r1_g, r1_e, _ = _extract_square_features(r_img1, "white")
    rc1, rne1, _, _ = _compute_square_diffs(r1_bgr, r1_g, r1_e, r0_bgr, r0_g, r0_e)
    assert watcher._match_legal_moves(recap_b0, rc1, rne1, None) == [recap_m1]

    recap_m2 = chess.Move.from_uci("a8e8")  # Black immediately recaptures Rxe8 on same square!
    recap_b2 = recap_b1.copy()
    recap_b2.push(recap_m2)
    r_img2 = render_board(recap_b2, highlight={chess.A8, chess.E8}, same_shape=True)
    r2_bgr, r2_g, r2_e, _ = _extract_square_features(r_img2, "white")
    rc2, rne2, _, _ = _compute_square_diffs(r2_bgr, r2_g, r2_e, r1_bgr, r1_g, r1_e)
    got_recap = watcher._match_legal_moves(recap_b1, rc2, rne2, recap_m1)
    assert got_recap == [recap_m2], f"Recapture failed! Got {got_recap}"
    print("Same-square recapture (Rxe8+ -> Rxe8) OK")

    # Test 2-ply fast sequence
    b3 = b2.copy()
    m3 = chess.Move.from_uci("g1f3")
    m4 = chess.Move.from_uci("b8c6")
    b3.push(m3)
    b3.push(m4)
    img3 = render_board(b3, highlight={chess.B8, chess.C6})
    b3_bgr, b3_g, b3_e, _ = _extract_square_features(img3, "white")
    comb3, ne3, _, _ = _compute_square_diffs(b3_bgr, b3_g, b3_e, b2_bgr, b2_g, b2_e)
    assert watcher._match_legal_moves(b2, comb3, ne3, m2) == [m3, m4]
    print("BoardWatcher 2-ply fast sequence OK")

    # Test auto-color detection
    assert _guess_bottom_color(img0) == "white"
    assert _guess_bottom_color(np.ascontiguousarray(img0[::-1, ::-1])) == "black"
    print("Chess.com bottom color detection OK")

    # Test Chess.com check red-glow tolerance
    chk_board = chess.Board("rnbqkbnr/pppp1ppp/8/4p3/4P3/5Q2/PPPP1PPP/RNB1KBNR w KQkq - 0 1")
    chk_img0 = render_board(chk_board)
    c0_bgr, c0_g, c0_e, _ = _extract_square_features(chk_img0, "white")
    chk_after = chk_board.copy()
    chk_mv = chess.Move.from_uci("f3f7")
    chk_after.push(chk_mv)
    chk_img1 = render_board(chk_after, highlight={chess.F3, chess.F7})
    chk_img1[0:40, 160:200, 2] = 230
    chk_img1[0:40, 160:200, 1] = 40
    c1_bgr, c1_g, c1_e, _ = _extract_square_features(chk_img1, "white")
    cc, cne, _, _ = _compute_square_diffs(c1_bgr, c1_g, c1_e, c0_bgr, c0_g, c0_e)
    assert watcher._match_legal_moves(chk_board, cc, cne, None) == [chk_mv]
    print("Chess.com check red-glow tolerance OK")

    # Regression test: prev_move animation tail (e1f1) + black move d8e6 must NOT emit d8e6+f1e1!
    tail_board = chess.Board("3n4/p3rppk/3r1q1p/3p4/QP1P4/2R1P1R1/P3BP1P/5K2 b - - 8 22")
    comb_tail = np.zeros(64, dtype=np.float32)
    edge_tail = np.zeros(64, dtype=np.float32)
    comb_tail[chess.E6] = 91.0
    comb_tail[chess.D8] = 55.2
    comb_tail[chess.E1] = 74.0
    comb_tail[chess.F1] = 48.3
    edge_tail[chess.E6] = 40.0
    edge_tail[chess.D8] = 35.0
    edge_tail[chess.E1] = 28.0
    edge_tail[chess.F1] = 24.0
    got_tail = watcher._match_legal_moves(
        tail_board, comb_tail, edge_tail, chess.Move.from_uci("e1f1"), recent_commit=True
    )
    assert got_tail == [chess.Move.from_uci("d8e6")], f"Animation-tail phantom 2-ply bug: {got_tail}"
    print("Animation-tail phantom inverse 2-ply guard OK")


def render_svg_board(board: chess.Board, last_move: chess.Move | None = None, orientation: chess.Color = chess.WHITE) -> np.ndarray:
    svg = chess.svg.board(
        board,
        lastmove=last_move,
        orientation=orientation,
        coordinates=True,
        size=480,
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    img = QImage(480, 480, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.white)
    p = QPainter(img)
    renderer.render(p)
    p.end()
    ptr = img.bits()
    ptr.setsize(480 * 480 * 4)
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape((480, 480, 4))
    return arr[:, :, :3].copy()


def test_scanner_and_brightness_immunity() -> None:
    mid_fen = "r2q1rk1/pp2bppp/2n1pn2/2bp4/3P4/2NBPN2/PP3PPP/R1BQ1RK1 b - - 2 9"
    b = chess.Board(mid_fen)
    # Render SVG board with a valid last move highlight (e2->e3, so White just moved -> Black's turn!)
    last_mv = chess.Move.from_uci("e2e3")
    bgr = render_svg_board(b, last_move=last_mv, orientation=chess.WHITE)
    # Crop outer coordinate border (~4% margin of chess.svg.board)
    m = int(480 * 0.04)
    board_only = bgr[m : 480 - m, m : 480 - m]
    res = scan_board_from_frame(board_only, "white", default_turn=chess.WHITE)
    assert res is not None, "Scanner returned None"
    assert res.board.board_fen() == b.board_fen(), (
        f"Mid-game FEN mismatch!\nExpected: {b.board_fen()}\nGot:      {res.board.board_fen()}"
    )
    assert res.board.turn == chess.BLACK, "Failed to detect Black's turn from last-move highlight"
    print("Mid-game visual FEN scanner (White orientation + turn detection) OK")

    # Test flipped (Black) orientation too
    bgr_black = render_svg_board(b, last_move=last_mv, orientation=chess.BLACK)
    board_only_b = bgr_black[m : 480 - m, m : 480 - m]
    res_b = scan_board_from_frame(board_only_b, "black", default_turn=chess.WHITE)
    assert res_b is not None and res_b.board.board_fen() == b.board_fen(), "Black-orientation scan failed"
    print("Mid-game visual FEN scanner (Black orientation) OK")

    # Test global brightness shift immunity (e.g. adaptive dimming / focus dim)
    g_bgr, g_gray, g_edge, _ = _extract_square_features(board_only, "white")
    dimmed = np.clip(board_only.astype(np.int16) - 15, 0, 255).astype(np.uint8)
    b_bgr, b_gray, b_edge, _ = _extract_square_features(dimmed, "white")
    comb_shift, _, _, _ = _compute_square_diffs(b_bgr, b_gray, b_edge, g_bgr, g_gray, g_edge)
    assert int(np.sum(comb_shift > 9.0)) == 0, f"False changed squares on brightness shift: {comb_shift}"
    print("Global brightness shift immunity OK")

    # Reject garbage >32-piece noisy screenshots instead of producing illegal FENs that crash Stockfish
    rng = np.random.default_rng(42)
    noisy = np.zeros((320, 320, 3), dtype=np.uint8)
    for r in range(8):
        for c in range(8):
            bg = (235, 236, 208) if (r + c) % 2 == 0 else (115, 149, 82)
            noisy[r * 40 : (r + 1) * 40, c * 40 : (c + 1) * 40] = bg
            if r * 8 + c < 40:
                noisy[r * 40 + 8 : r * 40 + 32, c * 40 + 8 : c * 40 + 32] = (
                    (245, 245, 245) if (r + c) % 2 == 0 else (30, 30, 30)
                )
    assert scan_board_from_frame(noisy, "white") is None, "Scanner must reject >32-piece illegal board"
    print("Scanner >32-piece illegal FEN rejection OK")


def test_qt_ui() -> None:
    app = QApplication([])
    app.setFont(QFont("Segoe UI", 9))
    win = CoachWindow()
    test_region = BoardRegion(100, 100, 480, 480, 100, 100, 480, 480)
    win.board_overlay.set_region(test_region)
    win.show()
    for _ in range(6):
        app.processEvents()
        time.sleep(0.08)
    win.toggle_arrows()
    win.toggle_player_color()
    win.toggle_arrows()
    win.toggle_player_color()
    win.board_overlay.repaint()
    win.repaint()
    win.diag.log("TEST", "Troubleshoot log check", ok=True)
    win.open_troubleshoot()
    app.processEvents()
    assert win._troubleshoot_dlg is not None and win._troubleshoot_dlg.isVisible()
    rep = win.diag.build_text_report(win.cfg, win.board)
    assert "TROUBLESHOOT RAPORU" in rep
    win._troubleshoot_dlg.close()
    assert not win.threat_card.isVisible(), "Threat text banner should stay hidden"
    win.toggle_all_overlay()
    assert not win.isVisible() and not win.board_overlay.isVisible()
    win.toggle_all_overlay()
    assert win.isVisible()
    sel = RegionSelectorOverlay("white")
    sel.show()
    app.processEvents()
    sel.repaint()
    sel.close()
    win.close()
    print("Qt CoachWindow + BoardOverlay + RegionSelectorOverlay OK")


if __name__ == "__main__":
    test_engine_and_rapid_cancel()
    test_board_watcher()
    test_qt_ui()
    test_scanner_and_brightness_immunity()
    print("ALL TESTS PASSED")

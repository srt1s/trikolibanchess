"""Turkish Chess Coach commentary and tactical insight generator."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import chess

from engine import AnalysisResult, EngineLine

PIECE_NAMES_TR = {
    chess.PAWN: "Piyon",
    chess.KNIGHT: "At",
    chess.BISHOP: "Fil",
    chess.ROOK: "Kale",
    chess.QUEEN: "Vezir",
    chess.KING: "Şah",
}

PIECE_ACCUSATIVE_TR = {
    chess.PAWN: "piyonu",
    chess.KNIGHT: "atı",
    chess.BISHOP: "fili",
    chess.ROOK: "kaleyi",
    chess.QUEEN: "veziri",
    chess.KING: "şahı",
}

PIECE_VALUE = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 100,
}

PIECE_SYMBOLS_UNICODE = {
    (chess.KING, True): "♔",
    (chess.QUEEN, True): "♕",
    (chess.ROOK, True): "♖",
    (chess.BISHOP, True): "♗",
    (chess.KNIGHT, True): "♘",
    (chess.PAWN, True): "♙",
    (chess.KING, False): "♚",
    (chess.QUEEN, False): "♛",
    (chess.ROOK, False): "♜",
    (chess.BISHOP, False): "♝",
    (chess.KNIGHT, False): "♞",
    (chess.PAWN, False): "♟",
}

CENTER_SQUARES = {chess.E4, chess.D4, chess.E5, chess.D5}
EXTENDED_CENTER = {
    chess.C3, chess.D3, chess.E3, chess.F3,
    chess.C4, chess.F4, chess.C5, chess.F5,
    chess.C6, chess.D6, chess.E6, chess.F6,
}


@dataclass
class CandidateDisplay:
    """Formatted candidate move line for the coach panel."""

    rank: int
    uci: str
    headline: str
    eval_text: str
    pv_text: str
    from_sq: int
    to_sq: int


@dataclass
class CoachFeedback:
    """Structured Turkish coaching advice for the current board state."""

    headline_move: str
    eval_text: str
    eval_cp: int
    summary: str
    reasons: List[str] = field(default_factory=list)
    threat_warning: Optional[str] = None
    last_move_badge: Optional[Tuple[str, str]] = None  # (label, hex_color)
    candidates: List[CandidateDisplay] = field(default_factory=list)
    best_from_sq: Optional[int] = None
    best_to_sq: Optional[int] = None


def format_move_readable(board: chess.Board, move: chess.Move) -> str:
    """Formats a move cleanly with a piece symbol + algebraic notation."""
    if move not in board.legal_moves:
        return move.uci()
    san = board.san(move)
    piece = board.piece_at(move.from_square)
    if piece is None:
        return san
    sym = PIECE_SYMBOLS_UNICODE.get((piece.piece_type, piece.color), "")
    if san.startswith("O-O"):
        return f"{sym} {san}"
    if piece.piece_type == chess.PAWN:
        return f"{sym} {san}"
    return f"{sym} {san}"


def format_pv_sequence(board: chess.Board, pv_uci: List[str], max_plies: int = 6) -> str:
    """Converts a UCI PV list into compact readable SAN notation."""
    temp = board.copy(stack=False)
    parts: List[str] = []
    for uci in pv_uci[:max_plies]:
        try:
            mv = chess.Move.from_uci(uci)
        except ValueError:
            break
        if mv not in temp.legal_moves:
            break
        prefix = f"{temp.fullmove_number}." if temp.turn == chess.WHITE else ""
        if not parts and temp.turn == chess.BLACK:
            prefix = f"{temp.fullmove_number}..."
        san = temp.san(mv)
        parts.append(f"{prefix}{san}" if prefix else san)
        temp.push(mv)
    return " ".join(parts)


def classify_last_move(
    prev_cp_white: Optional[int],
    curr_cp_white: Optional[int],
    mover_was_white: bool,
) -> Optional[Tuple[str, str]]:
    """Grades the previous move based on centipawn loss."""
    if prev_cp_white is None or curr_cp_white is None:
        return None
    if mover_was_white:
        loss = prev_cp_white - curr_cp_white
    else:
        loss = curr_cp_white - prev_cp_white

    if loss <= 15:
        return ("★ En İyi / Mükemmel", "#10b981")
    if loss <= 45:
        return ("✓ İyi Hamle", "#38bdf8")
    if loss <= 110:
        return ("?! Belirsizlik", "#f59e0b")
    if loss <= 240:
        return ("? Hata", "#fb923c")
    return ("?? Büyük Hata", "#ef4444")


def _explain_move_reasons(board: chess.Board, move: chess.Move, line: EngineLine) -> List[str]:
    """Extracts human-readable Turkish tactical and positional reasons for a move."""
    reasons: List[str] = []
    piece = board.piece_at(move.from_square)
    if piece is None:
        return reasons

    after = board.copy(stack=False)
    is_capture = board.is_capture(move)
    captured_piece = board.piece_at(move.to_square)
    if is_capture and captured_piece is None and board.is_en_passant(move):
        captured_piece = chess.Piece(chess.PAWN, not board.turn)

    after.push(move)

    # 1. Mate / Check
    if after.is_checkmate():
        reasons.append("Rakip şahı doğrudan mat ediyor!")
        return reasons
    if line.mate_in is not None:
        mate_for_mover = (line.mate_in > 0) == (board.turn == chess.WHITE)
        if mate_for_mover:
            reasons.append(f"{abs(line.mate_in)} hamlede zorunlu mat ağı kuruyor.")
    if after.is_check():
        reasons.append("Şah çekerek rakibi savunmaya zorluyor.")

    # 2. Castling
    if board.is_castling(move):
        if chess.square_file(move.to_square) == 6:
            reasons.append("Kısa rok ile şahı güvenceye alıp kaleyi oyuna sokuyor.")
        else:
            reasons.append("Uzun rok ile şah güvenliği sağlayıp kaleyi merkeze getiriyor.")

    # 3. Promotion
    if move.promotion:
        promo_name = PIECE_NAMES_TR.get(move.promotion, "taş")
        reasons.append(f"Piyonu {promo_name.lower()} olarak terfi ettiriyor.")

    # 4. Captures
    if is_capture and captured_piece is not None:
        cap_acc = PIECE_ACCUSATIVE_TR.get(captured_piece.piece_type, "taşı")
        is_defended = after.is_attacked_by(not board.turn, move.to_square)
        if not is_defended:
            reasons.append(f"Korunmayan {cap_acc} bedavaya alıyor.")
        elif PIECE_VALUE[captured_piece.piece_type] > PIECE_VALUE[piece.piece_type]:
            reasons.append(f"Daha değerli olan {cap_acc} kazanarak materyal öne geçiyor.")
        else:
            reasons.append(f"Rakibin {cap_acc} alarak baskıyı azaltıyor/değişiyor.")

    # 5. Forks & high-value attacks after move
    attacked_squares = after.attacks(move.to_square)
    valuable_targets: List[str] = []
    for sq in attacked_squares:
        target = after.piece_at(sq)
        if target and target.color != piece.color:
            if target.piece_type == chess.KING:
                valuable_targets.append("şaha")
            elif PIECE_VALUE[target.piece_type] > PIECE_VALUE[piece.piece_type]:
                valuable_targets.append(PIECE_ACCUSATIVE_TR[target.piece_type])
            elif target.piece_type in (chess.QUEEN, chess.ROOK) and not after.is_attacked_by(
                target.color, sq
            ):
                valuable_targets.append(f"korumasız {PIECE_ACCUSATIVE_TR[target.piece_type]}")

    if len(valuable_targets) >= 2:
        reasons.append(
            f"{' ve '.join(valuable_targets[:2])} aynı anda saldırarak çatal kuruyor!"
        )
    elif len(valuable_targets) == 1 and "şaha" not in valuable_targets[0]:
        reasons.append(f"Rakip {valuable_targets[0]} tehdit ederek tempo kazanıyor.")

    # 6. Opening development & center control
    start_rank = 0 if board.turn == chess.WHITE else 7
    if (
        board.fullmove_number <= 12
        and piece.piece_type in (chess.KNIGHT, chess.BISHOP)
        and chess.square_rank(move.from_square) == start_rank
        and chess.square_rank(move.to_square) != start_rank
    ):
        reasons.append(f"{PIECE_NAMES_TR[piece.piece_type]} taşını geliştirip aktif kareye çıkarıyor.")

    if move.to_square in CENTER_SQUARES:
        reasons.append("Merkez karelere doğrudan hakimiyet kuruyor.")
    elif move.to_square in EXTENDED_CENTER and piece.piece_type in (chess.KNIGHT, chess.BISHOP, chess.PAWN):
        reasons.append("Merkez kontrolünü destekleyen sağlam bir konum alıyor.")

    # 7. Rook on open / semi-open file
    if piece.piece_type == chess.ROOK:
        file_idx = chess.square_file(move.to_square)
        own_pawns = sum(
            1
            for r in range(8)
            if (p := after.piece_at(chess.square(file_idx, r)))
            and p.piece_type == chess.PAWN
            and p.color == piece.color
        )
        opp_pawns = sum(
            1
            for r in range(8)
            if (p := after.piece_at(chess.square(file_idx, r)))
            and p.piece_type == chess.PAWN
            and p.color != piece.color
        )
        if own_pawns == 0 and opp_pawns == 0:
            reasons.append("Kaleyi tamamen açık dikeye yerleştiriyor.")
        elif own_pawns == 0:
            reasons.append("Kaleyi yarı açık dikeyde rakip piyonlara yöneltiyor.")

    if not reasons:
        reasons.append("Pozisyonu güçlendiren ve taş koordinasyonunu artıran en sağlam hamle.")

    return reasons[:3]


def _describe_threat(board: chess.Board, threat_uci: Optional[str], threat_cp: Optional[int], threat_mate: Optional[int]) -> Optional[str]:
    if not threat_uci or board.is_check():
        return None

    flipped = board.copy(stack=False)
    flipped.turn = not board.turn
    flipped.ep_square = None
    try:
        mv = chess.Move.from_uci(threat_uci)
    except ValueError:
        return None
    if mv not in flipped.legal_moves:
        return None

    # Only warn if the opponent's free move would actually capture/checkmate/gain sharply
    after = flipped.copy(stack=False)
    is_cap = flipped.is_capture(mv)
    cap_piece = flipped.piece_at(mv.to_square)
    after.push(mv)

    mv_text = format_move_readable(flipped, mv)
    if after.is_checkmate() or (threat_mate is not None and (threat_mate > 0) == (flipped.turn == chess.WHITE)):
        return f"Dikkat! Rakip {mv_text} ile mat tehdidi oluşturuyor."
    if is_cap and cap_piece and PIECE_VALUE[cap_piece.piece_type] >= 3:
        cap_name = PIECE_ACCUSATIVE_TR.get(cap_piece.piece_type, "taşı")
        return f"Tehdit: Rakip boşta kalırsa {mv_text} ile {cap_name} alabilir."
    if after.is_check():
        return f"Dikkat: Rakip {mv_text} ile şah çekme tehdidi taşıyor."
    return f"Rakip fikri: {mv_text} hamlesini kolluyor."


def build_coach_feedback(
    board: chess.Board,
    result: AnalysisResult,
    player_color: str,
    prev_eval_cp: Optional[int] = None,
    last_move_was_white: Optional[bool] = None,
) -> CoachFeedback:
    """Produces complete Turkish coach feedback from Stockfish output."""
    if board.is_game_over():
        outcome = board.outcome()
        if outcome and outcome.winner is True:
            msg = "Oyun bitti: Beyaz kazandı!"
        elif outcome and outcome.winner is False:
            msg = "Oyun bitti: Siyah kazandı!"
        else:
            msg = "Oyun berabere bitti."
        return CoachFeedback(
            headline_move="Oyun Bitti",
            eval_text="—",
            eval_cp=0,
            summary=msg,
        )

    if not result.lines:
        return CoachFeedback(
            headline_move="Analiz ediliyor...",
            eval_text="0.0",
            eval_cp=0,
            summary="Pozisyon inceleniyor...",
        )

    best_line = result.lines[0]
    best_move = best_line.best_move
    if best_move is None or best_move not in board.legal_moves:
        return CoachFeedback(
            headline_move="—",
            eval_text=best_line.display_eval(),
            eval_cp=best_line.normalized_cp(),
            summary="Geçerli hamle bekleniyor.",
        )

    is_player_turn = (
        (board.turn == chess.WHITE and player_color == "white")
        or (board.turn == chess.BLACK and player_color == "black")
    )

    headline_move = format_move_readable(board, best_move)
    from_sq_name = chess.square_name(best_move.from_square)
    to_sq_name = chess.square_name(best_move.to_square)
    eval_text = best_line.display_eval()
    eval_cp = best_line.normalized_cp()

    reasons = _explain_move_reasons(board, best_move, best_line)
    if is_player_turn:
        summary = f"Sıra sende: {headline_move} ({from_sq_name} → {to_sq_name})"
    else:
        summary = f"Rakip sırası • En iyi yanıt: {headline_move} ({from_sq_name} → {to_sq_name})"

    threat_warning = _describe_threat(
        board,
        result.threat_uci,
        result.threat_score_cp,
        result.threat_mate_in,
    )

    badge = None
    if prev_eval_cp is not None and last_move_was_white is not None:
        badge = classify_last_move(prev_eval_cp, eval_cp, last_move_was_white)

    candidates: List[CandidateDisplay] = []
    for idx, line in enumerate(result.lines, start=1):
        mv = line.best_move
        if mv is None or mv not in board.legal_moves:
            continue
        candidates.append(
            CandidateDisplay(
                rank=idx,
                uci=line.uci_move,
                headline=format_move_readable(board, mv),
                eval_text=line.display_eval(),
                pv_text=format_pv_sequence(board, line.pv, max_plies=5),
                from_sq=mv.from_square,
                to_sq=mv.to_square,
            )
        )

    return CoachFeedback(
        headline_move=headline_move,
        eval_text=eval_text,
        eval_cp=eval_cp,
        summary=summary,
        reasons=reasons,
        threat_warning=threat_warning,
        last_move_badge=badge,
        candidates=candidates,
        best_from_sq=best_move.from_square,
        best_to_sq=best_move.to_square,
    )

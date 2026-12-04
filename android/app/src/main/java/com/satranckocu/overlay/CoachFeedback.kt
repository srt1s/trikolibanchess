package com.satranckocu.overlay

import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.roundToInt

data class HighlightSquareTarget(
    val rank: Int,         // 1 = best, 2 = 2nd best
    val fromSq: Int,
    val toSq: Int,
    val accuracyPct: Int,  // 0..100
    val winPct: Int,       // 0..100 for side to move
    val label: String
)

data class AndroidCoachAdvice(
    val headlineMove: String,
    val evalText: String,
    val evalCp: Int,
    val winPct: Int,
    val lastMoveAccuracyPct: Int?,
    val summary: String,
    val reason: String,
    val threatWarning: String?,
    val highlights: List<HighlightSquareTarget>,
    val threatSquare: Int?
)

object CoachFeedbackBuilder {
    private val CENTER = setOf(
        makeSq(3, 3), makeSq(4, 3), makeSq(3, 4), makeSq(4, 4)
    )

    /** Standard Lichess/Chess.com logistic win-chance % from mover's centipawn perspective. */
    fun cpToWinPercent(cpFromMover: Int): Double {
        val clamped = cpFromMover.coerceIn(-2000, 2000)
        return 50.0 + 50.0 * (2.0 / (1.0 + exp(-0.00368208 * clamped)) - 1.0)
    }

    /** Standard move accuracy % from win-percent loss (0..100). */
    fun winLossToAccuracy(winBefore: Double, winAfter: Double): Int {
        val loss = (winBefore - winAfter).coerceAtLeast(0.0)
        val raw = 103.1668 * exp(-0.04354 * loss) - 3.1669
        return raw.roundToInt().coerceIn(0, 100)
    }

    fun build(
        board: ChessBoard,
        result: AndroidAnalysisResult,
        playerColor: PieceColor,
        prevEvalWhiteCp: Int? = null,
        lastMoverWasWhite: Boolean? = null
    ): AndroidCoachAdvice {
        val legal = board.legalMoves()
        if (legal.isEmpty()) {
            return AndroidCoachAdvice(
                headlineMove = "Oyun Bitti",
                evalText = "—",
                evalCp = 0,
                winPct = 50,
                lastMoveAccuracyPct = null,
                summary = if (board.isInCheck()) "Şah Mat!" else "Pat / Berabere",
                reason = "",
                threatWarning = null,
                highlights = emptyList(),
                threatSquare = null
            )
        }

        val bestLine = result.lines.firstOrNull()
        val bestMove = bestLine?.let { ChessMove.fromUci(it.uciMove) }
        if (bestLine == null || bestMove == null || legal.none { it == bestMove }) {
            return AndroidCoachAdvice(
                headlineMove = "Analiz...",
                evalText = "0.0",
                evalCp = 0,
                winPct = 50,
                lastMoveAccuracyPct = null,
                summary = "Pozisyon inceleniyor...",
                reason = "",
                threatWarning = null,
                highlights = emptyList(),
                threatSquare = null
            )
        }

        val turnSign = if (board.turn == PieceColor.WHITE) 1 else -1
        val bestWhiteCp = bestLine.normalizedCp()
        val bestWinPct = cpToWinPercent(bestWhiteCp * turnSign)

        val lastAcc: Int? = if (prevEvalWhiteCp != null && lastMoverWasWhite != null) {
            val moverSign = if (lastMoverWasWhite) 1 else -1
            val winBefore = cpToWinPercent(prevEvalWhiteCp * moverSign)
            val winAfter = cpToWinPercent(bestWhiteCp * moverSign)
            winLossToAccuracy(winBefore, winAfter)
        } else null

        val highlights = ArrayList<HighlightSquareTarget>(2)
        for ((idx, line) in result.lines.take(2).withIndex()) {
            val mv = ChessMove.fromUci(line.uciMove) ?: continue
            if (legal.none { it == mv }) continue
            val lineWin = cpToWinPercent(line.normalizedCp() * turnSign)
            val acc = if (idx == 0) 100 else winLossToAccuracy(bestWinPct, lineWin)
            if (idx == 1 && acc < 82) continue
            val p = board.squares[mv.from]
            val san = board.san(mv)
            val lbl = if (p != null) "${p.unicode()}$san" else san
            highlights.add(
                HighlightSquareTarget(
                    rank = idx + 1,
                    fromSq = mv.from,
                    toSq = mv.to,
                    accuracyPct = acc,
                    winPct = lineWin.roundToInt().coerceIn(1, 99),
                    label = lbl
                )
            )
        }

        val piece = board.squares[bestMove.from]
        val san = board.san(bestMove)
        val headline = if (piece != null) "${piece.unicode()} $san" else san
        val isMine = board.turn == playerColor
        val winInt = bestWinPct.roundToInt().coerceIn(1, 99)
        val summary = if (isMine) {
            "Oyna: ${squareName(bestMove.from)} → ${squareName(bestMove.to)} • Kazanma %$winInt"
        } else {
            "Rakip sırası • En iyi: $headline (Kazanma %$winInt)"
        }

        val reason = explainReason(board, bestMove, bestLine)
        val threatMove = result.threatUci?.let { ChessMove.fromUci(it) }
        val threatWarning = threatMove?.let {
            val flipped = board.copy().apply {
                turn = turn.opposite()
                epSquare = -1
            }
            val cap = flipped.squares[it.to]
            if (cap != null && cap.type.value >= 3) {
                "Tehdit: ${flipped.san(it)} (${cap.type.trAcc} alabilir)"
            } else if (flipped.legalMoves().any { m -> m == it } && flipped.givesCheck(it)) {
                "Dikkat: Rakip ${flipped.san(it)} ile şah çekebilir"
            } else null
        }

        return AndroidCoachAdvice(
            headlineMove = headline,
            evalText = bestLine.displayEval(),
            evalCp = bestWhiteCp,
            winPct = winInt,
            lastMoveAccuracyPct = lastAcc,
            summary = summary,
            reason = reason,
            threatWarning = threatWarning,
            highlights = highlights,
            threatSquare = if (threatWarning != null) threatMove?.to else null
        )
    }

    private fun explainReason(board: ChessBoard, mv: ChessMove, line: AndroidEngineLine): String {
        val p = board.squares[mv.from] ?: return "En sağlam devam yolu."
        val after = board.copy()
        val cap = board.squares[mv.to]
        after.push(mv)

        if (after.isInCheck() && after.legalMoves().isEmpty()) return "Şah mat ediyor!"
        if (line.mateIn != null && ((line.mateIn > 0) == (board.turn == PieceColor.WHITE))) {
            return "${abs(line.mateIn)} hamlede zorunlu mat!"
        }
        if (after.isInCheck()) return "Şah çekerek tempo kazanıyor."
        if (p.type == PieceType.KING && abs(sqFile(mv.to) - sqFile(mv.from)) == 2) {
            return "Rok atarak şahı güvenceye alıyor."
        }
        if (cap != null && cap.type.value > p.type.value) {
            return "Daha değerli ${cap.type.trAcc} kazanıyor."
        }
        if (cap != null) {
            return "Rakibin ${cap.type.trAcc} alıyor."
        }
        if (mv.to in CENTER) return "Merkez kareleri kontrol altına alıyor."
        if (board.fullmoveNumber <= 12 && (p.type == PieceType.KNIGHT || p.type == PieceType.BISHOP)) {
            return "${p.type.trName} taşını oyuna geliştiriyor."
        }
        return "Pozisyonu ve taş koordinasyonunu güçlendiriyor."
    }
}

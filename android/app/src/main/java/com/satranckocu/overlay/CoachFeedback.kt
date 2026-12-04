package com.satranckocu.overlay

data class AndroidCoachAdvice(
    val headlineMove: String,
    val evalText: String,
    val evalCp: Int,
    val summary: String,
    val reason: String,
    val threatWarning: String?,
    val bestFrom: Int?,
    val bestTo: Int?,
    val altMoves: List<Pair<Int, Int>>,
    val threatPair: Pair<Int, Int>?
)

object CoachFeedbackBuilder {
    private val CENTER = setOf(
        makeSq(3, 3), makeSq(4, 3), makeSq(3, 4), makeSq(4, 4)
    )

    fun build(
        board: ChessBoard,
        result: AndroidAnalysisResult,
        playerColor: PieceColor
    ): AndroidCoachAdvice {
        val legal = board.legalMoves()
        if (legal.isEmpty()) {
            return AndroidCoachAdvice(
                headlineMove = "Oyun Bitti",
                evalText = "—",
                evalCp = 0,
                summary = if (board.isInCheck()) "Şah Mat!" else "Pat / Berabere",
                reason = "",
                threatWarning = null,
                bestFrom = null,
                bestTo = null,
                altMoves = emptyList(),
                threatPair = null
            )
        }

        val bestLine = result.lines.firstOrNull()
        val bestMove = bestLine?.let { ChessMove.fromUci(it.uciMove) }
        if (bestLine == null || bestMove == null || legal.none { it == bestMove }) {
            return AndroidCoachAdvice(
                headlineMove = "Analiz...",
                evalText = "0.0",
                evalCp = 0,
                summary = "Pozisyon inceleniyor...",
                reason = "",
                threatWarning = null,
                bestFrom = null,
                bestTo = null,
                altMoves = emptyList(),
                threatPair = null
            )
        }

        val piece = board.squares[bestMove.from]
        val san = board.san(bestMove)
        val headline = if (piece != null) "${piece.unicode()} $san" else san
        val isMine = board.turn == playerColor
        val summary = if (isMine) {
            "Sıra sende: $headline (${squareName(bestMove.from)} → ${squareName(bestMove.to)})"
        } else {
            "Rakip sırası • En güçlü yanıtı: $headline"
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
                "Tehdit: Rakip ${flipped.san(it)} ile ${cap.type.trAcc} alabilir!"
            } else if (flipped.legalMoves().any { m -> m == it } && flipped.givesCheck(it)) {
                "Dikkat: Rakip ${flipped.san(it)} ile şah çekebilir."
            } else null
        }

        val alts = result.lines.drop(1).mapNotNull { line ->
            ChessMove.fromUci(line.uciMove)?.let { it.from to it.to }
        }

        return AndroidCoachAdvice(
            headlineMove = headline,
            evalText = bestLine.displayEval(),
            evalCp = bestLine.normalizedCp(),
            summary = summary,
            reason = reason,
            threatWarning = threatWarning,
            bestFrom = bestMove.from,
            bestTo = bestMove.to,
            altMoves = alts,
            threatPair = threatMove?.let { it.from to it.to }
        )
    }

    private fun explainReason(board: ChessBoard, mv: ChessMove, line: AndroidEngineLine): String {
        val p = board.squares[mv.from] ?: return "En sağlam devam yolu."
        val after = board.copy()
        val cap = board.squares[mv.to]
        after.push(mv)

        if (after.isInCheck() && after.legalMoves().isEmpty()) return "Rakip şahı mat ediyor!"
        if (line.mateIn != null && ((line.mateIn > 0) == (board.turn == PieceColor.WHITE))) {
            return "${kotlin.math.abs(line.mateIn)} hamlede zorunlu mat!"
        }
        if (after.isInCheck()) return "Şah çekerek tempo kazanıyor."
        if (p.type == PieceType.KING && kotlin.math.abs(sqFile(mv.to) - sqFile(mv.from)) == 2) {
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

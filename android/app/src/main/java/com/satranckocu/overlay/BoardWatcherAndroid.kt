package com.satranckocu.overlay

import android.graphics.Color
import android.graphics.Rect
import java.nio.ByteBuffer
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.sqrt

/**
 * Zero-allocation ByteBuffer differential move detector tailored for Chess.com Android.
 */
class BoardWatcherAndroid {
    private var baseLuma = Array(64) { FloatArray(256) }
    private var baseColor = Array(64) { FloatArray(256 * 3) }
    private var baseEdge = Array(64) { FloatArray(256) }
    private var hasBaseline = false

    private var pendingLuma: Array<FloatArray>? = null
    private var pendingColor: Array<FloatArray>? = null
    private var pendingEdge: Array<FloatArray>? = null
    private var pendingStds: FloatArray? = null
    private var pendingCombined: FloatArray? = null
    private var pendingNormEdge: FloatArray? = null
    private var pendingMaxDiff: Float = 0f
    private var pendingChangedCount: Int = 0
    private var stableTicks = 0
    private var resetConfirmTicks = 0
    private var resetCooldownUntil = 0L

    fun resetBaseline() {
        hasBaseline = false
        clearPending()
        resetConfirmTicks = 0
    }

    private fun clearPending() {
        pendingLuma = null
        pendingColor = null
        pendingEdge = null
        pendingStds = null
        pendingCombined = null
        pendingNormEdge = null
        pendingMaxDiff = 0f
        pendingChangedCount = 0
        stableTicks = 0
    }

    data class DetectionOutput(
        val moves: List<ChessMove> = emptyList(),
        val newGameDetected: Boolean = false,
        val guessedColor: PieceColor? = null
    )

    /**
     * Called when MediaProjection returns null (screen completely static since last frame).
     * Advances settlement immediately so moves without a live ticking clock never stall.
     */
    fun onNoNewFrame(board: ChessBoard, playerColor: PieceColor): DetectionOutput? {
        val pLuma = pendingLuma ?: return null
        val pColor = pendingColor ?: return null
        val pEdge = pendingEdge ?: return null
        val pStds = pendingStds ?: return null
        val pComb = pendingCombined ?: return null
        val pNorm = pendingNormEdge ?: return null
        if (pendingMaxDiff < 6.5f) return null
        stableTicks++
        if (stableTicks < 2) return null
        return finalizeSettledFrame(
            pLuma, pColor, pEdge, pStds, pComb, pNorm, pendingChangedCount, board, playerColor
        )
    }

    fun processBuffer(
        buffer: ByteBuffer,
        imgW: Int,
        imgH: Int,
        pixelStride: Int,
        rowStride: Int,
        boardRect: Rect,
        board: ChessBoard,
        playerColor: PieceColor
    ): DetectionOutput? {
        if (boardRect.width() < 120 || boardRect.height() < 120) return null
        val left = boardRect.left.coerceIn(0, imgW - 1)
        val top = boardRect.top.coerceIn(0, imgH - 1)
        val w = boardRect.width().coerceAtMost(imgW - left)
        val h = boardRect.height().coerceAtMost(imgH - top)
        if (w < 120 || h < 120) return null

        val cap = buffer.capacity()
        val currLuma = Array(64) { FloatArray(256) }
        val currColor = Array(64) { FloatArray(256 * 3) }
        val currEdge = Array(64) { FloatArray(256) }
        val stds = FloatArray(64)

        val sqW = w / 8f
        val sqH = h / 8f

        for (row in 0..7) {
            // Sample inner 50% of each square so highlight borders & corner pills stay outside
            val y0 = top + ((row + 0.25f) * sqH).toInt()
            val y1 = top + ((row + 0.75f) * sqH).toInt()
            for (col in 0..7) {
                val x0 = left + ((col + 0.25f) * sqW).toInt()
                val x1 = left + ((col + 0.75f) * sqW).toInt()

                val sq = if (playerColor == PieceColor.WHITE) {
                    makeSq(col, 7 - row)
                } else {
                    makeSq(7 - col, row)
                }

                val luma = currLuma[sq]
                val rgb = currColor[sq]
                val edge = currEdge[sq]
                var sum = 0f
                var sumSq = 0f

                for (py in 0 until 16) {
                    val sy = (y0 + (py + 0.5f) * (y1 - y0) / 16f).toInt().coerceIn(0, imgH - 1)
                    val rowBase = sy * rowStride
                    for (px in 0 until 16) {
                        val sx = (x0 + (px + 0.5f) * (x1 - x0) / 16f).toInt().coerceIn(0, imgW - 1)
                        val off = rowBase + sx * pixelStride
                        if (off + 2 >= cap) continue
                        val r = (buffer.get(off).toInt() and 0xFF).toFloat()
                        val g = (buffer.get(off + 1).toInt() and 0xFF).toFloat()
                        val b = (buffer.get(off + 2).toInt() and 0xFF).toFloat()
                        val y = 0.299f * r + 0.587f * g + 0.114f * b
                        val idx = py * 16 + px
                        luma[idx] = y
                        rgb[idx * 3] = r
                        rgb[idx * 3 + 1] = g
                        rgb[idx * 3 + 2] = b
                        sum += y
                        sumSq += y * y
                    }
                }
                val mean = sum / 256f
                stds[sq] = sqrt((sumSq / 256f - mean * mean).coerceAtLeast(0f))

                for (py in 1 until 15) {
                    for (px in 1 until 15) {
                        val idx = py * 16 + px
                        val gx = luma[idx + 1] - luma[idx - 1]
                        val gy = luma[idx + 16] - luma[idx - 16]
                        edge[idx] = hypot(gx, gy)
                    }
                }
            }
        }

        if (!hasBaseline) {
            baseLuma = currLuma
            baseColor = currColor
            baseEdge = currEdge
            hasBaseline = true
            clearPending()
            resetConfirmTicks = 0
            return null
        }

        val combined = FloatArray(64)
        val normEdge = FloatArray(64)
        var maxDiff = 0f
        var changedCount = 0

        for (sq in 0..63) {
            var ed = 0f
            var gd = 0f
            var cd = 0f
            val cl = currLuma[sq]
            val bl = baseLuma[sq]
            val cc = currColor[sq]
            val bc = baseColor[sq]
            val ce = currEdge[sq]
            val be = baseEdge[sq]
            for (i in 0 until 256) {
                ed += abs(ce[i] - be[i])
                gd += abs(cl[i] - bl[i])
                cd += abs(cc[i * 3] - bc[i * 3]) + abs(cc[i * 3 + 1] - bc[i * 3 + 1]) + abs(cc[i * 3 + 2] - bc[i * 3 + 2])
            }
            val eAvg = (ed / 256f) / 3.0f
            val gAvg = gd / 256f
            val cAvg = cd / (256f * 3f)
            normEdge[sq] = eAvg
            val comb = 0.45f * eAvg + 0.30f * cAvg + 0.25f * gAvg
            combined[sq] = comb
            if (comb > maxDiff) maxDiff = comb
            if (comb > 9.0f) changedCount++
        }

        if (maxDiff < 6.5f) {
            clearPending()
            resetConfirmTicks = 0
            return null
        }

        val prevPending = pendingLuma
        if (prevPending != null) {
            var inter = 0f
            for (sq in 0..63) {
                var d = 0f
                for (i in 0 until 256) d += abs(currLuma[sq][i] - prevPending[sq][i])
                inter += d / 256f
            }
            if (inter / 64f < 1.6f) stableTicks++ else stableTicks = 0
        } else {
            stableTicks = 0
        }
        pendingLuma = currLuma
        pendingColor = currColor
        pendingEdge = currEdge
        pendingStds = stds
        pendingCombined = combined
        pendingNormEdge = normEdge
        pendingMaxDiff = maxDiff
        pendingChangedCount = changedCount
        if (stableTicks < 2) return null

        return finalizeSettledFrame(
            currLuma, currColor, currEdge, stds, combined, normEdge, changedCount, board, playerColor
        )
    }

    private fun finalizeSettledFrame(
        currLuma: Array<FloatArray>,
        currColor: Array<FloatArray>,
        currEdge: Array<FloatArray>,
        stds: FloatArray,
        combined: FloatArray,
        normEdge: FloatArray,
        changedCount: Int,
        board: ChessBoard,
        playerColor: PieceColor
    ): DetectionOutput? {
        val now = System.currentTimeMillis()
        if (board.ply() >= 6 && changedCount >= 12 && now > resetCooldownUntil && looksLikeStart(stds)) {
            resetConfirmTicks++
            if (resetConfirmTicks < 2) return null
            resetConfirmTicks = 0
            val guessed = guessBottomColor(currLuma)
            baseLuma = currLuma
            baseColor = currColor
            baseEdge = currEdge
            clearPending()
            resetCooldownUntil = now + 2000L
            return DetectionOutput(newGameDetected = true, guessedColor = guessed)
        }
        resetConfirmTicks = 0

        if (changedCount > 18) {
            stableTicks = 0
            return null
        }

        val matched = matchLegalMoves(board, combined, normEdge, board.lastMove())
        if (matched != null) {
            baseLuma = currLuma
            baseColor = currColor
            baseEdge = currEdge
            clearPending()
            return DetectionOutput(moves = matched)
        }
        return null
    }

    private fun matchLegalMoves(
        board: ChessBoard,
        combined: FloatArray,
        normEdge: FloatArray,
        prevMove: ChessMove?
    ): List<ChessMove>? {
        val outside = combined.copyOf()
        if (prevMove != null) {
            for (sq in intArrayOf(prevMove.from, prevMove.to)) {
                if (normEdge[sq] < 6.0f) outside[sq] *= 0.25f
            }
        }

        var bestMove: ChessMove? = null
        var bestScore = -1e9f
        val outsideHighCount = outside.count { it > 9.0f }

        for (mv in board.legalMoves()) {
            if (mv.promotion != null && mv.promotion != PieceType.QUEEN) continue
            if (mv.promotion != null && outsideHighCount >= 4) continue
            val aff = board.affectedSquares(mv)
            val minIn = aff.minOf { combined[it] }
            if (minIn < 6.5f) continue
            val avgIn = aff.sumOf { combined[it].toDouble() }.toFloat() / aff.size

            val ignored = HashSet(aff)
            if (board.givesCheck(mv)) {
                val oppKing = board.kingSquare(board.turn.opposite())
                if (oppKing >= 0) ignored.add(oppKing)
            }

            val topOut = (0..63)
                .filter { it !in ignored }
                .map { outside[it] }
                .sortedDescending()
                .take(2)
                .sum() * 0.85f
            val score = avgIn - topOut
            if (score > bestScore) {
                bestScore = score
                bestMove = mv
            }
        }
        if (bestMove != null && bestScore > 5.5f) return listOf(bestMove)
        return null
    }

    private fun looksLikeStart(stds: FloatArray): Boolean {
        val empty = ArrayList<Float>(32)
        val pieces = ArrayList<Float>(32)
        for (r in 2..5) for (f in 0..7) empty.add(stds[makeSq(f, r)])
        for (r in intArrayOf(0, 1, 6, 7)) for (f in 0..7) pieces.add(stds[makeSq(f, r)])
        empty.sort()
        pieces.sort()
        val emptyMed = empty[16]
        val pieceMed = pieces[16]
        if (pieceMed < emptyMed + 12f) return false
        return empty.count { it < emptyMed + 9f } >= 31 && pieces.count { it > emptyMed + 10f } >= 30
    }

    private fun guessBottomColor(currLuma: Array<FloatArray>): PieceColor? {
        var botSum = 0f
        var topSum = 0f
        for (f in 0..7) {
            for (r in 0..1) botSum += currLuma[makeSq(f, r)].average().toFloat()
            for (r in 6..7) topSum += currLuma[makeSq(f, r)].average().toFloat()
        }
        val diff = (botSum - topSum) / 16f
        return when {
            abs(diff) < 8f -> null
            diff > 0 -> PieceColor.WHITE
            else -> PieceColor.BLACK
        }
    }
}

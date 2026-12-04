package com.satranckocu.overlay

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.view.MotionEvent
import android.view.View
import kotlin.math.max
import kotlin.math.min

/**
 * Click-through transparent overlay that highlights origin/target squares and displays
 * accuracy % badges without drawing arrows or blocking square centers from MediaProjection.
 */
class BoardArrowOverlayView(context: Context) : View(context) {

    private var boardRect: Rect? = null
    private var playerColor: PieceColor = PieceColor.WHITE
    private var advice: AndroidCoachAdvice? = null
    private var showHighlights = true
    private val viewLoc = IntArray(2)

    private val fromBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(215, 56, 189, 248) // Cyan dashed origin frame
        style = Paint.Style.STROKE
        pathEffect = DashPathEffect(floatArrayOf(12f, 8f), 0f)
    }
    private val bestBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(245, 16, 215, 145) // Bright emerald target frame
        style = Paint.Style.STROKE
    }
    private val bestEdgeGlowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(36, 16, 215, 145) // Very light tint so center piece stays visible
        style = Paint.Style.FILL
    }
    private val altBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(175, 56, 189, 248)
        style = Paint.Style.STROKE
    }
    private val threatBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(215, 239, 68, 68)
        style = Paint.Style.STROKE
        pathEffect = DashPathEffect(floatArrayOf(10f, 8f), 0f)
    }
    private val badgeBg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(230, 10, 18, 32)
        style = Paint.Style.FILL
    }
    private val badgeBorder = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(230, 16, 215, 145)
        style = Paint.Style.STROKE
        strokeWidth = 2.5f
    }
    private val badgeText = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.rgb(236, 253, 245)
        textAlign = Paint.Align.CENTER
        isFakeBoldText = true
    }

    fun update(rect: Rect?, color: PieceColor, newAdvice: AndroidCoachAdvice?, visible: Boolean) {
        boardRect = rect
        playerColor = color
        advice = newAdvice
        showHighlights = visible
        postInvalidate()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val rawRect = boardRect ?: return
        if (!showHighlights) return
        val adv = advice ?: return

        getLocationOnScreen(viewLoc)
        val rect = Rect(
            rawRect.left - viewLoc[0],
            rawRect.top - viewLoc[1],
            rawRect.right - viewLoc[0],
            rawRect.bottom - viewLoc[1]
        )

        val sqW = rect.width() / 8f
        val sqH = rect.height() / 8f
        val sqMin = min(sqW, sqH)
        val radius = max(6f, sqMin * 0.12f)

        // Optional opponent threat square border
        adv.threatSquare?.let { tSq ->
            val tRect = squareRect(rect, tSq)
            tRect.inset(4f, 4f)
            threatBorderPaint.strokeWidth = max(4f, sqMin * 0.06f)
            canvas.drawRoundRect(tRect, radius, radius, threatBorderPaint)
        }

        // Draw #2 candidate first (subtle sky-blue frame + corner %)
        val alt = adv.highlights.getOrNull(1)
        if (alt != null) {
            val altRect = squareRect(rect, alt.toSq)
            altRect.inset(5f, 5f)
            altBorderPaint.strokeWidth = max(4f, sqMin * 0.055f)
            canvas.drawRoundRect(altRect, radius, radius, altBorderPaint)
            drawCornerBadge(
                canvas,
                altRect,
                "%${alt.accuracyPct}",
                sqMin,
                Color.argb(210, 56, 189, 248)
            )
        }

        // Draw #1 best move origin + target square highlight + accuracy % badge
        val best = adv.highlights.firstOrNull() ?: return

        val fromRect = squareRect(rect, best.fromSq)
        fromRect.inset(5f, 5f)
        fromBorderPaint.strokeWidth = max(4f, sqMin * 0.065f)
        canvas.drawRoundRect(fromRect, radius, radius, fromBorderPaint)

        val toRect = squareRect(rect, best.toSq)
        toRect.inset(3f, 3f)
        canvas.drawRoundRect(toRect, radius, radius, bestEdgeGlowPaint)
        bestBorderPaint.strokeWidth = max(6f, sqMin * 0.095f)
        canvas.drawRoundRect(toRect, radius, radius, bestBorderPaint)

        // Accuracy & win % badge pinned to top edge of target square (leaves square center clear!)
        drawCornerBadge(
            canvas,
            toRect,
            "%${best.accuracyPct} • K:%${best.winPct}",
            sqMin,
            Color.argb(240, 16, 215, 145)
        )
    }

    private fun drawCornerBadge(
        canvas: Canvas,
        sqRect: RectF,
        text: String,
        sqMin: Float,
        strokeColor: Int
    ) {
        badgeText.textSize = max(18f, sqMin * 0.19f)
        val tw = badgeText.measureText(text) + 18f
        val th = badgeText.textSize + 10f
        val cx = sqRect.centerX()
        val cy = sqRect.top + th * 0.38f
        val pill = RectF(cx - tw / 2f, cy - th / 2f, cx + tw / 2f, cy + th / 2f)
        badgeBorder.color = strokeColor
        canvas.drawRoundRect(pill, 8f, 8f, badgeBg)
        canvas.drawRoundRect(pill, 8f, 8f, badgeBorder)
        canvas.drawText(text, cx, cy + badgeText.textSize * 0.34f, badgeText)
    }

    private fun squareRect(rect: Rect, sq: Int): RectF {
        val f = sqFile(sq)
        val r = sqRank(sq)
        val col = if (playerColor == PieceColor.WHITE) f else 7 - f
        val row = if (playerColor == PieceColor.WHITE) 7 - r else r
        val sw = rect.width() / 8f
        val sh = rect.height() / 8f
        val l = rect.left + col * sw
        val t = rect.top + row * sh
        return RectF(l, t, l + sw, t + sh)
    }
}

/**
 * Full-screen drag-to-calibrate overlay with an 8x8 alignment grid for mobile Chess.com.
 */
class BoardCalibrationView(
    context: Context,
    private val onSelected: (Rect) -> Unit,
    private val onCancelled: () -> Unit
) : View(context) {

    private var startX = 0f
    private var startY = 0f
    private var currX = 0f
    private var currY = 0f
    private var dragging = false
    private val viewLoc = IntArray(2)

    private val dimPaint = Paint().apply { color = Color.argb(145, 9, 13, 24) }
    private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.rgb(16, 185, 129)
        style = Paint.Style.STROKE
        strokeWidth = 5f
    }
    private val gridPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(175, 56, 189, 248)
        style = Paint.Style.STROKE
        strokeWidth = 2f
    }
    private val bannerText = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.WHITE
        textSize = 36f
        textAlign = Paint.Align.CENTER
        isFakeBoldText = true
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.action) {
            MotionEvent.ACTION_DOWN -> {
                startX = event.rawX
                startY = event.rawY
                currX = startX
                currY = startY
                dragging = true
                invalidate()
                return true
            }
            MotionEvent.ACTION_MOVE -> {
                if (dragging) {
                    currX = event.rawX
                    currY = event.rawY
                    invalidate()
                }
                return true
            }
            MotionEvent.ACTION_UP -> {
                dragging = false
                val rect = Rect(
                    min(startX, currX).toInt(),
                    min(startY, currY).toInt(),
                    max(startX, currX).toInt(),
                    max(startY, currY).toInt()
                )
                if (rect.width() >= 180 && rect.height() >= 180) {
                    onSelected(rect)
                } else {
                    onCancelled()
                }
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), dimPaint)
        canvas.drawText(
            "Chess.com tahtasının sol üstünden sağ altına sürükle",
            width / 2f,
            160f,
            bannerText
        )
        if (dragging) {
            getLocationOnScreen(viewLoc)
            val l = min(startX, currX) - viewLoc[0]
            val t = min(startY, currY) - viewLoc[1]
            val r = max(startX, currX) - viewLoc[0]
            val b = max(startY, currY) - viewLoc[1]
            canvas.drawRect(l, t, r, b, borderPaint)
            val sw = (r - l) / 8f
            val sh = (b - t) / 8f
            for (i in 1..7) {
                canvas.drawLine(l + i * sw, t, l + i * sw, b, gridPaint)
                canvas.drawLine(l, t + i * sh, r, t + i * sh, gridPaint)
            }
        }
    }
}

package com.satranckocu.overlay

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PointF
import android.graphics.Rect
import android.graphics.RectF
import android.view.MotionEvent
import android.view.View
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * Click-through transparent overlay drawing arrows directly on top of Chess.com.
 */
class BoardArrowOverlayView(context: Context) : View(context) {

    private var boardRect: Rect? = null
    private var playerColor: PieceColor = PieceColor.WHITE
    private var advice: AndroidCoachAdvice? = null
    private var showArrows = true
    private val viewLoc = IntArray(2)

    private val bestPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(235, 16, 215, 145)
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
    }
    private val bestFill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(235, 16, 215, 145)
        style = Paint.Style.FILL
    }
    private val altPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(160, 56, 189, 248)
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
    }
    private val altFill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(160, 56, 189, 248)
        style = Paint.Style.FILL
    }
    private val threatPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(185, 239, 68, 68)
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        pathEffect = DashPathEffect(floatArrayOf(18f, 12f), 0f)
    }
    private val threatFill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(185, 239, 68, 68)
        style = Paint.Style.FILL
    }
    private val ringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(180, 16, 215, 145)
        style = Paint.Style.STROKE
        strokeWidth = 4f
    }
    private val pillBg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(225, 10, 18, 32)
        style = Paint.Style.FILL
    }
    private val pillText = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.WHITE
        textAlign = Paint.Align.CENTER
        isFakeBoldText = true
    }

    fun update(rect: Rect?, color: PieceColor, newAdvice: AndroidCoachAdvice?, visible: Boolean) {
        boardRect = rect
        playerColor = color
        advice = newAdvice
        showArrows = visible
        postInvalidate()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val rawRect = boardRect ?: return
        if (!showArrows) return
        val adv = advice ?: return

        // Convert screen-absolute boardRect into this overlay view's local coordinates
        getLocationOnScreen(viewLoc)
        val rect = Rect(
            rawRect.left - viewLoc[0],
            rawRect.top - viewLoc[1],
            rawRect.right - viewLoc[0],
            rawRect.bottom - viewLoc[1]
        )

        val sqSize = min(rect.width(), rect.height()) / 8f

        adv.threatPair?.let { (tf, tt) ->
            drawArrow(
                canvas,
                sqCenter(rect, tf),
                sqCenter(rect, tt),
                threatPaint.apply { strokeWidth = max(4f, sqSize * 0.09f) },
                threatFill,
                max(16f, sqSize * 0.28f)
            )
        }

        adv.altMoves.firstOrNull()?.let { (af, at) ->
            drawArrow(
                canvas,
                sqCenter(rect, af),
                sqCenter(rect, at),
                altPaint.apply { strokeWidth = max(5f, sqSize * 0.11f) },
                altFill,
                max(18f, sqSize * 0.30f)
            )
        }

        val bf = adv.bestFrom ?: return
        val bt = adv.bestTo ?: return
        val p1 = sqCenter(rect, bf)
        val p2 = sqCenter(rect, bt)
        canvas.drawCircle(p2.x, p2.y, sqSize * 0.40f, ringPaint)
        drawArrow(
            canvas,
            p1,
            p2,
            bestPaint.apply { strokeWidth = max(8f, sqSize * 0.17f) },
            bestFill,
            max(22f, sqSize * 0.38f)
        )

        pillText.textSize = max(24f, sqSize * 0.24f)
        val label = "${adv.headlineMove} (${adv.evalText})"
        val tw = pillText.measureText(label) + 26f
        val th = pillText.textSize + 18f
        val lx = p2.x.coerceIn(rect.left + tw / 2f, rect.right - tw / 2f)
        val ly = (p2.y - sqSize * 0.45f).coerceAtLeast(rect.top + th / 2f)
        val pill = RectF(lx - tw / 2f, ly - th / 2f, lx + tw / 2f, ly + th / 2f)
        canvas.drawRoundRect(pill, 12f, 12f, pillBg)
        canvas.drawText(label, lx, ly + pillText.textSize * 0.34f, pillText)
    }

    private fun sqCenter(rect: Rect, sq: Int): PointF {
        val f = sqFile(sq)
        val r = sqRank(sq)
        val col = if (playerColor == PieceColor.WHITE) f else 7 - f
        val row = if (playerColor == PieceColor.WHITE) 7 - r else r
        val sw = rect.width() / 8f
        val sh = rect.height() / 8f
        return PointF(rect.left + (col + 0.5f) * sw, rect.top + (row + 0.5f) * sh)
    }

    private fun drawArrow(
        canvas: Canvas,
        start: PointF,
        end: PointF,
        strokePaint: Paint,
        headPaint: Paint,
        headLen: Float
    ) {
        val dx = end.x - start.x
        val dy = end.y - start.y
        val dist = hypot(dx, dy)
        if (dist < 10f) return
        val ux = dx / dist
        val uy = dy / dist
        val px = -uy
        val py = ux

        val neckX = end.x - ux * headLen
        val neckY = end.y - uy * headLen
        canvas.drawLine(start.x, start.y, neckX, neckY, strokePaint)

        val halfW = headLen * 0.58f
        val path = Path().apply {
            moveTo(end.x, end.y)
            lineTo(neckX + px * halfW, neckY + py * halfW)
            lineTo(neckX - px * halfW, neckY - py * halfW)
            close()
        }
        canvas.drawPath(path, headPaint)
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

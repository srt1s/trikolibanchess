package com.satranckocu.overlay

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.drawable.GradientDrawable
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.DisplayMetrics
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.app.NotificationCompat

/**
 * Foreground service hosting the click-through board arrow overlay, floating panel,
 * and Android 14+-compliant MediaProjection screen capture loop.
 */
class CoachOverlayService : Service() {

    private lateinit var windowManager: WindowManager
    private val mainHandler = Handler(Looper.getMainLooper())

    private var arrowOverlay: BoardArrowOverlayView? = null
    private var calibrationView: BoardCalibrationView? = null
    private var panelView: LinearLayout? = null

    private var tvMove: TextView? = null
    private var tvEval: TextView? = null
    private var tvSummary: TextView? = null
    private var tvReason: TextView? = null
    private var tvThreat: TextView? = null
    private var btnColor: Button? = null
    private var btnArrows: Button? = null

    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var screenW = 1080
    private var screenH = 2400
    private var screenDensity = 420

    private var boardRect: Rect? = null
    private var playerColor = PieceColor.WHITE
    private var showHighlights = true
    private var watching = true
    private var engineReady = false
    private var uiInitialized = false
    private val board = ChessBoard()
    private val watcher = BoardWatcherAndroid()
    private lateinit var engine: AndroidStockfishEngine
    private var latestAdvice: AndroidCoachAdvice? = null
    private var prevEvalWhiteCp: Int? = null
    private var lastMoverWasWhite: Boolean? = null

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            mainHandler.post {
                emitStatus("Ekran yakalama sonlandırıldı.")
                stopSelf()
            }
        }
    }

    private val captureRunnable = object : Runnable {
        override fun run() {
            if (watching && boardRect != null) {
                grabAndProcessFrame()
            }
            mainHandler.postDelayed(this, 160L)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        windowManager = getSystemService(WINDOW_SERVICE) as WindowManager
        val dm = DisplayMetrics()
        @Suppress("DEPRECATION")
        windowManager.defaultDisplay.getRealMetrics(dm)
        screenW = dm.widthPixels
        screenH = dm.heightPixels
        screenDensity = dm.densityDpi
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent == null || intent.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }

        val resultCode = intent.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED)
        val data: Intent? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            intent.getParcelableExtra(EXTRA_RESULT_DATA, Intent::class.java)
        } else {
            @Suppress("DEPRECATION")
            intent.getParcelableExtra(EXTRA_RESULT_DATA)
        }

        if (resultCode != Activity.RESULT_OK || data == null) {
            emitStatus("Ekran yakalama izni eksik, servis başlatılamadı.")
            stopSelf()
            return START_NOT_STICKY
        }

        try {
            val notif = buildNotification()
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(101, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
            } else {
                startForeground(101, notif)
            }
        } catch (e: Exception) {
            emitStatus("Ön plan servis hatası: ${e.message}")
            stopSelf()
            return START_NOT_STICKY
        }

        if (!uiInitialized) {
            uiInitialized = true
            try {
                createArrowOverlay()
                createFloatingPanel()
                startEngineAsync()
            } catch (e: Exception) {
                emitStatus("Overlay pencere hatası: ${e.message}")
                stopSelf()
                return START_NOT_STICKY
            }
            mainHandler.postDelayed(captureRunnable, 300L)
        }

        if (mediaProjection == null) {
            try {
                val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
                val proj = mgr.getMediaProjection(resultCode, data)
                if (proj == null) {
                    emitStatus("MediaProjection alınamadı.")
                    stopSelf()
                    return START_NOT_STICKY
                }
                // Required on Android 14+ BEFORE createVirtualDisplay()
                proj.registerCallback(projectionCallback, mainHandler)
                mediaProjection = proj
                setupVirtualDisplay()
            } catch (e: Exception) {
                emitStatus("Ekran yakalama hatası: ${e.javaClass.simpleName}: ${e.message}")
                stopSelf()
                return START_NOT_STICKY
            }
        }

        return START_NOT_STICKY
    }

    private fun startEngineAsync() {
        engine = AndroidStockfishEngine(
            context = this,
            onResult = { res -> mainHandler.post { handleEngineResult(res) } },
            onError = { msg ->
                mainHandler.post {
                    tvSummary?.text = msg
                    emitStatus(msg)
                }
            }
        )
        Thread({
            val ok = engine.start()
            mainHandler.post {
                engineReady = ok
                if (ok) {
                    analyzeCurrentBoard()
                }
            }
        }, "StartStockfish").start()
    }

    private fun setupVirtualDisplay() {
        val proj = mediaProjection ?: return
        imageReader = ImageReader.newInstance(screenW, screenH, PixelFormat.RGBA_8888, 2)
        virtualDisplay = proj.createVirtualDisplay(
            "trikolibanchessCapture",
            screenW,
            screenH,
            screenDensity,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            imageReader?.surface,
            null,
            mainHandler
        )
    }

    private fun grabAndProcessFrame() {
        val rect = boardRect ?: return
        val reader = imageReader ?: return
        val image = try {
            reader.acquireLatestImage()
        } catch (_: Exception) {
            null
        }
        if (image == null) {
            val out = watcher.onNoNewFrame(board, playerColor)
            if (out != null) applyDetectionOutput(out)
            return
        }

        try {
            val plane = image.planes[0]
            val buffer = plane.buffer
            buffer.rewind()
            val out = watcher.processBuffer(
                buffer = buffer,
                imgW = image.width,
                imgH = image.height,
                pixelStride = plane.pixelStride,
                rowStride = plane.rowStride,
                boardRect = rect,
                board = board,
                playerColor = playerColor
            )
            if (out != null) applyDetectionOutput(out)
        } catch (e: Exception) {
            tvSummary?.text = "Kare okuma hatası: ${e.message}"
        } finally {
            image.close()
        }
    }

    private fun applyDetectionOutput(out: BoardWatcherAndroid.DetectionOutput) {
        if (out.newGameDetected) {
            board.loadFen(ChessBoard.START_FEN)
            prevEvalWhiteCp = null
            lastMoverWasWhite = null
            out.guessedColor?.let {
                playerColor = it
                updateColorButton()
            }
            analyzeCurrentBoard()
        } else if (out.moves.isNotEmpty()) {
            var pushed = false
            for (mv in out.moves) {
                val moverWhite = board.turn == PieceColor.WHITE
                if (board.push(mv)) {
                    prevEvalWhiteCp = latestAdvice?.evalCp
                    lastMoverWasWhite = moverWhite
                    pushed = true
                }
            }
            if (pushed) analyzeCurrentBoard()
        }
    }

    private fun analyzeCurrentBoard() {
        if (!engineReady) return
        engine.analyze(board.toFen(), movetimeMs = 650, multipv = 3, checkThreat = true)
    }

    private fun handleEngineResult(res: AndroidAnalysisResult) {
        if (res.fen != board.toFen()) return
        val adv = CoachFeedbackBuilder.build(
            board = board,
            result = res,
            playerColor = playerColor,
            prevEvalWhiteCp = prevEvalWhiteCp,
            lastMoverWasWhite = lastMoverWasWhite
        )
        latestAdvice = adv
        tvMove?.text = adv.headlineMove
        val accSuffix = adv.lastMoveAccuracyPct?.let { " • Son:%$it" } ?: ""
        tvEval?.text = "${adv.evalText} (%${adv.winPct})$accSuffix"
        tvSummary?.text = adv.summary
        tvReason?.text = adv.reason
        if (adv.threatWarning != null) {
            tvThreat?.text = "⚠ ${adv.threatWarning}"
            tvThreat?.visibility = View.VISIBLE
        } else {
            tvThreat?.visibility = View.GONE
        }
        arrowOverlay?.update(boardRect, playerColor, adv, showHighlights)
    }

    private fun applyCutoutMode(params: WindowManager.LayoutParams) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            params.layoutInDisplayCutoutMode =
                WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }
    }

    private fun createArrowOverlay() {
        val view = BoardArrowOverlayView(this)
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT
        )
        applyCutoutMode(params)
        arrowOverlay = view
        windowManager.addView(view, params)
    }

    private fun makeCompactButton(label: String, onClick: (Button) -> Unit): Button {
        return Button(this).apply {
            text = label
            textSize = 11f
            isAllCaps = false
            minWidth = 0
            minimumWidth = 0
            minHeight = 0
            minimumHeight = 0
            setPadding(20, 12, 20, 12)
            setOnClickListener { onClick(this) }
        }
    }

    private fun createFloatingPanel() {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(22, 18, 22, 18)
            background = GradientDrawable().apply {
                setColor(Color.argb(235, 11, 17, 32))
                cornerRadius = 26f
                setStroke(2, Color.rgb(30, 41, 59))
            }
        }

        val header = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val title = TextView(this).apply {
            text = "♟ trikolibanchess"
            setTextColor(Color.WHITE)
            textSize = 14f
            setTypeface(null, android.graphics.Typeface.BOLD)
        }
        header.addView(title, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        val closeBtn = makeCompactButton("✕") { stopSelf() }
        header.addView(closeBtn)
        root.addView(header)

        val moveRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        tvMove = TextView(this).apply {
            text = "—"
            setTextColor(Color.rgb(52, 211, 153))
            textSize = 19f
            setTypeface(null, android.graphics.Typeface.BOLD)
        }
        tvEval = TextView(this).apply {
            text = "0.0"
            setTextColor(Color.WHITE)
            textSize = 14f
            gravity = Gravity.END
        }
        moveRow.addView(tvMove, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        moveRow.addView(tvEval)
        root.addView(moveRow)

        tvSummary = TextView(this).apply {
            text = "Önce 'Tahta Seç' ile Chess.com tahtasını işaretle."
            setTextColor(Color.rgb(203, 213, 225))
            textSize = 12f
        }
        root.addView(tvSummary)

        tvReason = TextView(this).apply {
            text = ""
            setTextColor(Color.rgb(148, 163, 184))
            textSize = 11f
        }
        root.addView(tvReason)

        tvThreat = TextView(this).apply {
            visibility = View.GONE
            setTextColor(Color.rgb(252, 165, 165))
            textSize = 11f
        }
        root.addView(tvThreat)

        val btnRow1 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val btnCalibrate = makeCompactButton("Tahta Seç") { openCalibration() }
        btnColor = makeCompactButton("Beyaz") {
            playerColor = playerColor.opposite()
            updateColorButton()
            watcher.resetBaseline()
            arrowOverlay?.update(boardRect, playerColor, latestAdvice, showHighlights)
        }
        btnRow1.addView(btnCalibrate)
        btnRow1.addView(btnColor)
        root.addView(btnRow1)

        val btnRow2 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        btnArrows = makeCompactButton("Kare: Açık") { b ->
            showHighlights = !showHighlights
            b.text = if (showHighlights) "Kare: Açık" else "Kare: Gizli"
            arrowOverlay?.update(boardRect, playerColor, latestAdvice, showHighlights)
        }
        val btnUndo = makeCompactButton("Geri Al") {
            if (board.pop()) {
                prevEvalWhiteCp = null
                lastMoverWasWhite = null
                watcher.resetBaseline()
                analyzeCurrentBoard()
            }
        }
        val btnNew = makeCompactButton("Yeni") {
            board.loadFen(ChessBoard.START_FEN)
            prevEvalWhiteCp = null
            lastMoverWasWhite = null
            watcher.resetBaseline()
            analyzeCurrentBoard()
        }
        btnRow2.addView(btnArrows)
        btnRow2.addView(btnUndo)
        btnRow2.addView(btnNew)
        root.addView(btnRow2)

        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = 40
            y = 120
        }

        root.setOnTouchListener(object : View.OnTouchListener {
            var initX = 0
            var initY = 0
            var touchX = 0f
            var touchY = 0f
            override fun onTouch(v: View, event: MotionEvent): Boolean {
                when (event.action) {
                    MotionEvent.ACTION_DOWN -> {
                        initX = params.x
                        initY = params.y
                        touchX = event.rawX
                        touchY = event.rawY
                        return true
                    }
                    MotionEvent.ACTION_MOVE -> {
                        params.x = initX + (event.rawX - touchX).toInt()
                        params.y = initY + (event.rawY - touchY).toInt()
                        windowManager.updateViewLayout(root, params)
                        return true
                    }
                }
                return false
            }
        })

        panelView = root
        windowManager.addView(root, params)
    }

    private fun updateColorButton() {
        btnColor?.text = if (playerColor == PieceColor.WHITE) "Beyaz" else "Siyah"
    }

    private fun openCalibration() {
        if (calibrationView != null) return
        val cal = BoardCalibrationView(
            this,
            onSelected = { rect ->
                boardRect = rect
                watcher.resetBaseline()
                arrowOverlay?.update(boardRect, playerColor, latestAdvice, showHighlights)
                closeCalibration()
                tvSummary?.text = "Tahta seçildi! Hamle bekleniyor..."
            },
            onCancelled = { closeCalibration() }
        )
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT
        )
        applyCutoutMode(params)
        calibrationView = cal
        windowManager.addView(cal, params)
    }

    private fun closeCalibration() {
        calibrationView?.let {
            try {
                windowManager.removeView(it)
            } catch (_: Exception) {
            }
        }
        calibrationView = null
    }

    private fun emitStatus(msg: String) {
        sendBroadcast(Intent(ACTION_STATUS).apply {
            setPackage(packageName)
            putExtra(EXTRA_STATUS_MSG, msg)
        })
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                "trikolibanchess Overlay",
                NotificationManager.IMPORTANCE_LOW
            )
            val mgr = getSystemService(NotificationManager::class.java)
            mgr.createNotificationChannel(ch)
        }
    }

    private fun buildNotification(): Notification {
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("trikolibanchess Aktif")
            .setContentText("Chess.com üzerinde kare vurgusu çalışıyor.")
            .setSmallIcon(android.R.drawable.ic_menu_compass)
            .build()
    }

    override fun onDestroy() {
        mainHandler.removeCallbacks(captureRunnable)
        if (::engine.isInitialized) engine.stop()
        closeCalibration()
        arrowOverlay?.let { try { windowManager.removeView(it) } catch (_: Exception) {} }
        panelView?.let { try { windowManager.removeView(it) } catch (_: Exception) {} }
        virtualDisplay?.release()
        imageReader?.close()
        mediaProjection?.let {
            try {
                it.unregisterCallback(projectionCallback)
                it.stop()
            } catch (_: Exception) {
            }
        }
        super.onDestroy()
    }

    companion object {
        const val CHANNEL_ID = "satranc_kocu_overlay"
        const val ACTION_STOP = "com.satranckocu.overlay.STOP"
        const val ACTION_STATUS = "com.satranckocu.overlay.STATUS"
        const val EXTRA_STATUS_MSG = "status_msg"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_RESULT_DATA = "result_data"
    }
}

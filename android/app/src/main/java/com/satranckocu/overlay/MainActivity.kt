package com.satranckocu.overlay

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.Gravity
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import java.io.File

class MainActivity : AppCompatActivity() {

    private lateinit var statusTv: TextView

    private val projectionLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { res ->
        if (res.resultCode == Activity.RESULT_OK && res.data != null) {
            val svc = Intent(this, CoachOverlayService::class.java).apply {
                putExtra(CoachOverlayService.EXTRA_RESULT_CODE, res.resultCode)
                putExtra(CoachOverlayService.EXTRA_RESULT_DATA, res.data)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(svc)
            } else {
                startService(svc)
            }
            statusTv.text = "Overlay başlatıldı! Şimdi Chess.com uygulamasını açabilirsin."
        } else {
            statusTv.text = "Ekran yakalama izni verilmedi."
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(48, 96, 48, 48)
            setBackgroundColor(Color.rgb(11, 17, 32))
        }

        val title = TextView(this).apply {
            text = "♟ trikolibanchess"
            setTextColor(Color.WHITE)
            textSize = 22f
            setTypeface(null, android.graphics.Typeface.BOLD)
        }
        root.addView(title)

        val stockfishOk = File(applicationInfo.nativeLibraryDir, "libstockfish.so").exists()
        statusTv = TextView(this).apply {
            text = if (stockfishOk) {
                "Motor hazır. İzinleri verip başlatabilirsin."
            } else {
                "Uyarı: app/src/main/jniLibs/arm64-v8a/libstockfish.so dosyası henüz eklenmemiş."
            }
            setTextColor(Color.rgb(203, 213, 225))
            textSize = 14f
            setPadding(0, 28, 0, 36)
        }
        root.addView(statusTv)

        val btnStart = Button(this).apply {
            text = "Başlat (Overlay + Ekran)"
            setOnClickListener { startOverlayFlow() }
        }
        root.addView(btnStart)

        val btnStop = Button(this).apply {
            text = "Durdur"
            setOnClickListener {
                stopService(Intent(this@MainActivity, CoachOverlayService::class.java))
                statusTv.text = "Durduruldu."
            }
        }
        root.addView(btnStop)

        setContentView(root)
    }

    private fun startOverlayFlow() {
        if (!Settings.canDrawOverlays(this)) {
            val intent = Intent(
                Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                Uri.parse("package:$packageName")
            )
            startActivity(intent)
            statusTv.text = "'Diğer uygulamaların üzerinde göster' iznini açıp geri dön."
            return
        }
        val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        projectionLauncher.launch(mgr.createScreenCaptureIntent())
    }
}

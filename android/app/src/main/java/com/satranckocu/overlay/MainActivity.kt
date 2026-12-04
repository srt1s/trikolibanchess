package com.satranckocu.overlay

import android.Manifest
import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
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
import androidx.core.content.ContextCompat
import java.io.File

class MainActivity : AppCompatActivity() {

    private lateinit var statusTv: TextView
    private var pendingStartAfterNotif = false

    private val statusReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            val msg = intent?.getStringExtra(CoachOverlayService.EXTRA_STATUS_MSG) ?: return
            statusTv.text = msg
        }
    }

    private val notifLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) {
        if (pendingStartAfterNotif) {
            pendingStartAfterNotif = false
            launchProjectionOrOverlay()
        }
    }

    private val projectionLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { res ->
        if (res.resultCode == Activity.RESULT_OK && res.data != null) {
            try {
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
            } catch (e: Exception) {
                statusTv.text = "Servis başlatma hatası: ${e.javaClass.simpleName}: ${e.message}"
            }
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

        val sfFile = File(applicationInfo.nativeLibraryDir, "libstockfish.so")
        val abi = Build.SUPPORTED_ABIS.firstOrNull() ?: "bilinmiyor"
        statusTv = TextView(this).apply {
            text = if (sfFile.exists()) {
                "Motor hazır ($abi). İzinleri verip başlatabilirsin."
            } else {
                "Uyarı: libstockfish.so bulunamadı (ABI: $abi, dir: ${applicationInfo.nativeLibraryDir})."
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

    override fun onStart() {
        super.onStart()
        val filter = IntentFilter(CoachOverlayService.ACTION_STATUS)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(statusReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("UnspecifiedRegisterReceiverFlag")
            registerReceiver(statusReceiver, filter)
        }
    }

    override fun onStop() {
        try {
            unregisterReceiver(statusReceiver)
        } catch (_: Exception) {
        }
        super.onStop()
    }

    private fun startOverlayFlow() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                pendingStartAfterNotif = true
                notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                return
            }
        }
        launchProjectionOrOverlay()
    }

    private fun launchProjectionOrOverlay() {
        if (!Settings.canDrawOverlays(this)) {
            val intent = Intent(
                Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                Uri.parse("package:$packageName")
            )
            startActivity(intent)
            statusTv.text = "'Diğer uygulamaların üzerinde göster' iznini açıp geri dön."
            return
        }
        try {
            val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            projectionLauncher.launch(mgr.createScreenCaptureIntent())
        } catch (e: Exception) {
            statusTv.text = "Ekran izni açılamadı: ${e.message}"
        }
    }
}

package com.agytavern.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.res.AssetManager
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.Executors

class TavernService : Service() {

    companion object {
        const val CHANNEL_ID = "agy_tavern_service"
        const val NOTIF_ID = 1001
        @Volatile
        var activePort: Int = 0
        @Volatile
        var lastError: String? = null
    }

    private val executor = Executors.newSingleThreadExecutor()

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        startForeground(NOTIF_ID, buildNotification("正在启动 AGY-Tavern 本地酒馆引擎..."))
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        executor.execute {
            try {
                lastError = null
                val writableDir = File(filesDir, "agy_tavern_home").apply { mkdirs() }

                // 1) Always extract fresh web/ static UI assets from APK
                copyAssetTree(assets, "agy_tavern/web", File(writableDir, "web"), overwrite = true)
                // 2) Seed default data/ files ONLY if missing (never overwrite user saves/configs!)
                copyAssetTree(assets, "agy_tavern/data", File(writableDir, "data"), overwrite = false)

                if (!Python.isStarted()) {
                    Python.start(AndroidPlatform(this))
                }
                AndroidLegadoBridge.init(applicationContext)
                val py = Python.getInstance()
                val mod = py.getModule("android_entry")
                try {
                    mod.callAttr("register_android_bridges", AndroidLegadoBridge)
                } catch (_: Throwable) {
                }
                try {
                    val hHost = System.getProperty("http.proxyHost")?.trim().orEmpty()
                    val hPort = System.getProperty("http.proxyPort")?.trim().orEmpty()
                    val sHost = System.getProperty("https.proxyHost")?.trim().orEmpty()
                    val sPort = System.getProperty("https.proxyPort")?.trim().orEmpty()
                    val httpProxy = if (hHost.isNotEmpty() && hPort.isNotEmpty()) "http://$hHost:$hPort" else ""
                    val httpsProxy = if (sHost.isNotEmpty() && sPort.isNotEmpty()) "http://$sHost:$sPort" else httpProxy
                    mod.callAttr("sync_android_proxy", httpProxy, httpsProxy)
                } catch (_: Throwable) {
                }
                val port = mod.callAttr("start_server", writableDir.absolutePath, 8765).toInt()
                activePort = port
                val nm = getSystemService(NotificationManager::class.java)
                nm.notify(NOTIF_ID, buildNotification("AGY-Tavern 运行中 · 127.0.0.1:$port"))
            } catch (e: Throwable) {
                e.printStackTrace()
                lastError = "${e.javaClass.simpleName}: ${e.message ?: "unknown error"}"
            }
        }
        return START_STICKY
    }

    private fun copyAssetTree(am: AssetManager, assetPath: String, dest: File, overwrite: Boolean) {
        val children = am.list(assetPath) ?: emptyArray()
        if (children.isEmpty()) {
            // Leaf file
            if (!overwrite && dest.exists()) return
            dest.parentFile?.mkdirs()
            am.open(assetPath).use { inp ->
                FileOutputStream(dest).use { out ->
                    inp.copyTo(out)
                }
            }
        } else {
            dest.mkdirs()
            for (child in children) {
                copyAssetTree(am, "$assetPath/$child", File(dest, child), overwrite)
            }
        }
    }

    override fun onDestroy() {
        executor.execute {
            try {
                if (Python.isStarted()) {
                    Python.getInstance().getModule("android_entry").callAttr("stop_server")
                }
            } catch (_: Exception) {
            }
            activePort = 0
        }
        executor.shutdown()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                "AGY-Tavern 本地引擎",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "保持 AGY-Tavern 本地 Python 酒馆服务在后台运行"
            }
            getSystemService(NotificationManager::class.java).createNotificationChannel(ch)
        }
    }

    private fun buildNotification(text: String): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pi = PendingIntent.getActivity(
            this,
            0,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("AGY-Tavern")
            .setContentText(text)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setOngoing(true)
            .setContentIntent(pi)
            .build()
    }
}

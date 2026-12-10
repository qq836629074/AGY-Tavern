package com.agytavern.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import com.chaquo.python.Python
import java.io.File
import java.util.concurrent.Executors

class TavernService : Service() {

    companion object {
        const val CHANNEL_ID = "agy_tavern_service"
        const val NOTIF_ID = 1001
        @Volatile
        var activePort: Int = 0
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
                val py = Python.getInstance()
                val mod = py.getModule("android_entry")
                val writableDir = File(filesDir, "agy_tavern_home").apply { mkdirs() }
                val port = mod.callAttr("start_server", writableDir.absolutePath, 8765).toInt()
                activePort = port
                val nm = getSystemService(NotificationManager::class.java)
                nm.notify(NOTIF_ID, buildNotification("AGY-Tavern 运行中 · 127.0.0.1:$port"))
            } catch (e: Exception) {
                e.printStackTrace()
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        executor.execute {
            try {
                Python.getInstance().getModule("android_entry").callAttr("stop_server")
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
            .setSmallIcon(android.R.drawable.ic_menu_compass)
            .setOngoing(true)
            .setContentIntent(pi)
            .build()
    }
}

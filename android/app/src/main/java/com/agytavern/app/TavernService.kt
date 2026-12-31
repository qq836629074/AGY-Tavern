package com.agytavern.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.content.res.AssetManager
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.Executors

class TavernService : Service() {

    companion object {
        const val CHANNEL_ID = "agy_tavern_service"
        const val NOTIF_ID = 1001
        private const val WAKE_LOCK_TIMEOUT_MS = 6L * 60L * 1000L
        @Volatile
        var activePort: Int = 0
        @Volatile
        var lastError: String? = null
        @Volatile
        var instance: TavernService? = null
    }

    private val executor = Executors.newSingleThreadExecutor()
    private val genLock = Any()
    private var genWakeLock: PowerManager.WakeLock? = null
    @Volatile
    private var isGeneratingNow: Boolean = false

    override fun onCreate() {
        super.onCreate()
        instance = this
        try {
            createNotificationChannel()
            val notif = buildNotification("正在启动 AGY-Tavern 本地酒馆引擎...")
            val fgType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            } else {
                0
            }
            ServiceCompat.startForeground(this, NOTIF_ID, notif, fgType)
        } catch (t: Throwable) {
            t.printStackTrace()
        }
    }

    @JvmName("setGenerationActive")
    fun setGenerationActive(active: Boolean, activeCount: Int) {
        synchronized(genLock) {
            isGeneratingNow = active
            try {
                if (active) {
                    if (genWakeLock == null) {
                        val pm = getSystemService(Context.POWER_SERVICE) as? PowerManager
                        genWakeLock = pm?.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "AGYTavern:GenerationKeepAlive")?.apply {
                            setReferenceCounted(false)
                        }
                    }
                    genWakeLock?.acquire(WAKE_LOCK_TIMEOUT_MS)
                } else {
                    if (genWakeLock?.isHeld == true) {
                        genWakeLock?.release()
                    }
                }
            } catch (_: Throwable) {
            }
            try {
                val nm = getSystemService(NotificationManager::class.java)
                val port = activePort
                val label = if (active) {
                    if (activeCount > 1) {
                        "⚡ 正在后台生成 $activeCount 路剧情（防锁屏断连保活中）…"
                    } else {
                        "⚡ 正在后台生成剧情（防锁屏断连保活中）…"
                    }
                } else if (port > 0) {
                    "AGY-Tavern 运行中 · 127.0.0.1:$port"
                } else {
                    "AGY-Tavern 本地引擎运行中"
                }
                nm?.notify(NOTIF_ID, buildNotification(label))
            } catch (_: Throwable) {
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        executor.execute {
            try {
                lastError = null
                val writableDir = File(filesDir, "agy_tavern_home").apply { mkdirs() }

                // 1) Always extract fresh web/ static UI assets from APK.
                //    On version / lastUpdateTime change, wipe old web/ first so removed/renamed files never linger.
                val webDir = File(writableDir, "web")
                val stamp = currentBuildStamp()
                val stampFile = File(writableDir, ".web_build_stamp")
                val oldStamp = try { if (stampFile.exists()) stampFile.readText().trim() else "" } catch (_: Exception) { "" }
                if (stamp.isNotEmpty() && stamp != oldStamp) {
                    try { webDir.deleteRecursively() } catch (_: Exception) {}
                }
                copyAssetTree(assets, "agy_tavern/web", webDir, overwrite = true)
                if (stamp.isNotEmpty() && stamp != oldStamp) {
                    try { stampFile.writeText(stamp) } catch (_: Exception) {}
                }
                // 2) Seed default data/ files ONLY if missing (never overwrite user saves/configs or resurrect deleted builtins!)
                val deletedBuiltins = loadDeletedBuiltins(writableDir)
                copyAssetTree(
                    assets,
                    "agy_tavern/data",
                    File(writableDir, "data"),
                    overwrite = false,
                    skipRelPaths = deletedBuiltins,
                    currentRel = "data",
                )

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
                try {
                    mod.callAttr("register_android_generation_service", this)
                } catch (_: Throwable) {
                }
                try {
                    val nm = getSystemService(NotificationManager::class.java)
                    nm?.notify(NOTIF_ID, buildNotification("AGY-Tavern 运行中 · 127.0.0.1:$port"))
                } catch (_: Throwable) {
                }
            } catch (e: Throwable) {
                e.printStackTrace()
                lastError = "${e.javaClass.simpleName}: ${e.message ?: "unknown error"}"
            }
        }
        return START_STICKY
    }

    @Suppress("DEPRECATION")
    private fun currentBuildStamp(): String {
        return try {
            val pi = packageManager.getPackageInfo(packageName, 0)
            val code = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) pi.longVersionCode else pi.versionCode.toLong()
            "${pi.versionName}|$code|${pi.lastUpdateTime}"
        } catch (_: Exception) {
            ""
        }
    }

    private fun loadDeletedBuiltins(writableDir: File): Set<String> {
        val f = File(writableDir, "data/deleted_builtins.json")
        if (!f.exists()) return emptySet()
        return try {
            val raw = f.readText(Charsets.UTF_8).trimStart('\uFEFF').trim()
            if (raw.isEmpty()) return emptySet()
            val arr = if (raw.startsWith("[")) {
                org.json.JSONArray(raw)
            } else {
                org.json.JSONObject(raw).optJSONArray("paths") ?: org.json.JSONArray()
            }
            val out = mutableSetOf<String>()
            for (i in 0 until arr.length()) {
                val p = arr.optString(i, "").replace('\\', '/').trim().trimStart('/')
                if (p.isNotEmpty() && !p.contains("..")) {
                    out.add(p)
                }
            }
            out
        } catch (_: Exception) {
            emptySet()
        }
    }

    private fun copyAssetTree(
        am: AssetManager,
        assetPath: String,
        dest: File,
        overwrite: Boolean,
        skipRelPaths: Set<String> = emptySet(),
        currentRel: String = "",
    ) {
        val children = am.list(assetPath) ?: emptyArray()
        if (children.isEmpty()) {
            // Leaf file
            val normRel = currentRel.replace('\\', '/').trimStart('/')
            if (normRel.isNotEmpty() && normRel in skipRelPaths) return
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
                val childRel = if (currentRel.isEmpty()) child else "$currentRel/$child"
                copyAssetTree(am, "$assetPath/$child", File(dest, child), overwrite, skipRelPaths, childRel)
            }
        }
    }

    override fun onDestroy() {
        instance = null
        synchronized(genLock) {
            try {
                if (genWakeLock?.isHeld == true) {
                    genWakeLock?.release()
                }
            } catch (_: Throwable) {
            }
            genWakeLock = null
            isGeneratingNow = false
        }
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

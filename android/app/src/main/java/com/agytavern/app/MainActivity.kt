package com.agytavern.app

import android.annotation.SuppressLint
import android.app.Activity
import android.content.ContentValues
import android.content.Intent
import android.content.pm.ActivityInfo
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.util.Base64
import android.view.Gravity
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import java.io.ByteArrayInputStream
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URL
import java.net.URLDecoder
import java.util.Locale
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private lateinit var splashContainer: FrameLayout
    private lateinit var splashLabel: TextView
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private var lastBackPressAt: Long = 0L
    @Volatile private var isVnFullscreen: Boolean = false
    @Volatile private var hasInitialLoaded: Boolean = false
    @Volatile private var isRecoveringService: Boolean = false
    @Volatile private var currentLoadedPort: Int = 0
    @Volatile private var activeRemoteUrl: String = ""
    private val pollExecutor = Executors.newSingleThreadExecutor()
    private val downloadExecutor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())

    private fun companionPrefs() = getSharedPreferences("agy_tavern_companion", MODE_PRIVATE)

    private fun getSavedRemoteHostUrl(): String =
        (companionPrefs().getString("remote_host_url", "") ?: "").trim()

    private fun saveRemoteHostUrl(url: String) {
        companionPrefs().edit().putString("remote_host_url", url.trim()).apply()
    }

    private fun isPrivateOrTailscaleHost(host: String): Boolean {
        val h = host.trim().lowercase(Locale.ROOT)
        if (h == "127.0.0.1" || h == "localhost" || h == "::1") return true
        val parts = h.split('.')
        if (parts.size != 4) return false
        val nums = parts.map { it.toIntOrNull() ?: return false }
        if (nums.any { it < 0 || it > 255 }) return false
        val (a, b, _, _) = nums
        if (a == 10) return true
        if (a == 192 && b == 168) return true
        if (a == 172 && b in 16..31) return true
        if (a == 100 && b in 64..127) return true // Tailscale CGNAT
        return false
    }

    private fun normalizeCompanionUrl(raw: String): String? {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) return null
        val uri = try { Uri.parse(trimmed) } catch (_: Exception) { return null }
        val scheme = (uri.scheme ?: "").lowercase(Locale.ROOT)
        val host = (uri.host ?: "").lowercase(Locale.ROOT)
        if (scheme != "http" && scheme != "https") return null
        if (host.isBlank() || !isPrivateOrTailscaleHost(host)) return null
        return trimmed
    }

    private fun pingUrlReachable(baseUrl: String, timeoutMs: Int = 1400): Boolean {
        var conn: HttpURLConnection? = null
        return try {
            val u = Uri.parse(baseUrl)
            val portPart = if (u.port > 0) ":${u.port}" else ""
            val probe = "${u.scheme}://${u.host}$portPart/api/ping"
            conn = (URL(probe).openConnection(Proxy.NO_PROXY) as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                requestMethod = "GET"
            }
            val code = conn.responseCode
            code == 200 || code == 401
        } catch (_: Exception) {
            false
        } finally {
            conn?.disconnect()
        }
    }

    private val fileChooserLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val cb = filePathCallback
        filePathCallback = null
        if (cb == null) return@registerForActivityResult
        if (result.resultCode != Activity.RESULT_OK || result.data == null) {
            cb.onReceiveValue(null)
            return@registerForActivityResult
        }
        val data = result.data!!
        val uris = mutableListOf<Uri>()
        data.clipData?.let { clip ->
            for (i in 0 until clip.itemCount) {
                clip.getItemAt(i).uri?.let { uris.add(it) }
            }
        }
        if (uris.isEmpty()) {
            data.data?.let { uris.add(it) }
        }
        cb.onReceiveValue(if (uris.isEmpty()) null else uris.toTypedArray())
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val root = FrameLayout(this).apply {
            setBackgroundColor(0xFF0E1018.toInt())
        }

        webView = WebView(this).apply {
            setBackgroundColor(0xFF0E1018.toInt())
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                databaseEnabled = true
                allowFileAccess = true
                allowContentAccess = true
                mediaPlaybackRequiresUserGesture = false
                mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
                useWideViewPort = true
                loadWithOverviewMode = true
            }
            addJavascriptInterface(AndroidBridge(), "AgyAndroid")
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(
                    view: WebView?,
                    request: WebResourceRequest?
                ): Boolean {
                    val uri = request?.url ?: return false
                    val host = (uri.host ?: "").lowercase(Locale.ROOT)
                    if (host == "127.0.0.1" || host == "localhost") {
                        return false
                    }
                    val remoteHost = try { (Uri.parse(activeRemoteUrl).host ?: "").lowercase(Locale.ROOT) } catch (_: Exception) { "" }
                    if (remoteHost.isNotBlank() && host == remoteHost && isPrivateOrTailscaleHost(host)) {
                        return false
                    }
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, uri))
                    } catch (_: Exception) {
                    }
                    return true
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    super.onPageFinished(view, url)
                    splashContainer.visibility = FrameLayout.GONE
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onShowFileChooser(
                    webView: WebView?,
                    filePathCallback: ValueCallback<Array<Uri>>?,
                    fileChooserParams: FileChooserParams?
                ): Boolean {
                    this@MainActivity.filePathCallback?.onReceiveValue(null)
                    this@MainActivity.filePathCallback = filePathCallback
                    val intent = Intent(Intent.ACTION_GET_CONTENT).apply {
                        addCategory(Intent.CATEGORY_OPENABLE)
                        type = "*/*"
                        putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
                    }
                    return try {
                        fileChooserLauncher.launch(Intent.createChooser(intent, "选择角色卡 / 世界书 / 小说 / 图片"))
                        true
                    } catch (e: Exception) {
                        this@MainActivity.filePathCallback = null
                        false
                    }
                }
            }
            setDownloadListener { url, _, contentDisposition, mimeType, _ ->
                handleWebViewDownload(url, contentDisposition, mimeType)
            }
        }

        splashContainer = FrameLayout(this).apply {
            setBackgroundColor(0xFF0E1018.toInt())
            val bar = ProgressBar(this@MainActivity)
            addView(
                bar,
                FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.WRAP_CONTENT,
                    FrameLayout.LayoutParams.WRAP_CONTENT,
                    Gravity.CENTER
                )
            )
            splashLabel = TextView(this@MainActivity).apply {
                text = "AGY-Tavern 正在唤醒本地 Python 引擎..."
                setTextColor(0xFFCFD8FF.toInt())
                textSize = 14f
                setPadding(48, 160, 48, 0)
                gravity = Gravity.CENTER_HORIZONTAL
            }
            addView(
                splashLabel,
                FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.MATCH_PARENT,
                    FrameLayout.LayoutParams.WRAP_CONTENT,
                    Gravity.CENTER
                )
            )
        }

        root.addView(
            webView,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )
        root.addView(
            splashContainer,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )
        setContentView(root)

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (isVnFullscreen) {
                    webView.evaluateJavascript(
                        "if(typeof vnToggleFullscreen==='function') vnToggleFullscreen(false);",
                        null
                    )
                    applyFullscreenLandscape(false)
                    return
                }
                if (webView.canGoBack()) {
                    webView.goBack()
                    return
                }
                val now = System.currentTimeMillis()
                if (now - lastBackPressAt < 2000L) {
                    finish()
                } else {
                    lastBackPressAt = now
                    Toast.makeText(this@MainActivity, "再按一次返回键退出 AGY-Tavern", Toast.LENGTH_SHORT).show()
                }
            }
        })

        startTavernServiceAndLoad()
    }

    private fun pingLocalServer(port: Int, timeoutMs: Int = 600): Boolean {
        if (port <= 0) return false
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL("http://127.0.0.1:$port/api/ping")
                .openConnection(Proxy.NO_PROXY) as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                requestMethod = "GET"
            }
            conn.responseCode == 200
        } catch (_: Exception) {
            false
        } finally {
            conn?.disconnect()
        }
    }

    private fun startTavernServiceSafely() {
        try {
            val svcIntent = Intent(this, TavernService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                ContextCompat.startForegroundService(this, svcIntent)
            } else {
                startService(svcIntent)
            }
        } catch (_: Exception) {
        }
    }

    override fun onResume() {
        super.onResume()
        if (!hasInitialLoaded || isRecoveringService) return
        if (activeRemoteUrl.isNotBlank()) return
        pollExecutor.execute {
            if (isRecoveringService) return@execute
            val checkPort = TavernService.activePort.takeIf { it > 0 } ?: currentLoadedPort
            if (checkPort > 0 && pingLocalServer(checkPort, 800)) {
                return@execute
            }
            isRecoveringService = true
            try {
                mainHandler.post {
                    startTavernServiceSafely()
                }
                var recoveredPort = 0
                for (attempt in 1..60) {
                    val p = TavernService.activePort
                    if (p > 0 && pingLocalServer(p, 600)) {
                        recoveredPort = p
                        break
                    }
                    Thread.sleep(250)
                }
                if (recoveredPort > 0) {
                    val portChanged = (currentLoadedPort != 0 && recoveredPort != currentLoadedPort)
                    currentLoadedPort = recoveredPort
                    mainHandler.post {
                        if (portChanged) {
                            val prevPath = try { Uri.parse(webView.url ?: "").path ?: "/m" } catch (_: Exception) { "/m" }
                            val targetPath = if (prevPath == "/" || prevPath.startsWith("/m") || prevPath.startsWith("/reader")) prevPath else "/m"
                            webView.loadUrl("http://127.0.0.1:$recoveredPort$targetPath")
                        }
                        Toast.makeText(
                            this@MainActivity,
                            "✨ 本地酒馆引擎已自动重连",
                            Toast.LENGTH_SHORT
                        ).show()
                    }
                }
            } catch (_: InterruptedException) {
            } finally {
                isRecoveringService = false
            }
        }
    }

    private fun startTavernServiceAndLoad() {
        val savedRemote = getSavedRemoteHostUrl()
        if (savedRemote.isNotBlank() && normalizeCompanionUrl(savedRemote) != null) {
            splashLabel.text = "正在连接电脑端 AGY-Tavern…"
            pollExecutor.execute {
                val reachable = pingUrlReachable(savedRemote, 1500)
                if (reachable) {
                    activeRemoteUrl = savedRemote
                    mainHandler.post {
                        hasInitialLoaded = true
                        webView.loadUrl(savedRemote)
                    }
                    return@execute
                }
                mainHandler.post {
                    splashLabel.text = "电脑伴侣暂未在线，正在启动手机本机引擎…"
                    Toast.makeText(
                        this@MainActivity,
                        "电脑伴侣未在线，已自动切换为手机本机模式",
                        Toast.LENGTH_LONG
                    ).show()
                    startLocalTavernServiceAndLoad()
                }
            }
            return
        }
        startLocalTavernServiceAndLoad()
    }

    private fun startLocalTavernServiceAndLoad() {
        activeRemoteUrl = ""
        startTavernServiceSafely()

        pollExecutor.execute {
            var loadedUrl: String? = null
            var loadedPort = 0
            var fatalErr: String? = null
            for (attempt in 1..160) {
                val err = TavernService.lastError
                if (err != null) {
                    fatalErr = err
                    break
                }
                val port = TavernService.activePort
                if (port > 0 && pingLocalServer(port, 500)) {
                    loadedPort = port
                    loadedUrl = "http://127.0.0.1:$port/m"
                    break
                }
                Thread.sleep(250)
            }
            mainHandler.post {
                if (loadedUrl != null) {
                    currentLoadedPort = loadedPort
                    hasInitialLoaded = true
                    webView.loadUrl(loadedUrl)
                } else if (fatalErr != null) {
                    splashLabel.text = "引擎启动失败：$fatalErr"
                    Toast.makeText(this, "启动失败：$fatalErr", Toast.LENGTH_LONG).show()
                } else {
                    splashLabel.text = "本地 Python 引擎启动超时，请重启应用"
                    Toast.makeText(this, "本地 Python 引擎启动超时，请重启应用", Toast.LENGTH_LONG).show()
                }
            }
        }
    }


    private inner class AndroidBridge {
        @JavascriptInterface
        fun setFullscreenLandscape(enabled: Boolean) {
            mainHandler.post {
                applyFullscreenLandscape(enabled)
            }
        }

        @JavascriptInterface
        fun getRemoteHostUrl(): String {
            return activeRemoteUrl.ifBlank { getSavedRemoteHostUrl() }
        }

        @JavascriptInterface
        fun setRemoteHostUrl(url: String): Boolean {
            val normalized = normalizeCompanionUrl(url) ?: return false
            saveRemoteHostUrl(normalized)
            activeRemoteUrl = normalized
            mainHandler.post {
                Toast.makeText(
                    this@MainActivity,
                    "🚀 正在连接电脑端：$normalized",
                    Toast.LENGTH_SHORT
                ).show()
                webView.loadUrl(normalized)
            }
            return true
        }

        @JavascriptInterface
        fun switchToLocalMode(): Boolean {
            saveRemoteHostUrl("")
            activeRemoteUrl = ""
            mainHandler.post {
                val p = TavernService.activePort.takeIf { it > 0 } ?: currentLoadedPort
                if (p > 0) {
                    Toast.makeText(this@MainActivity, "📱 已切回手机本机引擎", Toast.LENGTH_SHORT).show()
                    webView.loadUrl("http://127.0.0.1:$p/")
                } else {
                    splashContainer.visibility = FrameLayout.VISIBLE
                    splashLabel.text = "正在启动手机本机引擎…"
                    startLocalTavernServiceAndLoad()
                }
            }
            return true
        }

        @JavascriptInterface
        fun saveBase64File(filename: String, mimeType: String, base64Data: String): Boolean {
            return try {
                val raw = base64Data.trim()
                val payload = if (raw.startsWith("data:", ignoreCase = true)) {
                    val commaIdx = raw.indexOf(',')
                    if (commaIdx >= 0) raw.substring(commaIdx + 1) else raw
                } else {
                    raw
                }
                val bytes = Base64.decode(payload, Base64.DEFAULT)
                val safeName = sanitizeFilename(filename.ifBlank { "AGY-Tavern_export.bin" })
                val savedPath = saveStreamToDownloads(
                    safeName,
                    normalizeMimeType(mimeType),
                    ByteArrayInputStream(bytes)
                )
                mainHandler.post {
                    Toast.makeText(
                        this@MainActivity,
                        "✅ 已保存到 $savedPath",
                        Toast.LENGTH_LONG
                    ).show()
                }
                true
            } catch (e: Exception) {
                mainHandler.post {
                    Toast.makeText(
                        this@MainActivity,
                        "❌ 保存失败：${e.message ?: "存储异常"}",
                        Toast.LENGTH_LONG
                    ).show()
                }
                false
            }
        }
    }

    private fun handleWebViewDownload(
        url: String?,
        contentDisposition: String?,
        mimeType: String?
    ) {
        if (url.isNullOrBlank()) return
        val uri = try {
            Uri.parse(url)
        } catch (_: Exception) {
            return
        }
        val scheme = (uri.scheme ?: "").lowercase(Locale.ROOT)
        val host = (uri.host ?: "").lowercase(Locale.ROOT)

        val remoteHost = try { (Uri.parse(activeRemoteUrl).host ?: "").lowercase(Locale.ROOT) } catch (_: Exception) { "" }
        val isTavernHost = (scheme == "http" && (host == "127.0.0.1" || host == "localhost" || (remoteHost.isNotBlank() && host == remoteHost && isPrivateOrTailscaleHost(host))))

        // a) External https:// (or non-tavern http://) downloads -> hand off to system browser
        if (!isTavernHost) {
            mainHandler.post {
                try {
                    startActivity(Intent(Intent.ACTION_VIEW, uri))
                } catch (_: Exception) {
                    Toast.makeText(
                        this@MainActivity,
                        "无法打开系统浏览器下载该链接",
                        Toast.LENGTH_SHORT
                    ).show()
                }
            }
            return
        }

        // b) Local or paired PC companion exports -> fetch with Proxy.NO_PROXY on background thread
        if (isTavernHost) {
            val reqCookies = try { CookieManager.getInstance().getCookie(url) ?: "" } catch (_: Exception) { "" }
            mainHandler.post {
                Toast.makeText(this@MainActivity, "⏳ 正在保存导出文件…", Toast.LENGTH_SHORT).show()
            }
            downloadExecutor.execute {
                var conn: HttpURLConnection? = null
                try {
                    conn = (URL(url).openConnection(Proxy.NO_PROXY) as HttpURLConnection).apply {
                        instanceFollowRedirects = true
                        connectTimeout = 15_000
                        readTimeout = 120_000
                        requestMethod = "GET"
                        if (reqCookies.isNotBlank()) {
                            setRequestProperty("Cookie", reqCookies)
                        }
                    }
                    val code = conn.responseCode
                    if (code !in 200..299) {
                        throw IllegalStateException("HTTP $code")
                    }
                    val headerDisp = conn.getHeaderField("Content-Disposition")
                    val effectiveDisp = if (!headerDisp.isNullOrBlank()) headerDisp else contentDisposition
                    val headerMime = conn.contentType
                    val effectiveMime = normalizeMimeType(
                        if (!headerMime.isNullOrBlank()) headerMime else mimeType
                    )
                    val fileName = parseDownloadFilename(url, effectiveDisp, effectiveMime)
                    val savedPath = conn.inputStream.use { input ->
                        saveStreamToDownloads(fileName, effectiveMime, input)
                    }
                    mainHandler.post {
                        Toast.makeText(
                            this@MainActivity,
                            "✅ 已保存到 $savedPath",
                            Toast.LENGTH_LONG
                        ).show()
                    }
                } catch (e: Exception) {
                    mainHandler.post {
                        Toast.makeText(
                            this@MainActivity,
                            "❌ 导出失败：${e.message ?: "下载异常"}",
                            Toast.LENGTH_LONG
                        ).show()
                    }
                } finally {
                    conn?.disconnect()
                }
            }
        }
    }

    private fun normalizeMimeType(mimeType: String?): String {
        val raw = (mimeType ?: "").substringBefore(';').trim()
        return if (raw.isEmpty() || raw.equals("unknown", ignoreCase = true)) {
            "application/octet-stream"
        } else {
            raw
        }
    }

    private fun parseDownloadFilename(
        url: String,
        contentDisposition: String?,
        mimeType: String?
    ): String {
        val disp = contentDisposition.orEmpty()
        // Prefer RFC 5987 filename*=UTF-8''... for lossless CJK filenames
        val utf8Regex = Regex("filename\\*\\s*=\\s*(?:UTF-8|utf-8)''([^;\\r\\n]+)")
        utf8Regex.find(disp)?.groupValues?.getOrNull(1)?.let { encoded ->
            try {
                val decoded = URLDecoder.decode(encoded.trim().trim('"', '\''), "UTF-8")
                if (decoded.isNotBlank()) return sanitizeFilename(decoded)
            } catch (_: Exception) {
            }
        }
        val quotedRegex = Regex("filename\\s*=\\s*\"([^\"\\r\\n]+)\"")
        quotedRegex.find(disp)?.groupValues?.getOrNull(1)?.let { name ->
            if (name.isNotBlank()) return sanitizeFilename(name)
        }
        val plainRegex = Regex("filename\\s*=\\s*([^;\\r\\n]+)")
        plainRegex.find(disp)?.groupValues?.getOrNull(1)?.let { name ->
            val cleaned = name.trim().trim('"', '\'')
            if (cleaned.isNotBlank()) return sanitizeFilename(cleaned)
        }
        val guessed = URLUtil.guessFileName(url, contentDisposition, mimeType)
        return sanitizeFilename(guessed.ifBlank { "AGY-Tavern_export.bin" })
    }

    private fun sanitizeFilename(rawName: String): String {
        val base = rawName
            .substringAfterLast('/')
            .substringAfterLast('\\')
            .replace(Regex("[:*?\"<>|\\x00-\\x1F]"), "_")
            .trim()
            .trim('.')
        val safe = if (base.isBlank()) "AGY-Tavern_export.bin" else base
        return if (safe.length > 160) safe.take(160) else safe
    }

    private fun saveStreamToDownloads(
        filename: String,
        mimeType: String,
        input: InputStream
    ): String {
        val safeName = sanitizeFilename(filename)
        val cleanMime = normalizeMimeType(mimeType)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val resolver = contentResolver
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, safeName)
                put(MediaStore.Downloads.MIME_TYPE, cleanMime)
                put(MediaStore.Downloads.RELATIVE_PATH, "${Environment.DIRECTORY_DOWNLOADS}/AGY-Tavern")
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: throw IllegalStateException("无法创建下载文件条目")
            try {
                resolver.openOutputStream(uri)?.use { out ->
                    input.copyTo(out, bufferSize = 64 * 1024)
                    out.flush()
                } ?: throw IllegalStateException("无法打开下载输出流")
                val doneValues = ContentValues().apply {
                    put(MediaStore.Downloads.IS_PENDING, 0)
                }
                resolver.update(uri, doneValues, null, null)
                return "Download/AGY-Tavern/$safeName"
            } catch (e: Exception) {
                try {
                    resolver.delete(uri, null, null)
                } catch (_: Exception) {
                }
                throw e
            }
        } else {
            @Suppress("DEPRECATION")
            val publicRoot = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
            val publicDir = File(publicRoot, "AGY-Tavern")
            val targetDir = if ((publicDir.exists() || publicDir.mkdirs()) && publicDir.canWrite()) {
                publicDir
            } else {
                val appDir = File(
                    getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: filesDir,
                    "AGY-Tavern"
                )
                appDir.mkdirs()
                appDir
            }
            val outFile = pickUniqueFile(targetDir, safeName)
            FileOutputStream(outFile).use { out ->
                input.copyTo(out, bufferSize = 64 * 1024)
                out.flush()
            }
            return if (targetDir == publicDir) {
                "Download/AGY-Tavern/${outFile.name}"
            } else {
                outFile.absolutePath
            }
        }
    }

    private fun pickUniqueFile(dir: File, filename: String): File {
        var candidate = File(dir, filename)
        if (!candidate.exists()) return candidate
        val dot = filename.lastIndexOf('.')
        val stem = if (dot > 0) filename.substring(0, dot) else filename
        val ext = if (dot > 0) filename.substring(dot) else ""
        for (i in 1..999) {
            candidate = File(dir, "${stem}_$i$ext")
            if (!candidate.exists()) return candidate
        }
        return File(dir, "${stem}_${System.currentTimeMillis()}$ext")
    }

    private fun applyFullscreenLandscape(enabled: Boolean) {
        isVnFullscreen = enabled
        requestedOrientation = if (enabled) {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        } else {
            ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        }
        val controller = WindowCompat.getInsetsController(window, window.decorView)
        if (enabled) {
            controller.systemBarsBehavior =
                WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            controller.hide(WindowInsetsCompat.Type.systemBars())
        } else {
            controller.show(WindowInsetsCompat.Type.systemBars())
        }
    }

    override fun onDestroy() {
        pollExecutor.shutdownNow()
        downloadExecutor.shutdownNow()
        webView.destroy()
        super.onDestroy()
    }
}

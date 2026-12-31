package com.agytavern.app

import android.Manifest
import android.animation.AnimatorSet
import android.animation.ObjectAnimator
import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.app.Activity
import android.content.ContentValues
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.Rect
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.MediaStore
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.text.TextUtils
import android.util.Base64
import android.view.ActionMode
import android.view.Gravity
import android.view.Menu
import android.view.MenuItem
import android.view.View
import android.view.WindowManager
import android.view.animation.AccelerateDecelerateInterpolator
import android.view.animation.DecelerateInterpolator
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.core.view.ViewCompat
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
import org.json.JSONArray
import org.json.JSONObject

class MainActivity : AppCompatActivity() {

    private lateinit var rootContainer: FrameLayout
    private lateinit var webView: WebView
    private lateinit var splashContainer: FrameLayout
    private lateinit var splashLogoView: ImageView
    private lateinit var splashProgressTrack: FrameLayout
    private lateinit var splashProgressGlow: View
    private lateinit var splashLabel: TextView
    private var splashPulseAnimator: AnimatorSet? = null
    private var splashGlowAnimator: ObjectAnimator? = null
    private var splashShownAtMs: Long = 0L
    private var isSplashExiting: Boolean = false
    private var pendingModeSwitchSplash: Boolean = false
    private var pendingSplashDismissRunnable: Runnable? = null
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private var lastBackPressAt: Long = 0L
    @Volatile private var isVnFullscreen: Boolean = false
    @Volatile private var isImmersiveStatusBar: Boolean = false
    @Volatile private var currentSystemBarBgColor: Int = 0xFF0E1018.toInt()
    @Volatile private var currentSystemBarIsLight: Boolean = false
    @Volatile private var hasInitialLoaded: Boolean = false
    @Volatile private var isEngineStarted: Boolean = false
    @Volatile private var isRecoveringService: Boolean = false
    @Volatile private var currentLoadedPort: Int = 0
    @Volatile private var activeRemoteUrl: String = ""
    private val pollExecutor = Executors.newSingleThreadExecutor()
    private val downloadExecutor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())
    private var nativeTts: TextToSpeech? = null
    @Volatile private var nativeTtsReady: Boolean = false
    @Volatile private var nativeTtsInitStarted: Boolean = false
    @Volatile private var nativeTtsInitFailed: Boolean = false
    @Volatile private var readerOrientationMode: String = "auto"
    @Volatile private var suppressNativeSelectionMenu: Boolean = false
    @Volatile private var lastCutoutLeftDp: Int = 0
    @Volatile private var lastCutoutRightDp: Int = 0
    @Volatile private var lastSafeTopDp: Int = 0
    private var loginOverlayContainer: LinearLayout? = null
    private var loginWebView: WebView? = null
    private var loginSourceUrl: String = ""
    private var loginInitialUrl: String = ""

    private fun isCurrentlyLandscape(): Boolean =
        resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE

    private fun injectAndroidSafeAreaCssVars() {
        if (!::webView.isInitialized) return
        val l = lastCutoutLeftDp
        val r = lastCutoutRightDp
        val t = lastSafeTopDp
        mainHandler.post {
            if (!::webView.isInitialized) return@post
            try {
                webView.evaluateJavascript(
                    "(function(){var s=document.documentElement&&document.documentElement.style;if(!s)return;s.setProperty('--android-cutout-left','${l}px');s.setProperty('--android-cutout-right','${r}px');s.setProperty('--android-safe-top','${t}px');s.setProperty('--reader-safe-top','0px');s.setProperty('--reader-safe-bottom','0px');})();",
                    null
                )
            } catch (_: Exception) {
            }
        }
    }

    private fun syncSystemBarVisibility() {
        try {
            val targetView = if (::rootContainer.isInitialized) rootContainer else window.decorView
            val controller = WindowCompat.getInsetsController(window, targetView)
            controller.isAppearanceLightStatusBars = currentSystemBarIsLight
            controller.isAppearanceLightNavigationBars = currentSystemBarIsLight
            if (isVnFullscreen) {
                controller.systemBarsBehavior =
                    WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                controller.hide(WindowInsetsCompat.Type.systemBars())
            } else if (isCurrentlyLandscape() || isImmersiveStatusBar) {
                controller.systemBarsBehavior =
                    WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                controller.hide(WindowInsetsCompat.Type.statusBars())
                controller.show(WindowInsetsCompat.Type.navigationBars())
            } else {
                controller.show(WindowInsetsCompat.Type.statusBars())
                controller.show(WindowInsetsCompat.Type.navigationBars())
            }
        } catch (_: Exception) {
        }
    }

    private inner class SuppressingActionModeCallback2(
        private val delegate: ActionMode.Callback
    ) : ActionMode.Callback2() {
        override fun onCreateActionMode(mode: ActionMode?, menu: Menu?): Boolean {
            delegate.onCreateActionMode(mode, menu)
            menu?.clear()
            return true
        }

        override fun onPrepareActionMode(mode: ActionMode?, menu: Menu?): Boolean {
            delegate.onPrepareActionMode(mode, menu)
            menu?.clear()
            return true
        }

        override fun onActionItemClicked(mode: ActionMode?, item: MenuItem?): Boolean {
            return delegate.onActionItemClicked(mode, item)
        }

        override fun onDestroyActionMode(mode: ActionMode?) {
            delegate.onDestroyActionMode(mode)
        }

        override fun onGetContentRect(mode: ActionMode?, view: View?, outRect: Rect?) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && delegate is ActionMode.Callback2) {
                delegate.onGetContentRect(mode, view, outRect)
            } else {
                super.onGetContentRect(mode, view, outRect)
            }
        }
    }

    private fun wrapSuppressingActionModeCallback(delegate: ActionMode.Callback): ActionMode.Callback {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            return SuppressingActionModeCallback2(delegate)
        }
        return object : ActionMode.Callback {
            override fun onCreateActionMode(mode: ActionMode?, menu: Menu?): Boolean {
                delegate.onCreateActionMode(mode, menu)
                menu?.clear()
                return true
            }

            override fun onPrepareActionMode(mode: ActionMode?, menu: Menu?): Boolean {
                delegate.onPrepareActionMode(mode, menu)
                menu?.clear()
                return true
            }

            override fun onActionItemClicked(mode: ActionMode?, item: MenuItem?): Boolean {
                return delegate.onActionItemClicked(mode, item)
            }

            override fun onDestroyActionMode(mode: ActionMode?) {
                delegate.onDestroyActionMode(mode)
            }
        }
    }

    override fun onActionModeStarted(mode: ActionMode?) {
        super.onActionModeStarted(mode)
        if (suppressNativeSelectionMenu) {
            try {
                mode?.menu?.clear()
            } catch (_: Exception) {
            }
        }
    }

    companion object {
        private const val MIN_SPLASH_DISPLAY_MS = 650L
        private const val SPLASH_EXIT_DURATION_MS = 280L
        private const val SYSTEM_SPLASH_EXIT_DURATION_MS = 220L
    }

    private fun dp(value: Float): Int =
        (value * resources.displayMetrics.density + 0.5f).toInt()

    private fun companionPrefs() = getSharedPreferences("agy_tavern_companion", MODE_PRIVATE)

    private fun readerPrefsStore() = getSharedPreferences("agy_tavern_reader_prefs", MODE_PRIVATE)

    private fun isAllowedSharedPrefKey(key: String): Boolean {
        val k = key.trim()
        return k.isNotEmpty() && k.length <= 64 &&
            (k.startsWith("agy_reader_") || k.startsWith("agy_tavern_") || k.startsWith("agy_m_"))
    }

    @Suppress("DEPRECATION")
    private fun currentAppBuildStamp(): String {
        return try {
            val pi = packageManager.getPackageInfo(packageName, 0)
            val code = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) pi.longVersionCode else pi.versionCode.toLong()
            "${pi.versionName}|$code|${pi.lastUpdateTime}"
        } catch (_: Exception) {
            ""
        }
    }

    /** Overlay-install guard: version/lastUpdateTime changed -> drop stale WebView HTTP cache once. */
    private fun clearWebCacheIfAppUpdated(wv: WebView) {
        val stamp = currentAppBuildStamp()
        if (stamp.isEmpty()) return
        val prefs = companionPrefs()
        if (prefs.getString("web_cache_build_stamp", "") == stamp) return
        try {
            wv.clearCache(true)
        } catch (_: Exception) {
        }
        prefs.edit().putString("web_cache_build_stamp", stamp).apply()
    }

    private fun resetNativeTts() {
        try {
            nativeTts?.stop()
            nativeTts?.shutdown()
        } catch (_: Exception) {
        }
        nativeTts = null
        nativeTtsReady = false
        nativeTtsInitFailed = false
        nativeTtsInitStarted = false
        ensureNativeTtsInitialized()
    }

    private fun ensureNativeTtsInitialized() {
        if (nativeTtsInitStarted) return
        nativeTtsInitStarted = true
        nativeTtsInitFailed = false
        try {
            nativeTts = TextToSpeech(applicationContext) { status ->
                if (status == TextToSpeech.SUCCESS) {
                    try {
                        nativeTts?.language = Locale.SIMPLIFIED_CHINESE
                    } catch (_: Exception) {
                    }
                    nativeTts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                        override fun onStart(utteranceId: String?) {
                            dispatchNativeTtsEvent("start", utteranceId ?: "", "")
                        }

                        override fun onDone(utteranceId: String?) {
                            dispatchNativeTtsEvent("done", utteranceId ?: "", "")
                        }

                        @Deprecated("Deprecated in Java")
                        override fun onError(utteranceId: String?) {
                            dispatchNativeTtsEvent("error", utteranceId ?: "", "原生朗读引擎报错")
                        }

                        override fun onError(utteranceId: String?, errorCode: Int) {
                            dispatchNativeTtsEvent("error", utteranceId ?: "", "原生朗读错误码 $errorCode")
                        }
                    })
                    nativeTtsReady = true
                    dispatchNativeTtsEvent("ready", "", "")
                } else {
                    nativeTtsReady = false
                    nativeTtsInitFailed = true
                    dispatchNativeTtsEvent("init_failed", "", "系统未安装或未启用文字转语音引擎（错误码 $status）")
                }
            }
        } catch (_: Throwable) {
            nativeTtsReady = false
            nativeTtsInitFailed = true
        }
    }

    private fun applyReaderOrientation(mode: String) {
        val m = mode.trim().lowercase(Locale.ROOT)
        readerOrientationMode = if (m == "portrait" || m == "landscape") m else "auto"
        if (isVnFullscreen) return
        requestedOrientation = when (readerOrientationMode) {
            "portrait" -> ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
            "landscape" -> ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
            else -> ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        }
        applySystemBarStyle(currentSystemBarBgColor, currentSystemBarIsLight)
        syncSystemBarVisibility()
        if (::rootContainer.isInitialized) {
            ViewCompat.requestApplyInsets(rootContainer)
        }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        applySystemBarStyle(currentSystemBarBgColor, currentSystemBarIsLight)
        syncSystemBarVisibility()
        if (::rootContainer.isInitialized) {
            ViewCompat.requestApplyInsets(rootContainer)
        }
    }

    private fun dispatchNativeTtsEvent(event: String, utteranceId: String, errorMsg: String) {
        mainHandler.post {
            if (!::webView.isInitialized) return@post
            try {
                val payload = JSONObject()
                    .put("event", event)
                    .put("id", utteranceId)
                    .put("error", errorMsg)
                    .toString()
                webView.evaluateJavascript(
                    "if(typeof window.__agyNativeTtsEvent==='function'){window.__agyNativeTtsEvent($payload);}",
                    null
                )
            } catch (_: Exception) {
            }
        }
    }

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

    private val notificationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { _ ->
        // Graceful silent degradation when user denies POST_NOTIFICATIONS.
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        try {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
            if (granted) return
            val prefs = companionPrefs()
            if (prefs.getBoolean("asked_post_notifications", false)) return
            prefs.edit().putBoolean("asked_post_notifications", true).apply()
            notificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        } catch (_: Throwable) {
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
        val splashScreen = installSplashScreen()
        splashScreen.setOnExitAnimationListener { splashScreenView ->
            try {
                splashScreenView.view.animate()
                    .alpha(0f)
                    .setDuration(SYSTEM_SPLASH_EXIT_DURATION_MS)
                    .setInterpolator(DecelerateInterpolator())
                    .withEndAction {
                        try {
                            splashScreenView.remove()
                        } catch (_: Exception) {
                        }
                    }
                    .start()
            } catch (_: Exception) {
                try {
                    splashScreenView.remove()
                } catch (_: Exception) {
                }
            }
        }
        super.onCreate(savedInstanceState)
        AndroidLegadoBridge.init(applicationContext)
        ensureNativeTtsInitialized()
        WindowCompat.setDecorFitsSystemWindows(window, false)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.attributes = window.attributes.apply {
                layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
            }
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            window.attributes = window.attributes.apply {
                layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
            }
        }

        val root = FrameLayout(this).apply {
            setBackgroundColor(currentSystemBarBgColor)
        }
        rootContainer = root

        webView = object : WebView(this) {
            override fun startActionMode(callback: ActionMode.Callback?): ActionMode? {
                if (suppressNativeSelectionMenu && callback != null) {
                    return super.startActionMode(wrapSuppressingActionModeCallback(callback))
                }
                return super.startActionMode(callback)
            }

            override fun startActionMode(callback: ActionMode.Callback?, type: Int): ActionMode? {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && suppressNativeSelectionMenu && callback != null) {
                    return super.startActionMode(wrapSuppressingActionModeCallback(callback), type)
                }
                return super.startActionMode(callback, type)
            }
        }.apply {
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
            clearWebCacheIfAppUpdated(this)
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
                    flushCookiesSafely()
                    if (url.isNullOrBlank() || url == "about:blank") return
                    val path = try { Uri.parse(url).path ?: "" } catch (_: Exception) { "" }
                    if (!path.startsWith("/m")) {
                        suppressNativeSelectionMenu = false
                    }
                    injectAndroidSafeAreaCssVars()
                    scheduleSplashExitIfNeeded()
                }

                override fun onReceivedError(
                    view: WebView?,
                    request: WebResourceRequest?,
                    error: WebResourceError?
                ) {
                    super.onReceivedError(view, request, error)
                    if (request?.isForMainFrame != true) return
                    val desc = error?.description?.toString()?.takeIf { it.isNotBlank() } ?: "页面连接失败"
                    val failedUrl = request.url?.toString().orEmpty()
                    mainHandler.post {
                        if (splashContainer.visibility == View.VISIBLE) {
                            showSplashError("页面加载失败：$desc\n请检查本机引擎或电脑端地址后重启应用")
                        } else {
                            Toast.makeText(
                                this@MainActivity,
                                "页面加载失败（$desc）：$failedUrl",
                                Toast.LENGTH_LONG
                            ).show()
                        }
                    }
                }

                override fun onReceivedHttpError(
                    view: WebView?,
                    request: WebResourceRequest?,
                    errorResponse: WebResourceResponse?
                ) {
                    super.onReceivedHttpError(view, request, errorResponse)
                    if (request?.isForMainFrame != true) return
                    val status = errorResponse?.statusCode ?: return
                    if (status < 400) return
                    val reason = errorResponse.reasonPhrase?.takeIf { it.isNotBlank() } ?: "HTTP 错误"
                    mainHandler.post {
                        if (splashContainer.visibility == View.VISIBLE) {
                            showSplashError("服务返回异常（HTTP $status $reason）\n请稍后重试或切换连接模式")
                        } else {
                            Toast.makeText(
                                this@MainActivity,
                                "页面服务异常：HTTP $status $reason",
                                Toast.LENGTH_LONG
                            ).show()
                        }
                    }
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

        splashContainer = buildSplashOverlay()
        splashShownAtMs = SystemClock.elapsedRealtime()
        startSplashAnimations()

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
        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val density = resources.displayMetrics.density.coerceAtLeast(1f)
            val cutout = insets.displayCutout
            val cutoutInsets = insets.getInsets(WindowInsetsCompat.Type.displayCutout())
            val cutoutLeftPx = maxOf(cutout?.safeInsetLeft ?: 0, cutoutInsets.left)
            val cutoutRightPx = maxOf(cutout?.safeInsetRight ?: 0, cutoutInsets.right)
            val cutoutTopPx = maxOf(cutout?.safeInsetTop ?: 0, cutoutInsets.top)
            val cutoutLeftDp = (cutoutLeftPx / density + 0.5f).toInt()
            val cutoutRightDp = (cutoutRightPx / density + 0.5f).toInt()
            val landscape = isCurrentlyLandscape()
            if (isVnFullscreen) {
                view.setPadding(0, 0, 0, 0)
                lastSafeTopDp = 0
            } else {
                val status = insets.getInsets(WindowInsetsCompat.Type.statusBars())
                val statusAlways = insets.getInsetsIgnoringVisibility(WindowInsetsCompat.Type.statusBars())
                val nav = insets.getInsets(WindowInsetsCompat.Type.navigationBars())
                val ime = insets.getInsets(WindowInsetsCompat.Type.ime())
                val topPad = when {
                    landscape -> 0
                    isImmersiveStatusBar -> cutoutTopPx
                    else -> maxOf(status.top, statusAlways.top, cutoutTopPx)
                }
                val bottomPad = maxOf(nav.bottom, ime.bottom)
                view.setPadding(0, topPad, 0, bottomPad)
                lastSafeTopDp = 0
            }
            lastCutoutLeftDp = cutoutLeftDp
            lastCutoutRightDp = cutoutRightDp
            injectAndroidSafeAreaCssVars()
            WindowInsetsCompat.CONSUMED
        }
        applySystemBarStyle(currentSystemBarBgColor, currentSystemBarIsLight)
        syncSystemBarVisibility()

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (loginOverlayContainer != null) {
                    if (loginWebView?.canGoBack() == true) {
                        loginWebView?.goBack()
                    } else {
                        closeSourceLoginOverlay(cancelled = true)
                    }
                    return
                }
                if (isVnFullscreen) {
                    webView.evaluateJavascript(
                        "if(typeof vnToggleFullscreen==='function') vnToggleFullscreen(false);",
                        null
                    )
                    applyFullscreenLandscape(false)
                    return
                }
                if (splashContainer.visibility == View.VISIBLE) {
                    handleDoubleBackExit()
                    return
                }
                webView.evaluateJavascript(
                    "(function(){try{return typeof window.__agyHandleBack==='function'?Boolean(window.__agyHandleBack()):false;}catch(e){return false;}})()"
                ) { rawResult ->
                    val handled = rawResult?.trim()?.trim('"')?.equals("true", ignoreCase = true) == true
                    if (handled) return@evaluateJavascript
                    val curPath = try {
                        Uri.parse(webView.url ?: "").path ?: ""
                    } catch (_: Exception) {
                        ""
                    }
                    val isMinimalMode = curPath == "/m" || curPath.startsWith("/m/") ||
                        curPath == "/reader" || curPath.startsWith("/reader/")
                    if (!isMinimalMode && webView.canGoBack()) {
                        webView.goBack()
                        return@evaluateJavascript
                    }
                    handleDoubleBackExit()
                }
            }
        })

        requestNotificationPermissionIfNeeded()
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

    private fun buildSplashOverlay(): FrameLayout {
        val container = FrameLayout(this).apply {
            setBackgroundColor(0xFF0E1018.toInt())
            isClickable = true
            isFocusable = true
        }

        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            clipChildren = false
            clipToPadding = false
        }

        splashLogoView = ImageView(this).apply {
            setImageResource(R.drawable.ic_splash_logo)
            scaleType = ImageView.ScaleType.FIT_CENTER
            contentDescription = "AGY-Tavern"
        }
        column.addView(
            splashLogoView,
            LinearLayout.LayoutParams(dp(96f), dp(96f))
        )

        val brandTitle = TextView(this).apply {
            text = "AGY-Tavern"
            setTextColor(0xFFEEF1FF.toInt())
            textSize = 22f
            typeface = Typeface.DEFAULT_BOLD
            letterSpacing = 0.08f
            gravity = Gravity.CENTER
        }
        column.addView(
            brandTitle,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = dp(10f)
            }
        )

        val trackWidthPx = dp(152f)
        val trackHeightPx = dp(3f)
        val glowWidthPx = dp(64f)

        splashProgressTrack = FrameLayout(this).apply {
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(99f).toFloat()
                setColor(0xFF1E243B.toInt())
            }
            clipChildren = true
            clipToOutline = true
        }

        splashProgressGlow = View(this).apply {
            background = GradientDrawable(
                GradientDrawable.Orientation.LEFT_RIGHT,
                intArrayOf(
                    0x008B7CFF,
                    0xFF8B7CFF.toInt(),
                    0xFFCFD8FF.toInt(),
                    0x008B7CFF
                )
            ).apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(99f).toFloat()
            }
            translationX = -glowWidthPx.toFloat()
        }
        splashProgressTrack.addView(
            splashProgressGlow,
            FrameLayout.LayoutParams(glowWidthPx, trackHeightPx, Gravity.START or Gravity.CENTER_VERTICAL)
        )
        column.addView(
            splashProgressTrack,
            LinearLayout.LayoutParams(trackWidthPx, trackHeightPx).apply {
                topMargin = dp(20f)
            }
        )

        val isFirstLaunchAfterInstall = try {
            companionPrefs().getString("web_cache_build_stamp", "").isNullOrEmpty()
        } catch (_: Throwable) {
            false
        }
        splashLabel = TextView(this).apply {
            text = if (isFirstLaunchAfterInstall) {
                "首次安装正在初始化本地引擎（约 5~10 秒，后续秒开）..."
            } else {
                "AGY-Tavern 正在唤醒本地 Python 引擎..."
            }
            setTextColor(0xFFCFD8FF.toInt())
            textSize = 13.5f
            gravity = Gravity.CENTER_HORIZONTAL
            setLineSpacing(dp(3f).toFloat(), 1f)
            setPadding(dp(32f), 0, dp(32f), 0)
        }
        column.addView(
            splashLabel,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = dp(16f)
            }
        )

        container.addView(
            column,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.CENTER
            )
        )
        return container
    }

    private fun startSplashAnimations() {
        stopSplashAnimations()
        val pulseX = ObjectAnimator.ofFloat(splashLogoView, View.SCALE_X, 0.96f, 1.03f).apply {
            duration = 1450L
            repeatCount = ValueAnimator.INFINITE
            repeatMode = ValueAnimator.REVERSE
            interpolator = AccelerateDecelerateInterpolator()
        }
        val pulseY = ObjectAnimator.ofFloat(splashLogoView, View.SCALE_Y, 0.96f, 1.03f).apply {
            duration = 1450L
            repeatCount = ValueAnimator.INFINITE
            repeatMode = ValueAnimator.REVERSE
            interpolator = AccelerateDecelerateInterpolator()
        }
        val pulseAlpha = ObjectAnimator.ofFloat(splashLogoView, View.ALPHA, 0.84f, 1f).apply {
            duration = 1450L
            repeatCount = ValueAnimator.INFINITE
            repeatMode = ValueAnimator.REVERSE
            interpolator = AccelerateDecelerateInterpolator()
        }
        splashPulseAnimator = AnimatorSet().apply {
            playTogether(pulseX, pulseY, pulseAlpha)
            start()
        }

        val glowWidth = dp(64f).toFloat()
        val trackWidth = dp(152f).toFloat()
        splashProgressGlow.translationX = -glowWidth
        splashGlowAnimator = ObjectAnimator.ofFloat(
            splashProgressGlow,
            View.TRANSLATION_X,
            -glowWidth,
            trackWidth
        ).apply {
            duration = 1350L
            repeatCount = ValueAnimator.INFINITE
            repeatMode = ValueAnimator.RESTART
            interpolator = AccelerateDecelerateInterpolator()
            start()
        }
    }

    private fun stopSplashAnimations() {
        splashPulseAnimator?.cancel()
        splashPulseAnimator = null
        splashGlowAnimator?.cancel()
        splashGlowAnimator = null
        if (::splashLogoView.isInitialized) {
            splashLogoView.scaleX = 1f
            splashLogoView.scaleY = 1f
            splashLogoView.alpha = 1f
        }
    }

    private fun showSplashOverlay(statusText: String) {
        pendingSplashDismissRunnable?.let { mainHandler.removeCallbacks(it) }
        pendingSplashDismissRunnable = null
        splashContainer.animate().cancel()
        splashContainer.alpha = 1f
        splashContainer.scaleX = 1f
        splashContainer.scaleY = 1f
        splashContainer.visibility = View.VISIBLE
        splashProgressTrack.visibility = View.VISIBLE
        splashLabel.setTextColor(0xFFCFD8FF.toInt())
        splashLabel.text = statusText
        splashShownAtMs = SystemClock.elapsedRealtime()
        isSplashExiting = false
        pendingModeSwitchSplash = true
        startSplashAnimations()
    }

    private fun showSplashError(message: String) {
        pendingSplashDismissRunnable?.let { mainHandler.removeCallbacks(it) }
        pendingSplashDismissRunnable = null
        stopSplashAnimations()
        splashProgressTrack.visibility = View.INVISIBLE
        splashLabel.setTextColor(0xFFFFB4B4.toInt())
        splashLabel.text = message
        pendingModeSwitchSplash = false
    }

    private fun scheduleSplashExitIfNeeded() {
        if (isFinishing || isDestroyed) return
        val shouldDismiss = !hasInitialLoaded || pendingModeSwitchSplash
        if (!shouldDismiss) return
        hasInitialLoaded = true
        pendingModeSwitchSplash = false
        if (splashContainer.visibility != View.VISIBLE || isSplashExiting) return

        val elapsed = SystemClock.elapsedRealtime() - splashShownAtMs
        val delayMs = (MIN_SPLASH_DISPLAY_MS - elapsed).coerceAtLeast(0L)
        pendingSplashDismissRunnable?.let { mainHandler.removeCallbacks(it) }
        val exitTask = Runnable {
            pendingSplashDismissRunnable = null
            performSplashExit()
        }
        pendingSplashDismissRunnable = exitTask
        if (delayMs == 0L) {
            exitTask.run()
        } else {
            mainHandler.postDelayed(exitTask, delayMs)
        }
    }

    private fun performSplashExit() {
        if (isFinishing || isDestroyed) return
        if (splashContainer.visibility != View.VISIBLE || isSplashExiting) return
        isSplashExiting = true
        splashContainer.animate().cancel()
        splashContainer.animate()
            .alpha(0f)
            .scaleX(1.03f)
            .scaleY(1.03f)
            .setDuration(SPLASH_EXIT_DURATION_MS)
            .setInterpolator(DecelerateInterpolator())
            .withEndAction {
                stopSplashAnimations()
                splashContainer.visibility = View.GONE
                splashContainer.alpha = 1f
                splashContainer.scaleX = 1f
                splashContainer.scaleY = 1f
                isSplashExiting = false
            }
            .start()
    }

    override fun onPause() {
        flushCookiesSafely()
        super.onPause()
    }

    override fun onStop() {
        flushCookiesSafely()
        super.onStop()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) {
            applySystemBarStyle(currentSystemBarBgColor, currentSystemBarIsLight)
            syncSystemBarVisibility()
            if (::rootContainer.isInitialized) {
                ViewCompat.requestApplyInsets(rootContainer)
            }
        }
    }

    override fun onResume() {
        super.onResume()
        applySystemBarStyle(currentSystemBarBgColor, currentSystemBarIsLight)
        syncSystemBarVisibility()
        if (hasInitialLoaded && !pendingModeSwitchSplash && splashContainer.visibility == View.VISIBLE && !isSplashExiting) {
            stopSplashAnimations()
            splashContainer.visibility = View.GONE
            splashContainer.alpha = 1f
            splashContainer.scaleX = 1f
            splashContainer.scaleY = 1f
        }
        if (!isEngineStarted || isRecoveringService) return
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
                        isEngineStarted = true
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
                    isEngineStarted = true
                    webView.loadUrl(loadedUrl)
                } else if (fatalErr != null) {
                    showSplashError("引擎启动失败：$fatalErr")
                    Toast.makeText(this, "启动失败：$fatalErr", Toast.LENGTH_LONG).show()
                } else {
                    showSplashError("本地 Python 引擎启动超时，请重启应用")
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
        fun setScreenOrientation(mode: String): Boolean {
            mainHandler.post { applyReaderOrientation(mode) }
            return true
        }

        @JavascriptInterface
        fun getScreenOrientation(): String = readerOrientationMode

        @JavascriptInterface
        fun getNativeTtsStatus(): String {
            if (!nativeTtsInitStarted) {
                mainHandler.post { ensureNativeTtsInitialized() }
                return "initializing"
            }
            return when {
                nativeTtsReady && nativeTts != null -> "ready"
                nativeTtsInitFailed -> "failed"
                else -> "initializing"
            }
        }

        @JavascriptInterface
        fun retryNativeTts(): Boolean {
            mainHandler.post { resetNativeTts() }
            return true
        }

        @JavascriptInterface
        fun setSystemBarStyle(bgHex: String, isLightBg: Boolean) {
            val parsed = try {
                Color.parseColor(bgHex.trim())
            } catch (_: Exception) {
                return
            }
            mainHandler.post {
                applySystemBarStyle(parsed, isLightBg)
            }
        }

        @JavascriptInterface
        fun setImmersiveStatusBar(hidden: Boolean) {
            mainHandler.post {
                applyImmersiveStatusBar(hidden)
            }
        }

        @JavascriptInterface
        fun setSuppressNativeSelectionMenu(enabled: Boolean): Boolean {
            suppressNativeSelectionMenu = enabled
            return true
        }

        @JavascriptInterface
        fun getSharedPref(key: String): String {
            if (!isAllowedSharedPrefKey(key)) return ""
            return try {
                readerPrefsStore().getString(key.trim(), "") ?: ""
            } catch (_: Exception) {
                ""
            }
        }

        @JavascriptInterface
        fun setSharedPref(key: String, value: String): Boolean {
            if (!isAllowedSharedPrefKey(key)) return false
            return try {
                readerPrefsStore().edit().putString(key.trim(), value).apply()
                true
            } catch (_: Exception) {
                false
            }
        }

        @JavascriptInterface
        fun isNativeTtsAvailable(): Boolean {
            if (!nativeTtsInitStarted) {
                mainHandler.post { ensureNativeTtsInitialized() }
            }
            return nativeTtsReady && nativeTts != null
        }

        @JavascriptInterface
        fun getNativeTtsVoices(): String {
            val out = JSONObject()
            val arr = JSONArray()
            val tts = nativeTts
            if (!nativeTtsReady || tts == null) {
                out.put("ok", false).put("ready", false).put("engine", "").put("voices", arr)
                return out.toString()
            }
            try {
                val enginePkg = try { tts.defaultEngine ?: "" } catch (_: Exception) { "" }
                val rawVoices = try { tts.voices?.toList() ?: emptyList() } catch (_: Exception) { emptyList() }
                val sorted = rawVoices.sortedWith(
                    compareBy<android.speech.tts.Voice>(
                        { v ->
                            val loc = v.locale?.toLanguageTag()?.lowercase(Locale.ROOT) ?: ""
                            when {
                                loc.startsWith("zh-cn") || loc.startsWith("zh_cn") || loc == "zh" -> 0
                                loc.startsWith("zh") -> 1
                                else -> 5
                            }
                        },
                        { v -> if (v.isNetworkConnectionRequired) 1 else 0 },
                        { v -> -v.quality },
                        { v -> v.name ?: "" }
                    )
                )
                for (v in sorted.take(120)) {
                    val locTag = v.locale?.toLanguageTag() ?: ""
                    val dispLoc = try { v.locale?.getDisplayName(Locale.SIMPLIFIED_CHINESE) ?: locTag } catch (_: Exception) { locTag }
                    val item = JSONObject()
                        .put("name", v.name ?: "")
                        .put("locale", locTag)
                        .put("displayLocale", dispLoc)
                        .put("quality", v.quality)
                        .put("latency", v.latency)
                        .put("networkRequired", v.isNetworkConnectionRequired)
                    arr.put(item)
                }
                out.put("ok", true).put("ready", true).put("engine", enginePkg).put("voices", arr)
            } catch (e: Exception) {
                out.put("ok", false).put("ready", nativeTtsReady).put("error", e.message ?: "failed").put("voices", arr)
            }
            return out.toString()
        }

        @JavascriptInterface
        fun speakNativeTts(text: String, voiceName: String, rate: Float, utteranceId: String): Boolean {
            val tts = nativeTts
            if (!nativeTtsReady || tts == null) return false
            val clean = text.trim()
            if (clean.isEmpty()) return false
            return try {
                val clampedRate = rate.coerceIn(0.5f, 2.5f)
                tts.setSpeechRate(clampedRate)
                if (voiceName.isNotBlank()) {
                    val matched = tts.voices?.firstOrNull { it.name == voiceName }
                    if (matched != null) {
                        tts.voice = matched
                    }
                }
                val params = Bundle().apply {
                    putString(TextToSpeech.Engine.KEY_PARAM_UTTERANCE_ID, utteranceId)
                }
                val res = tts.speak(clean, TextToSpeech.QUEUE_FLUSH, params, utteranceId)
                res == TextToSpeech.SUCCESS
            } catch (_: Exception) {
                false
            }
        }

        @JavascriptInterface
        fun stopNativeTts(): Boolean {
            return try {
                nativeTts?.stop()
                true
            } catch (_: Exception) {
                false
            }
        }

        @JavascriptInterface
        fun openSystemTtsSettings(): Boolean {
            return try {
                mainHandler.post {
                    try {
                        val intent = Intent("com.android.settings.TTS_SETTINGS").apply {
                            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        }
                        startActivity(intent)
                    } catch (_: Exception) {
                        Toast.makeText(
                            this@MainActivity,
                            "请在系统设置中搜索「文字转语音」选择离线语音引擎（如 MultiTTS / SherpaTTS）",
                            Toast.LENGTH_LONG
                        ).show()
                    }
                }
                true
            } catch (_: Exception) {
                false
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
                    webView.loadUrl("http://127.0.0.1:$p/m")
                } else {
                    showSplashOverlay("正在启动手机本机引擎…")
                    startLocalTavernServiceAndLoad()
                }
            }
            return true
        }

        @JavascriptInterface
        fun supportsNativeCookieLogin(): Boolean = true

        @JavascriptInterface
        fun openSourceLoginWebView(
            loginUrl: String,
            sourceUrl: String,
            sourceName: String,
            customUserAgent: String
        ): Boolean {
            val cleanTarget = loginUrl.trim()
            if (!cleanTarget.startsWith("http://", ignoreCase = true) &&
                !cleanTarget.startsWith("https://", ignoreCase = true)
            ) {
                return false
            }
            mainHandler.post {
                showSourceLoginOverlay(
                    cleanTarget,
                    sourceUrl.trim(),
                    sourceName.trim(),
                    customUserAgent.trim()
                )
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

    private fun handleDoubleBackExit() {
        val now = System.currentTimeMillis()
        if (now - lastBackPressAt < 2000L) {
            finish()
        } else {
            lastBackPressAt = now
            Toast.makeText(this@MainActivity, "再按一次返回键退出 AGY-Tavern", Toast.LENGTH_SHORT).show()
        }
    }

    private fun flushCookiesSafely() {
        try {
            CookieManager.getInstance().flush()
        } catch (_: Exception) {
        }
    }

    @Suppress("DEPRECATION")
    private fun applySystemBarStyle(bgColor: Int, isLightBg: Boolean) {
        currentSystemBarBgColor = bgColor
        currentSystemBarIsLight = isLightBg
        try {
            window.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS)
            window.setBackgroundDrawable(ColorDrawable(bgColor))
            window.decorView.setBackgroundColor(bgColor)
            window.statusBarColor = Color.TRANSPARENT
            window.navigationBarColor = Color.TRANSPARENT
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                window.isStatusBarContrastEnforced = false
                window.isNavigationBarContrastEnforced = false
            }
        } catch (_: Exception) {
        }
        if (::rootContainer.isInitialized) {
            rootContainer.setBackgroundColor(bgColor)
        }
        if (::webView.isInitialized) {
            webView.setBackgroundColor(bgColor)
        }
        try {
            val targetView = if (::rootContainer.isInitialized) rootContainer else window.decorView
            val controller = WindowCompat.getInsetsController(window, targetView)
            controller.isAppearanceLightStatusBars = isLightBg
            controller.isAppearanceLightNavigationBars = isLightBg
        } catch (_: Exception) {
        }
    }

    @Suppress("DEPRECATION")
    private fun applyImmersiveStatusBar(hidden: Boolean) {
        isImmersiveStatusBar = hidden
        if (isVnFullscreen) return
        try {
            window.setBackgroundDrawable(ColorDrawable(currentSystemBarBgColor))
            window.statusBarColor = Color.TRANSPARENT
            window.navigationBarColor = Color.TRANSPARENT
            if (::rootContainer.isInitialized) {
                rootContainer.setBackgroundColor(currentSystemBarBgColor)
            }
            syncSystemBarVisibility()
            if (::rootContainer.isInitialized) {
                ViewCompat.requestApplyInsets(rootContainer)
            }
        } catch (_: Exception) {
        }
    }

    @Suppress("DEPRECATION")
    private fun applyFullscreenLandscape(enabled: Boolean) {
        isVnFullscreen = enabled
        requestedOrientation = if (enabled) {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        } else {
            when (readerOrientationMode) {
                "portrait" -> ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
                "landscape" -> ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                else -> ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
            }
        }
        val targetView = if (::rootContainer.isInitialized) rootContainer else window.decorView
        val controller = WindowCompat.getInsetsController(window, targetView)
        if (enabled) {
            if (::rootContainer.isInitialized) rootContainer.setPadding(0, 0, 0, 0)
            controller.systemBarsBehavior =
                WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            controller.hide(WindowInsetsCompat.Type.systemBars())
        } else {
            controller.show(WindowInsetsCompat.Type.navigationBars())
            applyImmersiveStatusBar(isImmersiveStatusBar)
        }
        if (::rootContainer.isInitialized) {
            ViewCompat.requestApplyInsets(rootContainer)
        }
    }

    private fun cleanOriginUrlForCookie(raw: String): String {
        val base = raw.trim().substringBefore('#').trim()
        if (base.isEmpty()) return ""
        if (base.startsWith("http://", ignoreCase = true) || base.startsWith("https://", ignoreCase = true)) {
            return base
        }
        val hostPart = base.substringBefore('/')
        return if (hostPart.contains('.') && !hostPart.contains(' ')) "https://$base" else ""
    }

    private fun collectMergedCookiesForUrls(urls: List<String>): String {
        val merged = LinkedHashMap<String, String>()
        try {
            val cm = CookieManager.getInstance()
            cm.flush()
            val visited = LinkedHashSet<String>()
            for (raw in urls) {
                val u = cleanOriginUrlForCookie(raw)
                if (u.isEmpty() || !visited.add(u)) continue
                val cookieStr = cm.getCookie(u) ?: continue
                for (part in cookieStr.split(';')) {
                    val trimmed = part.trim()
                    val eq = trimmed.indexOf('=')
                    if (eq > 0) {
                        val k = trimmed.substring(0, eq).trim()
                        val v = trimmed.substring(eq + 1).trim()
                        if (k.isNotEmpty()) {
                            merged[k] = v
                        }
                    }
                }
            }
        } catch (_: Exception) {
        }
        return merged.entries.joinToString("; ") { "${it.key}=${it.value}" }
    }

    private fun dispatchLoginCookieResult(
        ok: Boolean,
        cancelled: Boolean,
        sourceUrl: String,
        currentUrl: String,
        cookie: String,
        error: String = ""
    ) {
        mainHandler.post {
            if (!::webView.isInitialized) return@post
            try {
                val payload = JSONObject()
                    .put("ok", ok)
                    .put("cancelled", cancelled)
                    .put("source_url", sourceUrl)
                    .put("url", currentUrl)
                    .put("cookie", cookie)
                    .put("error", error)
                    .toString()
                webView.evaluateJavascript(
                    "if(typeof window.__agyNativeLoginCookieResult==='function'){window.__agyNativeLoginCookieResult($payload);}",
                    null
                )
            } catch (_: Exception) {
            }
        }
    }

    private fun closeSourceLoginOverlay(cancelled: Boolean) {
        val srcUrl = loginSourceUrl
        val curUrl = loginWebView?.url ?: loginInitialUrl
        try {
            loginWebView?.apply {
                stopLoading()
                loadUrl("about:blank")
                clearHistory()
                removeAllViews()
                destroy()
            }
        } catch (_: Throwable) {
        }
        loginWebView = null
        loginOverlayContainer?.let { container ->
            try {
                if (::rootContainer.isInitialized) {
                    rootContainer.removeView(container)
                }
            } catch (_: Exception) {
            }
        }
        loginOverlayContainer = null
        loginSourceUrl = ""
        loginInitialUrl = ""
        if (cancelled && srcUrl.isNotEmpty()) {
            dispatchLoginCookieResult(
                ok = false,
                cancelled = true,
                sourceUrl = srcUrl,
                currentUrl = curUrl,
                cookie = ""
            )
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun showSourceLoginOverlay(
        loginUrl: String,
        sourceUrl: String,
        sourceName: String,
        customUserAgent: String
    ) {
        if (!::rootContainer.isInitialized) return
        if (loginOverlayContainer != null) {
            closeSourceLoginOverlay(cancelled = false)
        }
        loginSourceUrl = sourceUrl
        loginInitialUrl = loginUrl

        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(0xFF10131C.toInt())
            isClickable = true
            isFocusable = true
        }

        val topBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(0xFF171B28.toInt())
            val padL = maxOf(dp(10f), dp(lastCutoutLeftDp.toFloat()))
            val padR = maxOf(dp(10f), dp(lastCutoutRightDp.toFloat()))
            setPadding(padL, dp(6f), padR, dp(6f))
        }

        val closeBtn = TextView(this).apply {
            text = "✕ 关闭"
            setTextColor(0xFFE2E6F3.toInt())
            textSize = 13f
            setPadding(dp(8f), dp(6f), dp(10f), dp(6f))
            setOnClickListener { closeSourceLoginOverlay(cancelled = true) }
        }

        val titleCol = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(4f), 0, dp(6f), 0)
        }
        val titleView = TextView(this).apply {
            text = sourceName.ifBlank { "书源登录" }
            setTextColor(Color.WHITE)
            textSize = 13.5f
            setTypeface(null, Typeface.BOLD)
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }
        val urlView = TextView(this).apply {
            text = loginUrl
            setTextColor(0xFF9AA3BA.toInt())
            textSize = 11f
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.MIDDLE
        }
        titleCol.addView(titleView)
        titleCol.addView(urlView)

        val refreshBtn = TextView(this).apply {
            text = "↻"
            setTextColor(0xFFE2E6F3.toInt())
            textSize = 16f
            setPadding(dp(8f), dp(4f), dp(8f), dp(4f))
            setOnClickListener { loginWebView?.reload() }
        }

        val extractBg = GradientDrawable().apply {
            setColor(0xFF7B61FF.toInt())
            cornerRadius = dp(18f).toFloat()
        }
        val extractBtn = TextView(this).apply {
            text = "✓ 提取并返回"
            setTextColor(Color.WHITE)
            textSize = 12.5f
            setTypeface(null, Typeface.BOLD)
            background = extractBg
            setPadding(dp(12f), dp(7f), dp(12f), dp(7f))
            setOnClickListener {
                val curUrl = loginWebView?.url?.takeIf { it.isNotBlank() } ?: loginUrl
                val mergedCookie = collectMergedCookiesForUrls(listOf(loginUrl, sourceUrl, curUrl))
                closeSourceLoginOverlay(cancelled = false)
                dispatchLoginCookieResult(
                    ok = true,
                    cancelled = false,
                    sourceUrl = sourceUrl,
                    currentUrl = curUrl,
                    cookie = mergedCookie
                )
            }
        }

        topBar.addView(closeBtn)
        topBar.addView(
            titleCol,
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        )
        topBar.addView(refreshBtn)
        topBar.addView(
            extractBtn,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { leftMargin = dp(4f) }
        )

        val progressBar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            progress = 15
            visibility = View.VISIBLE
        }

        val divider = View(this).apply {
            setBackgroundColor(0xFF282E42.toInt())
        }

        val cm = CookieManager.getInstance()
        cm.setAcceptCookie(true)
        val wv = WebView(this).apply {
            setBackgroundColor(Color.WHITE)
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                databaseEnabled = true
                useWideViewPort = true
                loadWithOverviewMode = true
                setSupportZoom(true)
                builtInZoomControls = true
                displayZoomControls = false
                setSupportMultipleWindows(false)
                javaScriptCanOpenWindowsAutomatically = false
                mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
                userAgentString = customUserAgent.ifBlank {
                    "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
                }
            }
            cm.setAcceptThirdPartyCookies(this, true)
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(
                    view: WebView?,
                    request: WebResourceRequest?
                ): Boolean {
                    val uri = request?.url ?: return false
                    val scheme = (uri.scheme ?: "").lowercase(Locale.ROOT)
                    if (scheme == "http" || scheme == "https") {
                        return false
                    }
                    // Block non-http schemes (intent://, tel:, app deep links) inside login WebView
                    return true
                }

                override fun onPageStarted(view: WebView?, url: String?, favicon: android.graphics.Bitmap?) {
                    super.onPageStarted(view, url, favicon)
                    if (!url.isNullOrBlank()) {
                        urlView.text = url
                    }
                    progressBar.visibility = View.VISIBLE
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    super.onPageFinished(view, url)
                    if (!url.isNullOrBlank()) {
                        urlView.text = url
                    }
                    flushCookiesSafely()
                    progressBar.visibility = View.GONE
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onProgressChanged(view: WebView?, newProgress: Int) {
                    progressBar.progress = newProgress.coerceIn(0, 100)
                    progressBar.visibility = if (newProgress >= 100) View.GONE else View.VISIBLE
                }
            }
        }

        container.addView(
            topBar,
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        )
        container.addView(
            progressBar,
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(2.5f))
        )
        container.addView(
            divider,
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 1)
        )
        container.addView(
            wv,
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f)
        )

        loginWebView = wv
        loginOverlayContainer = container
        rootContainer.addView(
            container,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )
        wv.loadUrl(loginUrl)
    }

    override fun onDestroy() {
        closeSourceLoginOverlay(cancelled = false)
        pendingSplashDismissRunnable?.let { mainHandler.removeCallbacks(it) }
        pendingSplashDismissRunnable = null
        stopSplashAnimations()
        if (::splashContainer.isInitialized) {
            splashContainer.animate().cancel()
        }
        try {
            nativeTts?.stop()
            nativeTts?.shutdown()
        } catch (_: Exception) {
        }
        nativeTts = null
        nativeTtsReady = false
        pollExecutor.shutdownNow()
        downloadExecutor.shutdownNow()
        webView.destroy()
        super.onDestroy()
    }
}

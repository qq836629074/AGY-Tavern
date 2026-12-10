package com.agytavern.app

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.content.pm.ActivityInfo
import android.webkit.JavascriptInterface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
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
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URL
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private lateinit var splashContainer: FrameLayout
    private lateinit var splashLabel: TextView
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private var lastBackPressAt: Long = 0L
    @Volatile private var isVnFullscreen: Boolean = false
    private val pollExecutor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())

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
                    val host = uri.host ?: ""
                    if (host == "127.0.0.1" || host == "localhost") {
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

    private fun startTavernServiceAndLoad() {
        val svcIntent = Intent(this, TavernService::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            ContextCompat.startForegroundService(this, svcIntent)
        } else {
            startService(svcIntent)
        }

        pollExecutor.execute {
            var loadedUrl: String? = null
            var fatalErr: String? = null
            for (attempt in 1..160) {
                val err = TavernService.lastError
                if (err != null) {
                    fatalErr = err
                    break
                }
                val port = TavernService.activePort
                if (port > 0) {
                    try {
                        val conn = URL("http://127.0.0.1:$port/api/ping")
                            .openConnection(Proxy.NO_PROXY) as HttpURLConnection
                        conn.connectTimeout = 500
                        conn.readTimeout = 500
                        if (conn.responseCode == 200) {
                            loadedUrl = "http://127.0.0.1:$port/"
                            conn.disconnect()
                            break
                        }
                        conn.disconnect()
                    } catch (_: Exception) {
                    }
                }
                Thread.sleep(250)
            }
            mainHandler.post {
                if (loadedUrl != null) {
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
        webView.destroy()
        super.onDestroy()
    }
}

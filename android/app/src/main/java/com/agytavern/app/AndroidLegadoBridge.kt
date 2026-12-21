package com.agytavern.app

import android.annotation.SuppressLint
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import org.json.JSONArray
import org.json.JSONObject
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import java.util.regex.Pattern

/**
 * Native Android offscreen WebView bridge for Python (Chaquopy):
 * 1) fetchPageJson(): headless offscreen WebView for Legado webView=true sources & anti-bot challenges.
 * 2) evalJsJson(): sandboxed offline V8 JS evaluation for Legado @js:/<js> rules when quickjs/node is absent.
 */
object AndroidLegadoBridge {

    @Volatile
    private var appContext: Context? = null

    private val mainHandler = Handler(Looper.getMainLooper())
    private val jsLock = Any()
    @Volatile
    private var jsWebView: WebView? = null
    @Volatile
    private var jsWebViewReady: Boolean = false

    @JvmStatic
    fun init(context: Context) {
        appContext = context.applicationContext
    }

    @JvmStatic
    fun isReady(): Boolean = appContext != null

    @JvmStatic
    @SuppressLint("SetJavaScriptEnabled")
    fun evalJsJson(wrappedExpression: String, timeoutSec: Double = 4.0): String {
        val ctx = appContext ?: return JSONObject().put("ok", false).put("error", "Android context not initialized").toString()
        val timeoutMs = ((timeoutSec.coerceIn(0.8, 12.0)) * 1000.0).toLong()

        synchronized(jsLock) {
            val resultRef = AtomicReference<String?>(null)
            val errRef = AtomicReference<String?>(null)
            val latch = CountDownLatch(1)

            mainHandler.post {
                try {
                    var wv = jsWebView
                    if (wv == null) {
                        wv = WebView(ctx).apply {
                            settings.javaScriptEnabled = true
                            settings.domStorageEnabled = false
                            settings.allowFileAccess = false
                            settings.allowContentAccess = false
                            settings.blockNetworkLoads = true
                            settings.cacheMode = WebSettings.LOAD_NO_CACHE
                        }
                        wv.loadDataWithBaseURL("about:blank", "<!doctype html><html><body></body></html>", "text/html", "utf-8", null)
                        jsWebView = wv
                        jsWebViewReady = true
                    }
                    wv.evaluateJavascript(wrappedExpression) { raw ->
                        resultRef.set(raw)
                        latch.countDown()
                    }
                } catch (e: Throwable) {
                    errRef.set(e.message ?: e.javaClass.simpleName)
                    latch.countDown()
                }
            }

            val completed = try {
                latch.await(timeoutMs, TimeUnit.MILLISECONDS)
            } catch (_: InterruptedException) {
                false
            }
            if (!completed) {
                return JSONObject().put("ok", false).put("error", "Android WebView JS timed out").toString()
            }
            errRef.get()?.let { err ->
                return JSONObject().put("ok", false).put("error", err).toString()
            }
            val raw = resultRef.get()
            if (raw == null || raw == "null" || raw == "undefined") {
                return JSONObject().put("ok", true).put("raw", "").toString()
            }
            return JSONObject().put("ok", true).put("raw", raw).toString()
        }
    }

    @JvmStatic
    @SuppressLint("SetJavaScriptEnabled")
    fun fetchPageJson(
        url: String,
        headersJson: String = "{}",
        webJs: String = "",
        sourceRegex: String = "",
        timeoutSec: Double = 12.0
    ): String {
        val ctx = appContext ?: return JSONObject()
            .put("url", url)
            .put("html", "")
            .put("cookies", JSONObject())
            .put("matched_urls", JSONArray())
            .put("error", "Android context not initialized")
            .toString()

        val timeoutMs = ((timeoutSec.coerceIn(3.0, 28.0)) * 1000.0).toLong()
        val extraHeaders = mutableMapOf<String, String>()
        var customUa = ""
        try {
            val obj = JSONObject(headersJson.ifBlank { "{}" })
            val keys = obj.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                val v = obj.optString(k, "")
                if (k.equals("User-Agent", ignoreCase = true)) {
                    customUa = v
                } else if (v.isNotEmpty()) {
                    extraHeaders[k] = v
                }
            }
        } catch (_: Exception) {
        }

        val regexPattern: Pattern? = try {
            if (sourceRegex.isNotBlank()) Pattern.compile(sourceRegex) else null
        } catch (_: Exception) {
            null
        }

        val matchedUrls = Collections.synchronizedList(mutableListOf<String>())
        val finalUrlRef = AtomicReference(url)
        val htmlRef = AtomicReference("")
        val finished = AtomicBoolean(false)
        val latch = CountDownLatch(1)
        val webViewHolder = AtomicReference<WebView?>(null)

        fun decodeJsStringResult(raw: String?): String {
            if (raw.isNullOrEmpty() || raw == "null" || raw == "undefined") return ""
            return try {
                JSONArray("[$raw]").optString(0, "")
            } catch (_: Exception) {
                raw.trim('"')
            }
        }

        mainHandler.post {
            try {
                val cm = CookieManager.getInstance()
                cm.setAcceptCookie(true)
                val wv = WebView(ctx).apply {
                    settings.javaScriptEnabled = true
                    settings.domStorageEnabled = true
                    settings.databaseEnabled = true
                    settings.loadsImagesAutomatically = false
                    settings.blockNetworkImage = true
                    settings.mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
                    settings.cacheMode = WebSettings.LOAD_DEFAULT
                    if (customUa.isNotBlank()) {
                        settings.userAgentString = customUa
                    } else {
                        settings.userAgentString =
                            "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
                    }
                }
                cm.setAcceptThirdPartyCookies(wv, true)
                webViewHolder.set(wv)

                val captureHtml = Runnable {
                    if (!finished.compareAndSet(false, true)) return@Runnable
                    try {
                        val curUrl = wv.url ?: url
                        finalUrlRef.set(curUrl)
                        val extract = {
                            wv.evaluateJavascript("document.documentElement ? document.documentElement.outerHTML : ''") { rawHtml ->
                                htmlRef.set(decodeJsStringResult(rawHtml))
                                latch.countDown()
                            }
                        }
                        if (webJs.isNotBlank()) {
                            wv.evaluateJavascript("(function(){try{$webJs}catch(e){return ''}})()") { _ ->
                                mainHandler.postDelayed({ extract() }, 180L)
                            }
                        } else {
                            extract()
                        }
                    } catch (_: Throwable) {
                        latch.countDown()
                    }
                }

                wv.webViewClient = object : WebViewClient() {
                    override fun shouldInterceptRequest(
                        view: WebView?,
                        request: WebResourceRequest?
                    ): WebResourceResponse? {
                        val reqUrl = request?.url?.toString() ?: ""
                        if (reqUrl.isNotEmpty() && regexPattern != null) {
                            try {
                                if (regexPattern.matcher(reqUrl).find() && matchedUrls.size < 64) {
                                    matchedUrls.add(reqUrl)
                                }
                            } catch (_: Exception) {
                            }
                        }
                        return super.shouldInterceptRequest(view, request)
                    }

                    override fun onPageFinished(view: WebView?, loadedUrl: String?) {
                        super.onPageFinished(view, loadedUrl)
                        if (!loadedUrl.isNullOrBlank()) finalUrlRef.set(loadedUrl)
                        mainHandler.postDelayed(captureHtml, 380L)
                    }
                }

                if (extraHeaders.isNotEmpty()) {
                    wv.loadUrl(url, extraHeaders)
                } else {
                    wv.loadUrl(url)
                }
            } catch (_: Throwable) {
                latch.countDown()
            }
        }

        try {
            latch.await(timeoutMs, TimeUnit.MILLISECONDS)
        } catch (_: InterruptedException) {
        }

        val finalUrl = finalUrlRef.get() ?: url
        val cookieObj = JSONObject()
        try {
            val rawCookie = CookieManager.getInstance().getCookie(finalUrl)
                ?: CookieManager.getInstance().getCookie(url)
                ?: ""
            if (rawCookie.isNotBlank()) {
                for (part in rawCookie.split(";")) {
                    val idx = part.indexOf('=')
                    if (idx > 0) {
                        val k = part.substring(0, idx).trim()
                        val v = part.substring(idx + 1).trim()
                        if (k.isNotEmpty()) cookieObj.put(k, v)
                    }
                }
            }
        } catch (_: Exception) {
        }

        mainHandler.post {
            try {
                webViewHolder.get()?.apply {
                    stopLoading()
                    loadUrl("about:blank")
                    clearHistory()
                    removeAllViews()
                    destroy()
                }
            } catch (_: Throwable) {
            }
        }

        val matchedArr = JSONArray()
        synchronized(matchedUrls) {
            for (u in matchedUrls) matchedArr.put(u)
        }

        return JSONObject()
            .put("url", finalUrl)
            .put("html", htmlRef.get() ?: "")
            .put("cookies", cookieObj)
            .put("matched_urls", matchedArr)
            .toString()
    }
}

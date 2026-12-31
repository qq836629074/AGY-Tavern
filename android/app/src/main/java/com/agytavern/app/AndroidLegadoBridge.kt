package com.agytavern.app

import android.annotation.SuppressLint
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import java.util.regex.Pattern
import javax.crypto.Cipher
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.SecretKeySpec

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
    private val bridgeJsLock = Any()
    @Volatile
    private var jsWebView: WebView? = null
    @Volatile
    private var bridgeJsWebView: WebView? = null
    private val jsWebViewReady = AtomicBoolean(false)
    private val bridgeJsWebViewReady = AtomicBoolean(false)

    private class NativeJsCryptoAndBridge {
        @JavascriptInterface
        fun hash(algo: String, text: String): String {
            return try {
                val md = MessageDigest.getInstance(algo)
                val digest = md.digest(text.toByteArray(StandardCharsets.UTF_8))
                val sb = StringBuilder(digest.size * 2)
                for (b in digest) {
                    sb.append(String.format("%02x", b.toInt() and 0xff))
                }
                sb.toString()
            } catch (_: Throwable) {
                ""
            }
        }

        private fun normalizeAesKey(raw: ByteArray): ByteArray {
            val targetLen = when {
                raw.size <= 16 -> 16
                raw.size <= 24 -> 24
                else -> 32
            }
            if (raw.size == targetLen) return raw
            val out = ByteArray(targetLen)
            System.arraycopy(raw, 0, out, 0, minOf(raw.size, targetLen))
            return out
        }

        private fun resolveCipherSpec(transformation: String): Pair<String, Boolean> {
            val tr = transformation.ifBlank { "AES/ECB/PKCS5Padding" }.trim()
            val upper = tr.uppercase()
            val mode = when {
                upper.contains("CBC") -> "CBC"
                upper.contains("CFB") -> "CFB"
                upper.contains("OFB") -> "OFB"
                upper.contains("CTR") -> "CTR"
                else -> "ECB"
            }
            val pad = if (upper.contains("NOPADDING")) "NoPadding" else "PKCS5Padding"
            return Pair("AES/$mode/$pad", mode != "ECB")
        }

        private fun decodeBytes(data: String, encoding: String): ByteArray {
            return when (encoding.lowercase()) {
                "base64" -> android.util.Base64.decode(data, android.util.Base64.DEFAULT)
                "hex" -> {
                    val clean = data.replace(Regex("\\s+"), "")
                    val out = ByteArray(clean.length / 2)
                    for (i in out.indices) {
                        out[i] = clean.substring(i * 2, i * 2 + 2).toInt(16).toByte()
                    }
                    out
                }
                else -> data.toByteArray(StandardCharsets.UTF_8)
            }
        }

        @JavascriptInterface
        fun aesDecrypt(data: String, key: String, transformation: String, iv: String, inputEnc: String): String {
            return try {
                val raw = decodeBytes(data, inputEnc.ifBlank { "base64" })
                val keyBytes = normalizeAesKey(key.toByteArray(StandardCharsets.UTF_8))
                val (spec, needsIv) = resolveCipherSpec(transformation)
                val cipher = Cipher.getInstance(spec)
                val keySpec = SecretKeySpec(keyBytes, "AES")
                if (needsIv) {
                    val rawIv = iv.toByteArray(StandardCharsets.UTF_8)
                    val ivBytes = ByteArray(16)
                    System.arraycopy(rawIv, 0, ivBytes, 0, minOf(rawIv.size, 16))
                    cipher.init(Cipher.DECRYPT_MODE, keySpec, IvParameterSpec(ivBytes))
                } else {
                    cipher.init(Cipher.DECRYPT_MODE, keySpec)
                }
                String(cipher.doFinal(raw), StandardCharsets.UTF_8)
            } catch (_: Throwable) {
                ""
            }
        }

        @JavascriptInterface
        fun aesEncrypt(data: String, key: String, transformation: String, iv: String, outEnc: String): String {
            return try {
                val raw = data.toByteArray(StandardCharsets.UTF_8)
                val keyBytes = normalizeAesKey(key.toByteArray(StandardCharsets.UTF_8))
                val (spec, needsIv) = resolveCipherSpec(transformation)
                val cipher = Cipher.getInstance(spec)
                val keySpec = SecretKeySpec(keyBytes, "AES")
                if (needsIv) {
                    val rawIv = iv.toByteArray(StandardCharsets.UTF_8)
                    val ivBytes = ByteArray(16)
                    System.arraycopy(rawIv, 0, ivBytes, 0, minOf(rawIv.size, 16))
                    cipher.init(Cipher.ENCRYPT_MODE, keySpec, IvParameterSpec(ivBytes))
                } else {
                    cipher.init(Cipher.ENCRYPT_MODE, keySpec)
                }
                val enc = cipher.doFinal(raw)
                if (outEnc.equals("hex", ignoreCase = true)) {
                    val sb = StringBuilder(enc.size * 2)
                    for (b in enc) sb.append(String.format("%02x", b.toInt() and 0xff))
                    sb.toString()
                } else {
                    android.util.Base64.encodeToString(enc, android.util.Base64.NO_WRAP)
                }
            } catch (_: Throwable) {
                ""
            }
        }

        @JavascriptInterface
        fun bridgePost(port: Int, token: String, reqJson: String): String {
            if (port <= 0) return """{"ok":false,"error":"invalid bridge port"}"""
            var conn: HttpURLConnection? = null
            return try {
                val url = URL("http://127.0.0.1:$port/")
                conn = (url.openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 4000
                    readTimeout = 8000
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                    setRequestProperty("X-Bridge-Token", token)
                }
                val bytes = reqJson.toByteArray(StandardCharsets.UTF_8)
                conn.outputStream.use { it.write(bytes) }
                val stream = if (conn.responseCode in 200..299) conn.inputStream else conn.errorStream
                if (stream == null) return """{"ok":false,"error":"empty bridge response"}"""
                BufferedReader(InputStreamReader(stream, StandardCharsets.UTF_8)).use { it.readText() }
            } catch (e: Throwable) {
                JSONObject().put("ok", false).put("error", e.message ?: e.javaClass.simpleName).toString()
            } finally {
                try {
                    conn?.disconnect()
                } catch (_: Throwable) {
                }
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun ensureJsWebView(ctx: Context, forBridge: Boolean): WebView {
        val existing = if (forBridge) bridgeJsWebView else jsWebView
        val readyFlag = if (forBridge) bridgeJsWebViewReady else jsWebViewReady
        if (existing != null && readyFlag.get()) return existing
        val readyLatch = CountDownLatch(1)
        val createdRef = AtomicReference<WebView?>(existing)
        mainHandler.post {
            try {
                val cur = if (forBridge) bridgeJsWebView else jsWebView
                if (cur != null) {
                    createdRef.set(cur)
                    if (readyFlag.get()) {
                        readyLatch.countDown()
                        return@post
                    }
                    cur.webViewClient = object : WebViewClient() {
                        override fun onPageFinished(view: WebView?, url: String?) {
                            super.onPageFinished(view, url)
                            readyFlag.set(true)
                            readyLatch.countDown()
                        }
                    }
                    cur.loadDataWithBaseURL(
                        "https://agy.local/",
                        "<!doctype html><html><body></body></html>",
                        "text/html",
                        "utf-8",
                        null
                    )
                    return@post
                }
                val wv = WebView(ctx).apply {
                    settings.javaScriptEnabled = true
                    settings.domStorageEnabled = false
                    settings.allowFileAccess = false
                    settings.allowContentAccess = false
                    settings.blockNetworkLoads = true
                    settings.cacheMode = WebSettings.LOAD_NO_CACHE
                    addJavascriptInterface(NativeJsCryptoAndBridge(), "AgyNativeBridge")
                    webViewClient = object : WebViewClient() {
                        override fun onPageFinished(view: WebView?, url: String?) {
                            super.onPageFinished(view, url)
                            readyFlag.set(true)
                            readyLatch.countDown()
                        }
                    }
                }
                wv.loadDataWithBaseURL(
                    "https://agy.local/",
                    "<!doctype html><html><body></body></html>",
                    "text/html",
                    "utf-8",
                    null
                )
                if (forBridge) bridgeJsWebView = wv else jsWebView = wv
                createdRef.set(wv)
            } catch (_: Throwable) {
                readyLatch.countDown()
            }
        }
        try {
            readyLatch.await(2500L, TimeUnit.MILLISECONDS)
        } catch (_: InterruptedException) {
        }
        return createdRef.get() ?: (if (forBridge) bridgeJsWebView else jsWebView)
            ?: throw IllegalStateException("Failed to initialize offscreen JS WebView")
    }

    private fun runEvalOnWebView(ctx: Context, wrappedExpression: String, timeoutSec: Double, forBridge: Boolean): String {
        val timeoutMs = ((timeoutSec.coerceIn(0.8, 20.0)) * 1000.0).toLong()
        val lock = if (forBridge) bridgeJsLock else jsLock
        synchronized(lock) {
            val wv = try {
                ensureJsWebView(ctx, forBridge)
            } catch (e: Throwable) {
                return JSONObject().put("ok", false).put("error", e.message ?: "JS WebView init failed").toString()
            }
            val resultRef = AtomicReference<String?>(null)
            val errRef = AtomicReference<String?>(null)
            val latch = CountDownLatch(1)

            mainHandler.post {
                try {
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
    fun init(context: Context) {
        appContext = context.applicationContext
    }

    @JvmStatic
    fun isReady(): Boolean = appContext != null

    @JvmStatic
    @SuppressLint("SetJavaScriptEnabled")
    fun evalJsJson(wrappedExpression: String, timeoutSec: Double = 4.0): String {
        val ctx = appContext ?: return JSONObject().put("ok", false).put("error", "Android context not initialized").toString()
        return runEvalOnWebView(ctx, wrappedExpression, timeoutSec, forBridge = false)
    }

    @JvmStatic
    @SuppressLint("SetJavaScriptEnabled")
    fun evalJsWithBridgeJson(
        wrappedExpression: String,
        bridgePort: Int,
        bridgeToken: String,
        timeoutSec: Double = 10.0
    ): String {
        val ctx = appContext ?: return JSONObject().put("ok", false).put("error", "Android context not initialized").toString()
        return runEvalOnWebView(ctx, wrappedExpression, timeoutSec, forBridge = true)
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

    /**
     * Restore missing default built-in assets (characters/lorebooks/personas/presets/scenarios)
     * from APK assets without overwriting any existing user files.
     */
    @JvmStatic
    fun restoreDefaultBuiltins(writableDirPath: String): String {
        val ctx = appContext ?: return "[]"
        val am = ctx.assets
        val rootDir = java.io.File(writableDirPath)
        val restored = JSONArray()
        val folders = listOf("characters", "lorebooks", "personas", "presets", "scenarios")

        fun walk(assetPath: String, relPath: String, dest: java.io.File) {
            val children = try { am.list(assetPath) ?: emptyArray() } catch (_: Exception) { emptyArray() }
            if (children.isEmpty()) {
                if (dest.exists()) return
                try {
                    dest.parentFile?.mkdirs()
                    am.open(assetPath).use { inp ->
                        java.io.FileOutputStream(dest).use { out ->
                            inp.copyTo(out)
                        }
                    }
                    restored.put(relPath.replace('\\', '/'))
                } catch (_: Exception) {
                }
            } else {
                for (child in children) {
                    walk("$assetPath/$child", "$relPath/$child", java.io.File(dest, child))
                }
            }
        }

        for (folder in folders) {
            val rel = "data/$folder"
            walk("agy_tavern/$rel", rel, java.io.File(rootDir, rel))
        }
        return restored.toString()
    }
}

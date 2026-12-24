package app.youdown

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

class MainActivity : AppCompatActivity() {

    private val base = "http://127.0.0.1:${ServerService.PORT}"
    var web: WebView? = null
    private lateinit var splash: View
    private lateinit var status: TextView
    private var ready = false
    private var pendingUrl: String? = null
    private var fileCallback: ValueCallback<Array<Uri>>? = null

    private val pickFile = registerForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        fileCallback?.onReceiveValue(if (uri != null) arrayOf(uri) else null)
        fileCallback = null
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        askPermissions()
        ServerService.start(this)

        val root = FrameLayout(this).apply { setBackgroundColor(Color.parseColor("#0B0A14")) }
        val wv = WebView(this)
        web = wv
        wv.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            mediaPlaybackRequiresUserGesture = false
            setSupportMultipleWindows(false)
            userAgentString = "$userAgentString YouDownApp/${BuildConfigCompat.version(this@MainActivity)}"
        }
        wv.setBackgroundColor(Color.parseColor("#0B0A14"))
        wv.addJavascriptInterface(Bridge(this), "YouDownAndroid")
        wv.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val host = request.url.host ?: return false
                if (host == "127.0.0.1" || host == "localhost") return false
                // everything else (Google sign-in, Drive links, YouTube pages) opens in the real browser
                try { startActivity(Intent(Intent.ACTION_VIEW, request.url)) } catch (_: Exception) { }
                return true
            }
        }
        wv.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
                fileCallback?.onReceiveValue(null)
                fileCallback = callback
                pickFile.launch("*/*")
                return true
            }
        }
        // plain <a download> links (e.g. "Save to this device" in the library)
        wv.setDownloadListener { url, _, contentDisposition, mime, _ ->
            Bridge(this).save(url, "", URLUtil.guessFileName(url, contentDisposition, mime))
        }
        root.addView(wv, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))

        splash = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#0B0A14"))
            addView(ProgressBar(context))
            status = TextView(context).apply {
                text = "Starting YouDown…"
                setTextColor(Color.parseColor("#B4B0CC"))
                textSize = 15f
                setPadding(40, 40, 40, 0)
                gravity = Gravity.CENTER
            }
            addView(status)
        }
        root.addView(splash, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        setContentView(root)

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web?.canGoBack() == true) web?.goBack() else moveTaskToBack(true)
            }
        })

        handleIntent(intent)
        waitForServer()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    /** A link shared from YouTube (or opened with YouDown) goes straight to the Download page. */
    private fun handleIntent(intent: Intent?) {
        val text = when (intent?.action) {
            Intent.ACTION_SEND -> intent.getStringExtra(Intent.EXTRA_TEXT)
            Intent.ACTION_VIEW -> intent.dataString
            else -> null
        } ?: return
        val link = Regex("https?://\\S+").find(text)?.value ?: return
        val target = "$base/?url=${URLEncoder.encode(link, "UTF-8")}#/download"
        if (ready) web?.loadUrl(target) else pendingUrl = target
    }

    private fun waitForServer() {
        Thread {
            val started = System.currentTimeMillis()
            while (true) {
                try {
                    val c = URL("$base/api/ping").openConnection() as HttpURLConnection
                    c.connectTimeout = 1000
                    c.readTimeout = 1000
                    if (c.responseCode == 200) break
                } catch (_: Exception) { }
                ServerService.error?.let { err ->
                    runOnUiThread { status.text = "YouDown could not start:\n$err" }
                    return@Thread
                }
                val secs = (System.currentTimeMillis() - started) / 1000
                if (secs > 4) runOnUiThread { status.text = "Starting YouDown… (first start takes a little longer)" }
                Thread.sleep(300)
            }
            runOnUiThread {
                ready = true
                web?.loadUrl(pendingUrl ?: "$base/")
                pendingUrl = null
                splash.animate().alpha(0f).setDuration(250).withEndAction { splash.visibility = View.GONE }.start()
            }
        }.start()
    }

    private fun askPermissions() {
        val want = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            want += Manifest.permission.POST_NOTIFICATIONS
        }
        if (Build.VERSION.SDK_INT <= 28 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            want += Manifest.permission.WRITE_EXTERNAL_STORAGE
        }
        if (want.isNotEmpty()) ActivityCompat.requestPermissions(this, want.toTypedArray(), 1)
    }
}

object BuildConfigCompat {
    fun version(act: AppCompatActivity): String = try {
        act.packageManager.getPackageInfo(act.packageName, 0).versionName ?: ""
    } catch (_: Exception) { "" }
}

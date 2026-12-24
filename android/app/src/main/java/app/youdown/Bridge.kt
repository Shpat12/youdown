package app.youdown

import android.content.ContentValues
import android.content.Intent
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.webkit.JavascriptInterface
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLDecoder
import java.util.concurrent.Executors

/** window.YouDownAndroid in the web UI: saving files, sharing, opening links outside the app. */
class Bridge(private val act: MainActivity) {

    private val pool = Executors.newSingleThreadExecutor()   // one file at a time, in order

    @JavascriptInterface
    fun platform(): String = "android"

    /** Save a file served by YouDown into Download/YouDown/<folder>. */
    @JavascriptInterface
    fun save(url: String, folder: String, name: String) {
        pool.execute { saveUrl(url, folder, name) }
    }

    @JavascriptInterface
    fun openUrl(url: String) {
        act.runOnUiThread {
            try {
                act.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            } catch (_: Exception) { }
        }
    }

    /** Android share sheet (WhatsApp, Drive, Bluetooth, …) for a downloaded file. */
    @JavascriptInterface
    fun share(url: String, name: String, mime: String) {
        pool.execute {
            try {
                val dir = File(act.cacheDir, "share").apply { mkdirs(); listFiles()?.forEach { it.delete() } }
                val out = File(dir, safe(name))
                open(url).use { (input, _) -> out.outputStream().use { input.copyTo(it) } }
                val uri = FileProvider.getUriForFile(act, "app.youdown.files", out)
                val send = Intent(Intent.ACTION_SEND).apply {
                    type = mime.ifBlank { "application/octet-stream" }
                    putExtra(Intent.EXTRA_STREAM, uri)
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                act.runOnUiThread { act.startActivity(Intent.createChooser(send, "Share $name")) }
            } catch (e: Exception) {
                notifyJs(name, false, e.message ?: "share failed")
            }
        }
    }

    // ------------------------------------------------------------------

    private fun open(url: String): Pair<InputStream, HttpURLConnection> {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 15000
        c.readTimeout = 120000
        if (c.responseCode !in 200..299) throw RuntimeException("HTTP ${c.responseCode}")
        return Pair(c.inputStream, c)
    }

    private inline fun <T> Pair<InputStream, HttpURLConnection>.use(block: (Pair<InputStream, HttpURLConnection>) -> T): T {
        try { return block(this) } finally { first.close(); second.disconnect() }
    }

    private fun nameFrom(c: HttpURLConnection, fallback: String): String {
        val cd = c.getHeaderField("Content-Disposition") ?: return fallback
        Regex("filename\\*=UTF-8''([^;]+)").find(cd)?.let { return URLDecoder.decode(it.groupValues[1], "UTF-8") }
        Regex("filename=\"?([^\";]+)").find(cd)?.let { return it.groupValues[1] }
        return fallback
    }

    private fun safe(s: String) = s.replace(Regex("[\\\\/:*?\"<>|\\u0000-\\u001f]"), "_").trim().ifEmpty { "file" }

    fun saveUrl(url: String, folder: String, nameIn: String) {
        var name = nameIn
        val sub = folder.split('/').filter { it.isNotBlank() }.joinToString("/") { safe(it) }
        val rel = Environment.DIRECTORY_DOWNLOADS + "/YouDown" + (if (sub.isNotEmpty()) "/$sub" else "")
        try {
            open(url).use { (input, conn) ->
                if (name.isBlank()) name = nameFrom(conn, "download")
                name = safe(name)
                val mime = (conn.contentType ?: "application/octet-stream").substringBefore(';')
                if (Build.VERSION.SDK_INT >= 29) {
                    val values = ContentValues().apply {
                        put(MediaStore.Downloads.DISPLAY_NAME, name)
                        put(MediaStore.Downloads.MIME_TYPE, mime)
                        put(MediaStore.Downloads.RELATIVE_PATH, rel)
                        put(MediaStore.Downloads.IS_PENDING, 1)
                    }
                    val resolver = act.contentResolver
                    val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                        ?: throw RuntimeException("storage refused the file")
                    resolver.openOutputStream(uri)!!.use { input.copyTo(it, 256 * 1024) }
                    values.clear()
                    values.put(MediaStore.Downloads.IS_PENDING, 0)
                    resolver.update(uri, values, null, null)
                } else {
                    @Suppress("DEPRECATION")
                    val dir = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS),
                        "YouDown" + (if (sub.isNotEmpty()) "/$sub" else "")).apply { mkdirs() }
                    val out = File(dir, name)
                    out.outputStream().use { input.copyTo(it, 256 * 1024) }
                    MediaScannerConnection.scanFile(act, arrayOf(out.absolutePath), null, null)
                }
            }
            notifyJs(name, true, rel)
        } catch (e: Exception) {
            notifyJs(name.ifBlank { "file" }, false, e.message ?: "error")
        }
    }

    private fun notifyJs(name: String, ok: Boolean, msg: String) {
        act.runOnUiThread {
            act.web?.evaluateJavascript(
                "window.ydAndroidSaved && window.ydAndroidSaved(${JSONObject.quote(name)}, $ok, ${JSONObject.quote(msg)})", null)
        }
    }
}

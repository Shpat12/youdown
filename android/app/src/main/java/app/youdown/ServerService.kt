package app.youdown

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import androidx.core.app.NotificationCompat
import com.chaquo.python.Python
import java.io.File

/** Keeps the YouDown server (Python) running, also when the screen is off. */
class ServerService : Service() {

    companion object {
        const val PORT = 8765
        const val CHANNEL = "youdown"
        const val ACTION_QUIT = "app.youdown.QUIT"
        @Volatile var started = false
        @Volatile var error: String? = null

        fun start(ctx: Context) {
            val i = Intent(ctx, ServerService::class.java)
            if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i) else ctx.startService(i)
        }
    }

    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_QUIT) {
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            android.os.Process.killProcess(android.os.Process.myPid())
            return START_NOT_STICKY
        }
        showNotification()
        if (!started) {
            started = true
            acquireLocks()
            Thread({ startServer() }, "youdown-start").start()
        }
        return START_STICKY
    }

    private fun startServer() {
        try {
            val downloads = File(getExternalFilesDir(null) ?: filesDir, "YouDown").apply { mkdirs() }
            Python.getInstance().getModule("youdown.android_main").callAttr(
                "start", filesDir.absolutePath, downloads.absolutePath, applicationInfo.nativeLibraryDir, PORT)
        } catch (e: Throwable) {
            Log.e("YouDown", "Server failed to start", e)
            error = e.toString()
        }
    }

    private fun acquireLocks() {
        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "YouDown::downloads").apply { setReferenceCounted(false); acquire() }
        val wm = applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
        @Suppress("DEPRECATION")
        wifiLock = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "YouDown::wifi").apply { setReferenceCounted(false); acquire() }
    }

    override fun onDestroy() {
        wakeLock?.release()
        wifiLock?.release()
        super.onDestroy()
    }

    private fun showNotification() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "YouDown running", NotificationManager.IMPORTANCE_LOW))
        }
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), flags)
        val quit = PendingIntent.getService(this, 1, Intent(this, ServerService::class.java).setAction(ACTION_QUIT), flags)
        val n: Notification = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle("YouDown is ready")
            .setContentText("Downloads keep going in the background")
            .setContentIntent(open)
            .setOngoing(true)
            .addAction(0, "Quit", quit)
            .build()
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(1, n)
        }
    }
}

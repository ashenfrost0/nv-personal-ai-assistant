package com.nv.assistant

import android.app.Application
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.provider.Settings
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import com.nv.assistant.ui.MainActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

class NVApp : Application() {
    lateinit var voice: Voice

    override fun onCreate() {
        super.onCreate()
        DebugLog.init(this)
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "N-V connection", NotificationManager.IMPORTANCE_LOW).apply {
            description = "Keeps N-V connected to your laptop"
        })
        voice = Voice(this)
    }

    companion object { const val CHANNEL = "nv_link" }
}

/** Foreground service: owns the persistent connection to N-V Core so laptop commands reach the phone anytime. */
class NVService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    override fun onBind(intent: Intent?): IBinder? = null

    private fun micAllowed() = androidx.core.content.ContextCompat.checkSelfPermission(this,
        android.Manifest.permission.RECORD_AUDIO) == android.content.pm.PackageManager.PERMISSION_GRANTED

    /** Foreground with the microphone type when allowed (needed for always-on "Hey Envy" with the app closed). */
    private fun goForeground(text: String): Boolean {
        val special = if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0
        if (micAllowed() && Build.VERSION.SDK_INT >= 30) {
            try {
                ServiceCompat.startForeground(this, 7, notification(text), special or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
                DebugLog.d("foreground service started (special|microphone)")
                return true
            } catch (e: Exception) {
                // Android only allows starting a microphone service while the app is visible (e.g. not from boot)
                DebugLog.d("mic foreground not allowed: ${e.javaClass.simpleName}: ${e.message}")
            }
        }
        try {
            // Android blocks a background-started mic; tapping this notification opens N-V and turns listening back on
            ServiceCompat.startForeground(this, 7, notification("Tap once to turn \"Hey Envy\" back on"), special)
            DebugLog.d("foreground service started (special only — no background mic)")
        } catch (e: Exception) {
            DebugLog.d("foreground service FAILED: ${e.javaClass.simpleName}: ${e.message}")
        }
        return Build.VERSION.SDK_INT < 30 && micAllowed()
    }

    private fun startEars() {
        val app = application as NVApp
        if (goForeground("Listening for \"Hey Envy\"") && Prefs(this).wake) {
            if (!app.voice.startAlwaysOn()) android.util.Log.w("NV", "mic busy")
        }
    }

    override fun onCreate() {
        super.onCreate()
        startEars()
        val app = application as NVApp
        if (Core.client == null) Core.client = CoreClient(this, PhoneTools(this), app.voice)
        Core.client!!.start()
        scope.launch {
            Core.link.collect { l ->
                val ears = (application as NVApp).voice.alwaysOn
                val text = when (l) {
                    Link.ONLINE -> if (ears) "Listening for \"Hey Envy\"" else "Connected — open N-V once to enable \"Hey Envy\""
                    Link.CONNECTING -> "Connecting to your laptop…"
                    Link.PAIRING -> "Pairing…"
                    Link.OFFLINE -> "Laptop offline — will reconnect"
                }
                getSystemService(NotificationManager::class.java).notify(7, notification(text))
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startEars()   // re-run when the app is opened (after a reboot the mic can only start from the foreground)
        return START_STICKY
    }

    override fun onDestroy() {
        (application as NVApp).voice.stopAlwaysOn()
        Core.client?.stop()
        super.onDestroy()
    }

    private fun notification(text: String): Notification {
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(this, NVApp.CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_nv).setContentTitle("N-V").setContentText(text)
            .setOngoing(true).setContentIntent(open).setPriority(NotificationCompat.PRIORITY_LOW).build()
    }

    companion object {
        fun start(ctx: Context) {
            val i = Intent(ctx, NVService::class.java)
            if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i) else ctx.startService(i)
        }
    }
}

class DebugReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val path = intent.getStringExtra("path") ?: return
        val app = context.applicationContext as NVApp
        kotlin.concurrent.thread { DebugLog.d("debug wav: " + app.voice.engine.debugWav(path)) }
    }
}

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        // after a reboot or an app update (incl. over-the-air from the laptop) bring "Hey Envy" back without opening the app
        val ok = intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED
        if (!ok || !Prefs(context).paired) return
        NVService.start(context)
        // the mic may only start from the foreground: with "Display over other apps" allowed, pop an invisible
        // activity for a moment so listening comes back without the user opening N-V
        if (android.provider.Settings.canDrawOverlays(context)) {
            try {
                context.startActivity(Intent(context, com.nv.assistant.ui.StartActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION))
            } catch (e: Exception) { DebugLog.d("trampoline blocked: ${e.message}") }
        }
    }
}

/** Keeps the last ~30 notifications in memory (never stored, never sent unless N-V is asked to read them). */
class NotifListener : NotificationListenerService() {
    data class Item(val app: String, val title: String, val text: String)

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        if (sbn.packageName == packageName || sbn.isOngoing) return
        val ex = sbn.notification.extras
        val title = ex.getCharSequence(Notification.EXTRA_TITLE)?.toString() ?: return
        val text = ex.getCharSequence(Notification.EXTRA_TEXT)?.toString() ?: ""
        val label = try { packageManager.getApplicationLabel(packageManager.getApplicationInfo(sbn.packageName, 0)).toString() } catch (e: Exception) { sbn.packageName }
        synchronized(recent) { recent.add(Item(label, title, text.take(200))); while (recent.size > 30) recent.removeAt(0) }
    }

    companion object {
        val recent = mutableListOf<Item>()
        fun enabled(ctx: Context): Boolean {
            val flat = Settings.Secure.getString(ctx.contentResolver, "enabled_notification_listeners") ?: return false
            return flat.contains(ComponentName(ctx, NotifListener::class.java).flattenToString())
        }
    }
}

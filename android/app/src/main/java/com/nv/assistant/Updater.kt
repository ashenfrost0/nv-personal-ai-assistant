package com.nv.assistant

import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/**
 * Over-the-air updates from the user's own N-V Core (Wi-Fi, device-token auth). When the laptop has a newer build,
 * download it and show "Update ready — tap to install" (Android always asks the user to confirm installs).
 */
object Updater {
    @Volatile private var checking = false

    fun check(ctx: Context, wsBase: String, prefs: Prefs) {
        if (checking) return
        checking = true
        thread(name = "nv-update") {
            try { run(ctx, wsBase.replaceFirst("ws://", "http://").replaceFirst("wss://", "https://"), prefs) }
            catch (e: Exception) { Log.w("NV", "update check: ${e.message}") }
            finally { checking = false }
        }
    }

    private fun open(url: String, prefs: Prefs) = (URL(url).openConnection() as HttpURLConnection).apply {
        connectTimeout = 5000; readTimeout = 60000
        setRequestProperty("X-NV-Device", prefs.deviceId ?: ""); setRequestProperty("X-NV-Token", prefs.token ?: "")
    }

    private fun run(ctx: Context, http: String, prefs: Prefs) {
        val mine = ctx.packageManager.getPackageInfo(ctx.packageName, 0).let {
            if (Build.VERSION.SDK_INT >= 28) it.longVersionCode else @Suppress("DEPRECATION") it.versionCode.toLong()
        }
        val c = open("$http/phone/app/latest", prefs)
        if (c.responseCode != 200) return
        val latest = JSONObject(c.inputStream.bufferedReader().readText()).optLong("version_code", 0)
        c.disconnect()
        if (latest <= mine) return
        val apk = File(ctx.cacheDir, "updates/nv-$latest.apk").apply { parentFile?.mkdirs() }
        val d = open("$http/phone/app/apk", prefs)
        if (d.responseCode != 200) return
        d.inputStream.use { inp -> apk.outputStream().use { inp.copyTo(it, 1 shl 16) } }
        d.disconnect()
        val uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.files", apk)
        val install = Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        val pi = PendingIntent.getActivity(ctx, 42, install, PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(ctx, NVApp.CHANNEL).setSmallIcon(R.drawable.ic_stat_nv)
            .setContentTitle("N-V update ready").setContentText("Tap to install the new version from your laptop.")
            .setContentIntent(pi).setAutoCancel(true).setPriority(NotificationCompat.PRIORITY_HIGH).build()
        ctx.getSystemService(NotificationManager::class.java).notify(43, n)
        Core.add("nv", "A new version of me is ready — tap the notification to install it.")
    }
}

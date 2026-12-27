package com.nv.assistant

import android.content.Context
import android.util.Log
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/**
 * Downloads the phone-core model files (≈385 MB: wake word, Moonshine speech recognition, Piper voice) from the user's
 * own N-V Core over Wi-Fi — only missing/incomplete files, only for this paired device (token auth).
 */
object ModelSync {
    @Volatile private var running = false

    fun syncInBackground(ctx: Context, wsBase: String, prefs: Prefs) {
        if (running) return
        val http = wsBase.replaceFirst("ws://", "http://").replaceFirst("wss://", "https://")
        running = true
        thread(name = "nv-models") {
            try { sync(ctx, http, prefs) } catch (e: Exception) { Log.w("NV", "model sync: ${e.message}") } finally { running = false }
        }
    }

    private fun open(url: String, prefs: Prefs): HttpURLConnection {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 5000; c.readTimeout = 30000
        c.setRequestProperty("X-NV-Device", prefs.deviceId ?: "")
        c.setRequestProperty("X-NV-Token", prefs.token ?: "")
        return c
    }

    private fun sync(ctx: Context, http: String, prefs: Prefs) {
        val dir = File(ctx.getExternalFilesDir(null), "models")
        val c = open("$http/phone/models/manifest", prefs)
        if (c.responseCode != 200) return
        val files = JSONObject(c.inputStream.bufferedReader().readText()).getJSONArray("files")
        c.disconnect()
        val todo = (0 until files.length()).map { files.getJSONObject(it) }
            .filter { val f = File(dir, it.getString("path")); !f.exists() || f.length() != it.getLong("size") }
        if (todo.isEmpty()) return
        val total = todo.sumOf { it.getLong("size") }
        var done = 0L
        Core.add("nv", "Installing my offline brain from your laptop (${total / 1_048_576} MB). I'll work without the laptop once it's done.")
        for (f in todo) {
            val rel = f.getString("path")
            val out = File(dir, rel)
            out.parentFile?.mkdirs()
            val tmp = File(out.path + ".part")
            val conn = open("$http/phone/models/" + rel.split("/").joinToString("/") { java.net.URLEncoder.encode(it, "UTF-8").replace("+", "%20") }, prefs)
            if (conn.responseCode != 200) { conn.disconnect(); continue }
            conn.inputStream.use { inp -> tmp.outputStream().use { inp.copyTo(it, 1 shl 16) } }
            conn.disconnect()
            tmp.renameTo(out)
            done += f.getLong("size")
        }
        Core.add("nv", "Offline brain installed. I can now hear \"Hey Envy\" and help you even without the laptop.")
    }
}

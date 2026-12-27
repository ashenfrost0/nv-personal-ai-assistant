package com.nv.assistant

import android.content.Context
import android.util.Log
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Small diagnostics file (Android/data/com.nv.assistant/files/debug.log) — readable over USB even when the
 *  phone's vendor ROM hides app logcat output. Kept under 200 KB. */
object DebugLog {
    private var file: File? = null

    fun init(ctx: Context) { file = File(ctx.getExternalFilesDir(null), "debug.log") }

    @Synchronized
    fun d(msg: String) {
        Log.i("NV", msg)
        val f = file ?: return
        try {
            if (f.length() > 200_000) f.writeText("")
            f.appendText("${SimpleDateFormat("HH:mm:ss", Locale.US).format(Date())} $msg\n")
        } catch (_: Exception) { }
    }
}

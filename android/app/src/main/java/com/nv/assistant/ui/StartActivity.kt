package com.nv.assistant.ui

import android.app.Activity
import android.os.Bundle
import com.nv.assistant.DebugLog
import com.nv.assistant.NVService

/** Invisible, instant: lets the "Hey Envy" mic service start from the foreground after a reboot or app update. */
class StartActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        DebugLog.d("start trampoline")
        NVService.start(this)
        window.decorView.postDelayed({ finish(); overridePendingTransition(0, 0) }, 400)
    }
}

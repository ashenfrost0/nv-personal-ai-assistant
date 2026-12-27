package com.nv.assistant

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.os.Build
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * Persistent WebSocket to N-V Core (LAN / Tailscale / USB via adb reverse).
 * pair(code) → per-device token; hello(token) on every connect; ping every 15 s; exponential-backoff reconnect
 * cycling through every known Core address; executes commands with PhoneTools and streams replies to the UI.
 */
class CoreClient(private val ctx: Context, private val tools: PhoneTools, private val voice: Voice?) {
    private val prefs = Prefs(ctx)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val http = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(20, TimeUnit.SECONDS)
        .build()
    @Volatile private var ws: WebSocket? = null
    @Volatile private var online = false
    private var urlIndex = 0
    private var backoff = 1000L
    private var pairCode: String? = null
    private var heartbeat: Job? = null
    private var reconnectJob: Job? = null
    @Volatile var stopped = false

    fun start() {
        stopped = false
        if (!prefs.paired && pairCode == null) {
            Core.setLink(Link.OFFLINE, "Not paired — enter the code from the N-V dashboard")
            return
        }
        connect()
    }

    fun stop() {
        stopped = true
        heartbeat?.cancel(); reconnectJob?.cancel()
        ws?.close(1000, "bye"); ws = null
        Core.setLink(Link.OFFLINE, "Stopped")
    }

    fun pair(code: String, urls: List<String>) {
        if (urls.isNotEmpty()) prefs.urls = urls
        prefs.unpair()
        stopped = false
        backoff = 1000L
        pairCode = code.trim()
        urlIndex = 0
        ws?.cancel(); ws = null
        Core.setLink(Link.PAIRING, "Pairing…")
        connect()
    }

    fun say(text: String) {
        val t = text.trim()
        if (t.isEmpty()) return
        Core.add("you", t)
        if (!send(JSONObject().put("type", "say").put("text", t).put("speak", prefs.speakReplies))) {
            voice?.handleOfflineText(t)          // laptop away → the phone's own brain answers
        } else Core.setState("thinking")
    }

    /** Raw mic audio (16 kHz mono int16 LE) → Core transcribes it with the same engine as the laptop. */
    fun sendAudio(pcm: ByteArray, mode: String = "command", button: Boolean = false): Boolean =
        send(JSONObject().put("type", "audio").put("sr", 16000).put("mode", mode).put("button", button)
            .put("pcm_b64", android.util.Base64.encodeToString(pcm, android.util.Base64.NO_WRAP)))

    fun confirm(approved: Boolean) {
        Core.setPending(null)
        send(JSONObject().put("type", "confirm").put("approved", approved))
    }

    private fun send(o: JSONObject): Boolean = online && ws?.send(o.toString()) == true

    // ------------------------------------------------------------------ connection
    private fun connect() {
        if (stopped) return
        val urls = prefs.urls
        val base = urls[urlIndex % urls.size].trimEnd('/')
        if (pairCode == null) Core.setLink(Link.CONNECTING, "Connecting to $base")
        val req = Request.Builder().url("$base/ws/device").build()
        ws = http.newWebSocket(req, Listener(base))
    }

    private fun scheduleReconnect(reason: String) {
        online = false
        heartbeat?.cancel()
        if (stopped) return
        urlIndex++
        Core.setLink(if (pairCode != null) Link.PAIRING else Link.OFFLINE, "Offline ($reason) — retrying")
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            delay(backoff)
            backoff = (backoff * 2).coerceAtMost(30_000L)
            connect()
        }
    }

    private fun deviceInfo(): JSONObject {
        val bat = battery()
        return JSONObject().put("battery", bat.first).put("charging", bat.second)
            .put("model", "${Build.MANUFACTURER} ${Build.MODEL}").put("android", Build.VERSION.RELEASE)
    }

    fun battery(): Pair<Int, Boolean> {
        val i = ctx.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = i?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = i?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        val status = i?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val charging = status == BatteryManager.BATTERY_STATUS_CHARGING || status == BatteryManager.BATTERY_STATUS_FULL
        return Pair(if (level >= 0) level * 100 / scale else -1, charging)
    }

    inner class Listener(private val base: String) : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            val code = pairCode
            val hello = if (code != null) {
                JSONObject().put("type", "pair").put("code", code).put("kind", "android")
                    .put("name", "${Build.MANUFACTURER.replaceFirstChar { it.uppercase() }} ${Build.MODEL}")
            } else {
                JSONObject().put("type", "hello").put("device_id", prefs.deviceId).put("token", prefs.token)
                    .put("info", deviceInfo())
            }
            webSocket.send(hello.toString())
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            val m = try { JSONObject(text) } catch (e: Exception) { return }
            when (m.optString("type")) {
                "paired" -> {
                    prefs.deviceId = m.getString("device_id"); prefs.token = m.getString("token")
                    // keep the address that worked first in the list
                    prefs.urls = listOf(base) + prefs.urls.filter { it != base }
                    pairCode = null
                    Core.add("nv", "Paired with N-V Core. I'm on your phone now, Boss.")
                }
                "pair_failed", "auth_failed" -> {
                    pairCode = null
                    if (m.optString("type") == "auth_failed") prefs.unpair()
                    Core.setLink(Link.OFFLINE, m.optString("reason", "Pairing failed"))
                    stopped = true
                    webSocket.close(1000, null)
                }
                "welcome" -> {
                    online = true; backoff = 1000L
                    ModelSync.syncInBackground(ctx, base, prefs)   // fetch the phone-core models from the laptop if missing
                    Updater.check(ctx, base, prefs)                 // newer app build on the laptop? → offer to install
                    // share contact names with the laptop's speech engine (LAN only) so names are spelled right
                    scope.launch {
                        val names = tools.contactNames()
                        if (names.isNotEmpty()) webSocket.send(JSONObject().put("type", "vocab").put("names", org.json.JSONArray(names)).toString())
                    }
                    Core.setLink(Link.ONLINE, "Connected to N-V Core ($base)")
                    val every = m.optLong("heartbeat_s", 15L) * 1000
                    heartbeat?.cancel()
                    heartbeat = scope.launch {
                        while (isActive) {
                            delay(every)
                            val b = battery()
                            webSocket.send(JSONObject().put("type", "ping").put("battery", b.first).put("charging", b.second).toString())
                        }
                    }
                }
                "command" -> scope.launch {
                    val id = m.getString("id")
                    val res = try {
                        tools.execute(m.getString("tool"), m.optJSONObject("args") ?: JSONObject())
                    } catch (e: Exception) {
                        Log.e("NV", "tool failed", e)
                        ToolOut(false, "That failed on the phone: ${e.message}")
                    }
                    val out = JSONObject().put("type", "result").put("id", id).put("ok", res.ok).put("message", res.message)
                    res.say?.let { out.put("say", it) }
                    res.data?.let { out.put("data", it) }
                    webSocket.send(out.toString())
                }
                "reply_delta" -> Core.appendNv(m.optString("text"))
                "listen" -> voice?.openCommandWindow(8000)
                "heard" -> {
                    val t = m.optString("text")
                    if (t.isNotBlank()) Core.add("you", t)
                }
                "reply" -> {
                    val t = m.optString("text")
                    Core.finishNv(t)
                    Core.setPending(if (m.optBoolean("pending")) t else null)
                    if (m.optBoolean("speak", true) && prefs.speakReplies) {
                        val audio = m.optString("audio_b64", "")
                        if (audio.isNotEmpty()) voice?.playPcm(android.util.Base64.decode(audio, android.util.Base64.DEFAULT), m.optInt("sr", 22050))
                        else voice?.speak(t)
                    } else Core.setState("idle")
                }
                "state" -> Core.setState(m.optString("state", "idle"))
            }
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
            if (webSocket === ws) scheduleReconnect(if (reason.isNotEmpty()) reason else "closed")
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            if (webSocket === ws) scheduleReconnect(t.javaClass.simpleName)
        }
    }
}

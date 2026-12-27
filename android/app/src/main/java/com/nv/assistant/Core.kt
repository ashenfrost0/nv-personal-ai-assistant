package com.nv.assistant

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/** One line in the conversation. */
data class Msg(val who: String, val text: String, val ts: Long = System.currentTimeMillis())

enum class Link { OFFLINE, CONNECTING, ONLINE, PAIRING }

/** App-wide state shared by the service (network/tools) and the UI. */
object Core {
    private val _link = MutableStateFlow(Link.OFFLINE)
    val link: StateFlow<Link> = _link.asStateFlow()

    private val _state = MutableStateFlow("idle")          // idle | listening | thinking | speaking
    val state: StateFlow<String> = _state.asStateFlow()

    private val _messages = MutableStateFlow<List<Msg>>(emptyList())
    val messages: StateFlow<List<Msg>> = _messages.asStateFlow()

    private val _status = MutableStateFlow("")              // human-readable connection detail
    val status: StateFlow<String> = _status.asStateFlow()

    private val _level = MutableStateFlow(0f)               // voice level 0..1 for the avatar mouth
    val level: StateFlow<Float> = _level.asStateFlow()

    private val _pendingConfirm = MutableStateFlow<String?>(null)
    val pendingConfirm: StateFlow<String?> = _pendingConfirm.asStateFlow()

    var client: CoreClient? = null

    fun setLink(l: Link, detail: String = "") { _link.value = l; _status.value = detail }
    fun setState(s: String) { _state.value = s }
    fun setLevel(v: Float) { _level.value = v }
    fun setPending(p: String?) { _pendingConfirm.value = p }

    fun add(who: String, text: String) = _messages.update { (it + Msg(who, text)).takeLast(150) }

    /** Streamed reply: append to the last N-V line or start a new one. */
    fun appendNv(delta: String) = _messages.update { list ->
        val last = list.lastOrNull()
        if (last != null && last.who == "nv-live") list.dropLast(1) + last.copy(text = last.text + delta)
        else (list + Msg("nv-live", delta)).takeLast(150)
    }

    fun finishNv(text: String) = _messages.update { list ->
        val trimmed = if (list.lastOrNull()?.who == "nv-live") list.dropLast(1) else list
        (trimmed + Msg("nv", text)).takeLast(150)
    }
}

/** Small persisted settings (app-private storage). */
class Prefs(ctx: Context) {
    private val p = ctx.getSharedPreferences("nv", Context.MODE_PRIVATE)

    var urls: List<String>
        get() = (p.getString("urls", null) ?: "ws://127.0.0.1:8765").split(",").map { it.trim() }.filter { it.isNotEmpty() }
        set(v) = p.edit().putString("urls", v.joinToString(",")).apply()
    var deviceId: String?
        get() = p.getString("device_id", null)
        set(v) = p.edit().putString("device_id", v).apply()
    var token: String?
        get() = p.getString("token", null)
        set(v) = p.edit().putString("token", v).apply()
    var speakReplies: Boolean
        get() = p.getBoolean("speak", true)
        set(v) = p.edit().putBoolean("speak", v).apply()
    var speechRate: Float
        get() = p.getFloat("rate", 1.08f)
        set(v) = p.edit().putFloat("rate", v).apply()
    var wake: Boolean
        get() = p.getBoolean("wake", true)
        set(v) = p.edit().putBoolean("wake", v).apply()
    var conversation: Boolean
        get() = p.getBoolean("conversation", true)
        set(v) = p.edit().putBoolean("conversation", v).apply()

    val paired get() = deviceId != null && token != null
    fun unpair() = p.edit().remove("device_id").remove("token").apply()
}

package com.nv.assistant

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * The phone's own brain — used when the laptop (N-V Core) is out of reach.
 * Deterministic intents for everything the phone can do itself, plus keyless internet answers
 * (DuckDuckGo instant answers → Wikipedia summary) for questions. Risky actions (texts) ask first.
 */
class PhoneBrain(private val tools: PhoneTools) {
    data class Reply(val text: String, val pendingConfirm: Boolean = false)

    private var pending: (() -> ToolOut)? = null
    private var pendingPrompt = ""
    var asleep = false
        private set

    private val filler = Regex("^\\W*((hey|hi|ok|okay)\\s+)?(envy|n-?v|nv)?[\\s,.!]*((please|can you|could you|would you|will you|just|now)\\s+)*", RegexOption.IGNORE_CASE)

    fun handle(raw: String): Reply {
        val text = filler.replace(raw.trim(), "").trim().trimEnd('.', '!', '?')
        val t = text.lowercase(Locale.getDefault())

        // ---- confirmation of a pending risky action
        pending?.let { act ->
            pending = null
            if (Regex("^(yes|yeah|yep|sure|ok|okay|do it|go ahead|send it|confirm)\\b").containsMatchIn(t)) return say(act())
            if (Regex("^(no|nope|cancel|stop|don'?t|wait)\\b").containsMatchIn(t)) return Reply("Okay, cancelled.")
        }
        if (t.isEmpty()) return Reply(if (asleep) "" else "Yes?")

        // ---- offline / wake
        if (Regex("^(go offline|go to sleep|stop listening|be quiet|take a break|shut up)$").matches(t)) {
            asleep = true; return Reply("Going offline. Say Hey Envy when you need me.")
        }
        if (asleep) asleep = false

        Regex("^(take|click|snap)( a| my)? (selfie)").find(t)?.let { return say(tools.execute("phone_take_photo", JSONObject().put("camera", "front"))) }
        Regex("^(take|click|snap)( a)? (photo|picture|pic)").find(t)?.let { return say(tools.execute("phone_take_photo", JSONObject().put("camera", "back"))) }
        Regex("^(call|phone|dial|ring)\\s+(.+)$").find(t)?.let { return say(tools.execute("phone_call", JSONObject().put("contact", it.groupValues[2]))) }
        Regex("^(text|message|sms)\\s+(.+?)\\s+(saying|that|:)\\s+(.+)$").find(text)?.let { m ->
            val who = m.groupValues[2]; val msg = m.groupValues[4]
            pending = { tools.execute("phone_send_sms", JSONObject().put("contact", who).put("message", msg)) }
            pendingPrompt = "Text $who: \"$msg\" — send it?"
            return Reply(pendingPrompt, pendingConfirm = true)
        }
        Regex("^whatsapp\\s+(.+?)\\s+(saying|that|:)\\s+(.+)$").find(text)?.let { m ->
            return say(tools.execute("phone_whatsapp", JSONObject().put("contact", m.groupValues[1]).put("message", m.groupValues[3])))
        }
        Regex("^play\\s+(.+?)(\\s+on spotify)?$").find(t)?.let {
            val q = it.groupValues[1]
            return if (q in setOf("music", "something", "some music", "it")) say(tools.execute("phone_media", JSONObject().put("action", "play")))
            else say(tools.execute("phone_play_music", JSONObject().put("query", q)))
        }
        Regex("^(pause|stop)( the)?( music| song| it)?$").find(t)?.let { return say(tools.execute("phone_media", JSONObject().put("action", "pause"))) }
        Regex("^(resume|continue|unpause)( the)?( music| song| it)?$").find(t)?.let { return say(tools.execute("phone_media", JSONObject().put("action", "play"))) }
        Regex("^(next|skip)( song| track| it)?$").find(t)?.let { return say(tools.execute("phone_media", JSONObject().put("action", "next"))) }
        Regex("^(previous|last|go back)( song| track)?$").find(t)?.let { return say(tools.execute("phone_media", JSONObject().put("action", "previous"))) }
        Regex("^(set |turn )?(the )?volume (to |at )?(\\d{1,3})( percent|%)?$").find(t)?.let { return say(tools.execute("phone_volume", JSONObject().put("level", it.groupValues[4].toInt()))) }
        if (Regex("^(volume up|louder|turn it up)$").matches(t)) return say(tools.execute("phone_volume", JSONObject().put("change", 15)))
        if (Regex("^(volume down|quieter|softer|turn it down)$").matches(t)) return say(tools.execute("phone_volume", JSONObject().put("change", -15)))
        if (Regex("^mute$").matches(t)) return say(tools.execute("phone_volume", JSONObject().put("level", 0)))
        Regex("^(turn |switch )?(on|off)( the)? (flash ?light|torch)$|^(flash ?light|torch)( on| off)$").find(t)?.let {
            return say(tools.execute("phone_flashlight", JSONObject().put("on", !t.contains("off"))))
        }
        Regex("^(set (an )?alarm (for|at)|wake me up at)\\s+(\\d{1,2})(?::|\\s)?(\\d{2})?\\s*(am|pm|a\\.m\\.|p\\.m\\.)?").find(t)?.let { m ->
            var h = m.groupValues[4].toInt(); val min = m.groupValues[5].ifEmpty { "0" }.toInt()
            val ap = m.groupValues[6]
            if (ap.startsWith("p") && h < 12) h += 12
            if (ap.startsWith("a") && h == 12) h = 0
            return say(tools.execute("phone_set_alarm", JSONObject().put("hour", h).put("minute", min)))
        }
        Regex("^(set (a )?timer (for )?|timer for |remind me in )(\\d+)\\s*(seconds?|secs?|minutes?|mins?|hours?)").find(t)?.let { m ->
            val n = m.groupValues[4].toInt(); val u = m.groupValues[5]
            val sec = when { u.startsWith("h") -> n * 3600; u.startsWith("m") -> n * 60; else -> n }
            return say(tools.execute("phone_set_timer", JSONObject().put("seconds", sec)))
        }
        if (Regex("battery").containsMatchIn(t)) {
            val b = Core.client?.battery() ?: Pair(-1, false)
            return Reply("Phone battery's at ${b.first}%" + if (b.second) " and charging." else ".")
        }
        if (Regex("^(what'?s |what is )?(the )?time( is it)?( now)?$").matches(t)) return Reply("It's ${SimpleDateFormat("h:mm a", Locale.US).format(Date())}.")
        if (Regex("^(what'?s |what is )?(the |today'?s )?(date|day)( today)?$").matches(t)) return Reply("It's ${SimpleDateFormat("EEEE, d MMMM", Locale.US).format(Date())}.")
        Regex("^(navigate|directions|take me|drive) (to )?(.+)$").find(t)?.let { return say(tools.execute("phone_navigate", JSONObject().put("destination", it.groupValues[3]))) }
        Regex("^open\\s+(.+)$").find(t)?.let { return say(tools.execute("phone_open_app", JSONObject().put("app", it.groupValues[1]))) }
        if (Regex("notifications?").containsMatchIn(t)) {
            val r = tools.execute("phone_notifications", JSONObject().put("limit", 4))
            val arr = r.data?.optJSONArray("notifications")
            if (arr == null || arr.length() == 0) return say(r)
            val parts = (0 until arr.length()).map { val o = arr.getJSONObject(it); "${o.optString("app")}: ${o.optString("title")}" }
            return Reply("Latest: " + parts.joinToString(". ") + ".")
        }
        if (Regex("^where am i").containsMatchIn(t)) {
            val r = tools.execute("phone_location", JSONObject())
            val place = r.data?.optString("place").orEmpty()
            return Reply(if (r.ok && place.isNotBlank()) "You're around $place." else r.message)
        }
        if (Regex("^(hi|hello|hey|yo)$").matches(t)) return Reply("Hey! I'm running on your phone right now.")
        // ---- questions → internet (no laptop needed)
        return Reply(webAnswer(text) ?: "I can't reach your laptop, and I couldn't find that online. Try again when you're connected.")
    }

    private fun say(o: ToolOut) = Reply(o.say ?: o.message)

    /** Keyless answers: DuckDuckGo instant answer → Wikipedia summary. */
    private fun webAnswer(q: String): String? = try {
        val query = q.replace(Regex("^(who|what|when|where|why|how)( is| are| was| were| does| do)?\\s+(the |a |an )?", RegexOption.IGNORE_CASE), "").trim()
        val ddg = get("https://api.duckduckgo.com/?q=${URLEncoder.encode(q, "UTF-8")}&format=json&no_html=1&skip_disambig=1")
        val j = ddg?.let { JSONObject(it) }
        val a = j?.optString("Answer").orEmpty().ifBlank { j?.optString("AbstractText").orEmpty() }
        if (a.isNotBlank()) firstSentences(a) else {
            val title = URLEncoder.encode(query.replace(' ', '_'), "UTF-8")
            get("https://en.wikipedia.org/api/rest_v1/page/summary/$title")?.let { JSONObject(it).optString("extract") }
                ?.takeIf { it.isNotBlank() }?.let { firstSentences(it) }
        }
    } catch (e: Exception) { null }

    private fun firstSentences(s: String, n: Int = 2) = s.split(Regex("(?<=[.!?])\\s+")).take(n).joinToString(" ")

    private fun get(url: String): String? {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 4000; c.readTimeout = 5000
        c.setRequestProperty("User-Agent", "N-V/1.0 (personal assistant)")
        return try { if (c.responseCode == 200) c.inputStream.bufferedReader().readText() else null } finally { c.disconnect() }
    }
}

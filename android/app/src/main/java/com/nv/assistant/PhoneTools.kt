package com.nv.assistant

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.location.Geocoder
import android.location.LocationManager
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.AlarmClock
import android.provider.ContactsContract
import android.provider.Settings
import android.telecom.TelecomManager
import android.telephony.SmsManager
import android.view.KeyEvent
import androidx.core.content.ContextCompat
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

data class ToolOut(val ok: Boolean, val message: String, val say: String? = null, val data: JSONObject? = null)

/** Executes N-V Core commands on the phone. Each tool checks its Android runtime permission first. */
class PhoneTools(private val ctx: Context) {

    private fun has(p: String) = ContextCompat.checkSelfPermission(ctx, p) == PackageManager.PERMISSION_GRANTED
    private fun need(what: String) = ToolOut(false, "I need $what permission on the phone. Open the N-V app → Settings → Permissions.")

    fun execute(tool: String, a: JSONObject): ToolOut = when (tool) {
        "phone_call" -> call(a.optString("contact"))
        "phone_send_sms" -> sms(a.optString("contact"), a.optString("message"))
        "phone_whatsapp" -> whatsapp(a.optString("contact"), a.optString("message"))
        "phone_open_app" -> openApp(a.optString("app"))
        "phone_play_music" -> playMusic(a.optString("query"))
        "phone_take_photo" -> camera("photo", a.optString("camera", "back") == "front", a.optInt("countdown", 3))
        "phone_look" -> camera("look", a.optString("camera", "back") == "front", a.optInt("countdown", 1))
        "phone_youtube" -> youtube(a.optString("query"))
        "phone_flashlight" -> flashlight(a.optBoolean("on", true))
        "phone_set_alarm" -> alarm(a.optInt("hour"), a.optInt("minute"), a.optString("label", "N-V alarm"))
        "phone_set_timer" -> timer(a.optInt("seconds"), a.optString("label", "N-V timer"))
        "phone_media" -> media(a.optString("action", "play_pause"))
        "phone_volume" -> volume(if (a.has("level")) a.optInt("level") else null, if (a.has("change")) a.optInt("change") else null)
        "phone_navigate" -> navigate(a.optString("destination"), a.optString("mode", "driving"))
        "phone_location" -> location()
        "phone_battery" -> battery()
        "phone_notifications" -> notifications(a.optInt("limit", 5))
        "phone_find_contact" -> findContact(a.optString("name"))
        else -> ToolOut(false, "The phone doesn't know the tool $tool.")
    }

    // ------------------------------------------------------------------ contacts
    data class Contact(val name: String, val number: String)

    private fun lookup(query: String): List<Contact> {
        if (!has(Manifest.permission.READ_CONTACTS)) return emptyList()
        val q = query.trim().lowercase(Locale.getDefault())
        val out = LinkedHashMap<String, Contact>()
        ctx.contentResolver.query(
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
            arrayOf(ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME, ContactsContract.CommonDataKinds.Phone.NUMBER),
            null, null, null
        )?.use { c ->
            while (c.moveToNext()) {
                val name = c.getString(0) ?: continue
                val num = c.getString(1) ?: continue
                val n = name.lowercase(Locale.getDefault())
                if (n == q || n.split(" ").any { it == q } || n.startsWith(q) || (q.length >= 4 && n.contains(q))) {
                    out.putIfAbsent(name, Contact(name, num))
                }
            }
        }
        // exact name wins over partial matches ("Mom" vs "Mom Office")
        val exact = out.values.filter { it.name.equals(query.trim(), ignoreCase = true) }
        if (exact.isNotEmpty()) return exact
        if (out.isNotEmpty()) return out.values.toList()
        return fuzzy(query)
    }

    /** Speech-recognition spellings of Indian names rarely match exactly ("CUNYAMONE" → "Kunjamon").
     *  Score every contact by edit distance on the raw and a sound-alike key; return the clear winner or a short list. */
    private fun fuzzy(query: String): List<Contact> {
        val all = allContacts()
        if (all.isEmpty()) return emptyList()
        val q = query.lowercase(Locale.getDefault()).trim()
        val scored = all.map { c ->
            val n = c.name.lowercase(Locale.getDefault())
            val parts = n.split(" ").filter { it.isNotBlank() } + n.replace(" ", "")
            val s = parts.maxOf { maxOf(similarity(q.replace(" ", ""), it), similarity(phonetic(q), phonetic(it))) }
            c to s
        }.sortedByDescending { it.second }
        val best = scored.first()
        if (best.second < 0.62) return emptyList()
        val close = scored.filter { it.second >= best.second - 0.06 }.map { it.first }
        return if (close.size == 1) close else close.take(3)
    }

    private fun allContacts(): List<Contact> {
        if (!has(Manifest.permission.READ_CONTACTS)) return emptyList()
        val out = LinkedHashMap<String, Contact>()
        ctx.contentResolver.query(ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
            arrayOf(ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME, ContactsContract.CommonDataKinds.Phone.NUMBER),
            null, null, null)?.use { c -> while (c.moveToNext()) { val n = c.getString(0) ?: continue; out.putIfAbsent(n, Contact(n, c.getString(1) ?: "")) } }
        return out.values.toList()
    }

    /** Names for the laptop's speech engine (starred first) so Whisper learns how your contacts are spelled. */
    fun contactNames(limit: Int = 80): List<String> {
        if (!has(Manifest.permission.READ_CONTACTS)) return emptyList()
        val starred = ArrayList<String>(); val rest = ArrayList<String>()
        ctx.contentResolver.query(ContactsContract.Contacts.CONTENT_URI,
            arrayOf(ContactsContract.Contacts.DISPLAY_NAME, ContactsContract.Contacts.STARRED), null, null,
            ContactsContract.Contacts.DISPLAY_NAME + " ASC")?.use { c ->
            while (c.moveToNext()) { val n = c.getString(0) ?: continue; if (c.getInt(1) == 1) starred += n else rest += n }
        }
        return (starred + rest).distinct().take(limit)
    }

    private fun phonetic(s: String): String {
        var t = s.lowercase(Locale.getDefault()).filter { it.isLetter() }
        listOf("ph" to "f", "th" to "t", "sh" to "s", "ch" to "c", "kh" to "k", "gh" to "g", "bh" to "b", "dh" to "d",
            "q" to "k", "c" to "k", "z" to "j", "w" to "v", "y" to "i", "ee" to "i", "oo" to "u").forEach { (a, b) -> t = t.replace(a, b) }
        val sb = StringBuilder()
        t.forEachIndexed { i, ch -> if ((i == 0 || ch !in "aeiou") && (sb.isEmpty() || sb.last() != ch)) sb.append(ch) }
        return sb.toString()
    }

    private fun similarity(a: String, b: String): Double {
        if (a.isEmpty() || b.isEmpty()) return 0.0
        val d = Array(a.length + 1) { IntArray(b.length + 1) }
        for (i in 0..a.length) d[i][0] = i
        for (j in 0..b.length) d[0][j] = j
        for (i in 1..a.length) for (j in 1..b.length)
            d[i][j] = minOf(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + if (a[i - 1] == b[j - 1]) 0 else 1)
        return 1.0 - d[a.length][b.length].toDouble() / maxOf(a.length, b.length)
    }

    private fun resolveNumber(contact: String): Pair<Contact?, ToolOut?> {
        val digits = contact.filter { it.isDigit() || it == '+' }
        if (digits.count { it.isDigit() } >= 6) return Pair(Contact(contact, digits), null)
        if (!has(Manifest.permission.READ_CONTACTS)) return Pair(null, need("Contacts"))
        val m = lookup(contact)
        return when {
            m.isEmpty() -> Pair(null, ToolOut(false, "I couldn't find $contact in your contacts."))
            m.size > 1 -> {
                val names = m.take(4).map { it.name }
                val exactish = m.any { it.name.lowercase().contains(contact.lowercase().trim()) }
                val lead = if (exactish) "I found ${m.size} contacts named $contact" else "Did you mean"
                Pair(null, ToolOut(false, "$lead: ${names.joinToString(" or ")}? Which one?",
                    data = JSONObject().put("candidates", JSONArray(names))))
            }
            else -> Pair(m[0], null)
        }
    }

    private fun findContact(name: String): ToolOut {
        if (!has(Manifest.permission.READ_CONTACTS)) return need("Contacts")
        val m = lookup(name)
        if (m.isEmpty()) return ToolOut(false, "No contact named $name.")
        val arr = JSONArray(); m.take(6).forEach { arr.put(JSONObject().put("name", it.name).put("number", it.number)) }
        return ToolOut(true, "${m.size} match(es)", data = JSONObject().put("contacts", arr))
    }

    // ------------------------------------------------------------------ calls / messages
    @SuppressLint("MissingPermission")
    private fun call(contact: String): ToolOut {
        val (c, err) = resolveNumber(contact)
        if (err != null) return err
        if (!has(Manifest.permission.CALL_PHONE)) return need("Phone")
        val uri = Uri.fromParts("tel", c!!.number, null)
        // TelecomManager.placeCall works even while the app is in the background
        val tm = ctx.getSystemService(Context.TELECOM_SERVICE) as TelecomManager
        tm.placeCall(uri, Bundle())
        return ToolOut(true, "calling ${c.name} (${c.number})", say = "Calling ${c.name}.")
    }

    private fun sms(contact: String, message: String): ToolOut {
        val (c, err) = resolveNumber(contact)
        if (err != null) return err
        if (!has(Manifest.permission.SEND_SMS)) return need("SMS")
        val sm = if (Build.VERSION.SDK_INT >= 31) ctx.getSystemService(SmsManager::class.java) else @Suppress("DEPRECATION") SmsManager.getDefault()
        sm.sendMultipartTextMessage(c!!.number, null, sm.divideMessage(message), null, null)
        return ToolOut(true, "SMS sent to ${c.name}", say = "Text sent to ${c.name}.")
    }

    private fun whatsapp(contact: String, message: String): ToolOut {
        val (c, err) = resolveNumber(contact)
        if (err != null) return err
        val num = c!!.number.filter { it.isDigit() }.let { if (it.length == 10) "91$it" else it }
        val i = Intent(Intent.ACTION_VIEW, Uri.parse("https://wa.me/$num?text=${Uri.encode(message)}"))
        return launch(i, "WhatsApp chat with ${c.name} is ready — tap send.", "Opened WhatsApp for ${c.name}. Tap send.")
    }

    // ------------------------------------------------------------------ apps
    private fun openApp(name: String): ToolOut {
        val pm = ctx.packageManager
        val q = name.trim().lowercase(Locale.getDefault())
        val main = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val apps = pm.queryIntentActivities(main, 0).map { it.loadLabel(pm).toString() to it.activityInfo.packageName }
        val best = apps.firstOrNull { it.first.lowercase() == q }
            ?: apps.filter { it.first.lowercase().startsWith(q) }.minByOrNull { it.first.length }
            ?: apps.filter { it.first.lowercase().contains(q) }.minByOrNull { it.first.length }
            ?: apps.firstOrNull { it.second.lowercase().contains(q.replace(" ", "")) }
            ?: return ToolOut(false, "I couldn't find an app called $name on your phone.")
        val i = pm.getLaunchIntentForPackage(best.second) ?: return ToolOut(false, "${best.first} can't be opened.")
        return launch(i, "opened ${best.first}", "${best.first} is open on your phone.")
    }

    private fun launch(i: Intent, msg: String, say: String): ToolOut {
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (Build.VERSION.SDK_INT >= 29 && !Settings.canDrawOverlays(ctx) && !AppVisibility.foreground) {
            // Android blocks background activity starts unless "Display over other apps" is allowed
            return ToolOut(false, "Android blocked that because N-V is in the background. On the phone: N-V → Settings → allow 'Display over other apps'.")
        }
        ctx.startActivity(i)
        return ToolOut(true, msg, say = say)
    }

    // ------------------------------------------------------------------ music / video
    private fun installed(pkg: String) = try { ctx.packageManager.getPackageInfo(pkg, 0); true } catch (e: Exception) { false }

    /** MEDIA_PLAY_FROM_SEARCH makes Spotify / YouTube Music start playing the best match immediately. */
    private fun playMusic(query: String): ToolOut {
        if (query.isBlank()) return media("play")
        val i = Intent(android.provider.MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH)
            .putExtra(android.app.SearchManager.QUERY, query)
            .putExtra(android.provider.MediaStore.EXTRA_MEDIA_FOCUS, "vnd.android.cursor.item/*")
        val pkg = listOf("com.spotify.music", "com.google.android.apps.youtube.music").firstOrNull { installed(it) }
        if (pkg != null) i.setPackage(pkg)
        val app = if (pkg == "com.spotify.music") "Spotify" else if (pkg != null) "YouTube Music" else "your music app"
        return launch(i, "playing $query on $app (phone)", "Playing $query on $app.")
    }

    private fun youtube(query: String): ToolOut {
        val i = Intent(Intent.ACTION_SEARCH).setPackage("com.google.android.youtube").putExtra("query", query)
        val fallback = Intent(Intent.ACTION_VIEW, Uri.parse("https://www.youtube.com/results?search_query=${Uri.encode(query)}"))
        return launch(if (installed("com.google.android.youtube")) i else fallback, "YouTube search $query (phone)", "Here's $query on YouTube.")
    }

    // ------------------------------------------------------------------ camera
    private fun camera(mode: String, front: Boolean, countdown: Int): ToolOut {
        if (!has(Manifest.permission.CAMERA)) return need("Camera")
        if (Build.VERSION.SDK_INT >= 29 && !Settings.canDrawOverlays(ctx) && !AppVisibility.foreground) {
            return ToolOut(false, "Android won't let me open the camera from the background. On the phone: N-V → Settings → allow 'Display over other apps'.")
        }
        val id = java.util.UUID.randomUUID().toString()
        val wait = kotlinx.coroutines.CompletableDeferred<com.nv.assistant.ui.CameraActivity.CameraResult>()
        com.nv.assistant.ui.CameraActivity.results[id] = wait
        ctx.startActivity(Intent(ctx, com.nv.assistant.ui.CameraActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            .putExtra("id", id).putExtra("front", front).putExtra("mode", mode).putExtra("countdown", countdown))
        val r = kotlinx.coroutines.runBlocking { kotlinx.coroutines.withTimeoutOrNull(40_000) { wait.await() } }
            ?: return ToolOut(false, "The camera didn't respond.")
        if (!r.ok) return ToolOut(false, r.message)
        return if (mode == "look") ToolOut(true, "photo captured", data = JSONObject().put("jpeg_b64", r.jpegB64))
        else ToolOut(true, r.message, say = if (front) "Selfie saved to your gallery." else "Photo saved to your gallery.",
            data = JSONObject().put("saved_to", r.savedTo))
    }

    // ------------------------------------------------------------------ hardware
    private fun flashlight(on: Boolean): ToolOut {
        val cm = ctx.getSystemService(Context.CAMERA_SERVICE) as CameraManager
        val id = cm.cameraIdList.firstOrNull { cm.getCameraCharacteristics(it).get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true }
            ?: return ToolOut(false, "This phone has no flashlight.")
        cm.setTorchMode(id, on)
        return ToolOut(true, "flashlight ${if (on) "on" else "off"}", say = if (on) "Flashlight's on." else "Flashlight's off.")
    }

    private fun alarm(h: Int, m: Int, label: String): ToolOut {
        val i = Intent(AlarmClock.ACTION_SET_ALARM).putExtra(AlarmClock.EXTRA_HOUR, h).putExtra(AlarmClock.EXTRA_MINUTES, m)
            .putExtra(AlarmClock.EXTRA_MESSAGE, label).putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        val t = String.format(Locale.US, "%d:%02d %s", if (h % 12 == 0) 12 else h % 12, m, if (h < 12) "AM" else "PM")
        return launch(i, "alarm set for $t", "Alarm set for $t.")
    }

    private fun timer(sec: Int, label: String): ToolOut {
        val i = Intent(AlarmClock.ACTION_SET_TIMER).putExtra(AlarmClock.EXTRA_LENGTH, sec)
            .putExtra(AlarmClock.EXTRA_MESSAGE, label).putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        val human = if (sec >= 60) "${sec / 60} minute${if (sec / 60 != 1) "s" else ""}" + (if (sec % 60 != 0) " ${sec % 60} seconds" else "") else "$sec seconds"
        return launch(i, "timer $sec s", "Timer set for $human.")
    }

    private fun media(action: String): ToolOut {
        val am = ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val code = when (action) {
            "play" -> KeyEvent.KEYCODE_MEDIA_PLAY; "pause" -> KeyEvent.KEYCODE_MEDIA_PAUSE
            "next" -> KeyEvent.KEYCODE_MEDIA_NEXT; "previous" -> KeyEvent.KEYCODE_MEDIA_PREVIOUS
            else -> KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE
        }
        am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, code))
        am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, code))
        val say = mapOf("play" to "Playing.", "pause" to "Paused.", "next" to "Skipped.", "previous" to "Going back.")[action] ?: "Done."
        return ToolOut(true, "media $action", say = say)
    }

    private fun volume(level: Int?, change: Int?): ToolOut {
        val am = ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
        val cur = am.getStreamVolume(AudioManager.STREAM_MUSIC) * 100 / max
        val target = (level ?: (cur + (change ?: 0))).coerceIn(0, 100)
        am.setStreamVolume(AudioManager.STREAM_MUSIC, target * max / 100, 0)
        return ToolOut(true, "phone volume $target%", say = "Phone volume's at $target.")
    }

    private fun navigate(dest: String, mode: String): ToolOut {
        val m = mapOf("driving" to "d", "walking" to "w", "bicycling" to "b", "transit" to "d")[mode] ?: "d"
        val nav = Intent(Intent.ACTION_VIEW, Uri.parse("google.navigation:q=${Uri.encode(dest)}&mode=$m"))
        val i = if (nav.resolveActivity(ctx.packageManager) != null) nav
        else Intent(Intent.ACTION_VIEW, Uri.parse("https://www.google.com/maps/dir/?api=1&destination=${Uri.encode(dest)}"))
        return launch(i, "navigating to $dest", "Starting directions to $dest.")
    }

    @SuppressLint("MissingPermission")
    private fun location(): ToolOut {
        if (!has(Manifest.permission.ACCESS_FINE_LOCATION) && !has(Manifest.permission.ACCESS_COARSE_LOCATION)) return need("Location")
        val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        val loc = lm.getProviders(true).mapNotNull { lm.getLastKnownLocation(it) }.maxByOrNull { it.time }
            ?: return ToolOut(false, "The phone doesn't have a location fix yet.")
        var place = ""
        try {
            @Suppress("DEPRECATION")
            val a = Geocoder(ctx, Locale.getDefault()).getFromLocation(loc.latitude, loc.longitude, 1)?.firstOrNull()
            if (a != null) place = listOfNotNull(a.subLocality, a.locality, a.adminArea).joinToString(", ")
        } catch (_: Exception) { }
        return ToolOut(true, "location ${loc.latitude},${loc.longitude} $place",
            data = JSONObject().put("lat", loc.latitude).put("lon", loc.longitude).put("place", place).put("accuracy_m", loc.accuracy))
    }

    private fun battery(): ToolOut {
        val b = Core.client?.battery() ?: Pair(-1, false)
        return ToolOut(true, "phone battery ${b.first}%${if (b.second) " charging" else ""}",
            data = JSONObject().put("battery", b.first).put("charging", b.second).put("model", "${Build.MANUFACTURER} ${Build.MODEL}")
                .put("android", Build.VERSION.RELEASE))
    }

    private fun notifications(limit: Int): ToolOut {
        if (!NotifListener.enabled(ctx)) return ToolOut(false, "Notification access isn't on. Phone: N-V → Settings → Notification access.")
        val list = NotifListener.recent.takeLast(limit).reversed()
        if (list.isEmpty()) return ToolOut(true, "no recent notifications", say = "No new notifications.")
        val arr = JSONArray(); list.forEach { arr.put(JSONObject().put("app", it.app).put("title", it.title).put("text", it.text)) }
        return ToolOut(true, "${list.size} notifications", data = JSONObject().put("notifications", arr))
    }
}

/** Set by MainActivity so tools know whether starting activities is allowed. */
object AppVisibility { @Volatile var foreground = false }

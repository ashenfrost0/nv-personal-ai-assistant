package com.nv.assistant

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Locale
import kotlin.concurrent.thread
import kotlin.math.sqrt

/**
 * Phone voice — works exactly like the laptop:
 *  • Always-on mic (in the foreground service, app can be closed): cheap on-phone speech detection cuts phrases and
 *    sends them to N-V Core, which transcribes them (same GPU Whisper) and only reacts to "Hey Envy …".
 *  • Command mode (no wake word needed): after the mic button, after "Yes, sir?", and for a few seconds after each
 *    reply (follow-up), like the laptop.
 *  • Replies arrive as N-V's own Piper voice and are played here; the mic is paused while she speaks.
 * When the laptop is unreachable it falls back to Android's SpeechRecognizer + TextToSpeech.
 */
class Voice(private val ctx: Context) {
    private val main = Handler(Looper.getMainLooper())
    val engine = LocalEngine(ctx)                 // phone core: offline wake word, speech recognition, Piper voice
    val brain by lazy { PhoneBrain(PhoneTools(ctx)) }
    @Volatile private var loopRunning = false
    @Volatile private var oneShot = false
    @Volatile private var playing: AudioTrack? = null
    @Volatile private var commandUntil = 0L
    @Volatile var speaking = false
        private set
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    var onFinalText: ((String) -> Unit)? = null
    var onSpeechDone: (() -> Unit)? = null

    val alwaysOn get() = loopRunning

    init {
        tts = TextToSpeech(ctx) { status ->
            if (status == TextToSpeech.SUCCESS) {
                ttsReady = true
                tts?.language = Locale("en", "IN")
                tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(id: String?) { speaking = true; main.post { Core.setState("speaking") } }
                    override fun onDone(id: String?) { finishedSpeaking() }
                    @Deprecated("Deprecated in Java")
                    override fun onError(id: String?) { finishedSpeaking() }
                })
            }
        }
    }

    // ------------------------------------------------------------------ always-on listening ("Hey Envy")
    @SuppressLint("MissingPermission")
    fun startAlwaysOn(): Boolean {
        if (loopRunning) return true
        val sr = 16000
        val minBuf = AudioRecord.getMinBufferSize(sr, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = try {
            AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, sr, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf, sr))
        } catch (e: Exception) { null }
        if (rec == null || rec.state != AudioRecord.STATE_INITIALIZED) { rec?.release(); return false }
        loopRunning = true
        thread(name = "nv-wake") {
            try { micLoop(rec, sr) } catch (e: Exception) { Log.e("NV", "mic loop", e) }
            finally { try { rec.stop() } catch (_: Exception) {}; rec.release(); loopRunning = false }
        }
        return true
    }

    fun stopAlwaysOn() { loopRunning = false }

    private fun micLoop(rec: AudioRecord, sr: Int) {
        val frame = ShortArray(320)                        // 20 ms
        val pre = ArrayDeque<ShortArray>()                 // 300 ms pre-roll
        val seg = ArrayList<Short>(sr * 8)
        var noise = 300.0
        var started = false; var loud = 0; var silentMs = 0
        var woke = false
        var idleTicks = 0
        DebugLog.d("mic loop started (local wake model: ${engine.hasWake}, offline ASR: ${engine.hasAsr}, voice: ${engine.hasTts}, dir=${engine.dir})")
        rec.startRecording()
        while (loopRunning) {
            val n = rec.read(frame, 0, frame.size)
            if (n <= 0) continue
            if (++idleTicks % 3000 == 0) engine.trim()      // every ~60 s: free big models if unused
            if (speaking) {                                // never capture her own voice
                started = false; seg.clear(); pre.clear(); loud = 0
                continue
            }
            var sum = 0.0
            for (i in 0 until n) sum += frame[i] * frame[i].toDouble()
            val rms = sqrt(sum / n)
            var command = System.currentTimeMillis() < commandUntil
            val localWake = engine.hasWake
            if (localWake && !command && !oneShot) {
                val f = FloatArray(n) { frame[it] / 32768f }
                if (engine.wake(f)) {                 // "Hey Envy" heard on the phone itself
                    DebugLog.d("local wake word detected")
                    commandUntil = System.currentTimeMillis() + 8000
                    command = true
                    woke = true
                    beep()
                    main.post { Core.setState("listening") }
                }
            }
            if (command || started) Core.setLevel((rms / 3000.0).coerceIn(0.0, 1.0).toFloat())
            val threshold = maxOf(noise * 2.8, 450.0)
            val copy = frame.copyOf(n)
            if (!started) {
                noise = if (rms < threshold) noise * 0.97 + rms * 0.03 else noise   // adaptive noise floor
                pre.addLast(copy); if (pre.size > 15) pre.removeFirst()
                loud = if (rms > threshold) loud + 1 else 0
                if (loud >= 3) { started = true; seg.clear(); pre.forEach { f -> f.forEach { seg.add(it) } } }
                if (!command && Core.state.value == "listening" && !oneShot) main.post { if (Core.state.value == "listening") Core.setState("idle") }
            } else {
                copy.forEach { seg.add(it) }
                silentMs = if (rms > threshold * 0.75) 0 else silentMs + 20
                if (silentMs >= 800 || seg.size > sr * (if (command || oneShot) 12 else 8)) {   // noisy room: cut idle phrases at 8 s
                    started = false; silentMs = 0; loud = 0
                    if (seg.size >= sr / 3) {
                        DebugLog.d("speech segment ${seg.size / 16}ms (noise floor ${noise.toInt()}, command=$command)")
                        val button = oneShot
                        val wasCommand = command || button
                        oneShot = false
                        if (wasCommand) commandUntil = 0
                        when {
                            wasCommand -> dispatchCommand(ArrayList(seg), button || woke)
                            // laptop reachable → its Whisper (much better with accents) also listens for "Hey Envy …"
                            Core.link.value == Link.ONLINE -> if (seg.size <= sr * 9) send(seg, "wake", false)
                            // phone on its own → backup check with the offline recogniser if the keyword spotter missed it
                            engine.hasAsr && seg.size in (sr * 6 / 10)..(sr * 5) -> offlineWakeCheck(ArrayList(seg))
                        }
                        woke = false
                    }
                    seg.clear()
                    Core.setLevel(0f)
                }
            }
        }
    }

    /** A command phrase: laptop brain when connected, the phone's own brain when not. */
    private fun dispatchCommand(samples: List<Short>, explicit: Boolean) {
        if (Core.link.value == Link.ONLINE) { send(samples, "command", explicit); return }
        if (!engine.hasAsr) {
            main.post { Core.add("nv", "I can't reach your laptop and my offline speech models aren't installed yet.") }
            return
        }
        main.post { Core.setState("thinking") }
        thread(name = "nv-offline") {
            val f = FloatArray(samples.size) { samples[it] / 32768f }
            val text = try { engine.transcribe(f) } catch (e: Throwable) { Log.e("NV", "asr", e); "" }
            if (text.isBlank()) { main.post { Core.setState("idle") }; return@thread }
            main.post { Core.add("you", text) }
            val reply = try { brain.handle(text) } catch (e: Throwable) { PhoneBrain.Reply("Something went wrong on the phone.") }
            if (reply.text.isNotBlank()) {
                main.post { Core.finishNv(reply.text) }
                speakLocal(reply.text)
                if (reply.pendingConfirm) openCommandWindow(9000)
            } else main.post { Core.setState("idle") }
        }
    }

    @Volatile private var wakeChecking = false

    /** Offline: transcribe a short phrase on the phone and react if it starts with "Hey Envy" (any accent spelling). */
    private fun offlineWakeCheck(samples: List<Short>) {
        if (wakeChecking) return
        wakeChecking = true
        thread(name = "nv-wake-check") {
            try {
                val text = engine.transcribe(FloatArray(samples.size) { samples[it] / 32768f })
                val m = WAKE_TEXT.find(text) ?: return@thread
                val rest = text.substring(m.range.last + 1).trim(' ', ',', '.', '!', '?')
                DebugLog.d("offline transcript wake: '$text'")
                if (rest.split(" ").size < 2) {
                    speakLocal("Yes, sir?")
                    openCommandWindow(8000)
                    return@thread
                }
                main.post { Core.add("you", rest) }
                val reply = try { brain.handle(rest) } catch (e: Throwable) { PhoneBrain.Reply("Something went wrong on the phone.") }
                if (reply.text.isNotBlank()) {
                    main.post { Core.finishNv(reply.text) }
                    speakLocal(reply.text)
                    if (reply.pendingConfirm) openCommandWindow(9000)
                }
            } catch (e: Throwable) { Log.e("NV", "wake check", e) }
            finally { wakeChecking = false }
        }
    }

    /** Typed message while the laptop is unreachable. */
    fun handleOfflineText(text: String) {
        thread(name = "nv-offline-text") {
            val reply = brain.handle(text)
            main.post { Core.finishNv(reply.text) }
            speakLocal(reply.text)
        }
    }

    /** Speak with the phone's own copy of N-V's Piper voice (falls back to Android TTS). */
    fun speakLocal(text: String) {
        val audio = try { engine.synthesize(text) } catch (e: Throwable) { Log.e("NV", "tts", e); null }
        if (audio == null) { main.post { speak(text) }; return }
        val (pcm, rate) = audio
        val bytes = ByteBuffer.allocate(pcm.size * 2).order(ByteOrder.LITTLE_ENDIAN)
        pcm.forEach { bytes.putShort(it) }
        playPcm(bytes.array(), rate)
    }

    private fun beep() {
        try {
            val tg = android.media.ToneGenerator(android.media.AudioManager.STREAM_MUSIC, 40)
            tg.startTone(android.media.ToneGenerator.TONE_PROP_BEEP, 120)
            main.postDelayed({ tg.release() }, 300)
        } catch (_: Exception) { }
    }

    private fun send(samples: List<Short>, mode: String, button: Boolean = false) {
        val bytes = ByteBuffer.allocate(samples.size * 2).order(ByteOrder.LITTLE_ENDIAN)
        samples.forEach { bytes.putShort(it) }
        if (mode == "command") main.post { Core.setState("thinking") }
        Core.client?.sendAudio(bytes.array(), mode, button)
    }

    /** Core said "listen" (after "Yes, sir?") or a follow-up window: next phrase needs no wake word. */
    fun openCommandWindow(ms: Long = 8000) {
        commandUntil = System.currentTimeMillis() + ms
        main.post { Core.setState("listening") }
    }

    // ------------------------------------------------------------------ mic button
    fun listen() {
        stopSpeaking()
        if (Core.link.value != Link.ONLINE && !engine.hasAsr) { androidRecognizer(); return }
        if (loopRunning) { oneShot = true; openCommandWindow(9000); return }
        // always-on not running (e.g. mic permission only granted now) → start it and use it once
        if (startAlwaysOn()) { oneShot = true; openCommandWindow(9000) } else androidRecognizer()
    }

    fun cancelListening() { oneShot = false; commandUntil = 0; Core.setLevel(0f); Core.setState("idle") }

    /** Offline fallback (laptop unreachable): Android's own recognizer. */
    private fun androidRecognizer() {
        main.post {
            if (!SpeechRecognizer.isRecognitionAvailable(ctx)) {
                Core.add("nv", "The laptop is offline and this phone has no speech recognizer. Type instead.")
                return@post
            }
            stopAlwaysOn()  // free the mic for the system recognizer
            val r = SpeechRecognizer.createSpeechRecognizer(ctx)
            r.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(p: Bundle?) { Core.setState("listening") }
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(v: Float) { Core.setLevel(((v + 2f) / 12f).coerceIn(0f, 1f)) }
                override fun onBufferReceived(b: ByteArray?) {}
                override fun onEndOfSpeech() { Core.setLevel(0f) }
                override fun onError(error: Int) { Log.w("NV", "recognizer error $error"); Core.setState("idle"); r.destroy() }
                override fun onResults(b: Bundle?) {
                    Core.setState("idle"); r.destroy()
                    b?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.let { if (it.isNotBlank()) onFinalText?.invoke(it) }
                }
                override fun onPartialResults(p: Bundle?) {}
                override fun onEvent(t: Int, b: Bundle?) {}
            })
            r.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-IN"))
        }
    }

    // ------------------------------------------------------------------ speaking
    /** Plays N-V's own voice (16-bit PCM from Core) with a level for the avatar's lips. */
    fun playPcm(pcm: ByteArray, sampleRate: Int) {
        stopSpeaking()
        speaking = true
        thread(name = "nv-play") {
            val minBuf = AudioTrack.getMinBufferSize(sampleRate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
            val track = AudioTrack.Builder()
                .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                .setAudioFormat(AudioFormat.Builder().setSampleRate(sampleRate).setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                .setBufferSizeInBytes(maxOf(minBuf, 8192)).setTransferMode(AudioTrack.MODE_STREAM).build()
            playing = track
            main.post { Core.setState("speaking") }
            track.play()
            val chunk = 2048
            var off = 0
            val bb = ByteBuffer.wrap(pcm).order(ByteOrder.LITTLE_ENDIAN)
            while (off < pcm.size && playing === track) {
                val len = minOf(chunk, pcm.size - off)
                var sum = 0.0
                var i = off
                while (i + 1 < off + len) { val s = bb.getShort(i).toDouble(); sum += s * s; i += 2 }
                Core.setLevel((sqrt(sum / (len / 2)) / 6000.0).coerceIn(0.0, 1.0).toFloat())
                track.write(pcm, off, len)
                off += len
            }
            val finished = playing === track
            if (finished) { Thread.sleep(250); track.stop() }
            track.release()
            Core.setLevel(0f)
            if (finished) { playing = null; finishedSpeaking() }
        }
    }

    private fun finishedSpeaking() {
        Thread.sleep(200)         // let the room echo die down before the mic opens again
        speaking = false
        main.post {
            Core.setState("idle")
            onSpeechDone?.invoke()
            if (Prefs(ctx).conversation && loopRunning) openCommandWindow(8000)   // follow-up, like the laptop
        }
    }

    /** Fallback voice when the laptop didn't send audio. */
    fun speak(text: String) {
        if (!ttsReady || text.isBlank()) return
        tts?.setSpeechRate(Prefs(ctx).speechRate)
        tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "nv-${System.nanoTime()}")
    }

    fun stopSpeaking() {
        playing?.let { try { it.pause(); it.flush() } catch (_: Exception) {} }
        playing = null
        tts?.stop()
        speaking = false
        Core.setLevel(0f)
    }
}

/** "Hey Envy" as a speech recogniser may spell it for an Indian accent (mirrors nv/voice/wake.py). */
private val WAKE_TEXT = Regex(
    """^\W*(?:(?:hey|hi|hay|okay|ok|a)\W+)?(?:envy|envi|envie|enviy|envee|invy|anvy|n\W?v\b|a\W?n\W?v\b|and v\b|en v\b)\W*""",
    RegexOption.IGNORE_CASE)

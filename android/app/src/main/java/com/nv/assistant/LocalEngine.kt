package com.nv.assistant

import android.content.Context
import android.util.Log
import com.k2fsa.sherpa.onnx.FeatureConfig
import com.k2fsa.sherpa.onnx.KeywordSpotter
import com.k2fsa.sherpa.onnx.KeywordSpotterConfig
import com.k2fsa.sherpa.onnx.OfflineModelConfig
import com.k2fsa.sherpa.onnx.OfflineMoonshineModelConfig
import com.k2fsa.sherpa.onnx.OfflineRecognizer
import com.k2fsa.sherpa.onnx.OfflineRecognizerConfig
import com.k2fsa.sherpa.onnx.OfflineTts
import com.k2fsa.sherpa.onnx.OfflineTtsConfig
import com.k2fsa.sherpa.onnx.OfflineTtsModelConfig
import com.k2fsa.sherpa.onnx.OfflineTtsVitsModelConfig
import com.k2fsa.sherpa.onnx.OnlineModelConfig
import com.k2fsa.sherpa.onnx.OnlineStream
import com.k2fsa.sherpa.onnx.OnlineTransducerModelConfig
import java.io.File

/**
 * The phone's own speech engine (sherpa-onnx, fully offline, free):
 *  • "Hey Envy" keyword spotter (3 MB zipformer, runs on every frame, low CPU)
 *  • Moonshine-base speech recognition for commands (loaded on demand)
 *  • Piper "hfc_female" voice — the same voice as the laptop (loaded on demand)
 * Model files live in <app external files>/models (pushed over USB or downloaded from N-V Core over Wi-Fi).
 */
class LocalEngine(ctx: Context) {
    val dir: File = File(ctx.getExternalFilesDir(null), "models")
    private val kwsDir = File(dir, "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01")
    private val asrDir = File(dir, "sherpa-onnx-moonshine-base-en-int8")
    private val ttsDir = File(dir, "vits-piper-en_US-hfc_female-medium")
    private val keywords = File(dir, "keywords_envy.txt")

    private var kws: KeywordSpotter? = null
    private var kwsStream: OnlineStream? = null
    @Volatile private var asr: OfflineRecognizer? = null
    @Volatile private var tts: OfflineTts? = null
    @Volatile private var lastHeavyUse = 0L

    val hasWake get() = File(kwsDir, "tokens.txt").exists() && keywords.exists()
    val hasAsr get() = File(asrDir, "tokens.txt").exists()
    val hasTts get() = File(ttsDir, "tokens.txt").exists()

    // ------------------------------------------------------------------ wake word
    @Synchronized
    fun wake(samples: FloatArray): Boolean {
        if (!hasWake) return false
        val k = kws ?: try {
            KeywordSpotter(null, KeywordSpotterConfig(
                featConfig = FeatureConfig(sampleRate = 16000, featureDim = 80),
                modelConfig = OnlineModelConfig(
                    transducer = OnlineTransducerModelConfig(
                        encoder = File(kwsDir, "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx").path,
                        decoder = File(kwsDir, "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx").path,
                        joiner = File(kwsDir, "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx").path),
                    tokens = File(kwsDir, "tokens.txt").path, numThreads = 1, provider = "cpu", modelType = "zipformer2"),
                keywordsFile = keywords.path, keywordsScore = 2.0f, keywordsThreshold = 0.15f)).also { kws = it; DebugLog.d("keyword spotter loaded") }
        } catch (e: Throwable) { Log.e("NV", "kws init", e); return false }
        val s = kwsStream ?: k.createStream("").also { kwsStream = it }
        s.acceptWaveform(samples, 16000)
        var hit = false
        while (k.isReady(s)) {
            k.decode(s)
            if (k.getResult(s).keyword.isNotBlank()) { hit = true; k.reset(s) }
        }
        return hit
    }

    // ------------------------------------------------------------------ speech → text
    fun transcribe(samples: FloatArray): String {
        if (!hasAsr) return ""
        val r = asr ?: synchronized(this) {
            asr ?: OfflineRecognizer(null, OfflineRecognizerConfig(
                featConfig = FeatureConfig(sampleRate = 16000, featureDim = 80),
                modelConfig = OfflineModelConfig(
                    moonshine = OfflineMoonshineModelConfig(
                        preprocessor = File(asrDir, "preprocess.onnx").path,
                        encoder = File(asrDir, "encode.int8.onnx").path,
                        uncachedDecoder = File(asrDir, "uncached_decode.int8.onnx").path,
                        cachedDecoder = File(asrDir, "cached_decode.int8.onnx").path),
                    tokens = File(asrDir, "tokens.txt").path, numThreads = 4, provider = "cpu"))).also { asr = it }
        }
        lastHeavyUse = System.currentTimeMillis()
        val st = r.createStream()
        st.acceptWaveform(samples, 16000)
        r.decode(st)
        val text = r.getResult(st).text.trim()
        st.release()
        return text
    }

    // ------------------------------------------------------------------ text → speech (N-V's Piper voice)
    fun synthesize(text: String, speed: Float = 1.18f): Pair<ShortArray, Int>? {
        if (!hasTts || text.isBlank()) return null
        val t = tts ?: synchronized(this) {
            tts ?: OfflineTts(null, OfflineTtsConfig(model = OfflineTtsModelConfig(
                vits = OfflineTtsVitsModelConfig(
                    model = File(ttsDir, "en_US-hfc_female-medium.onnx").path,
                    tokens = File(ttsDir, "tokens.txt").path,
                    dataDir = File(ttsDir, "espeak-ng-data").path),
                numThreads = 2, provider = "cpu"))).also { tts = it }
        }
        lastHeavyUse = System.currentTimeMillis()
        val audio = t.generate(text, 0, speed)
        val pcm = ShortArray(audio.samples.size) { (audio.samples[it].coerceIn(-1f, 1f) * 32767).toInt().toShort() }
        return Pair(pcm, audio.sampleRate)
    }

    /** Debug: run the wake word + recogniser on a 16 kHz mono 16-bit WAV (adb broadcast com.nv.DEBUG_WAV). */
    fun debugWav(path: String): String {
        val bytes = File(path).readBytes()
        val n = (bytes.size - 44) / 2
        val f = FloatArray(n) { ((bytes[44 + 2 * it].toInt() and 0xff) or (bytes[45 + 2 * it].toInt() shl 8)).toShort() / 32768f }
        var hits = 0
        var i = 0
        while (i < n) { val e = minOf(n, i + 320); if (wake(f.copyOfRange(i, e))) hits++; i = e }
        val text = transcribe(f)
        return "wake hits=$hits text='$text'"
    }

    /** Free the big models after a few idle minutes (keeps the always-on service light). */
    fun trim() {
        if (System.currentTimeMillis() - lastHeavyUse > 5 * 60_000L) {
            asr?.release(); asr = null
            tts?.release(); tts = null
        }
    }
}

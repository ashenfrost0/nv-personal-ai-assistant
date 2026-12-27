package com.nv.assistant.ui

import android.content.ContentValues
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.os.Bundle
import android.provider.MediaStore
import android.util.Base64
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CompletableDeferred
import java.io.ByteArrayOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap

/**
 * N-V's camera: opens, counts down, captures automatically.
 *  mode=photo → saves to the gallery (Pictures/N-V)
 *  mode=look  → returns a downscaled JPEG to N-V Core for analysis (objects, text, QR) — nothing goes online
 */
class CameraActivity : ComponentActivity() {
    companion object {
        val results = ConcurrentHashMap<String, CompletableDeferred<CameraResult>>()
    }

    data class CameraResult(val ok: Boolean, val message: String, val jpegB64: String? = null, val savedTo: String? = null)

    private var label by mutableStateOf("")
    private var capture: ImageCapture? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val id = intent.getStringExtra("id") ?: ""
        val front = intent.getBooleanExtra("front", false)
        val mode = intent.getStringExtra("mode") ?: "photo"
        val countdown = intent.getIntExtra("countdown", 3).coerceIn(0, 10)
        val preview = PreviewView(this)
        setContent {
            Box(Modifier.fillMaxSize().background(Color.Black)) {
                AndroidView({ preview }, Modifier.fillMaxSize())
                Text(label, color = Color.White, fontSize = 96.sp, fontWeight = FontWeight.Bold, modifier = Modifier.align(Alignment.Center))
                Text(if (mode == "look") "N-V is looking…" else "N-V camera", color = Color(0xFFC4B5FD),
                    fontSize = 16.sp, modifier = Modifier.align(Alignment.TopCenter).padding(top = 48.dp))
            }
        }
        val providerF = ProcessCameraProvider.getInstance(this)
        providerF.addListener({
            val provider = providerF.get()
            val pv = Preview.Builder().build().also { it.surfaceProvider = preview.surfaceProvider }
            capture = ImageCapture.Builder().setCaptureMode(ImageCapture.CAPTURE_MODE_MINIMIZE_LATENCY).build()
            val selector = if (front) CameraSelector.DEFAULT_FRONT_CAMERA else CameraSelector.DEFAULT_BACK_CAMERA
            try {
                provider.unbindAll()
                provider.bindToLifecycle(this, selector, pv, capture)
            } catch (e: Exception) {
                finishWith(id, CameraResult(false, "Couldn't open the camera: ${e.message}"))
                return@addListener
            }
            countdownThenShoot(id, mode, countdown, front)
        }, ContextCompat.getMainExecutor(this))
    }

    private fun countdownThenShoot(id: String, mode: String, n: Int, front: Boolean) {
        if (n <= 0) { shoot(id, mode, front); return }
        label = n.toString()
        window.decorView.postDelayed({ countdownThenShoot(id, mode, n - 1, front) }, 800)
    }

    private fun shoot(id: String, mode: String, front: Boolean) {
        label = ""
        val cap = capture ?: return finishWith(id, CameraResult(false, "Camera not ready."))
        cap.takePicture(ContextCompat.getMainExecutor(this), object : ImageCapture.OnImageCapturedCallback() {
            override fun onCaptureSuccess(image: ImageProxy) {
                val bmp = toBitmap(image, front)
                image.close()
                if (mode == "look") {
                    val scale = 1280f / maxOf(bmp.width, bmp.height)
                    val small = if (scale < 1f) Bitmap.createScaledBitmap(bmp, (bmp.width * scale).toInt(), (bmp.height * scale).toInt(), true) else bmp
                    val out = ByteArrayOutputStream()
                    small.compress(Bitmap.CompressFormat.JPEG, 85, out)
                    finishWith(id, CameraResult(true, "captured", jpegB64 = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)))
                } else {
                    val name = "NV_${SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date())}.jpg"
                    val values = ContentValues().apply {
                        put(MediaStore.Images.Media.DISPLAY_NAME, name)
                        put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg")
                        put(MediaStore.Images.Media.RELATIVE_PATH, "Pictures/N-V")
                    }
                    val uri = contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
                    if (uri == null) { finishWith(id, CameraResult(false, "Couldn't save the photo.")); return }
                    contentResolver.openOutputStream(uri)?.use { bmp.compress(Bitmap.CompressFormat.JPEG, 92, it) }
                    finishWith(id, CameraResult(true, "photo saved to Pictures/N-V/$name", savedTo = "Pictures/N-V/$name"))
                }
            }
            override fun onError(e: ImageCaptureException) { finishWith(id, CameraResult(false, "Capture failed: ${e.message}")) }
        })
    }

    private fun toBitmap(image: ImageProxy, front: Boolean): Bitmap {
        val buf = image.planes[0].buffer
        val bytes = ByteArray(buf.remaining()).also { buf.get(it) }
        val raw = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
        val m = Matrix().apply {
            postRotate(image.imageInfo.rotationDegrees.toFloat())
            if (front) postScale(-1f, 1f)
        }
        return Bitmap.createBitmap(raw, 0, 0, raw.width, raw.height, m, true)
    }

    private fun finishWith(id: String, r: CameraResult) {
        results.remove(id)?.complete(r)
        finish()
    }
}

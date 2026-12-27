package com.nv.assistant.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.animateColorAsState
import androidx.compose.foundation.Canvas
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.drawscope.translate
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin

private fun accentFor(state: String) = when (state) {
    "listening" -> Color(0xFF3CD2FF)
    "thinking" -> Color(0xFFC878FF)
    "speaking" -> Color(0xFFEB82FF)
    "offline" -> Color(0xFF5A5A78)
    else -> Color(0xFF9670FF)
}

/** Same wireframe monkey girl as the desktop dashboard: glasses, bow, blinking, lip-sync, listening ripples. */
@Composable
fun MonkeyAvatar(state: String, level: Float, modifier: Modifier = Modifier) {
    val accent by animateColorAsState(accentFor(state), tween(500), label = "accent")
    val inf = rememberInfiniteTransition(label = "t")
    val t by inf.animateFloat(0f, 1000f, infiniteRepeatable(tween(1_000_000, easing = LinearEasing)), label = "time")
    val seed = remember { (0..1000).random() }

    Canvas(modifier) {
        val time = t + seed
        val s = minOf(size.width / 360f, size.height / 400f)
        val line = Color(
            red = (accent.red * 0.45f + 0.35f).coerceAtMost(1f),
            green = (accent.green * 0.6f + 0.47f).coerceAtMost(1f), blue = 1f
        )
        val pink = Color(0xFFFF96C8)
        // gaze + blink + bounce
        val gx = sin(time * 0.37f) * 0.5f + sin(time * 0.11f) * 0.3f
        val gy = if (state == "thinking") -0.6f else sin(time * 0.23f) * 0.25f
        val blinkPhase = (time * 0.33f) % 4.2f
        val blink = if (blinkPhase < 0.15f) sin(blinkPhase / 0.15f * PI.toFloat()) else 0f
        val bounce = sin(time * 2.1f) * 2.5f + if (state == "speaking") level * 3f else 0f
        val mouth = if (state == "speaking") level else 0f
        val smile = when (state) { "speaking" -> 0.5f; "thinking" -> 0.1f; else -> 0.35f }

        // background glow
        drawCircle(Brush.radialGradient(listOf(accent.copy(alpha = 0.25f + level * 0.15f), Color.Transparent),
            center = center, radius = 230 * s), radius = 230 * s, center = center)

        translate(center.x + gx * 6 * s, center.y - 10 * s + bounce * s) {
            rotate(sin(time * 0.9f) * 1.7f, pivot = Offset.Zero) {
                val R = 100 * s
                fun w(v: Float) = v * s
                // body + tail
                val body = Path().apply {
                    moveTo(w(-60f), w(190f)); cubicTo(w(-58f), w(130f), w(-30f), w(104f), 0f, w(104f))
                    cubicTo(w(30f), w(104f), w(58f), w(130f), w(60f), w(190f))
                }
                drawPath(body, line.copy(alpha = 0.6f), style = Stroke(w(2f)))
                val tail = Path().apply {
                    moveTo(w(56f), w(176f)); cubicTo(w(110f), w(186f), w(130f), w(140f), w(112f), w(118f) + sin(time * 2) * w(4f))
                    cubicTo(w(100f), w(100f), w(82f), w(112f), w(92f), w(126f))
                }
                drawPath(tail, line.copy(alpha = 0.7f), style = Stroke(w(2.4f), cap = StrokeCap.Round))
                // ears
                for (side in listOf(-1f, 1f)) {
                    val wig = sin(time * 3 + side) * if (state == "listening") 3f else 1f
                    val ec = Offset(side * w(104f) + side * w(wig), w(-6f))
                    drawOval(Color(0xD90A0A1E), topLeft = ec - Offset(w(34f), w(38f)), size = Size(w(68f), w(76f)))
                    drawOval(line, topLeft = ec - Offset(w(34f), w(38f)), size = Size(w(68f), w(76f)), style = Stroke(w(2.6f)))
                    drawOval(pink.copy(alpha = 0.75f), topLeft = ec - Offset(w(20f), w(24f)) + Offset(side * w(2f), w(2f)),
                        size = Size(w(40f), w(48f)), style = Stroke(w(1.8f)))
                    if (state == "listening") for (k in 0..2) {
                        val ph = ((time * 1.3f + k / 3f) % 1f)
                        val r = w(10f) + (1 - ph) * w(26f)
                        val c = Offset(side * w(154f), w(-6f))
                        drawArc(accent.copy(alpha = ph * 0.8f), if (side > 0) -40f else 140f, 80f, false,
                            topLeft = c - Offset(r, r), size = Size(r * 2, r * 2), style = Stroke(w(2f)))
                    }
                }
                // head + wireframe sphere
                drawCircle(Brush.radialGradient(listOf(accent.copy(alpha = 0.22f), Color(0xEB08081A)),
                    center = Offset(w(-30f), w(-40f)), radius = R), radius = R, center = Offset.Zero)
                val headClip = Path().apply { addOval(Rect(Offset.Zero, R)) }
                clipPath(headClip) {
                    for (i in 1 until 8) {
                        val lat = -PI.toFloat() / 2 + i / 8f * PI.toFloat() + gy * 0.2f
                        val y = sin(lat) * R; val rx = cos(lat) * R
                        if (rx > 0) drawOval(line.copy(alpha = 0.2f), topLeft = Offset(-rx, y - rx * 0.18f), size = Size(rx * 2, rx * 0.36f), style = Stroke(w(0.9f)))
                    }
                    for (i in 0 until 10) {
                        val lon = i / 10f * PI.toFloat() + gx * 0.35f + sin(time * 0.6f) * 0.08f
                        val rx = abs(cos(lon)) * R
                        drawOval(line.copy(alpha = if (sin(lon) > 0) 0.2f else 0.07f), topLeft = Offset(-rx, -R), size = Size(rx * 2, R * 2), style = Stroke(w(0.9f)))
                    }
                }
                drawCircle(line, radius = R, center = Offset.Zero, style = Stroke(w(2.8f)))
                // tuft + bow
                val tuft = Path().apply {
                    moveTo(w(-14f), w(-98f)); quadraticTo(w(-10f), w(-126f), w(6f), w(-122f)); quadraticTo(w(-4f), w(-112f), w(2f), w(-100f))
                    moveTo(w(4f), w(-100f)); quadraticTo(w(14f), w(-122f), w(26f), w(-112f))
                }
                drawPath(tuft, line, style = Stroke(w(2.4f), cap = StrokeCap.Round))
                translate(w(40f), w(-86f)) {
                    rotate(20f + sin(time * 2) * 3f, pivot = Offset.Zero) {
                        for (side in listOf(-1f, 1f)) {
                            val bow = Path().apply {
                                moveTo(0f, 0f); quadraticTo(side * w(20f), w(-16f), side * w(24f), 0f); quadraticTo(side * w(20f), w(16f), 0f, 0f)
                            }
                            drawPath(bow, pink, style = Stroke(w(2.4f)))
                        }
                        drawCircle(pink.copy(alpha = 0.9f), w(4.5f), Offset.Zero)
                    }
                }
                // face mask
                translate(gx * w(5f), w(6f)) {
                    val mask = Path().apply {
                        moveTo(0f, w(-38f)); cubicTo(w(-18f), w(-70f), w(-78f), w(-66f), w(-76f), w(-18f))
                        cubicTo(w(-74f), w(22f), w(-52f), w(50f), w(-30f), w(66f)); cubicTo(w(-16f), w(78f), w(16f), w(78f), w(30f), w(66f))
                        cubicTo(w(52f), w(50f), w(74f), w(22f), w(76f), w(-18f)); cubicTo(w(78f), w(-66f), w(18f), w(-70f), 0f, w(-38f)); close()
                    }
                    drawPath(mask, accent.copy(alpha = 0.1f))
                    drawPath(mask, line.copy(alpha = 0.85f), style = Stroke(w(2f)))
                    for (side in listOf(-1f, 1f)) drawCircle(Brush.radialGradient(listOf(pink.copy(alpha = 0.5f), Color.Transparent),
                        center = Offset(side * w(50f), w(26f)), radius = w(18f)), w(18f), Offset(side * w(50f), w(26f)))
                    // eyes
                    val open = (1 - blink).coerceAtLeast(0.05f) * if (state == "listening") 1.1f else 1f
                    for (side in listOf(-1f, 1f)) {
                        val ec = Offset(side * w(30f), w(-12f))
                        if (open > 0.2f) {
                            drawOval(line, topLeft = ec - Offset(w(14f), w(17f) * open), size = Size(w(28f), w(34f) * open), style = Stroke(w(2f)))
                            val ic = ec + Offset(gx * w(5f), gy * w(4f) + w(1f))
                            drawCircle(Brush.radialGradient(listOf(Color.White, accent, accent.copy(alpha = 0.3f)), center = ic, radius = w(10.5f)), w(10.5f) * open.coerceAtMost(1f), ic)
                            drawCircle(Color(0xF205050F), w(5f) * open.coerceAtMost(1f), ic)
                            drawCircle(Color.White, w(2.6f), ic + Offset(w(-3.5f), w(-4f)))
                        } else {
                            drawArc(line, 200f, 140f, false, topLeft = ec - Offset(w(11f), w(7f)), size = Size(w(22f), w(22f)), style = Stroke(w(2.6f)))
                        }
                        // lashes + brow
                        val lx = ec.x + side * w(13f); val ly = ec.y - w(10f) * open
                        drawLine(line, Offset(lx, ly), Offset(lx + side * w(7f), ly - w(5f)), w(2f), StrokeCap.Round)
                        val by = ec.y - w(34f) + if (state == "listening") w(-4f) else 0f
                        val brow = Path().apply { moveTo(ec.x - side * w(10f), by + w(2f)); quadraticTo(ec.x, by - w(4f), ec.x + side * w(12f), by + w(1f)) }
                        drawPath(brow, line, style = Stroke(w(2.4f), cap = StrokeCap.Round))
                        // glasses
                        drawCircle(line, w(25f), ec, style = Stroke(w(3f)))
                    }
                    drawPath(Path().apply { moveTo(w(-6f), w(-16f)); quadraticTo(0f, w(-22f), w(6f), w(-16f)) }, line, style = Stroke(w(3f)))
                    drawLine(line, Offset(w(-55f), w(-16f)), Offset(w(-74f), w(-22f)), w(3f))
                    drawLine(line, Offset(w(55f), w(-16f)), Offset(w(74f), w(-22f)), w(3f))
                    // muzzle, nose, mouth
                    drawOval(accent.copy(alpha = 0.08f), topLeft = Offset(w(-36f), w(14f)), size = Size(w(72f), w(52f)))
                    drawOval(line.copy(alpha = 0.75f), topLeft = Offset(w(-36f), w(14f)), size = Size(w(72f), w(52f)), style = Stroke(w(1.8f)))
                    for (side in listOf(-1f, 1f)) drawOval(line, topLeft = Offset(side * w(6f) - w(3f), w(24f)), size = Size(w(6f), w(4.4f)))
                    if (mouth > 0.08f) {
                        val mw = w(14f - mouth * 3f); val mh = w(4f + mouth * 15f)
                        val m = Path().apply {
                            moveTo(-mw, w(42f)); quadraticTo(0f, w(40f), mw, w(42f))
                            quadraticTo(mw + w(2f), w(42f) + mh, 0f, w(44f) + mh); quadraticTo(-mw - w(2f), w(42f) + mh, -mw, w(42f)); close()
                        }
                        drawPath(m, Color(0xE6140520)); drawPath(m, pink, style = Stroke(w(2.2f)))
                    } else {
                        val m = Path().apply { moveTo(w(-15f), w(40f) - smile * w(3f)); quadraticTo(0f, w(50f) + smile * w(7f), w(15f), w(40f) - smile * w(3f)) }
                        drawPath(m, pink, style = Stroke(w(2.4f), cap = StrokeCap.Round))
                    }
                }
                // thinking bubble
                if (state == "thinking") {
                    drawCircle(line.copy(alpha = 0.9f), w(4f), Offset(w(104f), w(-104f)), style = Stroke(w(1.8f)))
                    drawCircle(line.copy(alpha = 0.9f), w(7f), Offset(w(118f), w(-122f)), style = Stroke(w(1.8f)))
                    drawOval(line.copy(alpha = 0.9f), topLeft = Offset(w(120f), w(-170f)), size = Size(w(60f), w(40f)), style = Stroke(w(1.8f)))
                    for (i in 0..2) drawCircle(accent.copy(alpha = (0.3f + 0.7f * maxOf(0f, sin(time * 6 - i * 0.8f)))), w(3.6f), Offset(w(138f + i * 12f), w(-150f)))
                }
            }
        }
    }
}

package com.nv.assistant.ui

import android.Manifest
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.nv.assistant.AppVisibility
import com.nv.assistant.Core
import com.nv.assistant.CoreClient
import com.nv.assistant.Link
import com.nv.assistant.NVApp
import com.nv.assistant.NVService
import com.nv.assistant.NotifListener
import com.nv.assistant.PhoneTools
import com.nv.assistant.Prefs

private val BG = Color(0xFF05060B)
private val PANEL = Color(0xFF10121F)
private val LINE = Color(0x33968CFF)
private val TEXT = Color(0xFFE8E9F5)
private val MUTED = Color(0xFF8B8FB3)
private val VIOLET = Color(0xFF8B5CF6)
private val CYAN = Color(0xFF22D3EE)

class MainActivity : ComponentActivity() {
    private lateinit var prefs: Prefs
    private val perms = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        if (Prefs(this).paired) NVService.start(this)   // mic just granted → start always-on "Hey Envy"
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        intent?.getStringExtra("nv_urls")?.let { prefs.urls = it.split(",") }
        intent?.getStringExtra("nv_debug_wav")?.let { path ->
            kotlin.concurrent.thread { com.nv.assistant.DebugLog.d("debug wav: " + (application as NVApp).voice.engine.debugWav(path)) }
        }       // set by the laptop installer (adb)
        val app = application as NVApp
        if (Core.client == null) Core.client = CoreClient(this, PhoneTools(this), app.voice)
        app.voice.onFinalText = { Core.client?.say(it) }
        app.voice.onSpeechDone = null  // follow-up listening is handled inside Voice (works in background too)
        askPermissions()
        if (prefs.paired) NVService.start(this)
        intent?.getStringExtra("nv_code")?.let { code -> Core.client?.pair(code, prefs.urls); NVService.start(this) }
        setContent {
            MaterialTheme(colorScheme = darkColorScheme(primary = VIOLET, background = BG, surface = PANEL)) {
                Root(prefs, app)
            }
        }
    }

    override fun onResume() { super.onResume(); AppVisibility.foreground = true }
    override fun onPause() { super.onPause(); AppVisibility.foreground = false }

    fun askPermissions() {
        val list = mutableListOf(
            Manifest.permission.RECORD_AUDIO, Manifest.permission.CAMERA, Manifest.permission.READ_CONTACTS, Manifest.permission.CALL_PHONE,
            Manifest.permission.SEND_SMS, Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION
        )
        if (Build.VERSION.SDK_INT >= 33) list += Manifest.permission.POST_NOTIFICATIONS
        perms.launch(list.toTypedArray())
    }

    fun openOverlaySettings() = startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
    fun openNotificationAccess() = startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
    fun openBatterySettings() {
        val pm = getSystemService(PowerManager::class.java)
        if (!pm.isIgnoringBatteryOptimizations(packageName)) {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        } else startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
    }
}

@Composable
private fun Root(prefs: Prefs, app: NVApp) {
    var screen by remember { mutableStateOf(if (prefs.paired) "home" else "pair") }
    Box(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(Color(0xFF0B0A1E), BG, BG))).statusBarsPadding().navigationBarsPadding()) {
        when (screen) {
            "pair" -> PairScreen(prefs) { screen = "home" }
            "settings" -> SettingsScreen(prefs, onBack = { screen = "home" }, onUnpair = { prefs.unpair(); Core.client?.stop(); screen = "pair" })
            else -> HomeScreen(app, onSettings = { screen = "settings" })
        }
    }
}

@Composable
private fun StatusChip() {
    val link by Core.link.collectAsState()
    val (label, color) = when (link) {
        Link.ONLINE -> "Laptop connected" to Color(0xFF34D399)
        Link.CONNECTING -> "Connecting…" to Color(0xFFFBBF24)
        Link.PAIRING -> "Pairing…" to Color(0xFFFBBF24)
        Link.OFFLINE -> "Laptop offline" to Color(0xFFF87171)
    }
    Row(Modifier.clip(RoundedCornerShape(50)).background(PANEL).border(1.dp, LINE, RoundedCornerShape(50)).padding(horizontal = 12.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(8.dp).clip(CircleShape).background(color))
        Spacer(Modifier.width(8.dp))
        Text(label, color = MUTED, fontSize = 12.sp)
    }
}

@Composable
private fun HomeScreen(app: NVApp, onSettings: () -> Unit) {
    val state by Core.state.collectAsState()
    val level by Core.level.collectAsState()
    val msgs by Core.messages.collectAsState()
    val link by Core.link.collectAsState()
    val pending by Core.pendingConfirm.collectAsState()
    var input by remember { mutableStateOf("") }
    val listState = rememberLazyListState()
    LaunchedEffect(msgs.size, msgs.lastOrNull()?.text) { if (msgs.isNotEmpty()) listState.animateScrollToItem(msgs.size - 1) }

    val ctx = androidx.compose.ui.platform.LocalContext.current
    var bgRestricted by remember { mutableStateOf(false) }
    var batteryOpt by remember { mutableStateOf(false) }
    var noOverlay by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) {
        while (true) {
            val am = ctx.getSystemService(android.app.ActivityManager::class.java)
            val pm = ctx.getSystemService(android.os.PowerManager::class.java)
            bgRestricted = Build.VERSION.SDK_INT >= 28 && am.isBackgroundRestricted
            batteryOpt = !pm.isIgnoringBatteryOptimizations(ctx.packageName)
            noOverlay = !Settings.canDrawOverlays(ctx)
            kotlinx.coroutines.delay(2000)
        }
    }
    Column(Modifier.fillMaxSize().imePadding().padding(horizontal = 16.dp)) {
        if (bgRestricted || batteryOpt) {
            Column(Modifier.fillMaxWidth().padding(top = 8.dp).clip(RoundedCornerShape(12.dp)).background(Color(0x33F87171))
                .border(1.dp, Color(0x66F87171), RoundedCornerShape(12.dp)).padding(12.dp)) {
                Text("Android is limiting N-V in the background", color = Color(0xFFFECACA), fontWeight = FontWeight.SemiBold)
                if (bgRestricted) {
                    Text("1. Battery is set to Restricted → tap, then Battery → Unrestricted.", color = Color(0xFFFECACA), fontSize = 12.sp)
                    Button(onClick = { ctx.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${ctx.packageName}"))) },
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFF87171))) { Text("Open battery setting") }
                }
                if (batteryOpt) {
                    Text("${if (bgRestricted) "2" else "1"}. Battery optimisation is on → tap and choose Allow.", color = Color(0xFFFECACA), fontSize = 12.sp)
                    Button(onClick = {
                        try {
                            ctx.startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${ctx.packageName}")))
                        } catch (e: Exception) {
                            ctx.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
                        }
                    }, colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFF87171))) { Text("Allow running in background") }
                }
            }
        }
        if (noOverlay && !bgRestricted && !batteryOpt) {
            Column(Modifier.fillMaxWidth().padding(top = 8.dp).clip(RoundedCornerShape(12.dp)).background(Color(0x33F59E0B))
                .border(1.dp, Color(0x66F59E0B), RoundedCornerShape(12.dp)).padding(12.dp)) {
                Text("Make \"Hey Envy\" come back by itself", color = Color(0xFFFDE68A), fontWeight = FontWeight.SemiBold)
                Text("After a restart or update Android keeps the mic off until N-V is opened. Allow \"Display over other " +
                     "apps\" (and on vivo also \"Display pop-up windows while running in background\") so she can switch it back on.",
                    color = Color(0xFFFDE68A), fontSize = 12.sp)
                Button(onClick = {
                    ctx.startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:${ctx.packageName}")))
                }, colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFF59E0B))) { Text("Open setting") }
            }
        }
        Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("N-V", color = Color(0xFFC4B5FD), fontWeight = FontWeight.Bold, fontSize = 20.sp, letterSpacing = 6.sp)
            Spacer(Modifier.weight(1f))
            StatusChip()
            Spacer(Modifier.width(8.dp))
            Text("⚙", color = MUTED, fontSize = 22.sp, modifier = Modifier.clickable { onSettings() }.padding(6.dp))
        }
        MonkeyAvatar(if (link == Link.OFFLINE && state == "idle") "offline" else state, level, Modifier.fillMaxWidth().height(250.dp))
        Text(state.uppercase(), color = Color(0xFFA78BFA), fontFamily = FontFamily.Monospace, fontSize = 11.sp, letterSpacing = 5.sp,
            modifier = Modifier.align(Alignment.CenterHorizontally))
        Spacer(Modifier.height(8.dp))
        LazyColumn(state = listState, modifier = Modifier.weight(1f).fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(PANEL.copy(alpha = 0.7f))
            .border(1.dp, LINE, RoundedCornerShape(14.dp)).padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (msgs.isEmpty()) item { Text("Tap the mic and talk. Try \"open VS Code on my laptop\" or \"what's the status?\"", color = MUTED, fontSize = 13.sp) }
            items(msgs) { m ->
                val you = m.who == "you"
                Row {
                    Text(if (you) "YOU" else "N-V", color = if (you) CYAN else Color(0xFFA78BFA), fontFamily = FontFamily.Monospace,
                        fontSize = 11.sp, modifier = Modifier.width(44.dp).padding(top = 2.dp))
                    Text(m.text, color = TEXT, fontSize = 15.sp)
                }
            }
        }
        if (pending != null) {
            Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedButton(onClick = { Core.client?.confirm(false) }, modifier = Modifier.weight(1f)) { Text("Cancel") }
                Button(onClick = { Core.client?.confirm(true) }, modifier = Modifier.weight(1f)) { Text("Go ahead") }
            }
        }
        Row(Modifier.fillMaxWidth().padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(input, { input = it }, modifier = Modifier.weight(1f), placeholder = { Text("Tell N-V what to do…", color = MUTED) },
                singleLine = true, shape = RoundedCornerShape(12.dp),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = KeyboardActions(onSend = { Core.client?.say(input); input = "" }),
                colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = VIOLET, unfocusedBorderColor = LINE, focusedTextColor = TEXT, unfocusedTextColor = TEXT))
            Spacer(Modifier.width(10.dp))
            val listening = state == "listening"
            Box(Modifier.size(58.dp).clip(CircleShape)
                .background(Brush.radialGradient(if (listening) listOf(Color(0xFFA5F3FC), CYAN, Color(0xFF0E7490)) else listOf(Color(0xFFB8A3FF), VIOLET, Color(0xFF4C2FB8))))
                .clickable { if (listening) app.voice.cancelListening() else app.voice.listen() }, contentAlignment = Alignment.Center) {
                Text(if (listening) "■" else "🎤", fontSize = 22.sp, color = Color.White)
            }
        }
    }
}

@Composable
private fun PairScreen(prefs: Prefs, onPaired: () -> Unit) {
    var code by remember { mutableStateOf("") }
    var urls by remember { mutableStateOf(prefs.urls.joinToString(", ")) }
    val link by Core.link.collectAsState()
    val status by Core.status.collectAsState()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    LaunchedEffect(link) { if (link == Link.ONLINE && prefs.paired) onPaired() }
    Column(Modifier.fillMaxSize().padding(24.dp).verticalScroll(rememberScrollState()), horizontalAlignment = Alignment.CenterHorizontally) {
        MonkeyAvatar("idle", 0f, Modifier.fillMaxWidth().height(230.dp))
        Text("Pair with N-V Core", color = TEXT, fontSize = 22.sp, fontWeight = FontWeight.SemiBold)
        Spacer(Modifier.height(6.dp))
        Text("On the laptop: open the N-V dashboard → Devices → Generate pairing code.", color = MUTED, fontSize = 13.sp)
        Spacer(Modifier.height(18.dp))
        OutlinedTextField(code, { if (it.length <= 6) code = it.filter(Char::isDigit) }, label = { Text("6-digit code") }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword), modifier = Modifier.fillMaxWidth(),
            colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = VIOLET, unfocusedBorderColor = LINE, focusedTextColor = TEXT, unfocusedTextColor = TEXT))
        Spacer(Modifier.height(10.dp))
        OutlinedTextField(urls, { urls = it }, label = { Text("Laptop address(es)") }, singleLine = true, modifier = Modifier.fillMaxWidth(),
            colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = VIOLET, unfocusedBorderColor = LINE, focusedTextColor = TEXT, unfocusedTextColor = TEXT))
        Spacer(Modifier.height(16.dp))
        Button(onClick = {
            Core.client?.pair(code, urls.split(",").map { it.trim() }.filter { it.startsWith("ws") })
            NVService.start(ctx)
        }, enabled = code.length == 6, modifier = Modifier.fillMaxWidth().height(50.dp),
            colors = ButtonDefaults.buttonColors(containerColor = VIOLET)) { Text("Pair") }
        Spacer(Modifier.height(12.dp))
        Text(status, color = MUTED, fontSize = 12.sp)
    }
}

@Composable
private fun SettingsScreen(prefs: Prefs, onBack: () -> Unit, onUnpair: () -> Unit) {
    val act = androidx.compose.ui.platform.LocalContext.current as MainActivity
    var speak by remember { mutableStateOf(prefs.speakReplies) }
    var conv by remember { mutableStateOf(prefs.conversation) }
    var rate by remember { mutableFloatStateOf(prefs.speechRate) }
    var urls by remember { mutableStateOf(prefs.urls.joinToString(", ")) }
    val status by Core.status.collectAsState()
    Column(Modifier.fillMaxSize().padding(20.dp).verticalScroll(rememberScrollState())) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("←", color = TEXT, fontSize = 24.sp, modifier = Modifier.clickable { onBack() }.padding(end = 12.dp))
            Text("Settings", color = TEXT, fontSize = 22.sp, fontWeight = FontWeight.SemiBold)
        }
        Spacer(Modifier.height(16.dp))
        Section("Voice") {
            ToggleRow("Speak replies", speak) { speak = it; prefs.speakReplies = it }
            var wake by remember { mutableStateOf(prefs.wake) }
            ToggleRow("Always listen for \"Hey Envy\" (background)", wake) {
                wake = it; prefs.wake = it
                val v = (act.application as NVApp).voice
                if (it) NVService.start(act) else v.stopAlwaysOn()
            }
            ToggleRow("Keep listening after she replies", conv) { conv = it; prefs.conversation = it }
            Text("Speaking pace ${"%.2f".format(rate)}", color = MUTED, fontSize = 13.sp)
            Slider(rate, { rate = it }, valueRange = 0.7f..1.6f, onValueChangeFinished = { prefs.speechRate = rate })
        }
        Section("Connection") {
            Text(status, color = MUTED, fontSize = 12.sp)
            OutlinedTextField(urls, { urls = it }, label = { Text("Laptop address(es)") }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = VIOLET, unfocusedBorderColor = LINE, focusedTextColor = TEXT, unfocusedTextColor = TEXT))
            Spacer(Modifier.height(8.dp))
            OutlinedButton(onClick = { prefs.urls = urls.split(",").map { it.trim() }; Core.client?.stop(); Core.client?.start() }) { Text("Save & reconnect") }
        }
        Section("Permissions") {
            Text("Calls, contacts, SMS, location and mic are asked at start. These need a manual switch:", color = MUTED, fontSize = 12.sp)
            Spacer(Modifier.height(6.dp))
            OutlinedButton(onClick = { act.askPermissions() }, modifier = Modifier.fillMaxWidth()) { Text("Grant app permissions") }
            OutlinedButton(onClick = { act.openOverlaySettings() }, modifier = Modifier.fillMaxWidth()) { Text("Allow 'Display over other apps'") }
            OutlinedButton(onClick = { act.openNotificationAccess() }, modifier = Modifier.fillMaxWidth()) {
                Text(if (NotifListener.enabled(act)) "Notification access ✓" else "Allow notification access")
            }
            OutlinedButton(onClick = { act.openBatterySettings() }, modifier = Modifier.fillMaxWidth()) { Text("Don't let battery saver kill N-V") }
        }
        Section("Device") {
            OutlinedButton(onClick = onUnpair, modifier = Modifier.fillMaxWidth()) { Text("Unpair this phone", color = Color(0xFFF87171)) }
        }
    }
}

@Composable
private fun Section(title: String, content: @Composable () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(bottom = 14.dp).clip(RoundedCornerShape(14.dp)).background(PANEL).border(1.dp, LINE, RoundedCornerShape(14.dp)).padding(14.dp)) {
        Text(title.uppercase(), color = MUTED, fontSize = 11.sp, letterSpacing = 3.sp)
        Spacer(Modifier.height(8.dp))
        content()
    }
}

@Composable
private fun ToggleRow(label: String, value: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, color = TEXT, modifier = Modifier.weight(1f))
        Switch(value, onChange)
    }
}

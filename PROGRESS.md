# N-V (formerly NISH) — Progress log

Assistant renamed **NISH → N-V** (pronounced "Envy") at the user's request. Package: `nv/`. Wake: "Hey Envy" / "Envy".
User-requested personality: energetic, vibing butler + multi-domain genius; calls the user by the title in settings.

## How to run
```
cd C:\Users\aakas\Downloads\NISH
.venv\Scripts\pythonw.exe -m nv            # N-V Core: voice + tray icon, runs hidden. Dashboard/face open on request:
                                           #   "Envy, open your dashboard" / "Envy, show your face" / tray menu
.venv\Scripts\python.exe -m nv --show      # also open the dashboard immediately
.venv\Scripts\python.exe -m nv.cli         # text chat (no voice)
.venv\Scripts\python.exe scripts\nv_say.py "what's the status"   # send a command to the running Core
.venv\Scripts\python.exe -m pytest         # tests (unit + live LLM + device E2E)
```
Phone: N-V app (com.nv.assistant) installed on vivo T3 5G (Android 16), paired, connects over Wi-Fi
(ws://192.168.31.137:8765) or USB (`adb reverse tcp:8765 tcp:8765`). Rebuild: `cd android; .\gradlew.bat assembleDebug`
(JAVA_HOME = MS JDK 17; SDK at C:\Users\aakas\Android\Sdk), install: `adb install -r app\build\outputs\apk\debug\app-debug.apk`.

## Phase 0 — Inspect ✅
i5-13420H, 16 GB RAM (usually 85–98 % used!), RTX 2050 4 GB, Win 11, Python 3.11.9, Node 24, JDK 17, Ollama 0.35.
Model: `qwen3:4b-instruct-2507-q4_K_M`, `num_gpu: 99` (100 % GPU, 3.2 GB at 8k ctx), flash-attn + q8 KV
(user env vars OLLAMA_FLASH_ATTENTION=1, OLLAMA_KV_CACHE_TYPE=q8_0). Embeddings: `nomic-embed-text` forced to CPU
(`num_gpu: 0`) so it never evicts the brain. Old MAX/FOX projects: reused Piper voices + pycaw approach only.

## Phase 1 — Brain + Windows tools ✅
Provider abstraction (Ollama default; optional OpenAI/Gemini via .env). Orchestrator: LLM → JSON tool call →
jsonschema validation → risk (SAFE/CONFIRM/BLOCKED) → execute → reply. Guards added after real-use bugs:
- **Fast intent router** (`nv/core/fastpath.py`): common commands (pause, volume, open/close app, status, screenshot,
  tabs, undo/save, remember/forget, shutdown…) map straight to validated tool calls — 2–250 ms, no LLM.
- **False-claim guard**: a command answered with "done/paused/opened…" but no tool call is retried; never spoken.
- **Fresh-facts guard**: "who is the president / CEO / latest / price / news / today…" → live search BEFORE answering
  (model knowledge is 2024). Verified: "Donald Trump … 47th president since Jan 20 2025".
- **Anti-repeat guard**: model may not answer a different message with its previous reply verbatim.
- Terminal device errors ("Your phone is offline, Boss.") are spoken verbatim.
Tools (≈60): apps (resolver over Start Menu + Store apps + aliases), system status (instant templated sentence),
media, volume, **Spotify play that really plays** (Spotify quick search Ctrl+K → Shift+Enter, every keystroke only
while Spotify is foreground, verified via window title "Artist - Song"), YouTube play (top video), browser search/tabs,
focus app, edit text (undo/save/select-all…), type into app, Gmail compose/send (send=CONFIRM), WhatsApp desktop send
(CONFIRM), files (create/rename/move/copy/delete→Recycle Bin, search, open in VS Code; deletes/overwrites/bulk CONFIRM,
system dirs BLOCKED), web search (DDG via ddgs, google→bing→auto backends, warm client ≈0.7 s), read_webpage,
get_news, weather (Open-Meteo), currency (Frankfurter), memory tools, dashboard show/hide, phone tools.

## Phase 2 — Voice ✅ (accuracy work ongoing)
openWakeWord (hey_jarvis stand-in) + **transcript wake** ("Envy"/"Hey Envy"/"N-V" anywhere at the start, VAD-gated
Whisper) + always-listen filter (requests/questions accepted without wake word, chatter ignored) + follow-up window.
Silero VAD (ONNX, no torch). faster-whisper: GPU `small.en` int8_float16 if CUDA libs present, else `base.en` int8 CPU.
Vocabulary prompt includes installed app names. **Low-confidence commands are confirmed** ("did you say …?").
Piper TTS (en_US-hfc_female-medium, pace 0.82), persistent output stream, barge-in, push-to-talk Ctrl+Alt+N.
Mic: Windows mic was muted (unmuted with user consent); Intel SST mic outputs digital silence when nobody talks
(normal). Measured: idle CPU ≈1 % of total; "open Dashboard" by voice → 650 ms end-of-speech→audio.

## Phase 3 — Desktop UI ✅
FastAPI serves an HTML dashboard over a local WebSocket (token in data/ui_token, localhost only), shown in a
pywebview (WebView2) window + pystray tray. Hidden until asked. Views: avatar (default **wireframe monkey girl with
glasses**; cartoon girl and orb alternates; mesh face removed per user), conversation, mic, vitals (CPU/RAM/battery/VRAM),
phone card, activity log with risk badges, memory viewer with delete, devices + pairing code/QR, settings.

## Phase 4 — Memory / files / vision / proactive (partial)
✅ Memory: SQLite + nomic embeddings; remember/recall/list/forget (forget = CONFIRM), time-aware ("yesterday"),
sensitive-data guard, memories injected into context. Commands are NOT stored in conversation memory (temporary);
their effects persist. Verified: "Remember my laptop is called Beast" → "Your laptop is called Beast";
"What did I tell you yesterday about my project?" → recalled.
✅ Files + app control (see Phase 1 tools).
⬜ Vision (screen OCR / "what's on my screen" / click with confirm / form fill) — NOT built yet.
⬜ Proactive monitors (battery low, downloads, long tasks, reminders/timers on laptop, summaries) — NOT built yet
(settings toggles exist in the UI).

## Phase 5 — Core + device layer ✅
`/ws/device`: 6-digit one-time pairing code (5 min) → per-device token (SHA-256 stored), heartbeats (15 s),
offline after 45 s, command routing with ids/timeouts, phone→laptop requests, clear failure messages.
Binds 127.0.0.1 + LAN (+ Tailscale 100.64/10 if present), never 0.0.0.0; non-local HTTP is 403 except /api/health.
Simulated Android client `nv/device/sim_phone.py`; `tests/test_devices.py` E2E (pair, bad code/token, call Mom,
two-Rahuls disambiguation, phone→"open VS Code", offline message) — passing.
NOTE: Wi-Fi network profile is **Public** and pre-existing "Python" firewall rules allow inbound on Public. Suggest the
user switch the Wi-Fi to Private (Settings → Network → Wi-Fi → Private) — not changed by N-V.

## Phase 6 — Android client ✅ (first version installed)
Kotlin + Compose (AGP 8.7.3, Kotlin 2.0.21, compile/target 35, min 26). Foreground service (specialUse) with OkHttp
WebSocket, reconnect/backoff across addresses, boot receiver. Same monkey avatar. Voice: on-device SpeechRecognizer
→ automatic fallback to the standard recognizer (vivo has no offline English pack) + female TTS. Tools: call
(TelecomManager.placeCall, contact disambiguation), SMS (CONFIRM), WhatsApp (CONFIRM, opens chat), open app,
flashlight, alarm, timer, media, volume, navigate, location, battery, notifications (listener), find contact.
Verified live: paired; laptop→phone flashlight on/off + battery; user placed a real call via N-V.
Needs user taps on the phone: runtime permission prompts; Settings → "Display over other apps" (lets N-V open apps
from background); Notification access; battery "Don't optimise" (vivo kills background apps otherwise).

## 2026-10-03 — reliability + VoiceOS-style features + phone core + cameras
- **Supervisor** (`python -m nv.supervisor`, used by the Startup shortcut): restarts N-V on crash / failed start
  (verified: killed process → back in ~3 s). Startup errors now go to data/logs/nv.log (uvicorn log_config=None).
  Root cause of "not coming back": the server thread died silently on a cold start; plus overlong background-audio
  transcriptions (15–20 s). Idle clips > 8 s are skipped; idle clips use beam 1.
- **Speaker ID** (sherpa-onnx CAM++, local): "learn my voice" → 5 phrases (laptop or phone mic) → only the owner's
  voice triggers voice commands (mic button always works). Profile: data/voice_profile.npz. Not enrolled yet.
- **Dictation**: "start dictation" → cleaned text typed into the focused app (fillers/self-corrections removed by the
  local LLM: "Monday, sorry, Tuesday" → "Tuesday"); "new line", "delete that", "stop dictation".
- **Screen aware**: Windows built-in OCR (~0.3 s full screen, local) — look_at_screen (screen/window/selection),
  Ctrl+Alt+S circle-to-ask overlay, click_on_screen (CONFIRM).
- **Agent mode**: up to 8 chained steps; verified with stubs: Gmail flight → Calendar event → SMS Mom.
- **Web-app connectors** (user's own browser session, no keys): open_web_app, ask_ai_app (ChatGPT/Claude),
  calendar_add_event (pre-filled), gmail_search (reads results via OCR).
- **Phone core** (offline, sherpa-onnx AAR): local "Hey/Hi/Okay Envy" keyword spotter, Moonshine-base ASR, Piper
  hfc_female voice, PhoneBrain intents + DuckDuckGo/Wikipedia answers. Laptop reachable → laptop brain; else phone.
  Models (~360 MB) pushed via adb to /sdcard/Android/data/com.nv.assistant/files/models or auto-downloaded from
  Core (/phone/models/*, device-token auth).
- **Cameras**: laptop webcam (OpenCV) camera_photo, camera_look (MobileNetV2 objects + OCR + YuNet faces + QR),
  camera_scan_qr, presence_mode (welcome back / optional auto-lock, off by default). Phone: CameraX activity —
  phone_take_photo (countdown → Pictures/N-V), phone_look (photo analysed on the laptop).
- Echo filter, laptop/phone dedupe, offline mode ("go offline" until "Hey Envy"), live-reading guard (no invented %).
- **Phone blocker**: Android has N-V on "Restricted" background mode (RUN_ANY_IN_BACKGROUND=ignore) → service can't
  be foreground → mic silenced whenever N-V isn't on screen. User must set Battery → Unrestricted + Autostart.
  App shows a "Fix background listening" banner. Latest APK (cameras) built, not installed (phone unplugged).
- **Resolved (20:48)**: user set background = allowed + battery optimisation off; v3.0 installed over USB.
  Verified with phone on the home screen: local wake word → command audio → Core STT → reply spoken on phone.
  Diagnostics: DebugLog.kt writes /sdcard/Android/data/com.nv.assistant/files/debug.log (vivo hides app logcat).
  Self-test: `adb shell am start -n com.nv.assistant/.ui.MainActivity --es nv_debug_wav <wav on phone>`.
  OTA: phone checks /phone/app/latest on connect and offers newer laptop builds (bump versionCode).
- **21:20 fixes (v7)**: phone KWS missed the owner's accent → online, every idle phrase ≤9 s also goes to Core
  ("wake" mode, greedy Whisper) and offline a Moonshine transcript check backs up the KWS; more KWS variants.
  Wake regex learned accent spellings (A-N-V, Anbi, Ambi, A and V/B, K and B, Yay/Hey …). Android 16 blocks a
  background-started mic FGS (after reboot/update/kill) → BootReceiver also on MY_PACKAGE_REPLACED + invisible
  StartActivity trampoline (needs "Display over other apps", already allowed). Laptop: prompt fitted to num_ctx
  (8471-token overflow → "brain offline"), battery % removed from context (parroting), invented readings stripped
  after retry, no follow-up window after "I don't understand", time/date answered from the clock, noise
  hallucinations ("SSSS…") dropped. Laptop Intel SST mic still drops to digital silence at times (hardware/DSP).

## Where things are stored
Code: C:/Users/aakas/Downloads/NISH · settings: config/settings.yaml (+ data/settings.override.yaml) · memory:
data/memory.db · voice profile: data/voice_profile.npz · paired devices: data/devices.json · logs: data/logs/ ·
screenshots & laptop photos: C:/Users/aakas/Pictures/N-V · files created by voice: Desktop by default ·
models: models/ (Whisper in ~/.cache/huggingface) · Android source: android/ · APK:
android/app/build/outputs/apk/debug/app-debug.apk · phone photos: Gallery → Pictures/N-V.

## Known issues / next
- Accent accuracy: GPU Whisper small.en being enabled (CUDA libs download); keep tuning `voice.min_confidence`.
- Vision + proactive features (Phase 4 remainder).
- Custom "hey envy" openWakeWord model: see docs/WAKEWORD.md (to write).
- Not yet tested on device: phone_take_photo / phone_look, phone fully-offline mode (laptop off).
- Recommend voice enrollment ("Envy, learn my voice") so TV/background voices are ignored.

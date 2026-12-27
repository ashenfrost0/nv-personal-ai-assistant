# N-V — project context for Claude Code sessions

N-V = the user's personal voice-first assistant (female, JARVIS/FRIDAY-inspired) controlling their **Windows laptop**
and **Android phone** through one shared **N-V Core**. Real working app, not a demo. Read `PROGRESS.md` first.

## Personality
Energetic, upbeat, vibing, confident genius with warmth; slightly futuristic. Expert in EE/electronics/embedded,
mechanical, physics/science, maths, coding, cybersecurity (defensive), networking/communication, finance (explain/analyse,
no personal buy/sell instructions). Calls the user "Boss" occasionally (not every line). Short spoken replies, no markdown.
Never says "How can I assist you?". Confirms briefly ("Done.", "Chrome is open, Boss."). Keeps conversational context
("close Spotify" → "actually open it again" → reopens Spotify).

## Hard rules
- Free / open-source / local only. **Zero API keys required.** No paid APIs, cloud, subscriptions, or sign-ins.
  Optional OpenAI/Gemini providers exist behind the provider interface but are never required.
- Brain: Ollama local (`qwen3:4b-instruct-2507-q4_K_M`, forced 100% onto the RTX 2050 via `num_gpu: 99`).
- STT faster-whisper (fallback Vosk). TTS Piper, female voice. Wake word openWakeWord (NOT Porcupine). Always also a mic
  button + global push-to-talk hotkey.
- LLM never runs shell commands. Flow: user → LLM → JSON tool call → schema validation → permission check → execute →
  result → reply. Tools have risk levels: SAFE (run), CONFIRM (ask first: shutdown/restart/delete/overwrite/bulk file
  ops/sending messages/killing unknown processes/clicking), BLOCKED (formatting drives, security/AV settings, registry,
  bypassing OS/Android permissions).
- Deletions → Recycle Bin only. No hard-coded secrets (.env + `config/.env.example`).
- Screen contents never leave the machine unless the user explicitly configures an external service.
- Networking: LAN WebSocket with device-token auth, heartbeats, auto-reconnect. Remote only via Tailscale. Never bind
  0.0.0.0 / never expose to the public internet.
- Memory stores only useful, non-sensitive things (unless asked). User can list/delete memories.
- Proactive features configurable + rate-limited.
- Real-time info must come from real sources (DuckDuckGo via `ddgs`, Open-Meteo, Frankfurter) — never invented.

## Layout (python package `nv/`)
core/ (orchestrator, conversation, events, speech) · ai/ (provider iface, ollama, openai_compat, prompts, parsing) ·
tools/ (base, registry+validation, confirm) · computer/ (apps resolver, system, media, inputs, tools) · web/ (search,
realtime, tools) · voice/ · tts/ · vision/ · memory/ · device/ · server/ · proactive/ · desktop/ · android/ (Kotlin) ·
config/ (settings.yaml, aliases.yaml, .env.example) · tests/ (pytest) · scripts/ (benchmarks, setup).

## Working rules
- Build order: Phase 0 inspect → 1 brain+Windows tools → 2 voice → 3 desktop UI → 4 memory/files/vision/proactive →
  5 Core+device layer (+simulated Android client) → 6 Android app. Finish + test each phase before the next.
- Never claim something works without running it. Update PROGRESS.md after every phase.
- Tests: `.venv\Scripts\python.exe -m pytest` (unit + live LLM); `-m desktop` performs real desktop actions and must
  never touch windows the user already has open.
- Machine: i5-13420H, 16 GB RAM (often ~85% used), RTX 2050 4 GB, Win 11, Python 3.11.9 venv at `.venv`.

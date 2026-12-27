# Training a custom "Hey Envy" wake word (free, openWakeWord)

N-V already wakes on "Envy" / "Hey Envy" through **transcript wake** (VAD + Whisper), and on the pretrained
openWakeWord model **"hey jarvis"** as a low-CPU stand-in. A dedicated "hey_envy" model makes wake-ups faster
(≈80 ms, no Whisper pass) and works well with an Indian accent if you add your own recordings.

## 1. Train (≈1 hour, free Google Colab, no payment)
1. Open the official notebook: https://github.com/dscripka/openWakeWord → `notebooks/automatic_model_training.ipynb`
   ("Open in Colab"). A free Google account is needed for Colab only; nothing is uploaded from your laptop.
2. Runtime → Change runtime type → **T4 GPU**.
3. In the config cell set:
   ```
   target_phrase: ["hey envy", "envy"]
   model_name: "hey_envy"
   n_samples: 20000          # synthetic positives generated with Piper TTS (many voices/accents)
   n_samples_val: 2000
   steps: 50000
   ```
4. Run all cells. Download `hey_envy.onnx` at the end.

### Better accuracy for your voice (recommended)
Record ~30 clips of yourself saying "hey envy" (1–2 s each, quiet room + a few with background noise), e.g. with
`python scripts\record_wake.py` (or any recorder, 16 kHz mono WAV), upload them to the notebook's
`positive_train` folder before training. Real Indian-English samples noticeably reduce misses.

## 2. Install
Copy the file to `NISH\models\wakeword\hey_envy.onnx`. N-V loads it automatically
(`config/settings.yaml → wakeword.custom_model_path`) alongside the stand-in; set
`wakeword.models: []` to drop "hey jarvis".

## 3. Tune
Dashboard → Settings → Wake word → **Wake sensitivity** (default 0.5). Lower = triggers more easily (more false
wakes), higher = stricter. Check `data/logs/nv.log` for `wake word:` lines while testing.

"""Laptop camera skills — all local (OpenCV + small ONNX models), images never leave the machine.

  photo        capture + save to Pictures/N-V
  look         objects (MobileNetV2, ImageNet 1000 classes) + text held up to the camera (Windows OCR) + faces (YuNet)
  scan_qr      decode QR codes
  presence     optional watcher: greet when the owner comes back, optionally lock when they walk away
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

from ..config import MODELS_DIR

log = logging.getLogger("nv.camera")
VDIR = MODELS_DIR / "vision"
_cam_lock = threading.Lock()


def grab(warmup_frames: int = 6, index: int = 0):
    """One good frame from the webcam (first frames are often dark while auto-exposure settles)."""
    import cv2

    with _cam_lock:
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            raise RuntimeError("I can't open the camera (in use by another app, or blocked in Windows privacy settings).")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        frame = None
        for _ in range(warmup_frames):
            ok, f = cap.read()
            if ok:
                frame = f
        cap.release()
    if frame is None:
        raise RuntimeError("The camera didn't return an image.")
    return frame


def save_photo(frame, folder: Path) -> Path:
    import cv2

    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"photo_{datetime.now():%Y%m%d_%H%M%S}.jpg"
    cv2.imwrite(str(p), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return p


# ---------------------------------------------------------------------- faces
_face = None


def faces(frame) -> list[tuple[int, int, int, int, float]]:
    import cv2

    global _face
    h, w = frame.shape[:2]
    if _face is None:
        _face = cv2.FaceDetectorYN.create(str(VDIR / "face_yunet.onnx"), "", (w, h), 0.8, 0.3, 5000)
    _face.setInputSize((w, h))
    _, det = _face.detect(frame)
    if det is None:
        return []
    return [(int(d[0]), int(d[1]), int(d[2]), int(d[3]), float(d[-1])) for d in det]


# ---------------------------------------------------------------------- objects
_cls = None
_labels: list[str] = []


def objects(frame, top: int = 3) -> list[tuple[str, float]]:
    import cv2
    import onnxruntime as ort

    global _cls, _labels
    if _cls is None:
        _cls = ort.InferenceSession(str(VDIR / "mobilenetv2.onnx"), providers=["CPUExecutionProvider"])
        _labels = [l.split(" ", 1)[1].split(",")[0].strip() for l in
                   (VDIR / "imagenet_labels.txt").read_text(encoding="utf-8").splitlines() if " " in l]
    h, w = frame.shape[:2]
    s = min(h, w)
    crop = frame[(h - s) // 2:(h + s) // 2, (w - s) // 2:(w + s) // 2]          # centre square (what you hold up)
    img = cv2.cvtColor(cv2.resize(crop, (224, 224)), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    img = (img - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    x = img.transpose(2, 0, 1)[None].astype(np.float32)
    logits = _cls.run(None, {_cls.get_inputs()[0].name: x})[0][0]
    p = np.exp(logits - logits.max())
    p /= p.sum()
    idx = p.argsort()[::-1][:top]
    return [(_labels[i], float(p[i])) for i in idx]


# ---------------------------------------------------------------------- QR
def scan_qr(frame) -> list[str]:
    import cv2

    det = cv2.QRCodeDetector()
    try:
        ok, texts, _, _ = det.detectAndDecodeMulti(frame)
        return [t for t in texts if t] if ok else []
    except Exception:  # noqa: BLE001
        t, _, _ = det.detectAndDecode(frame)
        return [t] if t else []


async def read_text(frame) -> str:
    import cv2
    from PIL import Image

    from . import screen

    img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    lines = await screen.ocr(img)
    return "\n".join(l.text for l in lines)[:1500]


# ---------------------------------------------------------------------- presence
class Presence:
    """Every few seconds: is someone in front of the laptop? Greets on return; optional lock after leaving."""

    def __init__(self, on_return, on_away, interval_s: float = 6.0, away_after_s: float = 180.0):
        self.on_return, self.on_away = on_return, on_away
        self.interval_s, self.away_after_s = interval_s, away_after_s
        self.running = False
        self._last_seen = time.time()
        self._away = False

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        threading.Thread(target=self._loop, daemon=True, name="presence").start()

    def stop(self) -> None:
        self.running = False

    def _loop(self) -> None:
        while self.running:
            try:
                f = grab(warmup_frames=3)
                if faces(f):
                    if self._away and time.time() - self._last_seen > self.away_after_s:
                        self.on_return(time.time() - self._last_seen)
                    self._away = False
                    self._last_seen = time.time()
                elif not self._away and time.time() - self._last_seen > self.away_after_s:
                    self._away = True
                    self.on_away()
            except Exception as e:  # noqa: BLE001
                log.debug("presence: %s", e)
            time.sleep(self.interval_s)

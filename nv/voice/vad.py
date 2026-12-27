"""Silero VAD (ONNX, bundled with openWakeWord — no PyTorch needed)."""
from __future__ import annotations

import os

import numpy as np


def _model_path() -> str:
    import openwakeword

    return os.path.join(os.path.dirname(openwakeword.__file__), "resources", "models", "silero_vad.onnx")


class SileroVAD:
    CHUNK = 512  # samples at 16 kHz (32 ms)

    def __init__(self, threshold: float = 0.5):
        import onnxruntime as ort

        so = ort.SessionOptions()
        so.intra_op_num_threads = 1
        so.inter_op_num_threads = 1
        self.sess = ort.InferenceSession(_model_path(), sess_options=so, providers=["CPUExecutionProvider"])
        self.threshold = threshold
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((2, 1, 64), np.float32)
        self._c = np.zeros((2, 1, 64), np.float32)
        self._rem = np.zeros(0, np.float32)

    def prob(self, frame_int16: np.ndarray) -> float:
        """Max speech probability over the frame (any length; remainder carried to the next call)."""
        x = np.concatenate([self._rem, frame_int16.astype(np.float32) / 32768.0])
        best = 0.0
        n = len(x) // self.CHUNK
        for i in range(n):
            chunk = x[i * self.CHUNK:(i + 1) * self.CHUNK][None, :]
            out, self._h, self._c = self.sess.run(None, {"input": chunk, "sr": np.array(16000, np.int64),
                                                         "h": self._h, "c": self._c})
            best = max(best, float(out[0][0]))
        self._rem = x[n * self.CHUNK:]
        return best

    def is_speech(self, frame_int16: np.ndarray) -> bool:
        return self.prob(frame_int16) >= self.threshold

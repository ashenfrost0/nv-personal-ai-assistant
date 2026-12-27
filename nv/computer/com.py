"""Run Windows COM (pycaw) work safely.

All COM work runs on one long-lived worker thread that joins the process-wide multithreaded apartment (MTA) and never
uninitialises it. Because the MTA lives for the whole process, Python's GC may release leftover COM pointers from any
thread without the access-violation crashes seen when an apartment is torn down first.
"""
from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

sys.coinit_flags = 0  # COINIT_MULTITHREADED — must be set before comtypes is first imported


def _init() -> None:
    import comtypes

    comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)


_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="com", initializer=_init)


def run_com(fn: Callable[[], Any], timeout: float = 10) -> Any:
    return _pool.submit(fn).result(timeout)


def _endpoint_volume(device):
    # QueryInterface (not ctypes.cast): cast creates two Python wrappers that BOTH Release() the same interface,
    # a double release that crashes the process later during garbage collection.
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume

    return device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)


def speaker_state() -> dict:
    def work():
        from pycaw.pycaw import AudioUtilities

        ep = AudioUtilities.GetSpeakers().EndpointVolume
        return {"level": round(ep.GetMasterVolumeLevelScalar() * 100), "muted": bool(ep.GetMute())}
    return run_com(work)


def set_speaker(level: float | None = None, change: float | None = None, mute: bool | None = None) -> dict:
    def work():
        from pycaw.pycaw import AudioUtilities

        ep = AudioUtilities.GetSpeakers().EndpointVolume
        if mute is not None:
            ep.SetMute(1 if mute else 0, None)
        if level is not None or change is not None:
            cur = ep.GetMasterVolumeLevelScalar() * 100
            new = max(0, min(100, level if level is not None else cur + (change or 0)))
            ep.SetMasterVolumeLevelScalar(new / 100, None)
            if new > 0 and mute is None:
                ep.SetMute(0, None)
        return {"level": round(ep.GetMasterVolumeLevelScalar() * 100), "muted": bool(ep.GetMute())}
    return run_com(work)


def mic_state() -> dict | None:
    def work():
        from pycaw.pycaw import AudioUtilities

        mic = AudioUtilities.GetMicrophone()
        if mic is None:
            return None
        ev = _endpoint_volume(mic)
        return {"level": round(ev.GetMasterVolumeLevelScalar() * 100), "muted": bool(ev.GetMute())}
    return run_com(work)

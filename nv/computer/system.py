"""System status and power actions (Windows)."""
from __future__ import annotations

import ctypes
import subprocess
import time

import psutil

_prime = psutil.cpu_percent(None)  # prime the counter so the first real reading isn't 0


def system_status(sample_s: float = 0.25, detail: bool = False) -> dict:
    cpu = psutil.cpu_percent(interval=sample_s)
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")
    out = {
        "cpu_percent": round(cpu, 1),
        "cpu_cores": psutil.cpu_count(logical=True),
        "ram_percent": round(vm.percent, 1),
        "ram_used_gb": round(vm.used / 1e9, 1),
        "ram_total_gb": round(vm.total / 1e9, 1),
        "disk_c_percent": round(disk.percent, 1),
        "disk_c_free_gb": round(disk.free / 1e9, 1),
    }
    if detail:
        out["uptime_h"] = round((time.time() - psutil.boot_time()) / 3600, 1)
    bat = psutil.sensors_battery()
    if bat:
        out["battery_percent"] = round(bat.percent)
        out["plugged_in"] = bool(bat.power_plugged)
        if not bat.power_plugged and bat.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
            out["battery_minutes_left"] = int(bat.secsleft / 60)
    if not detail:
        return out
    try:
        top = sorted(
            (p for p in psutil.process_iter(["name", "memory_info"]) if p.info.get("memory_info")),
            key=lambda p: -p.info["memory_info"].rss)[:3]
        out["top_memory_apps"] = [f"{p.info['name']} {p.info['memory_info'].rss // 1_048_576}MB" for p in top]
    except psutil.Error:
        pass
    return out


def lock() -> None:
    ctypes.windll.user32.LockWorkStation()


def sleep() -> None:
    # SetSuspendState(hibernate=False, force=False, wakeupEventsDisabled=False)
    ctypes.windll.powrprof.SetSuspendState(0, 0, 0)


def shutdown(delay_s: int = 5) -> None:
    subprocess.Popen(["shutdown", "/s", "/t", str(delay_s)], creationflags=subprocess.CREATE_NO_WINDOW)


def restart(delay_s: int = 5) -> None:
    subprocess.Popen(["shutdown", "/r", "/t", str(delay_s)], creationflags=subprocess.CREATE_NO_WINDOW)


def cancel_shutdown() -> bool:
    r = subprocess.run(["shutdown", "/a"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0

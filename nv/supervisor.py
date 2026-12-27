"""N-V supervisor — keeps N-V running.

Starts `pythonw -m nv` and restarts it whenever it crashes, fails to start, or dies with the GPU/driver after sleep.
Stops only when N-V exits cleanly (exit code 0 = the user chose Quit in the tray).

    pythonw -m nv.supervisor          (this is what the Windows Startup shortcut runs)
"""
from __future__ import annotations

import logging
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "logs" / "supervisor.log"


def main() -> int:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=LOG, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log = logging.getLogger("nv.supervisor")
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
    args = [str(pyw), "-X", "faulthandler", "-m", "nv"] + sys.argv[1:]
    failures: list[float] = []
    while True:
        started = time.time()
        log.info("starting N-V: %s", " ".join(args))
        err_file = open(ROOT / "data" / "logs" / "core_err.txt", "ab")
        try:
            code = subprocess.call(args, cwd=str(ROOT), stdout=err_file, stderr=err_file,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        finally:
            err_file.close()
        ran = time.time() - started
        if code == 0:
            log.info("N-V exited normally (user quit) after %.0fs — supervisor stopping", ran)
            return 0
        failures = [t for t in failures if time.time() - t < 600] + [time.time()]
        delay = min(60, 3 * len(failures))   # 3 s, 6 s, … up to 60 s if it keeps failing
        log.warning("N-V exited with code %s after %.0fs — restarting in %ss (%d failures in 10 min)",
                    code, ran, delay, len(failures))
        time.sleep(delay)


if __name__ == "__main__":
    sys.exit(main())

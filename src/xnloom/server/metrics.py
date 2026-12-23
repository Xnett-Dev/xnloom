"""What this computer is doing right now. A value that cannot be measured is None, never a guess.

GPUs: NVIDIA through nvidia-smi (use, memory, temperature, power draw) and AMD through the kernel's files (use, memory and,
where its sensor reports them, temperature and power). Apple's unified memory is not measured here: xnloom runs on Linux."""
from __future__ import annotations

import shutil
import subprocess
import threading
import time
from pathlib import Path

_lock, _cache = threading.Lock(), {"at": 0.0, "data": {}}


def _nvidia() -> list[dict]:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        done = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.TimeoutExpired):
        return []

    def number(text):
        return float(text) if text.replace(".", "", 1).isdigit() else None

    rows = [[part.strip() for part in line.split(",")] for line in done.stdout.splitlines()] if done.returncode == 0 else []
    return [{"name": r[0], "percent": number(r[1]), "memory_used": (number(r[2]) or 0) * 2**20, "memory_total": (number(r[3]) or 0) * 2**20,
             "temperature": number(r[4]), "power": number(r[5])} for r in rows if len(r) == 6]


def _sensor(device: Path, name: str, scale: float) -> float | None:
    """A value of the card's hardware sensor (hwmon), in its unit: millidegrees or microwatts."""
    for path in sorted(device.glob(f"hwmon/hwmon*/{name}")):
        try:
            return round(float(path.read_text()) / scale, 1)
        except (OSError, ValueError):
            continue
    return None


def _amd() -> list[dict]:
    out = []
    for device in sorted(Path("/sys/class/drm").glob("card[0-9]/device")):
        try:
            if (device / "vendor").read_text().strip() != "0x1002":
                continue
            out.append({"name": "AMD GPU", "percent": float((device / "gpu_busy_percent").read_text()),
                        "memory_used": float((device / "mem_info_vram_used").read_text()),
                        "memory_total": float((device / "mem_info_vram_total").read_text()), "temperature": _sensor(device, "temp1_input", 1000),
                        "power": _sensor(device, "power1_average", 1e6) or _sensor(device, "power1_input", 1e6)})
        except (OSError, ValueError):
            continue
    return out


def read(folder: str | None = None) -> dict:
    """Measured at most once a second, however many clients ask. folder: the disk is the one that holds it (xnloom's data)."""
    with _lock:
        if time.monotonic() - _cache["at"] > 1:
            data = {"cpu": None, "memory_used": None, "memory_total": None, "disk_used": None, "disk_total": None, "uptime": None,
                    "gpus": _nvidia() or _amd()}
            try:
                usage = shutil.disk_usage(folder or "/")
                data.update(disk_used=usage.used, disk_total=usage.total)
            except OSError:
                pass
            try:
                import psutil
                memory = psutil.virtual_memory()
                data.update(cpu=psutil.cpu_percent(), memory_used=memory.total - memory.available, memory_total=memory.total,
                            uptime=round(time.time() - psutil.boot_time()))
            except ImportError:
                pass
            _cache.update(at=time.monotonic(), data=data)
        return _cache["data"]

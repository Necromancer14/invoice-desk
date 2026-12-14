"""Measure the first demo sign-in on a slow setup: seconds until the dashboard is complete and stable, and the server's peak memory.

    py tools/measure_demo_load.py [--competitors=N] [--live] [--runs=3]

Starts the app on a scratch file database (graph engine, one worker, as the Render image does apart from the CPU), waits for
/api/health, signs in as a demo admin and polls /api/stats?days=7 every 100 ms. "Stable" is: nothing queued or processing and
the same figures on three polls in a row. It also records every "received" value it saw (it must never decrease).
--competitors=N pins the server to one core and starts N busy loops on that same core, so it gets about 1/(N+1) of it
(N=9 is close to Render's free 0.1 CPU). --live loads the plan through the engine (the fallback, and what the app did
before the snapshot) instead of the snapshot. No network, no AI call.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = 8765


def call(path: str, body=None, token: str | None = None):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api{path}", data=json.dumps(body).encode() if body is not None else None,
                                 method="POST" if body is not None else "GET",
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def peak_memory_mb(pid: int) -> float:
    """Peak working set of a process, in MB (Windows), or VmHWM (Linux)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        handle = k32.OpenProcess(0x0400 | 0x0010, False, pid)      # query information, read memory
        c = Counters()
        c.cb = ctypes.sizeof(c)
        ctypes.WinDLL("psapi").GetProcessMemoryInfo(handle, ctypes.byref(c), c.cb)
        k32.CloseHandle(handle)
        return c.PeakWorkingSetSize / 1048576
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1]) / 1024
    return 0.0


def pin(proc: subprocess.Popen, core: int) -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.WinDLL("kernel32").SetProcessAffinityMask(int(proc._handle), 1 << core)    # noqa: SLF001
    else:
        os.sched_setaffinity(proc.pid, {core})


def one(competitors: int, live: bool) -> dict:
    tmp = tempfile.mkdtemp(prefix="invoice-desk-measure-")
    env = dict(os.environ, INVOICE_DESK_ENGINE="graph", INVOICE_DESK_WORKERS="1", INVOICE_DESK_DB=str(Path(tmp) / "desk.sqlite"),
               DEMO_MODE="1", PYTHONUNBUFFERED="1", INVOICE_DESK_NO_SNAPSHOT="1" if live else "")
    for k in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "GEMINI_API_KEY"):
        env.pop(k, None)
    burners = []
    t_start = time.time()
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "invoice_desk.api:app", "--port", str(PORT), "--log-level", "warning"],
                              cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if competitors:
            core = max(1, (os.cpu_count() or 2) - 1)
            pin(server, core)
            for _ in range(competitors):
                b = subprocess.Popen([sys.executable, "-c", "while True: pass"])
                pin(b, core)
                burners.append(b)
        while True:
            try:
                call("/health")
                break
            except Exception:  # noqa: BLE001 - not up yet
                time.sleep(0.1)
        healthy = time.time() - t_start
        mem_idle = peak_memory_mb(server.pid)
        t0 = time.time()
        token = call("/auth/demo", {"role": "admin"})["token"]
        login = time.time() - t0
        seen: list[tuple[float, int, int, int, int]] = []    # (t, received, queued+processing, waiting, review_queue)
        stable_at = None
        same = 0
        last = None
        while time.time() - t0 < 600:
            s = call("/stats?source=upload&days=7", token=token)
            cur = s["period"]["current"]
            busy = s["by_status"]["queued"] + s["by_status"]["processing"]
            seen.append((round(time.time() - t0, 2), cur["received"], busy, cur["waiting"], s["review_queue"]))
            key = (cur["received"], busy, cur["waiting"], s["review_queue"], cur["value"]["approved"])
            same = same + 1 if key == last else 0
            last = key
            if busy == 0 and same >= 2:
                stable_at = seen[-3][0]                       # the first of the three equal polls
                break
            time.sleep(0.1)
        received = [r for _, r, *_ in seen]
        totals = call("/stats?days=90", token=token)
        return dict(competitors=competitors, mode="live engine load" if live else "snapshot", seconds_to_health=round(healthy, 1),
                    login_response_s=round(login, 2), seconds_to_stable=stable_at, polls=len(seen),
                    received_first_to_last=(received[0], received[-1]), received_ever_decreased=any(b < a for a, b in zip(received, received[1:])),
                    review_queue=totals["review_queue"], runs=totals["total"], peak_memory_mb_idle=round(mem_idle),
                    peak_memory_mb=round(peak_memory_mb(server.pid)), first_polls=seen[:6])
    finally:
        for b in burners:
            b.kill()
        server.kill()
        server.wait()


if __name__ == "__main__":
    args = sys.argv[1:]
    n = next((int(a.split("=")[1]) for a in args if a.startswith("--competitors=")), 0)
    reps = next((int(a.split("=")[1]) for a in args if a.startswith("--runs=")), 1)
    for _ in range(reps):
        print(json.dumps(one(n, "--live" in args)))

"""The responsiveness probe: a small program at normal priority, like an editor or a terminal a person would be using.
Every 0.1 s it goes to sleep for 0.1 s and notes how late it woke (milliseconds). Once a second it also does one fixed
piece of processor work (hashing 8 MiB, about 5 to 20 ms on an idle core) and notes how long that took. Ends when its
input closes; prints one JSON line."""
import hashlib
import json
import sys
import threading
import time

late, work, stop = [], [], threading.Event()
threading.Thread(target=lambda: (sys.stdin.read(), stop.set()), daemon=True).start()
data = b"x" * (1 << 20)
n = 0
while not stop.is_set():
    t = time.perf_counter()
    time.sleep(0.1)
    late.append(round((time.perf_counter() - t - 0.1) * 1000, 2))
    n += 1
    if n % 10 == 0:
        t = time.perf_counter()
        h = hashlib.sha256()
        for _ in range(8):
            h.update(data)
        work.append(round((time.perf_counter() - t) * 1000, 2))
print(json.dumps({"late_ms": late, "work_ms": work}))

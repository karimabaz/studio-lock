"""A made job for part 3 of docs/WIDTH-BENCHMARK.md: takes GB of memory, the way a large build, a data load or a local
model does. Two processes; each fills half with random bytes in small steps over a fixed amount of processor work
(about a minute alone on a free core), keeps it, then does a fixed amount of work reading it. The work is
the same in every arm. Prints a checksum, so none of it can be skipped.
Usage: python3 bigjob.py GB"""
import hashlib
import multiprocessing
import os
import sys

STEP = 8 << 20


def half(gb):
    h, mem, n = hashlib.sha256(), [], int(gb * 1e9 / STEP)
    for i in range(n):                                  # 110 GB of hashing spread evenly over the filling
        mem.append(os.urandom(STEP))
        for _ in range(max(1, int(110e9 / STEP / n))):
            h.update(mem[-1])
    for i in range(int(60e9 / STEP)):                   # then 60 GB more, over all of it
        h.update(mem[i % n])
    return h.hexdigest()


if __name__ == "__main__":
    size = float(sys.argv[1]) / 2
    with multiprocessing.get_context("spawn").Pool(2) as pool:
        out = pool.map(half, [size, size])
    print("held %.1f GB; %s" % (2 * size, " ".join(x[:12] for x in out)))

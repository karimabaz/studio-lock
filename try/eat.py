import sys, time
block = bytearray(int(float(sys.argv[1]) * 2 ** 30))
for at in range(0, len(block), 4096): block[at] = 1
time.sleep(float(sys.argv[2]))

# Part 3's first try: INCOMPLETE, no result

December 22, 2026, run 51103127763, commit `404e3f5`. All three machines of part 3 went down before they were done.
**This is not a pass, and nothing here says whether the cores change is safe.**

| Machine | What is known |
|---|---|
| runner-1 | Went down in run 1 of 11, a run with no scheduler, about 3 minutes in. |
| runner-2 | Finished runs 1 to 4, all with Studio Lock, and went down in run 5 of 11, a run with no scheduler, about 5 minutes in. |
| runner-3 | GitHub: "The hosted runner lost communication with the server." It left no log. Which run it was in, and why it went down, are unknown. |

Both readable logs stop in a run with no scheduler. That doesn't prove why the machines went down.

What runner-2 printed for its finished runs. The result files with the readings went down with it, so the lowest free
memory, the pauses and the paired check can't be known:

| Run | Arm | Finished (s) | Peak memory (GB) | Swapped out (GB) | Out-of-memory kills | Failed jobs |
|---:|---|---:|---:|---:|---:|---|
| 1 | with the change, warm | 729 | 9.8 | 0.0 | 0 | none |
| 2 | before, warm | 740 | 8.4 | 0.0 | 0 | none |
| 3 | with the change, first day | 730 | 8.4 | 0.0 | 0 | none |
| 4 | before, first day | 749 | 8.5 | 0.0 | 0 | none |

`runner-1.log` and `runner-2.log` are the machines' logs from the first run on, unchanged.

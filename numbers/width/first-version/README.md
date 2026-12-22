# The first version of the cores change: part 1, measured, and not released

Three runners, 33 runs, December 22, 2026, commit `984ef4f`, on the published A/B workload. An independent review found
this version unsafe for memory the same day, and it was taken back ([docs/CORES.md](../../../docs/CORES.md)). **These
numbers say nothing about the released version.** Every run is in [SUMMARY.md](SUMMARY.md).

- **First day:** it finished sooner than the build before it in 6 of 6 pairs, by 5% (median 689 s against 736 s). It let
  more jobs run at once: peak memory was 1.4 GB higher, and each job got its result 6% later on average. The released
  version sizes first-time jobs as before, so this gain is gone.
- **After three runs of each job:** no difference (697 s against 698 s, 3 pairs each way). The flaw it was meant to fix, a
  known job kept on 1 of 4 cores, showed up in only 2 of these 6 runs of the build before it, against 3 of 6 in the
  published runs, and cost little here.
- Against no scheduler every finishing time is too close to call. One at a time took 695 s, no scheduler 707 s.
- The memory guard never acted, nothing was swapped and nothing was killed.

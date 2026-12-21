#!/bin/sh
# The whole A/B benchmark on this computer, in one command (Linux on x86-64, about 100 minutes and 20 GB of disk):
#   sh bench/ab/run.sh            one machine's worth: two pairs of each comparison
#   sh bench/ab/run.sh --learn    first make this computer's own learned history (about 40 minutes more); use it when
#                                 this isn't a 4-core, 16 GB machine like the one the kept history came from
# Everything lands in ~/studio-lock-ab (or $AB_ROOT); delete that folder to undo it. With sudo it also empties the
# file cache and swap between runs, as the published runs did. Leave the computer alone while it runs: without a
# scheduler this workload is meant to overload it.
set -e
cd "$(dirname "$0")"
command -v git >/dev/null && command -v curl >/dev/null && command -v rsync >/dev/null && command -v cc >/dev/null && command -v c++ >/dev/null || {
  echo "needs git, curl, rsync and a C and C++ compiler (Ubuntu: sudo apt install git curl rsync build-essential python3-venv)"; exit 1; }
python3 ab.py prep
if [ "$1" = "--learn" ]; then
  python3 ab.py learn --label learn
  AB_HISTORY="${AB_ROOT:-$HOME/studio-lock-ab}/results/learned-history.jsonl"; export AB_HISTORY
fi
python3 ab.py run --name runner-1 --order none,lock,lock-warm,serial,lock-warm,lock,none
python3 ab.py report

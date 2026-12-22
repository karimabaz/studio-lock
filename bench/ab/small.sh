#!/bin/sh
# Runs a command on 2 of this computer's cores with 8 GB of memory (a control group; Linux with systemd and sudo): a
# small computer made from a larger one. Everything the benchmark starts is inside, Studio Lock too.
exec sudo -E systemd-run --scope --quiet --uid="$(id -u)" --gid="$(id -g)" -p AllowedCPUs=0,2 -p MemoryMax=8G \
  env PATH="$PATH" HOME="$HOME" USER="$(id -un)" LOGNAME="$(id -un)" "$@"

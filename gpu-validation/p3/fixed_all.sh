#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
idx=2
for pair in '0 baseline' '0 hint' '1 hint' '1 baseline' '2 baseline' '2 hint'; do
 read -r seed mode <<< "$pair";idx=$((idx+1))
 echo "BEGIN $(date -Is) $seed $mode"; rc=0;bash run_fixed.sh "$mode" "$seed" "$idx"||rc=$?
 echo "END $(date -Is) $seed $mode rc=$rc";if [[ "$rc" != 0 ]];then exit "$rc";fi
done

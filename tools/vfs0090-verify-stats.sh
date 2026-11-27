#!/usr/bin/env bash
# N prób fprintd-verify z debugowym demonem; na końcu podsumowanie wyników i score.
# Użycie: ./vfs0090-verify-stats.sh [N=20] [palec=right-index-finger]
set -u
n=${1:-20}; finger=${2:-right-index-finger}
log_dir=$(pwd)/vfs0090-stats-$(date +%Y%m%d-%H%M%S); mkdir -p "$log_dir"
sudo -v || exit 1
was_active=0; systemctl is-active --quiet fprintd && was_active=1
sudo systemctl stop fprintd
sudo env G_MESSAGES_DEBUG=all /usr/lib/fprintd -t >"$log_dir/daemon.log" 2>&1 & dpid=$!
cleanup() { sudo pkill -TERM -f '^/usr/lib/fprintd -t' 2>/dev/null; wait $dpid 2>/dev/null; ((was_active)) && sudo systemctl start fprintd; }
trap cleanup EXIT INT TERM
for _ in $(seq 100); do grep -q "D-Bus service launched" "$log_dir/daemon.log" && break; sleep 0.2; done
for i in $(seq 1 "$n"); do
  echo "== $i/$n: przyłóż palec"
  timeout 30 fprintd-verify -f "$finger" >"$log_dir/verify-$(printf %02d $i).log" 2>&1
  grep -h "Verify result" "$log_dir/verify-$(printf %02d $i).log" | tail -1
  sleep 1
done
echo; echo "== Wyniki:"; grep -h "Verify result" "$log_dir"/verify-*.log | sort | uniq -c
echo "== Błędy demona:"; grep -E "WARNING|CRITICAL|Scan failed|too fast|too short|Interrupt not tracked|error" "$log_dir/daemon.log" | sed 's/.*: //' | sort | uniq -c | sort -rn | head -20
echo "== Najlepszy score na próbę:"; awk '/score [0-9]+\//{split($NF,a,"/"); if(a[1]>m)m=a[1]} /Verified finger/{print m+0; m=0}' "$log_dir/daemon.log" | tr '\n' ' '; echo
echo "Logi: $log_dir"

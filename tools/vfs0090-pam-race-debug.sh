#!/usr/bin/env bash
# Debugowy fprintd + powtarzane "sudo true" (odcisk) aż do wystąpienia błędu deaktywacji.
set -u
log=$(pwd)/vfs0090-race-$(date +%Y%m%d-%H%M%S).log
sudo -v || exit 1
sudo systemctl stop fprintd
sudo env G_MESSAGES_DEBUG=all /usr/lib/fprintd -t >"$log" 2>&1 &
trap 'sudo pkill -TERM -f "^/usr/lib/fprintd -t"; sleep 1; sudo systemctl start fprintd; echo "Log: $log"' EXIT
for _ in $(seq 50); do grep -q "D-Bus service launched" "$log" && break; sleep 0.2; done
for i in $(seq 1 15); do
  echo "== $i: przyłóż lewy wskazujący"
  sudo -k; sudo true
  sleep 2
  if grep -v "Nothing to drain" "$log" | grep -qE "not been opened|Deactivation failed|timed out|CRITICAL"; then echo "BŁĄD złapany w próbie $i"; break; fi
done

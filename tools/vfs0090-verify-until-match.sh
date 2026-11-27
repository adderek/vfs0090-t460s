#!/usr/bin/env bash

# Runs the debug fprintd daemon and retries verification until a match or Ctrl+C.
# Each verification attempt and the daemon's debug output are saved separately.

set -u
set -o pipefail

finger=${1:-right-index-finger}
log_dir="${2:-./vfs0090-logs-$(date +%Y%m%d-%H%M%S)}"
mkdir -p -- "$log_dir" || exit 1
log_dir=$(cd -- "$log_dir" && pwd)

daemon_pid=
verifier_pid=
service_was_active=0
cleanup_started=0

if systemctl is-active --quiet fprintd; then
  service_was_active=1
fi

cleanup() {
  (( cleanup_started )) && return
  cleanup_started=1

  if [[ -n "$verifier_pid" ]] && kill -0 "$verifier_pid" 2>/dev/null; then
    kill -TERM "$verifier_pid" 2>/dev/null || true
    wait "$verifier_pid" 2>/dev/null || true
  fi

  if [[ -n "$daemon_pid" ]] && kill -0 "$daemon_pid" 2>/dev/null; then
    sudo kill -TERM "$daemon_pid" 2>/dev/null || true
    wait "$daemon_pid" 2>/dev/null || true
  fi

  if (( service_was_active )); then
    sudo systemctl start fprintd || true
  fi
}

on_interrupt() {
  echo "\nInterrupted; stopping verification and cleaning up..."
  cleanup
  exit 130
}
trap on_interrupt INT TERM
trap cleanup EXIT

echo "Logs: $log_dir"
echo "Stopping fprintd service before starting the debug daemon..."
sudo systemctl stop fprintd || exit 1

sudo env G_MESSAGES_DEBUG=all /usr/lib/fprintd -t \
  >"$log_dir/daemon.log" 2>&1 &
daemon_pid=$!

# Wait until the foreground daemon owns the D-Bus name.
ready=0
for _ in $(seq 1 100); do
  if grep -q "D-Bus service launched with name: net.reactivated.Fprint" "$log_dir/daemon.log"; then
    ready=1
    break
  fi
  if ! kill -0 "$daemon_pid" 2>/dev/null; then
    echo "Debug daemon exited early. See $log_dir/daemon.log"
    exit 1
  fi
  sleep 0.2
done

if (( ! ready )); then
  echo "Timed out waiting for fprintd D-Bus startup. See $log_dir/daemon.log"
  exit 1
fi

verify_loop() {
  local attempt=1
  local attempt_file result

  while :; do
    printf -v attempt_file '%s/verify-%04d.log' "$log_dir" "$attempt"
    echo "===== Attempt $attempt ($(date --iso-8601=seconds)) ====="
    result=0
    if fprintd-verify -f "$finger" 2>&1 | tee "$attempt_file"; then
      :
    else
      result=$?
    fi

    if grep -q 'Verify result: verify-match' "$attempt_file"; then
      echo "MATCH on attempt $attempt. Logs: $log_dir"
      return 0
    fi

    if grep -q 'Verify result: verify-no-match' "$attempt_file"; then
      echo "No match on attempt $attempt; retrying."
    else
      echo "Attempt ended without a recognized match result (exit ${result:-0}); retrying after 2 seconds."
      sleep 2
    fi
    attempt=$((attempt + 1))
  done
}

verify_loop &
verifier_pid=$!
wait "$verifier_pid"
status=$?
verifier_pid=

if (( status == 0 )); then
  echo "Verification matched. Full daemon log: $log_dir/daemon.log"
fi
exit "$status"

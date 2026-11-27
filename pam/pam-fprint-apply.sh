#!/usr/bin/env bash
# Dodaje odcisk jako alternatywę dla hasła (sufficient: porażka/timeout -> pytanie o hasło).
# Użycie: sudo ./pam-fprint-apply.sh        Cofnięcie: sudo ./pam-fprint-revert.sh
set -eu
LINE='auth       sufficient   pam_fprintd.so max-tries=3 timeout=15'
TAG='# fprint-t460s'
for f in sudo xfce4-screensaver lightdm; do
  p=/etc/pam.d/$f
  [ -f "$p" ] || { echo "brak $p, pomijam"; continue; }
  if grep -q "$TAG" "$p"; then echo "$p: już skonfigurowane"; continue; fi
  cp -a "$p" "$p.pre-fprint"
  # wstaw przed pierwszą linią auth
  awk -v t="$TAG" -v l="$LINE" '!done && /^[-]?auth/ {print t; print l; done=1} {print}' "$p.pre-fprint" > "$p"
  echo "$p: dodano (kopia: $p.pre-fprint)"
done

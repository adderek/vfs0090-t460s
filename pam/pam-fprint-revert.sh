#!/usr/bin/env bash
set -eu
for f in sudo xfce4-screensaver lightdm; do
  p=/etc/pam.d/$f
  [ -f "$p" ] && grep -q '# fprint-t460s' "$p" && sed -i '/^# fprint-t460s$/{N;d}' "$p" && echo "$p: usunięto"
done

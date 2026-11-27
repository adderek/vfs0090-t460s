#!/usr/bin/env python3
# Uruchom: sudo systemctl stop fprintd; sudo python3 -I vfs0090-capture-diag.py [N]
# Zapisuje obrazy (PGM) + liczbę minucji do ./vfs0090-capture-<data>/
import sys, os, time, gi
gi.require_version('FPrint', '2.0')
from gi.repository import FPrint, GLib

n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
out = os.path.abspath(time.strftime('vfs0090-capture-%Y%m%d-%H%M%S'))
os.makedirs(out)
ctx = FPrint.Context(); ctx.enumerate()
devs = ctx.get_devices()
if not devs: sys.exit('brak urządzenia (fprintd zatrzymany? sudo?)')
dev = devs[0]; dev.open_sync()
print('urządzenie:', dev.get_name(), 'capture:', dev.has_feature(FPrint.DeviceFeature.CAPTURE))

def pgm(path, w, h, data):
    with open(path, 'wb') as f:
        f.write(b'P5\n%d %d\n255\n' % (w, h)); f.write(bytes(data))

with open(os.path.join(out, 'summary.tsv'), 'w') as s:
    s.write('i\tw\th\tminutiae\tmean\tmin\tmax\n')
    for i in range(1, n + 1):
        print(f'[{i}/{n}] przyłóż palec...', flush=True)
        try:
            img = dev.capture_sync(True)
        except GLib.Error as e:
            print('  błąd:', e.message); s.write(f'{i}\terr\t{e.message}\n'); time.sleep(1); continue
        w, h = img.get_width(), img.get_height()
        data = img.get_data()
        m = img.get_minutiae() or []
        pgm(os.path.join(out, f'img-{i:02d}.pgm'), w, h, data)
        try:
            b = img.get_binarized()
            if b: pgm(os.path.join(out, f'bin-{i:02d}.pgm'), w, h, b)
        except Exception:
            pass
        mean = sum(data) / len(data)
        print(f'  {w}x{h} minucje={len(m)} jasność śr={mean:.0f} min={min(data)} max={max(data)}')
        s.write(f'{i}\t{w}\t{h}\t{len(m)}\t{mean:.1f}\t{min(data)}\t{max(data)}\n')
        print('  zdejmij palec'); time.sleep(1.5)
dev.close_sync()
os.system(f'chown -R {os.environ.get("SUDO_UID","0")}:{os.environ.get("SUDO_GID","0")} "{out}"')
print('wyniki:', out)

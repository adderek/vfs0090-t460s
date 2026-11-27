# Validity 138a:0090 (ThinkPad T460s) on Arch Linux

Patched packaging of `libfprint-vfs009x-git` (AUR) plus small tools for the
Validity VFS0090 fingerprint reader. Driver fixes are also kept as separate
commits in [adderek/libfprint-tod-vfs0090](https://github.com/adderek/libfprint-tod-vfs0090)
(branch `t460s-fixes`, on top of gugah/libfprint-tod-vfs0090 `b1dc065`).

Result on a T460s: verification went from ~10% to ~95-100% with 0 false
accepts in testing, enroll no longer aborts, suspend/resume and reboot are
fine, and PAM (sudo, screen lock, lightdm) works without USB timeouts.

## Patches (`pkg/`)

| Patch | Fix |
|---|---|
| 0003 | 15 enroll stages instead of 5 |
| 0004 | reset `enroll_stage` per action (2nd enroll failed with "Driver did not set the type") |
| 0005 | the x2 image rescale was dead code (`#ifdef HAVE_PIXMAN` without `config.h`): 4-11 minutiae, below bozorth3's minimum of 10 → "score 0/12". **Main fix.** |
| 0006 | libfprint core: score all enrolled samples and log a `bz3-summary` line (used by the GUI) |
| 0007 | sensor capture error → retry instead of aborting |
| 0008 | thermal model 3 → 10 min (long enroll was stopped as "overheating") |
| 0009 | drain the reply of a cancelled command before deactivating (3 s USB timeout after every PAM match) |
| 0010 | defer `close()` until deactivation finishes ("Device has not been opened", use-after-free) |
| 0011 | no second deactivation from a scan SSM that outlived a cancel |
| 0012 | cancelled LED blink logged at debug level |

```sh
cd pkg && makepkg -si
# keep it from being replaced by the AUR version: IgnorePkg = libfprint-vfs009x-git in [options]
```

The sensor must already be paired/initialized (e.g. with python-validity /
validity-sensors-tools). Enrolled prints from older builds must be re-enrolled
after 0005.

## Tools

- `gui/fprint-gui.py` — GTK4/libadwaita: device info, verify with match
  confidence (bozorth3 score vs threshold, matching samples), named fingers,
  enroll, delete, history. Talks to fprintd over D-Bus, no root needed.
- `tools/vfs0090-verify-stats.sh N [finger]` — N verifies with a debug daemon, summary of results/scores.
- `tools/vfs0090-capture-diag.py N` — dump raw/binarized images and minutiae counts (root, fprintd stopped).
- `tools/vfs0090-pam-race-debug.sh` — repeat fingerprint `sudo` under a debug daemon until a deactivation error shows up.
- `pam/pam-fprint-apply.sh` / `pam-fprint-revert.sh` — add `pam_fprintd` as `sufficient` (password fallback) to sudo, xfce4-screensaver, lightdm.

Tip: fingers differ a lot. Check `probe-minutiae` in the GUI or stats; a finger
giving <15 minutiae per scan will be unreliable on this small sensor.

License: patches follow libfprint (LGPL-2.1-or-later); tools are MIT.

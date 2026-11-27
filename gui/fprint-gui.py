#!/usr/bin/env python3
"""Czytnik linii papilarnych: informacje, weryfikacja z pewnością dopasowania, dodawanie palców.

Rozmawia z fprintd przez D-Bus (bez roota). Pewność dopasowania czyta z linii
`bz3-summary` w journalu fprintd (patch 0006 w libfprint-vfs009x-git).
"""
import json
import os
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

BUS = "net.reactivated.Fprint"
FINGERS = [
    ("left-thumb", "Lewy kciuk"),
    ("left-index-finger", "Lewy wskazujący"),
    ("left-middle-finger", "Lewy środkowy"),
    ("left-ring-finger", "Lewy serdeczny"),
    ("left-little-finger", "Lewy mały"),
    ("right-thumb", "Prawy kciuk"),
    ("right-index-finger", "Prawy wskazujący"),
    ("right-middle-finger", "Prawy środkowy"),
    ("right-ring-finger", "Prawy serdeczny"),
    ("right-little-finger", "Prawy mały"),
]
FINGER_PL = dict(FINGERS)
# FpFinger enum: 1..10 w tej samej kolejności co FINGERS
FINGER_KEY_BY_ENUM = {i + 1: FINGERS[i][0] for i in range(len(FINGERS))}
NAMES_FILE = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                          "fprint-gui", "names.json")


def load_names():
    try:
        with open(NAMES_FILE) as f:
            return {k: v for k, v in json.load(f).items() if k in FINGER_PL and v}
    except (OSError, ValueError):
        return {}


def save_names(names):
    os.makedirs(os.path.dirname(NAMES_FILE), exist_ok=True)
    tmp = NAMES_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(names, f, ensure_ascii=False, indent=1)
    os.replace(tmp, NAMES_FILE)

STATUS_PL = {
    "verify-match": "Rozpoznano",
    "verify-no-match": "Nie rozpoznano",
    "verify-retry-scan": "Przyłóż palec jeszcze raz",
    "verify-swipe-too-short": "Za krótko, przyłóż ponownie",
    "verify-finger-not-centered": "Palec niewyśrodkowany, przyłóż ponownie",
    "verify-remove-and-retry": "Zdejmij palec i przyłóż ponownie",
    "verify-disconnected": "Czytnik odłączony",
    "verify-unknown-error": "Błąd odczytu",
    "enroll-stage-passed": "Etap zaliczony",
    "enroll-completed": "Zapisano palec",
    "enroll-retry-scan": "Przyłóż palec jeszcze raz",
    "enroll-swipe-too-short": "Za krótko, przyłóż ponownie",
    "enroll-finger-not-centered": "Palec niewyśrodkowany",
    "enroll-remove-and-retry": "Zdejmij palec i przyłóż ponownie",
    "enroll-data-full": "Pamięć pełna",
    "enroll-duplicate": "Ten palec jest już zapisany",
    "enroll-failed": "Rejestracja nieudana",
    "enroll-disconnected": "Czytnik odłączony",
    "enroll-unknown-error": "Błąd rejestracji",
}


def confidence(best, matched, samples, threshold):
    """Heurystyka 0..1: zapas score ponad próg (60%) + odsetek pasujących próbek (40%)."""
    if best < threshold or samples == 0:
        return 0.0
    margin = min(1.0, (best - threshold) / max(1, 30 - threshold))
    return round(0.6 * margin + 0.4 * matched / samples, 2)


def confidence_label(c, best, threshold):
    if best < threshold:
        return "brak dopasowania", "error"
    if c < 0.25:
        return "niska", "warning"
    if c < 0.6:
        return "średnia", "accent"
    return "wysoka", "success"


def read_summaries(since_epoch):
    """Linie bz3-summary z journala fprintd od podanego czasu."""
    try:
        out = subprocess.run(
            ["journalctl", "-u", "fprintd", "--since", f"@{since_epoch:.3f}",
             "-o", "json", "--no-pager", "--output-fields=MESSAGE"],
            capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    res = []
    for line in out.splitlines():
        try:
            msg = json.loads(line).get("MESSAGE", "")
        except ValueError:
            continue
        if isinstance(msg, list):  # binarny MESSAGE
            msg = bytes(msg).decode(errors="replace")
        if "bz3-summary" not in msg:
            continue
        kv = dict(p.split("=", 1) for p in msg.split("bz3-summary", 1)[1].split() if "=" in p)
        try:
            res.append({k: int(v) for k, v in kv.items()})
        except ValueError:
            pass
    return res


def journal_has(since_epoch, needle):
    try:
        out = subprocess.run(["journalctl", "-u", "fprintd", "--since", f"@{since_epoch:.3f}",
                              "-o", "cat", "--no-pager"], capture_output=True, text=True,
                             timeout=5).stdout
    except Exception:
        return False
    return needle in out


OVERHEAT_MSG = ("Programowa ochrona przed przegrzaniem libfprint wyłączyła czytnik "
                "(to nie jest odłączenie USB). Odczekaj kilka minut.")


def pkg_version(name):
    try:
        return subprocess.run(["pacman", "-Q", name], capture_output=True, text=True,
                              timeout=5).stdout.strip() or "—"
    except Exception:
        return "—"


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Czytnik linii papilarnych")
        self.set_default_size(560, 720)
        self.dev = None
        self.claimed = False
        self.mode = None  # "verify" / "enroll"
        self.t0 = 0.0
        self.enroll_done = 0
        self.history = []
        self.names = load_names()
        self.enroll_name = ""

        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Odśwież")
        refresh.connect("clicked", lambda *_: self.refresh())
        hb.pack_start(refresh)
        tv.add_top_bar(hb)
        self.toasts = Adw.ToastOverlay()
        page = Adw.PreferencesPage()
        self.toasts.set_child(page)
        tv.set_content(self.toasts)
        self.set_content(tv)

        # --- Informacje
        g = Adw.PreferencesGroup(title="Urządzenie")
        page.add(g)
        self.r_name = self._row(g, "Czytnik")
        self.r_scan = self._row(g, "Typ skanu / etapy rejestracji")
        self.r_svc = self._row(g, "Usługa fprintd")
        self.r_pkg = self._row(g, "Sterownik")

        # --- Zapisane palce
        self.g_fingers = Adw.PreferencesGroup(title="Zapisane palce")
        page.add(self.g_fingers)
        self.finger_rows = []

        # --- Weryfikacja
        g = Adw.PreferencesGroup(title="Weryfikacja",
                                 description="Pewność to heurystyka: zapas wyniku bozorth3 ponad próg "
                                             "i odsetek zapisanych próbek, które pasują.")
        page.add(g)
        self.verify_model = Gtk.StringList()
        self.r_vfinger = Adw.ComboRow(title="Palec", model=self.verify_model)
        g.add(self.r_vfinger)
        box = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_top=8)
        self.b_verify = Gtk.Button(label="Sprawdź", css_classes=["suggested-action", "pill"])
        self.b_verify.connect("clicked", self.on_verify)
        self.b_cancel = Gtk.Button(label="Anuluj", css_classes=["pill"], sensitive=False)
        self.b_cancel.connect("clicked", lambda *_: self.stop("Anulowano"))
        box.append(self.b_cancel)
        box.append(self.b_verify)

        self.status = Gtk.Label(label="Gotowy", css_classes=["title-3"], margin_top=12, wrap=True)
        self.conf_bar = Gtk.LevelBar(min_value=0, max_value=1, margin_top=6)
        self.conf_bar.add_offset_value("low", 0.25)
        self.conf_bar.add_offset_value("high", 0.6)
        self.conf_bar.add_offset_value("full", 1.0)
        self.conf_text = Gtk.Label(label="", css_classes=["dim-label"], wrap=True, margin_top=4)
        vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vb.append(box)
        vb.append(self.status)
        vb.append(self.conf_bar)
        vb.append(self.conf_text)
        g.add(vb)

        # --- Rejestracja
        g = Adw.PreferencesGroup(
            title="Dodaj palec",
            description="Slot to jedno z 10 miejsc fprintd. Nazwa jest dowolna: ten sam palec możesz "
                        "zapisać w kilku slotach (np. „prawy wskazujący – czubek”), co zwiększa "
                        "liczbę próbek. Przy każdym przyłożeniu zmieniaj trochę ułożenie palca.")
        page.add(g)
        self.enroll_model = Gtk.StringList()
        self.r_efinger = Adw.ComboRow(title="Slot (wskazany palec)", model=self.enroll_model)
        g.add(self.r_efinger)
        self.r_ename = Adw.EntryRow(title="Nazwa (opcjonalnie)")
        g.add(self.r_ename)
        self.b_enroll = Gtk.Button(label="Rejestruj", css_classes=["pill"], halign=Gtk.Align.END,
                                   margin_top=8)
        self.b_enroll.connect("clicked", self.on_enroll)
        self.enroll_bar = Gtk.ProgressBar(margin_top=8, show_text=True)
        eb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        eb.append(self.b_enroll)
        eb.append(self.enroll_bar)
        g.add(eb)

        # --- Historia
        self.g_hist = Adw.PreferencesGroup(title="Historia (ta sesja)")
        page.add(self.g_hist)
        self.hist_rows = []

        self.connect("close-request", self.on_close)
        self.refresh()

    def label(self, key):
        return self.names.get(key) or FINGER_PL.get(key, key)

    def label_enum(self, n):
        key = FINGER_KEY_BY_ENUM.get(n)
        return self.label(key) if key else "?"

    def _row(self, group, title):
        r = Adw.ActionRow(title=title, subtitle="—")
        r.set_subtitle_selectable(True)
        group.add(r)
        return r

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, timeout=3))

    # ---------- D-Bus
    def connect_dev(self):
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        mgr = Gio.DBusProxy.new_sync(bus, Gio.DBusProxyFlags.NONE, None, BUS,
                                     "/net/reactivated/Fprint/Manager", BUS + ".Manager")
        path = mgr.call_sync("GetDefaultDevice", None, Gio.DBusCallFlags.NONE, 5000, None)[0]
        dev = Gio.DBusProxy.new_sync(bus, Gio.DBusProxyFlags.NONE, None, BUS, path,
                                     BUS + ".Device")
        dev.connect("g-signal", self.on_signal)
        return dev

    def prop(self, name):
        v = self.dev.get_cached_property(name) if self.dev else None
        return v.unpack() if v is not None else None

    def refresh(self):
        try:
            if self.dev is None:
                self.dev = self.connect_dev()
            name = self.prop("name") or "—"
            self.r_name.set_subtitle(name)
            self.r_scan.set_subtitle(f"{self.prop('scan-type')} / {self.prop('num-enroll-stages')}")
            enrolled = self.list_enrolled()
        except GLib.Error as e:
            self.dev = None
            self.r_name.set_subtitle(f"niedostępny: {e.message}")
            enrolled = []
        svc = subprocess.run(["systemctl", "is-active", "fprintd"], capture_output=True,
                             text=True).stdout.strip()
        self.r_svc.set_subtitle(f"{svc} (uruchamiana na żądanie)")
        self.r_pkg.set_subtitle(f"{pkg_version('libfprint-vfs009x-git')}, {pkg_version('fprintd')}")

        for r in self.finger_rows:
            self.g_fingers.remove(r)
        self.finger_rows = []
        if not enrolled:
            r = Adw.ActionRow(title="Brak zapisanych palców")
            self.g_fingers.add(r)
            self.finger_rows.append(r)
        for f in enrolled:
            sub = f"slot: {FINGER_PL.get(f, f)}" if f in self.names else f
            r = Adw.ActionRow(title=self.label(f), subtitle=sub)
            b = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text="Zmień nazwę",
                           valign=Gtk.Align.CENTER, css_classes=["flat"])
            b.connect("clicked", self.on_rename, f)
            r.add_suffix(b)
            b = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Usuń palec",
                           valign=Gtk.Align.CENTER, css_classes=["flat"])
            b.connect("clicked", self.on_delete, f)
            r.add_suffix(b)
            self.g_fingers.add(r)
            self.finger_rows.append(r)

        self.verify_keys = ["any"] + enrolled
        self.verify_model.splice(0, self.verify_model.get_n_items(),
                                 ["Dowolny zapisany"] + [self.label(f) for f in enrolled])
        self.enroll_keys = [k for k, _ in FINGERS if k not in enrolled]
        self.enroll_model.splice(0, self.enroll_model.get_n_items(),
                                 [FINGER_PL[k] for k in self.enroll_keys])
        self.g_fingers.set_description(f"{len(enrolled)}/10 slotów zajętych")
        self.b_verify.set_sensitive(bool(enrolled) and self.mode is None)
        self.b_enroll.set_sensitive(bool(self.enroll_keys) and self.mode is None)
        self.r_ename.set_text("")

    def list_enrolled(self):
        try:
            return list(self.dev.call_sync("ListEnrolledFingers", GLib.Variant("(s)", ("",)),
                                           Gio.DBusCallFlags.NONE, 5000, None)[0])
        except GLib.Error as e:
            if "NoEnrolledPrints" in e.message:
                return []
            raise

    def claim(self):
        self.dev.call_sync("Claim", GLib.Variant("(s)", ("",)), Gio.DBusCallFlags.NONE,
                           10000, None)
        self.claimed = True

    def release(self):
        if self.claimed:
            try:
                self.dev.call_sync("Release", None, Gio.DBusCallFlags.NONE, 5000, None)
            except GLib.Error:
                pass
            self.claimed = False

    def busy(self, mode):
        self.mode = mode
        self.b_verify.set_sensitive(False)
        self.b_enroll.set_sensitive(False)
        self.b_cancel.set_sensitive(mode is not None)

    # ---------- Weryfikacja
    def on_verify(self, *_):
        if self.dev is None:
            return
        finger = self.verify_keys[self.r_vfinger.get_selected()]
        try:
            self.claim()
            self.t0 = time.time() - 0.5
            self.dev.call_sync("VerifyStart", GLib.Variant("(s)", (finger,)),
                               Gio.DBusCallFlags.NONE, 10000, None)
        except GLib.Error as e:
            self.release()
            self.status.set_label(f"Błąd: {e.message}")
            return
        self.busy("verify")
        self.status.set_label("Przyłóż palec…")
        self.conf_bar.set_value(0)
        self.conf_text.set_label("")

    def explain(self, result):
        if result.endswith("-disconnected") and journal_has(self.t0, "overheating"):
            return OVERHEAT_MSG
        return STATUS_PL.get(result, result)

    def on_signal(self, _proxy, _sender, signal, params):
        if signal == "VerifyStatus" and self.mode == "verify":
            result, done = params.unpack()
            self.status.set_label(self.explain(result) if done else STATUS_PL.get(result, result))
            if done:
                try:
                    self.dev.call_sync("VerifyStop", None, Gio.DBusCallFlags.NONE, 5000, None)
                except GLib.Error:
                    pass
                self.release()
                self.busy(None)
                self.refresh_buttons()
                # fprintd loguje bz3-summary tuż przed sygnałem; daj journalowi chwilę
                GLib.timeout_add(400, self.show_confidence, result)
        elif signal == "EnrollStatus" and self.mode == "enroll":
            result, done = params.unpack()
            if result == "enroll-stage-passed":
                self.enroll_done += 1
            total = max(1, self.prop("num-enroll-stages") or 15)
            frac = 1.0 if result == "enroll-completed" else min(0.99, self.enroll_done / total)
            self.enroll_bar.set_fraction(frac)
            self.enroll_bar.set_text(f"{STATUS_PL.get(result, result)} ({self.enroll_done})")
            if done:
                try:
                    self.dev.call_sync("EnrollStop", None, Gio.DBusCallFlags.NONE, 5000, None)
                except GLib.Error:
                    pass
                self.release()
                self.busy(None)
                if result == "enroll-completed" and self.enroll_name:
                    self.names[self.enroll_finger] = self.enroll_name
                    save_names(self.names)
                msg = self.explain(result)
                self.enroll_bar.set_text(msg)
                self.toast(msg)
                self.refresh()

    def refresh_buttons(self):
        self.b_verify.set_sensitive(True)
        self.b_enroll.set_sensitive(bool(self.enroll_keys))

    def show_confidence(self, result):
        sums = read_summaries(self.t0)
        if not sums:
            self.conf_text.set_label("Brak danych o wyniku w journalu "
                                     "(potrzebny libfprint-vfs009x-git z patchem 0006).")
            self.add_history(result, None, 0.0)
            return False
        lines = []
        best_entry = max(sums, key=lambda s: (s.get("matched", 0) > 0, s.get("best", 0)))
        for s in sums:
            thr = s.get("threshold", 12)
            c = confidence(s.get("best", 0), s.get("matched", 0), s.get("samples", 0), thr)
            lbl, _ = confidence_label(c, s.get("best", 0), thr)
            lines.append(f"{self.label_enum(s.get('finger'))}: wynik {s.get('best')} "
                         f"(próg {thr}), pasuje {s.get('matched')}/{s.get('samples')} próbek, "
                         f"pewność {lbl} {int(c * 100)}%")
        thr = best_entry.get("threshold", 12)
        c = confidence(best_entry.get("best", 0), best_entry.get("matched", 0),
                       best_entry.get("samples", 0), thr)
        lbl, _ = confidence_label(c, best_entry.get("best", 0), thr)
        self.conf_bar.set_value(c)
        lines.append(f"Minucje w odczycie: {best_entry.get('probe-minutiae', '?')}")
        self.conf_text.set_label("\n".join(lines))
        self.add_history(result, best_entry, c)
        return False

    def add_history(self, result, entry, c):
        t = time.strftime("%H:%M:%S")
        if entry:
            sub = (f"{self.label_enum(entry.get('finger'))}, wynik {entry.get('best')}, "
                   f"{entry.get('matched')}/{entry.get('samples')}, pewność {int(c * 100)}%")
        else:
            sub = "brak danych o wyniku"
        r = Adw.ActionRow(title=f"{t}  {STATUS_PL.get(result, result)}", subtitle=sub)
        self.g_hist.add(r)
        self.hist_rows.append(r)
        if len(self.hist_rows) > 10:
            self.g_hist.remove(self.hist_rows.pop(0))
        n = len(self.history) + 1
        self.history.append(result == "verify-match")
        self.g_hist.set_description(
            f"Skuteczność: {sum(self.history)}/{n} ({int(100 * sum(self.history) / n)}%)")

    # ---------- Rejestracja
    def on_enroll(self, *_):
        if self.dev is None or not self.enroll_keys:
            return
        finger = self.enroll_keys[self.r_efinger.get_selected()]
        try:
            self.claim()
            self.dev.call_sync("EnrollStart", GLib.Variant("(s)", (finger,)),
                               Gio.DBusCallFlags.NONE, 10000, None)
        except GLib.Error as e:
            self.release()
            self.toast(f"Błąd: {e.message}")
            return
        self.enroll_done = 0
        self.t0 = time.time() - 0.5
        self.enroll_finger = finger
        self.enroll_name = self.r_ename.get_text().strip()
        self.enroll_bar.set_fraction(0)
        self.enroll_bar.set_text(f"{self.enroll_name or FINGER_PL[finger]}: przyłóż palec…")
        self.busy("enroll")

    def on_rename(self, _btn, key):
        d = Adw.AlertDialog(heading="Zmień nazwę", body=f"Slot: {FINGER_PL[key]}")
        e = Gtk.Entry(text=self.names.get(key, ""), placeholder_text=FINGER_PL[key],
                      activates_default=True)
        d.set_extra_child(e)
        d.add_response("cancel", "Anuluj")
        d.add_response("ok", "Zapisz")
        d.set_default_response("ok")
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)

        def done(dlg, res):
            if dlg.choose_finish(res) != "ok":
                return
            name = e.get_text().strip()
            if name:
                self.names[key] = name
            else:
                self.names.pop(key, None)
            save_names(self.names)
            self.refresh()
        d.choose(self, None, done)

    def on_delete(self, _btn, key):
        if self.mode:
            return
        d = Adw.AlertDialog(heading=f"Usunąć „{self.label(key)}”?",
                            body="Wzorzec zostanie skasowany z /var/lib/fprint. Nie da się tego cofnąć.")
        d.add_response("cancel", "Anuluj")
        d.add_response("del", "Usuń")
        d.set_response_appearance("del", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_close_response("cancel")

        def done(dlg, res):
            if dlg.choose_finish(res) != "del":
                return
            try:
                self.claim()
                self.dev.call_sync("DeleteEnrolledFinger", GLib.Variant("(s)", (key,)),
                                   Gio.DBusCallFlags.NONE, 10000, None)
                self.names.pop(key, None)
                save_names(self.names)
                self.toast("Usunięto")
            except GLib.Error as err:
                self.toast(f"Błąd: {err.message}")
            finally:
                self.release()
            self.refresh()
        d.choose(self, None, done)

    def stop(self, msg):
        method = {"verify": "VerifyStop", "enroll": "EnrollStop"}.get(self.mode)
        if method:
            try:
                self.dev.call_sync(method, None, Gio.DBusCallFlags.NONE, 5000, None)
            except GLib.Error:
                pass
        self.release()
        self.busy(None)
        self.status.set_label(msg)
        self.refresh()

    def on_close(self, *_):
        if self.mode:
            self.stop("")
        self.release()
        return False


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id="pl.adderek.FprintGui",
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        win = self.props.active_window or Window(self)
        win.present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))

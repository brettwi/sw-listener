"""
SW Listener — receive-only shortwave broadcast listener for any Hamlib radio.

Picks AM shortwave broadcasts that are on the air now (EiBi schedule), scans
them and sorts them strongest first, listens to the strongest for up to 30
minutes while it stays above listening level, then moves on.  Back/Forward step
through the active stations; double-click one to tune it.

RECEIVE ONLY: no transmit or PTT command exists in this program (see
hamlib_radio.py).
"""

from __future__ import annotations

import collections
import datetime as dt
import json
import logging
import logging.handlers
import os
import queue
import statistics
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk
from typing import Optional

import schedule as sch
from app_paths import APP_AUTHOR, APP_FEEDBACK, APP_NAME, APP_VERSION, BUNDLE_DIR, DATA_DIR
from hamlib_radio import AGC_FAST, AGC_SLOW, DemoRadio, HamlibRadio, list_models

log = logging.getLogger("swlistener")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
LOG_FILE = os.path.join(DATA_DIR, "sw_listener.log")

DEFAULTS = {
    "model": 0, "model_label": "", "port": "", "baud": 0,
    "preamp": "on", "serial_lines_off": True, "extra_conf": "",
    "rts_refused_models": [],     # models whose Hamlib driver refuses rts_state
    "demo": False, "grid": "", "langs": "E",
    "start_db": -24, "stay_db": -36, "margin_db": 12, "dwell_min": 30,
}

# timings (seconds)
SETTLE_S, SAMPLE_S = 2.5, 3.0              # confirm a station (AGC slow)
SCAN_SETTLE_S, SCAN_SAMPLE_S = 0.8, 1.0    # scan (AGC fast)
SCAN_STALE_S = 25 * 60
REFRESH_TOP = 25
WEAK_RETRY_S, HEARD_RETRY_S = 20 * 60, 90 * 60
WATCH_EVERY_S, WATCH_WINDOW_S, WATCH_GRACE_S = 2.0, 60.0, 20.0


HELP_FILE = os.path.join(BUNDLE_DIR, "docs", "help.html")


def open_help(section: str = "") -> None:
    """Open the Help page in the default web browser (optionally at #section)."""
    if not os.path.exists(HELP_FILE):
        messagebox.showerror(APP_NAME, "The Help page is missing: " + HELP_FILE)
        return
    from pathlib import Path
    url = Path(HELP_FILE).as_uri() + (f"#{section}" if section else "")   # spaces -> %20
    if not webbrowser.open(url):
        os.startfile(HELP_FILE)


def load_settings() -> dict:
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    return s


def save_settings(s: dict) -> None:
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)


def s_text(db: Optional[int]) -> str:
    """dB relative to S9 -> 'S7' / 'S9+12'."""
    if db is None:
        return "—"
    if db >= 0:
        return f"S9+{db}" if db else "S9"
    return f"S{max(0, round(9 + db / 6))}"


# Extra search words per EiBi country code (EiBi spells some names its own
# way, e.g. "Brasil"), so a search for the common English name finds them.
COUNTRY_ALIASES = {
    "B": "brazil brasil", "G": "uk united kingdom britain british england",
    "USA": "usa us america united states", "CHN": "china chinese prc",
    "D": "germany deutschland german", "HOL": "netherlands holland dutch",
    "TWN": "taiwan", "KOR": "south korea", "KRE": "north korea",
    "J": "japan", "RUS": "russia", "IND": "india", "AUS": "australia",
    "NZL": "new zealand", "CUB": "cuba", "VTN": "vietnam", "INS": "indonesia",
    "E": "spain espana", "F": "france", "I": "italy", "POR": "portugal",
    "ARG": "argentina", "CLM": "colombia", "PRU": "peru", "EQA": "ecuador",
    "ROU": "romania", "TUR": "turkey turkiye", "IRN": "iran", "EGY": "egypt",
    "SAF": "south africa", "AFS": "south africa", "NIG": "nigeria",
}


def fold(text: str) -> str:
    """Lowercase without accents: 'Rádio Nacional' -> 'radio nacional'."""
    import unicodedata
    t = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in t if not unicodedata.combining(ch)).lower()


def band_name(khz: float) -> str:
    m = 300000 / khz
    for b in (120, 90, 75, 60, 49, 41, 31, 25, 22, 19, 16, 15, 13, 11):
        if abs(m - b) / b < 0.12:
            return f"{b} m band"
    return f"{m:.0f} m"


# ── worker thread ──────────────────────────────────────────────────────────
class Controller(threading.Thread):
    """Owns the radio.  The GUI reads snapshot() and sends commands:
    ("goto", khz), ("auto",), ("scan",), ("quit",)."""

    def __init__(self, radio, entries, season, settings: dict, demo: bool):
        super().__init__(daemon=True, name="radio")
        self.radio, self.entries, self.season = radio, entries, season
        self.cfg = settings
        self.langs = [x.strip() for x in settings["langs"].split(",") if x.strip()]
        self.dwell_s = int(settings["dwell_min"]) * 60
        self.demo = demo
        self._cmds: queue.Queue = queue.Queue()
        self._pending = None
        self._lock = threading.Lock()
        self.readings: dict[float, tuple[int, float]] = {}
        self.tried: dict[float, float] = {}
        self.auto = True
        self.khz: Optional[float] = None
        self.phase = "starting"
        self.smeter: Optional[int] = None
        self.noise: Optional[int] = None
        self.listen_since: Optional[float] = None
        self.last_scan_full = 0.0
        self.msg = ""
        self._noise_at = 0.0
        self._window: collections.deque = collections.deque()
        self.stopped = threading.Event()
        # Search filter (set by the GUI): only matching stations are scanned,
        # listed and chosen by Auto.  None = all stations.
        self.matcher = None
        self.query = ""
        if demo:
            global SETTLE_S, SAMPLE_S, SCAN_SETTLE_S, SCAN_SAMPLE_S
            SETTLE_S, SAMPLE_S, SCAN_SETTLE_S, SCAN_SAMPLE_S = 0.3, 0.6, 0.05, 0.3

    def send(self, *cmd) -> None:
        self._cmds.put(cmd)

    def start_db(self) -> int:
        n = self.noise if self.noise is not None else -99
        return max(int(self.cfg["start_db"]), n + int(self.cfg["margin_db"]))

    def stay_db(self) -> int:
        n = self.noise if self.noise is not None else -99
        return max(int(self.cfg["stay_db"]), n + int(self.cfg["margin_db"]) // 2)

    def snapshot(self) -> dict:
        with self._lock:
            return {"khz": self.khz, "phase": self.phase, "auto": self.auto,
                    "smeter": self.smeter, "noise": self.noise,
                    "start": self.start_db(), "stay": self.stay_db(),
                    "listen_since": self.listen_since, "msg": self.msg,
                    "readings": dict(self.readings)}

    def _set(self, **kw) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self, k, v)

    def candidates(self, min_left: int = sch.MIN_REMAINING_MIN) -> list:
        cands = sch.on_air_now(self.entries, self.season, self.langs, sch.utcnow(), min_left)
        m = self.matcher
        return [c for c in cands if m(c)] if m else cands

    def ranked(self, min_left: int = 1) -> list:
        """Strongest measured first; unmeasured last (by schedule score)."""
        now = time.monotonic()
        with self._lock:
            rd = dict(self.readings)

        def key(c):
            r = rd.get(c.khz)
            if r and now - r[1] < 3 * SCAN_STALE_S:
                return (0, -r[0], -c.score)
            return (1, 0, -c.score)
        return sorted(self.candidates(min_left), key=key)

    # interruptible waits
    def _cmd_waiting(self) -> bool:
        if self._pending is None:
            try:
                self._pending = self._cmds.get_nowait()
            except queue.Empty:
                return False
        return True

    def _take_cmd(self):
        self._cmd_waiting()
        c, self._pending = self._pending, None
        return c

    def _wait(self, seconds: float) -> bool:
        t_end = time.monotonic() + seconds
        while time.monotonic() < t_end:
            if self._cmd_waiting():
                return True
            time.sleep(0.1)
        return self._cmd_waiting()

    def _measure(self, seconds: float) -> Optional[int]:
        vals = []
        t_end = time.monotonic() + seconds
        while time.monotonic() < t_end:
            if self._cmd_waiting():
                return None
            v = self.radio.smeter()
            if v is not None:
                vals.append(v)
                self._set(smeter=v)
            time.sleep(0.25)
        return int(statistics.median(vals)) if vals else None

    def _tune(self, khz: float, agc: int) -> bool:
        self._set(khz=khz)
        return self.radio.tune(khz, agc=agc)

    def run(self) -> None:
        try:
            if self.radio.has_meter:
                self._measure_noise()
            else:
                self._set(msg="This radio reports no S-meter through Hamlib: "
                              "stations can't be sorted by strength.")
            while True:
                cmd = self._take_cmd()
                if cmd:
                    if cmd[0] == "quit":
                        break
                    self._handle(cmd)
                    continue
                if self.auto:
                    self._auto_step()
                else:
                    self._manual_step()
        except Exception:
            log.exception("Radio thread failed")
            self._set(phase="error — see the log (Help > Open log folder)")
        finally:
            try:
                self.radio.restore()
            finally:
                self.stopped.set()

    def _handle(self, cmd) -> None:
        if cmd[0] == "goto":
            self._set(auto=False, listen_since=None, msg="")
            if self._tune(cmd[1], AGC_SLOW):
                log.info("Manual: %g kHz", cmd[1])
            self._set(phase="manual")
        elif cmd[0] == "auto":
            log.info("Auto mode")
            self._set(auto=True, listen_since=None, msg="")
        elif cmd[0] == "scan" and self.radio.has_meter:
            self._scan(full=self.matcher is None)
        elif cmd[0] == "filter":
            _, query, matcher = cmd
            self._set(matcher=matcher, query=query, auto=True, listen_since=None,
                      msg=(f"Searching for '{query}'" if matcher else ""))
            if matcher:
                n = len(self.candidates(min_left=1))
                log.info("Search '%s': %d stations on the air", query, n)
                if self.radio.has_meter and self._scan(full=False, all_now=True):
                    self._set(msg=f"Showing {n} stations matching '{query}', strongest first")
            else:
                log.info("Search cleared")

    def _manual_step(self) -> None:
        v = self.radio.smeter()
        if v is not None:
            self._set(smeter=v)
        self._wait(1.0)

    def _measure_noise(self) -> None:
        vals = []
        self._set(phase="measuring the noise floor")
        for khz in sch.quiet_frequencies(self.entries):
            if self._cmd_waiting() or not self._tune(khz, AGC_SLOW):
                break
            if self._wait(SETTLE_S):
                break
            v = self._measure(SAMPLE_S)
            if v is None:
                break
            log.info("Noise reference %d kHz: %s (%d dB)", khz, s_text(v), v)
            vals.append(v)
        if vals:
            self._set(noise=int(statistics.median(vals)))
            log.info("Noise floor %s → start at ≥ %s, stay while ≥ %s",
                     s_text(self.noise), s_text(self.start_db()), s_text(self.stay_db()))
        self._noise_at = time.monotonic()

    def _scan(self, full: bool, all_now: bool = False) -> bool:
        """Measure on-air frequencies (AGC fast).  full: all, and remember the
        time of the full scan.  all_now: all current candidates (e.g. the
        matches of a search) without counting as a full scan.  Otherwise the
        strongest REFRESH_TOP plus any not measured recently."""
        now = time.monotonic()
        cands = self.candidates(min_left=1 if all_now else sch.MIN_REMAINING_MIN)
        if not full and not all_now:
            with self._lock:
                rd = dict(self.readings)
            top = [c for c in self.ranked(sch.MIN_REMAINING_MIN) if c.khz in rd][:REFRESH_TOP]
            new = [c for c in cands if c.khz not in rd or now - rd[c.khz][1] > 3 * SCAN_STALE_S]
            cands = top + [c for c in new if c not in top]
        cands.sort(key=lambda c: c.khz)
        log.info("%s scan: %d frequencies", "Full" if full else ("Search" if all_now else "Refresh"),
                 len(cands))
        for i, c in enumerate(cands, 1):
            self._set(phase=f"scanning {i} of {len(cands)}")
            if self._cmd_waiting() or not self._tune(c.khz, AGC_FAST):
                if self._cmd_waiting():
                    return False
                continue
            if self._wait(SCAN_SETTLE_S):
                return False
            v = self._measure(SCAN_SAMPLE_S)
            if v is None:
                return False
            with self._lock:
                self.readings[c.khz] = (v, time.monotonic())
        if full and self.matcher is None:
            self.last_scan_full = time.monotonic()
        self._last_scan_end = time.monotonic()
        return True

    def _auto_step(self) -> None:
        if self.listen_since is not None:
            self._listen_step()
            return
        if not self.radio.has_meter:              # no meter: schedule order only
            for c in self.candidates():
                if self.tried.get(c.khz, 0) <= time.monotonic() and self._tune(c.khz, AGC_SLOW):
                    self._window = collections.deque()
                    self._set(phase="listening", listen_since=time.monotonic())
                    return
            self._wait(60)
            return
        if time.monotonic() - self._noise_at > 3600:
            self._measure_noise()
        full = self.matcher is None and (
            self.last_scan_full == 0 or time.monotonic() - self.last_scan_full > 2 * 3600)
        just_scanned = time.monotonic() - getattr(self, "_last_scan_end", -1e9) < 120
        if (full or not just_scanned) and not self._scan(full=full):
            return
        now = time.monotonic()
        with self._lock:
            rd = dict(self.readings)
        for c in self.ranked(sch.MIN_REMAINING_MIN):
            r = rd.get(c.khz)
            if not r or r[0] < self.start_db():
                break
            if self.tried.get(c.khz, 0) > now:
                continue
            if not self._tune(c.khz, AGC_SLOW):
                continue
            self._set(phase=f"checking {c.khz:g} kHz")
            if self._wait(SETTLE_S):
                return
            v = self._measure(SAMPLE_S)
            if v is None:
                return
            with self._lock:
                self.readings[c.khz] = (v, time.monotonic())
            if v < self.start_db():
                log.info("weak  %s — %s", c.label(), s_text(v))
                self.tried[c.khz] = time.monotonic() + WEAK_RETRY_S
                continue
            log.info("LISTENING  %s — %s", c.label(), s_text(v))
            self._window = collections.deque()
            self._set(phase="listening", listen_since=time.monotonic())
            return
        self._set(phase="nothing strong enough — rescanning in 2 minutes")
        self._wait(120)

    def _leave(self, why: str) -> None:
        log.info("Leaving %g kHz: %s", self.khz, why)
        self.tried[self.khz] = time.monotonic() + (
            HEARD_RETRY_S if why.startswith("listened") else WEAK_RETRY_S)
        self._set(listen_since=None, msg=f"Left {self.khz:g} kHz: {why}")

    def _listen_step(self) -> None:
        now = time.monotonic()
        elapsed = now - self.listen_since
        if elapsed >= self.dwell_s:
            return self._leave(f"listened {self.dwell_s // 60} minutes")
        if not any(c.khz == self.khz for c in self.candidates(min_left=1)):
            return self._leave("broadcast ended (schedule)")
        v = self.radio.smeter()
        if v is not None:
            self._set(smeter=v)
            self._window.append((now, v))
        while self._window and self._window[0][0] < now - WATCH_WINDOW_S:
            self._window.popleft()
        if self.radio.has_meter and elapsed >= WATCH_GRACE_S and len(self._window) >= 10:
            med = int(statistics.median(x for _, x in self._window))
            if med < self.stay_db():
                return self._leave(f"faded to {s_text(med)} (1-minute median)")
        self._wait(WATCH_EVERY_S)


# ── Settings dialog ────────────────────────────────────────────────────────
class SettingsDialog(tk.Toplevel):
    BAUDS = ["(default)", "1200", "2400", "4800", "9600", "19200", "38400", "57600", "115200"]

    def __init__(self, master, settings: dict, models: list):
        super().__init__(master)
        self.title("Settings")
        self.transient(master)
        self.resizable(False, False)
        self.result: Optional[dict] = None
        self.s = dict(settings)
        self.models = models
        self.labels = [m.label() for m in models]
        pad = {"padx": 8, "pady": 3}

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        # Radio tab
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Radio")
        ttk.Label(f, text=f"Radio model ({len(models)} Hamlib models):").grid(
            row=0, column=0, columnspan=3, sticky="w", **pad)
        self.filter = tk.StringVar()
        ttk.Label(f, text="Search:").grid(row=1, column=0, sticky="w", **pad)
        e = ttk.Entry(f, textvariable=self.filter, width=30)
        e.grid(row=1, column=1, sticky="w", **pad)
        self.filter.trace_add("write", lambda *_: self._refilter())
        lf = ttk.Frame(f)
        lf.grid(row=2, column=0, columnspan=3, sticky="nsew", **pad)
        self.mlist = tk.Listbox(lf, width=56, height=7, exportselection=False)
        sb = ttk.Scrollbar(lf, command=self.mlist.yview)
        self.mlist.configure(yscrollcommand=sb.set)
        self.mlist.pack(side="left", fill="both")
        sb.pack(side="right", fill="y")
        self.selected = ttk.Label(f, font=("Segoe UI", 9, "bold"))
        self.selected.grid(row=9, column=0, columnspan=3, sticky="w", **pad)
        self.mlist.bind("<<ListboxSelect>>", lambda _e: self._show_selected())
        self._refilter()
        self._show_selected()

        ttk.Label(f, text="Port:").grid(row=3, column=0, sticky="w", **pad)
        self.port = ttk.Combobox(f, values=self._ports(), width=28)
        self.port.set(self.s["port"])
        self.port.grid(row=3, column=1, sticky="w", **pad)
        ttk.Label(f, text="COM port, or host:port for network radios",
                  foreground="gray").grid(row=3, column=2, sticky="w")
        ttk.Label(f, text="Baud rate:").grid(row=4, column=0, sticky="w", **pad)
        self.baud = ttk.Combobox(f, values=self.BAUDS, width=12, state="readonly")
        self.baud.set(str(self.s["baud"]) if self.s["baud"] else self.BAUDS[0])
        self.baud.grid(row=4, column=1, sticky="w", **pad)
        ttk.Label(f, text="Preamp:").grid(row=5, column=0, sticky="w", **pad)
        self.preamp = ttk.Combobox(f, values=["on", "off", "leave"], width=12, state="readonly")
        self.preamp.set(self.s["preamp"])
        self.preamp.grid(row=5, column=1, sticky="w", **pad)
        ttk.Label(f, text="'on' = IPO off on Yaesu radios", foreground="gray").grid(
            row=5, column=2, sticky="w")
        self.lines_off = tk.BooleanVar(value=self.s["serial_lines_off"])
        ttk.Checkbutton(f, text="Keep DTR and RTS off on the serial port (recommended: "
                        "they key some interfaces)", variable=self.lines_off).grid(
            row=6, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(f, text="Extra Hamlib settings:").grid(row=7, column=0, sticky="w", **pad)
        self.extra = ttk.Entry(f, width=30)
        self.extra.insert(0, self.s["extra_conf"])
        self.extra.grid(row=7, column=1, sticky="w", **pad)
        ttk.Label(f, text="e.g. civaddr=0x94", foreground="gray").grid(row=7, column=2, sticky="w")
        self.demo = tk.BooleanVar(value=self.s["demo"])
        ttk.Checkbutton(f, text="Demo mode (simulated radio, no radio needed)",
                        variable=self.demo).grid(row=8, column=0, columnspan=3, sticky="w", **pad)

        # Listening tab
        g = ttk.Frame(nb, padding=10)
        nb.add(g, text="Listening")
        rows = [("Your Maidenhead grid (for distances):", "grid", 10),
                ("Preferred languages, EiBi codes, best first:", "langs", 16),
                ("Start listening at (dB vs S9, S5 = -24):", "start_db", 8),
                ("Keep listening while above (dB vs S9, S3 = -36):", "stay_db", 8),
                ("Margin above the noise floor to start (dB):", "margin_db", 8),
                ("Minutes per broadcast:", "dwell_min", 8)]
        self.entries = {}
        for i, (text, key, w) in enumerate(rows):
            ttk.Label(g, text=text).grid(row=i, column=0, sticky="w", **pad)
            en = ttk.Entry(g, width=w)
            en.insert(0, str(self.s[key]))
            en.grid(row=i, column=1, sticky="w", **pad)
            self.entries[key] = en
        ttk.Label(g, text="Language codes: E English, S Spanish, P Portuguese, F French, "
                  "D German, A Arabic, M Mandarin, R Russian …", foreground="gray").grid(
            row=len(rows), column=0, columnspan=2, sticky="w", **pad)

        b = ttk.Frame(self)
        b.pack(fill="x", padx=10, pady=(0, 10))
        ttk.Button(b, text="Help", command=lambda: open_help("radio")).pack(side="left")
        ttk.Button(b, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(b, text="OK", command=self._ok, default="active").pack(side="right", padx=6)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()
        e.focus_set()

    def _ports(self) -> list[str]:
        try:
            from serial.tools import list_ports
            return [f"{p.device}" for p in sorted(list_ports.comports(), key=lambda p: p.device)]
        except Exception:
            return []

    def _show_selected(self) -> None:
        sel = self.mlist.curselection()
        if sel:
            label = self._shown[sel[0]].label()
        else:
            label = self.s.get("model_label") or "none"
        self.selected.config(text=f"Selected radio: {label}")

    def _refilter(self) -> None:
        q = self.filter.get().lower().split()
        self.mlist.delete(0, "end")
        self._shown = []
        for m, lab in zip(self.models, self.labels):
            if all(w in lab.lower() for w in q):
                self.mlist.insert("end", lab)
                self._shown.append(m)
                if m.number == self.s["model"]:
                    self.mlist.selection_set("end")
                    self.mlist.see("end")

    def _ok(self) -> None:
        sel = self.mlist.curselection()
        if sel:
            m = self._shown[sel[0]]
            self.s["model"], self.s["model_label"] = m.number, m.label()
        self.s["port"] = self.port.get().strip()
        b = self.baud.get()
        self.s["baud"] = int(b) if b.isdigit() else 0
        self.s["preamp"] = self.preamp.get()
        self.s["serial_lines_off"] = self.lines_off.get()
        self.s["extra_conf"] = self.extra.get().strip()
        self.s["demo"] = self.demo.get()
        try:
            for key in ("start_db", "stay_db", "margin_db", "dwell_min"):
                self.s[key] = int(self.entries[key].get())
        except ValueError:
            messagebox.showerror("Settings", "The levels and minutes must be whole numbers.",
                                 parent=self)
            return
        self.s["grid"] = self.entries["grid"].get().strip()
        if self.s["grid"] and not sch.grid_to_latlon(self.s["grid"]):
            messagebox.showerror("Settings", "That is not a Maidenhead grid (e.g. FN31pr).",
                                 parent=self)
            return
        self.s["langs"] = self.entries["langs"].get().strip() or "E"
        if not self.s["demo"] and not self.s["model"]:
            messagebox.showerror("Settings", "Choose a radio model (or Demo mode).", parent=self)
            return
        self.result = self.s
        self.destroy()


# ── main window ────────────────────────────────────────────────────────────
class MainWindow:
    def __init__(self, root: tk.Tk, entries, season, codes):
        self.root, self.entries, self.season, self.codes = root, entries, season, codes
        self.settings = load_settings()
        self.ctl: Optional[Controller] = None
        self.radio = None
        self._target: Optional[float] = None
        self._list_khz: list[float] = []
        self._models = None
        self._connecting = False
        self._query, self._matcher = "", None
        self._apply_home()

        root.title(APP_NAME)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(1180, sw - 40), min(740, sh - 90)
        root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2 - 20)}")
        root.minsize(min(980, sw - 40), min(600, sh - 90))
        root.protocol("WM_DELETE_WINDOW", self.on_exit)
        root.bind_all("<F1>", lambda _e: open_help())
        self._menu()

        self.status = ttk.Label(root, relief="sunken", anchor="w", padding=(6, 2))
        self.status.pack(side="bottom", fill="x")
        main = ttk.Frame(root, padding=10)
        main.pack(fill="both", expand=True)
        right = ttk.Frame(main)
        right.pack(side="right", fill="y", padx=(10, 0))
        left = ttk.Frame(main)
        left.pack(side="left", fill="both", expand=True)

        clock = ttk.Frame(left)
        clock.pack(fill="x")
        self.utc = ttk.Label(clock, font=("Segoe UI", 22, "bold"))
        self.utc.pack(side="left")
        self.local = ttk.Label(left, font=("Segoe UI", 11))
        self.local.pack(anchor="w")

        now = ttk.LabelFrame(left, text="Now tuned", padding=(10, 4, 10, 8))
        now.pack(fill="x", pady=(10, 0))
        self.freq = ttk.Label(now, font=("Segoe UI", 30, "bold"))
        self.freq.pack(anchor="w")
        self.band = ttk.Label(now, foreground="gray")
        self.band.pack(anchor="w")
        self.station = ttk.Label(now, font=("Segoe UI", 16, "bold"), wraplength=600)
        self.station.pack(anchor="w", pady=(8, 0))
        self.details = ttk.Label(now, wraplength=600)
        self.details.pack(anchor="w", pady=(2, 0))
        self.location = ttk.Label(now, wraplength=600)
        self.location.pack(anchor="w", pady=(2, 0))
        self.cochan = ttk.Label(now, foreground="gray", wraplength=600)
        self.cochan.pack(anchor="w", pady=(2, 0))

        sig = ttk.LabelFrame(left, text="Signal", padding=(10, 4, 10, 8))
        sig.pack(fill="x", pady=(10, 0))
        row = ttk.Frame(sig)
        row.pack(fill="x")
        self.meter = ttk.Progressbar(row, maximum=114, length=380)
        self.meter.pack(side="left")
        self.stext = ttk.Label(row, font=("Segoe UI", 13, "bold"), width=8)
        self.stext.pack(side="left", padx=10)
        self.thresh = ttk.Label(sig, foreground="gray")
        self.thresh.pack(anchor="w", pady=(4, 0))

        btns = ttk.Frame(left)
        btns.pack(fill="x", pady=(12, 0))
        ttk.Button(btns, text="◀  Back", width=12, command=lambda: self.step(-1)).pack(side="left")
        ttk.Button(btns, text="Forward  ▶", width=12,
                   command=lambda: self.step(+1)).pack(side="left", padx=6)
        self.auto_btn = ttk.Button(btns, text="Auto", width=12, command=self.on_auto)
        self.auto_btn.pack(side="left", padx=(18, 0))
        ttk.Button(btns, text="Rescan", width=12, command=self.on_rescan).pack(side="left", padx=6)
        self.mode = ttk.Label(left, font=("Segoe UI", 10, "bold"), wraplength=600)
        self.mode.pack(anchor="w", pady=(10, 0))
        self.msg = ttk.Label(left, foreground="gray", wraplength=600)
        self.msg.pack(anchor="w")

        srow = ttk.Frame(right)
        srow.pack(fill="x", pady=(0, 6))
        ttk.Label(srow, text="Search:").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(srow, textvariable=self.search_var, width=24)
        self.search_entry.pack(side="left", padx=4)
        self.search_entry.bind("<Return>", lambda _e: self.on_search())
        self.search_entry.bind("<Escape>", lambda _e: self.on_clear_search())
        ttk.Button(srow, text="Search", width=8, command=self.on_search).pack(side="left")
        ttk.Button(srow, text="Clear", width=7, command=self.on_clear_search).pack(side="left",
                                                                                padx=4)
        self.list_title = ttk.Label(right, text="Active now — strongest first",
                                    font=("Segoe UI", 10, "bold"))
        self.list_title.pack(anchor="w")
        ttk.Label(right, text="Search by station, country, language, target area or site, "
                  "e.g. BBC, China, Brazil, Portuguese", foreground="gray",
                  wraplength=440).pack(anchor="w")
        tf = ttk.Frame(right)
        tf.pack(fill="both", expand=True, pady=(4, 0))
        self.tree = ttk.Treeview(tf, columns=("khz", "sig", "station", "country"),
                                 show="headings", height=24, selectmode="browse")
        for col, text, w, anchor in (("khz", "kHz", 82, "e"), ("sig", "Signal", 60, "e"),
                                     ("station", "Station", 190, "w"),
                                     ("country", "Country", 110, "w")):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=w, anchor=anchor, stretch=(col == "station"))
        sb = ttk.Scrollbar(tf, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("tuned", background="#cce8ff")
        self.tree.bind("<Double-1>", self.on_pick)
        self.tree.bind("<Return>", self.on_pick)
        ttk.Label(right, text="Double-click a station to tune it.",
                  foreground="gray").pack(anchor="w")

        self._tick_clock()
        self._tick_state()
        self._tick_list()
        if self.settings["demo"] or self.settings["model"]:
            root.after(300, self.connect)
        else:
            root.after(300, self.open_settings)

    def _menu(self) -> None:
        m = tk.Menu(self.root)
        f = tk.Menu(m, tearoff=False)
        f.add_command(label="Settings…", command=self.open_settings)
        f.add_separator()
        f.add_command(label="Exit", command=self.on_exit)
        m.add_cascade(label="File", menu=f)
        r = tk.Menu(m, tearoff=False)
        r.add_command(label="Connect", command=self.connect)
        r.add_command(label="Disconnect", command=self.disconnect)
        r.add_separator()
        r.add_command(label="Rescan all stations", command=self.on_rescan)
        r.add_command(label="Auto", command=self.on_auto)
        m.add_cascade(label="Radio", menu=r)
        h = tk.Menu(m, tearoff=False)
        h.add_command(label="SW Listener Help", accelerator="F1", command=open_help)
        h.add_separator()
        h.add_command(label="EiBi schedule website",
                      command=lambda: webbrowser.open("http://www.eibispace.de/"))
        h.add_command(label="Open log folder", command=lambda: os.startfile(DATA_DIR))
        h.add_separator()
        h.add_command(label=f"Send feedback… ({APP_FEEDBACK})", command=self.feedback)
        h.add_command(label=f"About {APP_NAME}", command=self.about)
        m.add_cascade(label="Help", menu=h)
        self.root.config(menu=m)

    def _apply_home(self) -> None:
        sch.HOME = sch.grid_to_latlon(self.settings.get("grid", ""))

    # ── connection ──
    def connect(self) -> None:
        if self.ctl or self._connecting:
            return
        s = self.settings
        if s["demo"]:
            radio = DemoRadio()
        else:
            if not s["model"]:
                self.open_settings()
                return
            radio = HamlibRadio(s["model"], s["port"], s["baud"], s["preamp"],
                                s["serial_lines_off"], s["extra_conf"])
            if s["model"] in s.get("rts_refused_models", []):
                radio._rts_off = False       # learned earlier: DTR only, skip the failed try
        self._connecting = True
        self.status.config(text=f"Connecting to {s['model_label'] or 'demo radio'}…")

        def work():
            ok = radio.open()
            self.root.after(0, lambda: self._connected(radio, ok))
        threading.Thread(target=work, daemon=True, name="connect").start()

    def _connected(self, radio, ok: bool) -> None:
        self._connecting = False
        if not ok:
            s = self.settings
            baud = s["baud"] or "the radio's default"
            messagebox.showerror(APP_NAME, (
                f"Could not connect to the radio.\n\nRadio model: {s['model_label']}\n"
                f"Port: {s['port'] or '(none)'}    Baud rate: {baud}\n\n{radio.last_error}\n\n"
                "Check that the model matches your radio exactly (File > Settings), that the "
                "port and baud rate match the radio's CAT settings, and that no other program "
                "is using the port."))
            self.status.config(text="Not connected")
            return
        self.radio = radio
        s = self.settings
        if (isinstance(radio, HamlibRadio) and not radio._rts_off
                and s["model"] not in s.get("rts_refused_models", [])):
            s.setdefault("rts_refused_models", []).append(s["model"])
            save_settings(s)
            log.info("Remembered: model %s connects with only DTR held off", s["model"])
        self.ctl = Controller(radio, self.entries, self.season, self.settings,
                              demo=self.settings["demo"])
        self.ctl.start()

    def disconnect(self, then=None) -> None:
        if not self.ctl:
            if then:
                then()
            return
        ctl, self.ctl = self.ctl, None
        ctl.send("quit")
        self.status.config(text="Restoring the radio and disconnecting…")
        t0 = time.monotonic()

        def wait():
            if ctl.stopped.is_set() or time.monotonic() - t0 > 25:
                self.radio = None
                self.status.config(text="Not connected")
                if then:
                    then()
            else:
                self.root.after(200, wait)
        wait()

    def open_settings(self) -> None:
        if self._models is None:
            self.root.config(cursor="watch")
            self.root.update()
            self._models = list_models()
            self.root.config(cursor="")
        dlg = SettingsDialog(self.root, self.settings, self._models)
        self.root.wait_window(dlg)
        if dlg.result:
            self.settings = dlg.result
            save_settings(self.settings)
            self._apply_home()
            self.disconnect(then=self.connect)

    def about(self) -> None:
        messagebox.showinfo(f"About {APP_NAME}", (
            f"{APP_NAME} {APP_VERSION}\n\nAuthor: {APP_AUTHOR}\nFeedback: {APP_FEEDBACK}\n\n"
            "Receive-only shortwave broadcast listener for any "
            "radio supported by Hamlib.\n\nSchedule: EiBi (Eike Bierwirth), eibispace.de\n"
            "Radio control: Hamlib (LGPL/GPL), hamlib.github.io\n\n"
            "This program never transmits: it has no PTT or transmit command.\n\n"
            "Free software under the MIT License. Provided \"as is\", without warranty of "
            "any kind, express or implied, including merchantability and fitness for a "
            "particular purpose. Use at your own risk."))

    def feedback(self) -> None:
        """Open a new email to the author (default mail program)."""
        from urllib.parse import quote
        subject = quote(f"{APP_NAME} {APP_VERSION} feedback")
        if not webbrowser.open(f"mailto:{APP_FEEDBACK}?subject={subject}"):
            messagebox.showinfo(APP_NAME, f"Send feedback by email to {APP_FEEDBACK}")

    def on_exit(self) -> None:
        self.disconnect(then=self.root.destroy)

    # ── periodic updates ──
    def _tick_clock(self) -> None:
        now = sch.utcnow()
        local = dt.datetime.now()
        self.utc.config(text=f"{now:%H:%M:%S} UTC")
        self.local.config(text=f"Local {local:%H:%M:%S}  ·  {local:%A %d %B %Y}")
        self.root.after(250, self._tick_clock)

    def _cand(self, khz):
        for c in sch.on_air_now(self.entries, self.season, self._langs(), sch.utcnow(), 1):
            if c.khz == khz:
                return c
        return None

    def _langs(self) -> list[str]:
        return [x.strip() for x in self.settings["langs"].split(",") if x.strip()]

    def _tick_state(self) -> None:
        self.root.after(500, self._tick_state)
        if not self.ctl:
            if not self._connecting:
                self.mode.config(text="Not connected — Radio > Connect, or File > Settings")
            return
        s = self.ctl.snapshot()
        khz = s["khz"]
        if khz:
            self.freq.config(text=f"{khz:,.1f} kHz".replace(",", " "))
            self.band.config(text=f"{band_name(khz)}  ·  {khz / 1000:.4f} MHz  ·  AM")
            c = self._cand(khz)
            langs = self._langs()
            if c:
                pref = sorted(c.entries, key=lambda em: (em[0].lang not in langs,
                              langs.index(em[0].lang) if em[0].lang in langs else 0))
                e, left = pref[0]
                self.station.config(text=e.station)
                self.details.config(text=(
                    f"{self.codes.language(e.lang)}  ·  to {self.codes.target(e.target) or '—'}"
                    f"  ·  {e.start // 60:02d}{e.start % 60:02d}–{e.end // 60:02d}{e.end % 60:02d}"
                    f" UTC  ({left} min left)" + (f"  ·  days {e.days}" if e.days else "")))
                place, ll = self.codes.site(e)
                path = sch.path_from_home(ll)
                self.location.config(text=f"Station: {self.codes.country(e.itu)}    "
                                          f"Transmitter: {place}" + (f"  ({path})" if path else ""))
                others = list(dict.fromkeys(f"{o.station} ({o.itu})" for o, _ in pref[1:]
                                            if (o.station, o.itu) != (e.station, e.itu)))
                self.cochan.config(text="Also scheduled here: " + "; ".join(others)
                                   if others else "")
            else:
                self.station.config(text="(noise reference — nothing scheduled)"
                                    if s["phase"].startswith("measuring") else
                                    "(nothing scheduled on this frequency now)")
                for w in (self.details, self.location, self.cochan):
                    w.config(text="")
        v = s["smeter"]
        self.meter["value"] = 0 if v is None else max(0, v + 54)
        self.stext.config(text=s_text(v))
        self.thresh.config(text=(f"Noise floor {s_text(s['noise'])}  ·  start at {s_text(s['start'])}"
                                 f"  ·  stay while {s_text(s['stay'])} or better"))
        if s["auto"]:
            if s["listen_since"]:
                m = (time.monotonic() - s["listen_since"]) / 60
                st = f"AUTO — listening, {m:.0f} of {self.ctl.dwell_s // 60} minutes"
            else:
                st = f"AUTO — {s['phase']}"
        else:
            st = "MANUAL — press Auto to resume automatic selection"
        self.mode.config(text=st)
        self.msg.config(text=s["msg"])
        name = self.settings["model_label"] if not self.settings["demo"] else "Demo radio"
        port = f" on {self.settings['port']}" if self.settings["port"] and not self.settings["demo"] else ""
        self.status.config(text=f"Connected: {name}{port}   ·   receive only   ·   "
                                f"EiBi {self.season.upper()}")

    def _tick_list(self) -> None:
        self.root.after(3000, self._tick_list)
        self._refresh_list()

    def _refresh_list(self) -> None:
        if self.ctl:
            ranked = self.ctl.ranked()
            rd = self.ctl.snapshot()["readings"]
            tuned = self.ctl.khz
        else:
            ranked = sch.on_air_now(self.entries, self.season, self._langs(), sch.utcnow(), 1)
            if self._matcher:
                ranked = [c for c in ranked if self._matcher(c)]
            rd, tuned = {}, None
        if self._query:
            self.list_title.config(text=f"{len(ranked)} matching '{self._query}' — strongest first")
        else:
            self.list_title.config(text=f"Active now ({len(ranked)}) — strongest first")
        top = self.tree.yview()[0]
        self.tree.delete(*self.tree.get_children())
        self._list_khz = []
        langs = self._langs()
        for c in ranked:
            r = rd.get(c.khz)
            e = max(c.entries, key=lambda em: em[0].lang in langs)[0]
            self.tree.insert("", "end", iid=str(c.khz), values=(
                f"{c.khz:.1f}", s_text(r[0]) if r else "—", e.station,
                self.codes.country(e.itu)), tags=("tuned",) if c.khz == tuned else ())
            self._list_khz.append(c.khz)
        self.tree.yview_moveto(top)

    # ── actions ──
    def step(self, d: int) -> None:
        if not self.ctl or not self._list_khz:
            return
        cur = self._target if self._target is not None else self.ctl.khz
        i = (self._list_khz.index(cur) + d) if cur in self._list_khz else (0 if d > 0 else -1)
        i %= len(self._list_khz)
        self._target = self._list_khz[i]
        self.ctl.send("goto", self._target)
        self.tree.see(str(self._target))
        self.tree.selection_set(str(self._target))

    def on_pick(self, _evt=None) -> None:
        sel = self.tree.selection()
        if sel and self.ctl:
            self._target = float(sel[0])
            self.ctl.send("goto", self._target)

    # ── search ──
    def _search_text(self, e) -> str:
        """Everything a search can match for one schedule entry."""
        place, _ = self.codes.site(e)
        parts = [e.station, e.itu, self.codes.country(e.itu), COUNTRY_ALIASES.get(e.itu, ""),
                 self.codes.language(e.lang) if e.lang else "", self.codes.target(e.target),
                 COUNTRY_ALIASES.get(e.target, ""), place]
        host = e.site[1:].partition("-")[0] if e.site.startswith("/") else ""
        if host:
            parts += [self.codes.country(host), COUNTRY_ALIASES.get(host, "")]
        return fold(" ".join(parts))

    def _make_matcher(self, query: str):
        words = fold(query).split()
        if not words:
            return None
        cache: dict = {}

        def match(c) -> bool:
            for e, _ in c.entries:
                key = id(e)
                if key not in cache:
                    cache[key] = self._search_text(e)
                if all(w in cache[key] for w in words):
                    return True
            return False
        return match

    def on_search(self) -> None:
        query = self.search_var.get().strip()
        if not query:
            return self.on_clear_search()
        matcher = self._make_matcher(query)
        now_on = sch.on_air_now(self.entries, self.season, self._langs(), sch.utcnow(), 1)
        n = sum(1 for c in now_on if matcher(c))
        if n == 0:
            messagebox.showinfo(APP_NAME, f"No station on the air now matches '{query}'. "
                                "Try a station name (BBC), a country (China, Brazil), a "
                                "language (Spanish) or a target area (Europe).")
            return
        self._query, self._matcher = query, matcher
        self._target = None
        log.info("Search '%s': %d stations on the air now", query, n)
        if self.ctl:
            self.ctl.send("filter", query, matcher)
        self._tick_list_now()

    def on_clear_search(self) -> None:
        self.search_var.set("")
        if self._query and self.ctl:
            self.ctl.send("filter", "", None)
        self._query, self._matcher = "", None
        self._tick_list_now()

    def _tick_list_now(self) -> None:
        """Refresh the list at once (its 3-second timer keeps running)."""
        self.root.after(50, self._refresh_list)

    def on_auto(self) -> None:
        self._target = None
        if self.ctl:
            self.ctl.send("auto")

    def on_rescan(self) -> None:
        if self.ctl:
            self.ctl.send("scan")


def main() -> int:
    fmt = "%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s"
    logging.Formatter.converter = time.gmtime
    handlers = [logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=2_000_000,
                                                     backupCount=3, encoding="utf-8")]
    if sys.stdout:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format=fmt, datefmt="%Y-%m-%d %H:%M:%S",
                        handlers=handlers)
    log.info("%s %s starting", APP_NAME, APP_VERSION)
    if "--selftest" in sys.argv:
        from hamlib_radio import find_rigctld
        exe = find_rigctld()
        models = list_models()
        path, season = sch.fetch_schedule(sch.utcnow().date())
        n = len(sch.on_air_now(sch.load_schedule(path), season, ["E"], sch.utcnow()))
        r = HamlibRadio(1)                       # Hamlib's dummy radio
        ok = r.open() and r.tune(9500) and r.smeter() is not None
        r.restore()
        log.info("SELFTEST rigctld=%s models=%d schedule=%s on_air=%d dummy_radio=%s",
                 exe, len(models), season, n, ok)
        return 0 if exe and models and n and ok else 1

    try:                                    # sharp text on scaled displays
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    try:
        root.iconbitmap(default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                             "swlistener.ico"))
    except tk.TclError:
        pass
    try:
        ttk.Style(root).theme_use("vista")
    except tk.TclError:
        pass
    root.withdraw()
    try:
        path, season = sch.fetch_schedule(sch.utcnow().date())
    except SystemExit as e:
        messagebox.showerror(APP_NAME, f"{e}\n\nCheck the internet connection and try again.")
        return 1
    entries = sch.load_schedule(path)
    codes = sch.Codes.load()
    log.info("EiBi %s: %d entries", season.upper(), len(entries))
    root.deiconify()
    MainWindow(root, entries, season, codes)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

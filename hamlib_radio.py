"""
hamlib_radio.py — receive-only radio control through Hamlib's rigctld.

SW Listener starts the bundled rigctld.exe for the radio model chosen in
Settings (any of Hamlib's ~300 models) and talks to it over localhost TCP
using rigctld's extended protocol (every reply ends with "RPRT n").

RECEIVE ONLY.  This class has no transmit or PTT method and never sends
Hamlib's T/set_ptt command.  rigctld is started with dtr_state=OFF and
rts_state=OFF on serial radios, so even if the PTT port is chosen by mistake
the serial lines that key many interfaces stay low.
"""

from __future__ import annotations

import logging
import os
import re
import socket
import subprocess
import time
from dataclasses import dataclass
from typing import Optional

from app_paths import BUNDLE_DIR, DATA_DIR

RIGCTLD_LOG = os.path.join(DATA_DIR, "rigctld.log")

log = logging.getLogger("hamlib")

CREATE_NO_WINDOW = 0x08000000
# Hamlib AGC level values (rig.h enum agc_level_e)
AGC_FAST = 2
AGC_SLOW = 3


def find_rigctld() -> Optional[str]:
    """Bundled rigctld (hamlib\\ next to the program), else a WSJT-X copy."""
    names = ("rigctld.exe", "rigctld-wsjtx.exe")
    dirs = [os.path.join(BUNDLE_DIR, "hamlib"), BUNDLE_DIR,
            r"C:\WSJT\wsjtx\bin", r"C:\Program Files\wsjtx\bin",
            r"C:\Program Files (x86)\wsjtx\bin"]
    for d in dirs:
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p):
                return p
    return None


@dataclass
class RigModel:
    number: int
    mfg: str
    model: str
    status: str

    def label(self) -> str:
        return f"{self.mfg} {self.model}".strip() + f"  (#{self.number})"


def list_models(rigctld: Optional[str] = None) -> list[RigModel]:
    """All radio models Hamlib knows (`rigctld -l`)."""
    exe = rigctld or find_rigctld()
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "-l"], capture_output=True, text=True, timeout=20,
                             creationflags=CREATE_NO_WINDOW).stdout
    except Exception as e:
        log.warning("rigctld -l failed: %s", e)
        return []
    lines = out.splitlines()
    hdr = next((ln for ln in lines if "Rig #" in ln and "Mfg" in ln), None)
    if not hdr:
        return []
    c_mfg, c_model, c_ver = hdr.index("Mfg"), hdr.index("Model"), hdr.index("Version")
    c_stat = hdr.index("Status")
    c_macro = hdr.index("Macro") if "Macro" in hdr else None
    models = []
    for ln in lines[lines.index(hdr) + 1:]:
        num = ln[:c_mfg].strip()
        if not num.isdigit():
            continue
        models.append(RigModel(int(num), ln[c_mfg:c_model].strip(), ln[c_model:c_ver].strip(),
                               ln[c_stat:c_macro].strip()))
    models.sort(key=lambda m: (m.mfg.lower() not in ("hamlib",), m.mfg.lower(), m.model.lower()))
    return models


class RigError(Exception):
    pass


class HamlibRadio:
    """The listener's radio interface: tune(), smeter() (dB relative to S9),
    open(), restore().  Every method is receive-only."""

    def __init__(self, model: int, port: str = "", baud: int = 0,
                 preamp: str = "on", serial_lines_off: bool = True, extra_conf: str = ""):
        self.model, self.port, self.baud = model, port, baud
        self.preamp_mode = preamp            # "on" | "off" | "leave"
        self.serial_lines_off = serial_lines_off
        self.extra_conf = extra_conf.strip()
        self.proc: Optional[subprocess.Popen] = None
        self.sock: Optional[socket.socket] = None
        self.saved: dict = {}
        self.get_levels: set[str] = set()
        self.set_levels: set[str] = set()
        self.preamp_steps: list[int] = []
        self.has_meter = False
        self.last_error = ""
        # RTS is held off too, unless the radio's Hamlib driver uses hardware
        # flow control (RTS/CTS), as the Yaesu FT-891's does: then Hamlib
        # refuses rts_state ("cannot set RTS with hardware handshake").
        self._rts_off = True

    # ── rigctld process and protocol ──
    def _start(self) -> None:
        exe = find_rigctld()
        if not exe:
            raise RigError("Hamlib rigctld.exe not found (it should be in the program's "
                           "hamlib folder)")
        with socket.socket() as s:            # a free localhost port
            s.bind(("127.0.0.1", 0))
            tcp = s.getsockname()[1]
        args = [exe, "-m", str(self.model), "-T", "127.0.0.1", "-t", str(tcp)]
        if self.port:
            args += ["-r", self.port]
        if self.baud:
            args += ["-s", str(self.baud)]
        conf = []
        is_serial = self.port.upper().startswith("COM") or self.port.startswith("\\\\.\\")
        if self.serial_lines_off and is_serial:
            conf.append("dtr_state=OFF")
            if self._rts_off:
                conf.append("rts_state=OFF")
        if self.extra_conf:
            conf.append(self.extra_conf)
        if conf:
            args.append("--set-conf=" + ",".join(conf))
        log.info("Starting %s", " ".join(args))
        # rigctld's messages go to a file: a pipe nobody reads could fill and stall it
        self._errf = open(RIGCTLD_LOG, "wb")
        self.proc = subprocess.Popen(args, stdout=self._errf, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        t_end = time.monotonic() + 15
        while time.monotonic() < t_end:
            if self.proc.poll() is not None:
                raise RigError("rigctld exited: " + (self._stderr_tail()
                                                     or f"code {self.proc.returncode}"))
            try:
                self.sock = socket.create_connection(("127.0.0.1", tcp), timeout=2)
                self.sock.settimeout(5)
                self._buf = b""
                return
            except OSError:
                time.sleep(0.2)
        raise RigError("rigctld did not start listening within 15 s")

    def _stderr_tail(self, n: int = 3) -> str:
        """rigctld's last meaningful messages (its startup 'init' lines skipped)."""
        try:
            with open(RIGCTLD_LOG, encoding="utf-8", errors="replace") as f:
                lines = [ln.strip() for ln in f if ln.strip() and "init" not in ln.lower()]
            return " / ".join(lines[-n:])
        except OSError:
            return ""

    def _cmd(self, cmd: str) -> tuple[int, dict, list[str]]:
        """Send one extended-protocol command.  Returns (RPRT code, {key: value},
        raw lines)."""
        if not self.sock:
            raise RigError("not connected")
        self.sock.sendall(("+\\" + cmd + "\n").encode())
        lines: list[str] = []
        t_end = time.monotonic() + 8
        while True:
            while b"\n" not in self._buf:
                if time.monotonic() > t_end:
                    raise RigError(f"no reply to {cmd!r}")
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise RigError("rigctld closed the connection")
                self._buf += chunk
            line, self._buf = self._buf.split(b"\n", 1)
            text = line.decode(errors="replace").rstrip("\r")
            m = re.match(r"^RPRT (-?\d+)$", text)
            if m:
                kv = {}
                for ln in lines:
                    if ":" in ln:
                        k, _, v = ln.partition(":")
                        kv[k.strip()] = v.strip()
                return int(m[1]), kv, lines
            lines.append(text)

    def _ok(self, cmd: str) -> bool:
        try:
            code, _, _ = self._cmd(cmd)
        except RigError as e:
            self.last_error = str(e)
            return False
        return code == 0

    def _value(self, cmd: str) -> Optional[str]:
        """The last 'key: value' of a get command, or None."""
        try:
            code, kv, lines = self._cmd(cmd)
        except RigError as e:
            self.last_error = str(e)
            return None
        if code != 0:
            return None
        # lines[0] echoes the command ("get_level: PREAMP"); the value follows,
        # as "Frequency: 9500000" or bare ("10").
        if len(lines) < 2:
            return None
        last = lines[-1]
        return last.partition(":")[2].strip() if ":" in last else last.strip()

    # ── capabilities ──
    def _read_caps(self) -> None:
        try:
            _, _, lines = self._cmd("dump_caps")
        except RigError:
            return
        for ln in lines:
            k, _, v = ln.partition(":")
            k = k.strip().lower()
            if k == "get level":
                self.get_levels = {w.split("(")[0] for w in v.split()}
            elif k == "set level":
                self.set_levels = {w.split("(")[0] for w in v.split()}
            elif k == "preamp":
                self.preamp_steps = [int(x) for x in re.findall(r"(\d+)dB", v)]
        log.info("Radio caps: get %s; set %s; preamp %s", sorted(self.get_levels),
                 sorted(self.set_levels), self.preamp_steps)

    # ── public interface ──
    def open(self) -> bool:
        for attempt in (1, 2):
            ok = self._open_once()
            if ok:
                self.last_error = ""
                return True
            if attempt == 2:
                return False
            # Hamlib refuses rts_state on radios whose driver uses RTS/CTS flow
            # control ("cannot set RTS with hardware handshake", Yaesu FT-891).
            # rigctld's message is not reliably readable, so retry once on any
            # failure of a serial radio with only DTR held off.
            is_serial = self.port.upper().startswith("COM") or self.port.startswith("\\\\.\\")
            if self._rts_off and self.serial_lines_off and is_serial:
                log.warning("First connection failed (%s); retrying with only DTR held off "
                            "(radios whose Hamlib driver uses RTS/CTS flow control refuse "
                            "the RTS setting)", self.last_error)
                self._rts_off = False
                continue
            return False
        return False

    def _open_once(self) -> bool:
        try:
            self._start()
            freq = self._value("get_freq")
            if freq is None:
                raise RigError("the radio did not answer (check model, port and baud rate)")
            self._read_caps()
            mode = self._value("get_mode")
            _, kv, _ = self._cmd("get_mode")
            self.saved = {"freq": int(float(freq)), "mode": kv.get("Mode", ""),
                          "passband": kv.get("Passband", "0")}
            for lvl in ("AGC", "PREAMP", "ATT", "RFGAIN"):
                if lvl in self.get_levels and lvl in self.set_levels:
                    v = self._value(f"get_level {lvl}")
                    if v is not None:
                        self.saved[lvl] = v
            log.info("Saved radio state: %s", self.saved)
            self.has_meter = "STRENGTH" in self.get_levels or \
                self._value("get_level STRENGTH") is not None
            if "RFGAIN" in self.set_levels:
                self._ok("set_level RFGAIN 1.0")
            self._front_end()
            return True
        except Exception as e:                # any failure: never leave rigctld running
            if self.proc:
                try:
                    self.proc.wait(1)
                except subprocess.TimeoutExpired:
                    pass
            tail = self._stderr_tail()
            self.last_error = str(e) + ((" — Hamlib: " + tail) if tail else "")
            log.error("Radio: %s", e, exc_info=not isinstance(e, RigError))
            self.close()
            return False

    def _front_end(self) -> None:
        """Preamp per setting (default ON: e.g. FT-891 'IPO off'), attenuator off."""
        if "ATT" in self.set_levels:
            self._ok("set_level ATT 0")
        if "PREAMP" in self.set_levels and self.preamp_mode != "leave":
            want = (self.preamp_steps[0] if self.preamp_steps else 10) \
                if self.preamp_mode == "on" else 0
            cur = self._value("get_level PREAMP")
            if cur is None or int(float(cur)) != want:
                if self._ok(f"set_level PREAMP {want}"):
                    log.info("Preamp set to %s dB", want)

    def tune(self, khz: float, agc: int = AGC_SLOW) -> bool:
        hz = int(round(khz * 1000))
        if not self._ok(f"set_freq {hz}"):
            log.warning("set_freq %d failed: %s", hz, self.last_error)
            return False
        got = self._value("get_freq")
        if got is None or abs(int(float(got)) - hz) > 10:
            log.warning("Frequency %d not confirmed (radio reads %s)", hz, got)
            return False
        _, kv, _ = self._cmd("get_mode")
        if kv.get("Mode") != "AM":
            self._ok("set_mode AM 0")
        self._front_end()                    # band memory may change it
        if "AGC" in self.set_levels:
            self._ok(f"set_level AGC {agc}")
        return True

    def smeter(self) -> Optional[int]:
        """Signal strength in dB relative to S9 (S9 = 0, S1 = -48), or None."""
        v = self._value("get_level STRENGTH")
        try:
            return int(float(v)) if v is not None else None
        except ValueError:
            return None

    def restore(self) -> None:
        s = self.saved
        try:
            if self.sock and s:
                if s.get("freq"):
                    self._ok(f"set_freq {s['freq']}")
                if s.get("mode"):
                    self._ok(f"set_mode {s['mode']} {s.get('passband', '0')}")
                for lvl in ("AGC", "PREAMP", "ATT", "RFGAIN"):
                    if lvl in s:
                        self._ok(f"set_level {lvl} {s[lvl]}")
                log.info("Radio restored: %s", s)
        except Exception as e:
            log.warning("Restore failed: %s", e)
        finally:
            self.close()

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.sendall(b"q\n")
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        if getattr(self, "_errf", None):
            try:
                self._errf.close()
            except OSError:
                pass
            self._errf = None


class DemoRadio:
    """Simulated radio (Settings → Demo): random but repeatable signals."""
    has_meter = True
    last_error = ""

    def __init__(self):
        import random
        self._rnd = random.Random(7)
        self._base: dict[float, int] = {}
        self.khz = 0.0

    def open(self) -> bool:
        return True

    def tune(self, khz: float, agc: int = AGC_SLOW) -> bool:
        self.khz = khz
        time.sleep(0.1)
        return True

    def smeter(self) -> Optional[int]:
        b = self._base.setdefault(self.khz, int(self._rnd.triangular(-50, 40, -30)))
        return max(-54, min(60, b + self._rnd.randint(-4, 4)))

    def restore(self) -> None:
        pass

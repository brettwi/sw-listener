"""
schedule.py — EiBi shortwave schedule: download, parse, "on the air now",
plus EiBi's code tables (languages, countries, target areas, transmitter
sites with coordinates) and great-circle helpers.

EiBi (Eike Bierwirth) publishes the schedule free at http://www.eibispace.de/dx/
"""

from __future__ import annotations

import csv
import datetime as dt
import logging
import math
import os
import re
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Optional

from app_paths import DATA_DIR

SCHED_DIR = os.path.join(DATA_DIR, "schedule")
EIBI_URL = "http://www.eibispace.de/dx/sked-{season}.csv"
REFRESH_DAYS = 7
USER_AGENT = "SW-Listener/1.0"

log = logging.getLogger("schedule")


SW_LO_KHZ, SW_HI_KHZ = 2300, 26100      # shortwave broadcast range
# Shortwave broadcast bands (kHz), ITU allocations widened to where broadcasters
# actually sit.  EiBi also lists utility stations (Volmet, coast and air radio,
# mostly USB voice) without a utility code; nearly all are outside these bands.
BC_BANDS_KHZ = [(2300, 2500), (3200, 3400), (3900, 4050), (4700, 5110),
                (5800, 6300), (7200, 7600), (9250, 10000), (11500, 12200),
                (13500, 13900), (15000, 15900), (17400, 17900), (18900, 19100),
                (21400, 21900), (25600, 26100)]
MIN_REMAINING_MIN = 10                   # don't start a broadcast ending sooner
# Station-name words that mark a non-broadcast entry (EiBi has no utility
# flag in this file): aviation weather, beacons, data modes, military, RFID.
# Also entries an AM receiver can't play: "(USB)" sideband broadcasts and
# "DIGITAL"/"DRM" transmissions.
NOT_BROADCAST = ("volmet", "marker", "beacon", "fax", "rtty", "rfid", "air force",
                 "navy", "jammer", "(usb)", "(lsb)", "digital", "drm")
SKIP_DAYS = {"alt", "harm", "imod", "Ram", "Haj"}
IRREGULAR_DAYS = {"irr", "tent", "test"}
DAY_NAMES = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
# Amateur bands in the SW range: never treated as a quiet noise reference
HAM_KHZ = [(3500, 4000), (5330, 5410), (7000, 7300), (10100, 10150),
           (14000, 14350), (18068, 18168), (21000, 21450), (24890, 24990)]





# ── schedule ───────────────────────────────────────────────────────────────
def _last_sunday(year: int, month: int) -> dt.date:
    d = dt.date(year, month + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - 6) % 7)


def season_code(day: dt.date) -> str:
    """HFCC/EiBi season: A = summer (last Sunday of March), B = winter (last
    Sunday of October, running into the next year)."""
    y = day.year
    if day >= _last_sunday(y, 10):
        return f"b{y % 100:02d}"
    if day >= _last_sunday(y, 3):
        return f"a{y % 100:02d}"
    return f"b{(y - 1) % 100:02d}"


def previous_season(code: str) -> str:
    yy = int(code[1:])
    return f"a{yy:02d}" if code[0] == "b" else f"b{(yy - 1) % 100:02d}"


def fetch_schedule(today: dt.date) -> tuple[str, str]:
    """Path and season of an EiBi CSV for today.  Downloads it if missing or
    older than REFRESH_DAYS; on failure uses the cached copy (if any)."""
    os.makedirs(SCHED_DIR, exist_ok=True)
    for season in (season_code(today), previous_season(season_code(today))):
        path = os.path.join(SCHED_DIR, f"sked-{season}.csv")
        fresh = (os.path.exists(path)
                 and time.time() - os.path.getmtime(path) < REFRESH_DAYS * 86400)
        if not fresh:
            url = EIBI_URL.format(season=season)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                if not data.startswith(b"kHz"):
                    raise ValueError("not an EiBi CSV (header missing)")
                tmp = path + ".tmp"
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, path)
                log.info("Downloaded %s (%d kB)", url, len(data) // 1024)
            except Exception as e:
                log.warning("Could not download %s: %s", url, e)
        if os.path.exists(path):
            return path, season
    raise SystemExit("No EiBi schedule available (download failed, nothing cached)")


@dataclass
class Entry:
    khz: float
    start: int              # minutes after 00:00 UTC
    end: int                # minutes after 00:00 UTC (1440 = 24:00)
    days: str
    itu: str
    station: str
    lang: str
    target: str
    site: str
    persistence: int
    date_from: str = ""
    date_to: str = ""

    def label(self) -> str:
        lang = f" [{self.lang}]" if self.lang else ""
        tgt = f" → {self.target}" if self.target else ""
        return (f"{self.station} ({self.itu}){lang}{tgt} "
                f"{self.start // 60:02d}{self.start % 60:02d}-"
                f"{self.end // 60:02d}{self.end % 60:02d}")


def _hhmm(s: str) -> int:
    return int(s[:2]) * 60 + int(s[2:4])


def load_schedule(path: str) -> list[Entry]:
    out = []
    with open(path, encoding="latin-1", newline="") as f:
        rows = csv.reader(f, delimiter=";")
        next(rows, None)
        for r in rows:
            if len(r) < 9:
                continue
            try:
                khz = float(r[0])
                t0, t1 = r[1].split("-")
                p = int(r[8] or 1)
            except ValueError:
                continue
            out.append(Entry(khz, _hhmm(t0), _hhmm(t1), r[2].strip(), r[3].strip(),
                             r[4].strip(), r[5].strip(), r[6].strip(), r[7].strip(), p,
                             r[9].strip() if len(r) > 9 else "",
                             r[10].split("[")[0].strip() if len(r) > 10 else ""))
    return out


def _days_set(days: str) -> Optional[set[int]]:
    """Weekdays (0 = Monday) an entry runs on; None = every day; empty = skip
    (special codes such as '1.Sa', 'Last7', '3Nov')."""
    if not days or days in IRREGULAR_DAYS:
        return None
    if days.isdigit():
        return {int(c) - 1 for c in days if "1" <= c <= "7"}
    out: set[int] = set()
    for part in days.split(","):
        if "-" in part and len(part) == 5:
            a, b = part.split("-")
            if a not in DAY_NAMES or b not in DAY_NAMES:
                return set()
            i, j = DAY_NAMES.index(a), DAY_NAMES.index(b)
            while True:
                out.add(i)
                if i == j:
                    break
                i = (i + 1) % 7
        else:
            names = [part[k:k + 2] for k in range(0, len(part), 2)]
            if not names or any(n not in DAY_NAMES for n in names):
                return set()
            out.update(DAY_NAMES.index(n) for n in names)
    return out


def _date_ok(e: Entry, now: dt.datetime) -> bool:
    """Persistence 6 = valid only between DDMM dates."""
    if e.persistence != 6:
        return True
    try:
        f = (int(e.date_from[2:4]), int(e.date_from[:2]))
        t = (int(e.date_to[2:4]), int(e.date_to[:2]))
    except (ValueError, IndexError):
        return False
    d = (now.month, now.day)
    return f <= d <= t if f <= t else (d >= f or d <= t)


def usable(e: Entry, season: str) -> bool:
    """A listenable AM broadcast entry (not utility, jammer, CW, inactive)."""
    if not any(lo <= e.khz <= hi for lo, hi in BC_BANDS_KHZ):
        return False
    name = e.station.lower()
    if any(k in name for k in NOT_BROADCAST):
        return False
    if e.persistence >= 90 or e.persistence == 8:
        return False
    if (e.persistence == 5 and season[0] == "b") or (e.persistence == 4 and season[0] == "a"):
        return False
    if "jammer" in e.station.lower():
        return False
    if e.lang.startswith("-") and e.lang != "-MX":       # -CW, -TS, -TY ... not voice
        return False
    if e.days in SKIP_DAYS:
        return False
    return _days_set(e.days) != set()


def minutes_left(e: Entry, now: dt.datetime) -> Optional[int]:
    """Minutes until this entry's scheduled end if it is on the air now, else None."""
    t = now.hour * 60 + now.minute
    if not _date_ok(e, now):
        return None
    days = _days_set(e.days)
    wd = now.weekday()
    if e.start < e.end:                         # same day (incl. 0000-2400)
        if e.start <= t < e.end and (days is None or wd in days):
            return e.end - t
        return None
    if t >= e.start and (days is None or wd in days):           # wraps midnight
        return 1440 - t + e.end
    if t < e.end and (days is None or (wd - 1) % 7 in days):    # began yesterday
        return e.end - t
    return None


@dataclass
class Candidate:
    khz: float
    score: float
    entries: list = field(default_factory=list)    # (Entry, minutes_left)

    @property
    def minutes_left(self) -> int:
        return max(m for _, m in self.entries)

    def label(self) -> str:
        best = max(self.entries, key=lambda em: em[0].lang in ("E", "P", "S"))[0]
        more = f" (+{len(self.entries) - 1} co-channel)" if len(self.entries) > 1 else ""
        return f"{self.khz:g} kHz  {best.label()}{more}"


# Ordering hints.  The listener can set these from its settings.
HOME: Optional[tuple[float, float]] = None      # listener lat/lon
HOME_ITU: str = ""                               # listener's EiBi country code


def entry_score(e: Entry, langs: list[str], now: dt.datetime) -> float:
    """Order for trying stations that have not been measured yet."""
    s = 0.0
    if e.target in home_regions(HOME) or (HOME_ITU and e.target == HOME_ITU):
        s += 30
    elif e.target in ("Glo", ""):
        s += 10
    if e.lang in langs:
        s += 20 - 5 * min(3, langs.index(e.lang))
    if e.days in IRREGULAR_DAYS:
        s -= 10
    if e.persistence in (1, 2, 3, 4):
        s += 3
    local_hour = dt.datetime.now().hour            # Windows local time
    daytime = 8 <= local_hour < 17
    if (daytime and e.khz >= 9000) or (not daytime and e.khz <= 12100):
        s += 5
    return s


def on_air_now(entries: list[Entry], season: str, langs: list[str],
               now: dt.datetime, min_left: int = MIN_REMAINING_MIN) -> list[Candidate]:
    """On-air frequencies, best first.  One candidate per frequency."""
    by_khz: dict[float, Candidate] = {}
    for e in entries:
        if not usable(e, season):
            continue
        m = minutes_left(e, now)
        if m is None or m < min_left:
            continue
        c = by_khz.setdefault(e.khz, Candidate(e.khz, -1e9))
        c.entries.append((e, m))
        c.score = max(c.score, entry_score(e, langs, now))
    return sorted(by_khz.values(), key=lambda c: -c.score)


def quiet_frequencies(entries: list[Entry], n: int = 3) -> list[int]:
    """Frequencies (kHz) 5-16 MHz with nothing in the schedule within 15 kHz
    (any entry, utility and inactive included) and outside the ham bands."""
    used = sorted(e.khz for e in entries)
    out = []
    for khz in range(5050, 16000, 290):
        if any(lo - 15 <= khz <= hi + 15 for lo, hi in HAM_KHZ):
            continue
        if any(abs(u - khz) <= 15 for u in used):
            continue
        out.append(khz)
    step = max(1, len(out) // n)
    return out[::step][:n]


# ── EiBi codes: countries, target areas, transmitter sites ─────────────────
EIBI_README_URL = "http://www.eibispace.de/dx/README.TXT"
_COORD_RE = re.compile(
    r"(\d{1,2})([NS])(\d{2})(?:'(\d{2})\")?\s*-?\s*(\d{1,3})([EW])(\d{2})(?:'(\d{2})\")?")


def _coord(m: re.Match) -> tuple[float, float]:
    lat = int(m[1]) + int(m[3]) / 60 + int(m[4] or 0) / 3600
    lon = int(m[5]) + int(m[7]) / 60 + int(m[8] or 0) / 3600
    return (-lat if m[2] == "S" else lat, -lon if m[6] == "W" else lon)


@dataclass
class Site:
    name: str
    latlon: Optional[tuple[float, float]]


class Codes:
    """Country names, target-area names and transmitter sites from EiBi's
    README.TXT (sections II, III, IV).  Site codes are case-sensitive."""

    def __init__(self):
        self.countries: dict[str, str] = {}
        self.languages: dict[str, str] = {}
        self.targets: dict[str, str] = {}
        self.sites: dict[str, dict[str, Site]] = {}

    @classmethod
    def load(cls) -> "Codes":
        c = cls()
        path = os.path.join(SCHED_DIR, "README.TXT")
        os.makedirs(SCHED_DIR, exist_ok=True)
        if not (os.path.exists(path)
                and time.time() - os.path.getmtime(path) < REFRESH_DAYS * 86400):
            try:
                req = urllib.request.Request(EIBI_README_URL,
                                             headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                if b"Country codes" not in data:
                    raise ValueError("unexpected content")
                with open(path, "wb") as f:
                    f.write(data)
                log.info("Downloaded %s (%d kB)", EIBI_README_URL, len(data) // 1024)
            except Exception as e:
                log.warning("Could not download %s: %s", EIBI_README_URL, e)
        if not os.path.exists(path):
            return c
        with open(path, encoding="latin-1") as f:
            lines = f.read().splitlines()
        # The table of contents repeats the section titles; the tables follow
        # the LAST occurrence of each title.
        def last(title):
            idx = [i for i, ln in enumerate(lines) if ln.strip().startswith(title)]
            return idx[-1] if idx else len(lines)
        i1 = last("I) Language codes")
        i2, i3, i4 = last("II) Country codes"), last("III) Target-area codes"), \
            last("IV) Transmitter site codes")
        for ln in lines[i1 + 1:i2]:
            m = re.match(r"^\s{2,}(-?[A-Z0-9]{1,4})\s{2,}([^:(\[]+)", ln)
            if m:
                c.languages.setdefault(m[1], m[2].strip())
        for ln in lines[i2 + 1:i3]:
            m = re.match(r"^\s{2,}([A-Z]{1,3})\s{2,}(\S.*)$", ln)
            if m:
                c.countries[m[1]] = m[2].strip()
        for ln in lines[i3 + 1:i4]:
            m = re.match(r"^\s{2,}(\S+)\s+-\s+(\S.*)$", ln)
            if m:
                c.targets[m[1]] = m[2].strip()
        country = None
        for ln in lines[i4 + 1:]:
            m = re.match(r"^\s{2,}([A-Z]{1,3}):\s+(.*)$", ln)
            if m:
                country, rest = m[1], m[2]
            elif country and re.match(r"^\s{6,}\S", ln):
                rest = ln.strip()
            else:
                if not ln.strip():
                    continue
                country = None
                continue
            mc = re.match(r"^([A-Za-z0-9]{1,3})-(.*)$", rest)
            code, text = (mc[1], mc[2]) if mc else ("", rest.replace(" except:", ""))
            mm = _COORD_RE.search(text)
            name = (text[:mm.start()] if mm else text).strip(" ,")
            c.sites.setdefault(country, {}).setdefault(
                code, Site(name, _coord(mm) if mm else None))
        log.info("EiBi codes: %d countries, %d target areas, %d site lists",
                 len(c.countries), len(c.targets), len(c.sites))
        return c

    def language(self, code: str) -> str:
        """'E' -> 'English'; 'D,E' -> 'German, English'."""
        if not code:
            return "not listed"
        return ", ".join(self.languages.get(x, x) for x in code.split(","))

    def country(self, itu: str) -> str:
        return self.countries.get(itu, itu)

    def target(self, code: str) -> str:
        """'SAm' -> 'South America(s)': EiBi builds codes from a direction prefix
        ('S..' = 'South ..') and a base area ('Am')."""
        if not code:
            return ""
        t = self.targets.get(code) or self.countries.get(code)
        if t:
            return t.split(" (")[0]
        pre = self.targets.get(code[0] + "..")
        base = self.targets.get(code[1:])
        if pre and base:
            return pre.replace("..", base.split(" (")[0]).replace("America(s)", "America")
        return code

    def site(self, e: "Entry") -> tuple[str, Optional[tuple[float, float]]]:
        """(description, lat/lon) of the entry's transmitter site."""
        host, code = e.itu, e.site
        if code.startswith("/"):
            host, _, code = code[1:].partition("-")
        table = self.sites.get(host, {})
        s = table.get(code) or table.get("")
        if s is None and len(table) == 1:
            s = next(iter(table.values()))
        place = self.country(host)
        if s is None or not s.name or s.name.lower().startswith("unknown"):
            return place, None
        return (s.name if place.lower() in s.name.lower() else f"{s.name}, {place}"), s.latlon


def path_from_home(latlon) -> str:
    """'1,234 km, bearing 250°' from HOME, or ''."""
    if not latlon or not HOME:
        return ""
    return f"{distance_km(HOME, latlon):,.0f} km, bearing {bearing_deg(HOME, latlon):.0f}°"


# ── geography ──────────────────────────────────────────────────────────────
EARTH_R_KM = 6371.0


def grid_to_latlon(grid: str) -> Optional[tuple[float, float]]:
    """Center of a 4- or 6-character Maidenhead locator, or None if invalid."""
    g = (grid or "").strip()
    if len(g) < 4:
        return None
    g = g[:6]
    try:
        A, B = g[0].upper(), g[1].upper()
        if not ("A" <= A <= "R" and "A" <= B <= "R" and g[2].isdigit() and g[3].isdigit()):
            return None
        lon = (ord(A) - 65) * 20 - 180 + int(g[2]) * 2
        lat = (ord(B) - 65) * 10 - 90 + int(g[3])
        if len(g) == 6 and g[4].isalpha() and g[5].isalpha():
            lon += (ord(g[4].lower()) - 97) * (2 / 24) + (1 / 24)
            lat += (ord(g[5].lower()) - 97) * (1 / 24) + (1 / 48)
        else:
            lon += 1.0
            lat += 0.5
        return lat, lon
    except (IndexError, ValueError):
        return None


def distance_km(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (math.sin((la2 - la1) / 2) ** 2
         + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
    return 2 * EARTH_R_KM * math.asin(min(1.0, math.sqrt(h)))


def bearing_deg(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    y = math.sin(lo2 - lo1) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(lo2 - lo1)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def home_regions(home) -> set[str]:
    """EiBi target-area codes that cover the listener's location (rough; used
    only to order untested stations — the signal scan decides)."""
    if not home:
        return set()
    lat, lon = home
    if lon < -25:                                   # the Americas
        if lat < 12:
            return {"SAm", "LAm", "Am"}
        if lat < 30:
            return {"CAm", "Car", "LAm", "Am", "NAm"}
        return {"NAm", "Am", "CNA", "ENA" if lon > -100 else "WNA"}
    if lat > 35 and lon < 60:
        return {"Eu", "WEu" if lon < 15 else "EEu", "CEu", "SEu" if lat < 46 else "NEu"}
    if lon < 55:
        if lat > 15:
            return {"Af", "NAf", "ME"} if lon > 35 else {"Af", "NAf"}
        if lat > -10:
            return {"Af", "WAf" if lon < 15 else "EAf", "CAf"}
        return {"Af", "SAf"}
    if lat < -10 and lon > 110:
        return {"Oc", "AUS"}
    return {"As", "FE", "SEA" if lat < 25 else "EAs", "In"}


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)

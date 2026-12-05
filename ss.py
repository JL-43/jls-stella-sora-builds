#!/usr/bin/env python3
"""Stella Sora build helper: rankings + community priorities -> in-game preset share codes.

Data comes from StellaBase (https://stella.ennead.cc). The share-code layout is a port of
StellaBase's own encoder (reverse-engineered, not an official spec).

Commands:
  meta    [--mode blitz|drill]          top-100 teams across the event's missions, weighted by rank
  build   <team>                        priorities + code for one team ("Chixia,Leafia,Ridge" or "1.2")
  auto    [--mode blitz|drill]          build the top meta team
  images                                download every trekker picture into data/images/
  refresh [--full]                      fetch what changed on StellaBase; writes roster.md (a code for every trekker)
  roster                                same as refresh
  retier  <code>                        keep a code's picks, re-level them 6/5/4 by community priority
  decode  <code>                        show what a code contains
  encode  <spec.json>                   make a code from a hand-edited spec (see build --json)
  export  [--out web/public]            write the browser tool's data files (no network)
  serve   [--port 8765]                 the browser tool on this machine (no network)

Only `refresh` and `images` go online. Everything else reads the data the last refresh saved: the public
site refreshes once a week (GitHub Actions, Sundays), so StellaBase sees one visitor a week, not one per user.
"""
from __future__ import annotations

import argparse
import base64
import collections
import datetime as dt
import hashlib
import json
import math
import os
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://stella.ennead.cc"
REPO_URL = "https://github.com/JL-43/jls-stella-sora-builds"
SITE_URL = "https://jl-43.github.io/jls-stella-sora-builds/"
UA = f"stella-sora-builds/1.0 (+{REPO_URL})"
# Everything lives in the project folder, so it's the same however the tool is launched (terminal,
# Flatpak editor, ...) and moves with the folder. .cache/ is disposable; data/ holds the ranking
# snapshots (past rankings can't be re-downloaded) and the refresh state.
HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("STELLA_CACHE", HERE / ".cache"))
DATA = Path(os.environ.get("STELLA_DATA", HERE / "data"))
SNAPSHOTS = DATA / "snapshots"
IMAGES = DATA / "images"  # trekker pictures, kept for good once fetched (the sources come and go)

HOUR, DAY = 3600, 86400
TTL_RANKING = 30 * 60
TTL_STATIC = 7 * DAY
TTL_BUILD_LIST = 30 * 60
FOREVER = float("inf")
STALE_RANKING_DAYS = 14  # a ranking not refreshed for this long is shown as a past season

# Bump when the consensus / tiering logic changes: forces every roster entry to be recomputed.
ALGO_VERSION = 3

# Priority tier -> potential level in the code (your 6/5/4 convention).
TIER_LEVEL = {"core": 6, "medium": 5, "optional": 4}
TIER_VALUE = {"core": 3, "medium": 2, "optional": 1}
CORE_MIN_PICK = 0.30  # a core potential must be picked by >=30% of weighted builds
PICK_MIN = 0.35  # a normal/common potential must be picked by >=35% of weighted builds
LOW_CONFIDENCE = 3  # fewer community builds than this -> LOW
RANKING_WEIGHT = 2.0  # ranking evidence counts double vs community builds (roster)
META_MIN_USES = 2  # event meta hides teams fewer top-100 players used (they stay in the Trekkers tab)

# ---------------------------------------------------------------- share code format
SLOTS = ("main", "support1", "support2")
ROLE_GROUPS = {
    "main": ("mainCore", "mainNormal", "common"),
    "support": ("supportCore", "supportNormal", "common"),
}
N_CORE, N_NORMAL, N_COMMON = 4, 9, 3
CODE_BYTES = 27
MAX_LEVEL = 6
MAX_CORES = 2


def role_of(slot: str) -> str:
    return "main" if slot == "main" else "support"


def encode_code(slots: dict) -> str:
    """slots[slot] = {"trekkerId": int, "core": [bool]*4, "normal": [int]*9, "common": [int]*3}"""
    buf = bytearray(CODE_BYTES)
    pos = 0

    def put(value: int, bits: int) -> None:
        nonlocal pos
        for i in range(bits - 1, -1, -1):
            if (value >> i) & 1:
                buf[pos >> 3] |= 1 << (7 - (pos & 7))
            pos += 1

    def lvl(v) -> int:
        return 0 if not v or v < 0 else min(int(v), MAX_LEVEL)

    for s in SLOTS:
        put(max(0, int(slots[s]["trekkerId"])), 32)
    for s in SLOTS:
        p = slots[s]
        for i in range(N_CORE):
            put(1 if p["core"][i] else 0, 1)
        for i in range(N_NORMAL):
            put(lvl(p["normal"][i]), 3)
        for i in range(N_COMMON):
            put(lvl(p["common"][i]), 3)
    return base64.b64encode(bytes(buf)).decode()


def decode_code(code: str) -> dict | None:
    s = "".join(code.split()).replace("-", "+").replace("_", "/")
    if not s or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=" for c in s):
        return None
    s = s.ljust(math.ceil(len(s) / 4) * 4, "=")
    try:
        raw = base64.b64decode(s)
    except ValueError:
        return None
    if len(raw) < CODE_BYTES:
        return None
    pos = 0

    def get(bits: int) -> int:
        nonlocal pos
        v = 0
        for _ in range(bits):
            v = v * 2 + ((raw[pos >> 3] >> (7 - (pos & 7))) & 1)
            pos += 1
        return v

    ids = [get(32) for _ in SLOTS]
    out = {}
    for s, tid in zip(SLOTS, ids):
        out[s] = {
            "trekkerId": tid,
            "core": [get(1) == 1 for _ in range(N_CORE)],
            "normal": [min(get(3), MAX_LEVEL) for _ in range(N_NORMAL)],
            "common": [min(get(3), MAX_LEVEL) for _ in range(N_COMMON)],
        }
    if not any(out[s]["trekkerId"] for s in SLOTS):
        return None
    return out


def slots_from_refs(team: dict) -> dict:
    """team[slot] = (trekkerId, {ref: level}). Mirrors StellaBase: a listed potential is at least level 1."""
    out = {}
    for s in SLOTS:
        tid, refs = team[s]
        core_g, normal_g, common_g = ROLE_GROUPS[role_of(s)]

        def levels(group: str, n: int) -> list[int]:
            return [max(1, refs[f"{group}:{i}"]) if f"{group}:{i}" in refs else 0 for i in range(n)]

        out[s] = {
            "trekkerId": tid,
            "core": [v > 0 for v in levels(core_g, N_CORE)],
            "normal": levels(normal_g, N_NORMAL),
            "common": levels(common_g, N_COMMON),
        }
    return out


def refs_from_slots(decoded: dict) -> dict:
    """Inverse of slots_from_refs: slot -> (trekkerId, {ref: level}); core refs get level 1."""
    team = {}
    for s in SLOTS:
        p = decoded[s]
        core_g, normal_g, common_g = ROLE_GROUPS[role_of(s)]
        refs = {}
        for i, on in enumerate(p["core"]):
            if on:
                refs[f"{core_g}:{i}"] = 1
        for i, v in enumerate(p["normal"]):
            if v:
                refs[f"{normal_g}:{i}"] = v
        for i, v in enumerate(p["common"]):
            if v:
                refs[f"{common_g}:{i}"] = v
        team[s] = (p["trekkerId"], refs)
    return team


# ---------------------------------------------------------------- HTTP + cache
_last_request = 0.0
NET = collections.Counter()  # network fetches by endpoint kind (refresh reports and tests)
# Offline: every request is answered from the cache, however old, and a missing file is an error.
# main() turns it on for every command except refresh and images, so only those ever reach StellaBase.
OFFLINE = False


def _cache_path(key: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in key)
    if len(safe) > 120:
        safe = safe[:80] + "_" + hashlib.sha1(key.encode()).hexdigest()[:16]
    return CACHE / f"{safe}.json"


def get_json(path: str, params: dict | None = None, ttl: float = HOUR, key: str | None = None):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    cp = _cache_path(key or (path + "?" + urllib.parse.urlencode(params or {})))
    if cp.exists() and (OFFLINE or time.time() - cp.stat().st_mtime < ttl):
        return json.loads(cp.read_text())
    if OFFLINE:
        sys.exit(f"error: no saved copy of {url}. Run `python3 ss.py refresh` first (it's the only command "
                 f"that fetches from StellaBase).")
    global _last_request
    wait = 0.3 - (time.time() - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.time()
    NET["build detail" if path.startswith("/api/builds/") else path.removeprefix("/api/")] += 1
    req = urllib.request.Request(url, headers={"accept": "application/json", "user-agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        if cp.exists():
            print(f"! {url} failed ({e}); using cached copy from "
                  f"{dt.datetime.fromtimestamp(cp.stat().st_mtime):%Y-%m-%d %H:%M}", file=sys.stderr)
            return json.loads(cp.read_text())
        sys.exit(f"error: could not fetch {url}: {e}")
    if isinstance(data, dict) and data.get("error"):
        sys.exit(f"error: {url}: {data['error']}")
    cp.parent.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(data, ensure_ascii=False))
    return data


# ---------------------------------------------------------------- game data
class Data:
    """Game + community data.

    `now` drives the recency weights; `as_of` hides builds created after that time (the history
    tests use it to replay the past). Static lists are cached until something proves them stale:
    the trekker list is re-downloaded only when an unknown trekker id appears (ensure_known)."""

    def __init__(self, lang: str = "en", now: dt.datetime | None = None, as_of: dt.datetime | None = None):
        self.lang = lang
        self.now = now or dt.datetime.now(dt.timezone.utc)
        self.as_of = as_of
        self._chars = None
        self._detail = {}
        self._discs = None
        self._discs_refetched = False
        self._builds = None
        self._build_detail = {}

    # trekkers
    @property
    def chars(self) -> list[dict]:
        if self._chars is None:
            self._chars = get_json("/api/stella/characters", {"lang": self.lang}, FOREVER)
        return self._chars

    def ensure_known(self, ids) -> list[dict]:
        """Re-download the trekker list only if some id is unknown. -> the newly added trekkers."""
        known = {c["id"] for c in self.chars}
        if not set(ids) - known:
            return []
        self._chars = get_json("/api/stella/characters", {"lang": self.lang}, 0)
        return [c for c in self._chars if c["id"] not in known]

    def char_name(self, tid: int) -> str:
        for c in self.chars:
            if c["id"] == tid:
                return c["name"]
        return f"#{tid}"

    def char_element(self, tid: int) -> str:
        for c in self.chars:
            if c["id"] == tid:
                return c.get("element") or "?"
        return "?"

    def resolve(self, name: str) -> int:
        n = name.strip().lower()
        if n.isdigit():
            if any(c["id"] == int(n) for c in self.chars):
                return int(n)
            sys.exit(f"error: no trekker with id {n}")
        exact = [c for c in self.chars if c["name"].lower() == n]
        if exact:
            return exact[0]["id"]
        part = [c for c in self.chars if c["name"].lower().startswith(n)] or \
               [c for c in self.chars if n in c["name"].lower()]
        if len(part) == 1:
            return part[0]["id"]
        if not part:
            sys.exit(f"error: no trekker matches '{name}'")
        sys.exit(f"error: '{name}' is ambiguous: {', '.join(c['name'] for c in part)}")

    def character(self, tid: int) -> dict:
        if tid not in self._detail:
            self._detail[tid] = get_json(f"/api/stella/character/{tid}", {"lang": self.lang}, FOREVER)
        return self._detail[tid]

    def potentials(self, tid: int) -> dict:
        return self.character(tid).get("potentials") or {}

    def potential_name(self, tid: int, ref: str) -> str:
        g, i = ref.split(":")
        lst = self.potentials(tid).get(g) or []
        i = int(i)
        return lst[i]["name"] if i < len(lst) else ref

    def ref_for_name(self, tid: int, role: str, name: str) -> str:
        n = name.strip().lower()
        for g in ROLE_GROUPS[role]:
            for i, p in enumerate(self.potentials(tid).get(g) or []):
                if p.get("name", "").lower() == n:
                    return f"{g}:{i}"
        sys.exit(f"error: {self.char_name(tid)} has no {role} potential named '{name}'")

    # discs
    def disc_name(self, did: int) -> str:
        if self._discs is None or (did not in self._discs and not self._discs_refetched):
            stale = self._discs is not None  # an unknown disc id means the cached list is out of date
            self._discs_refetched = stale
            self._discs = {d["id"]: d["name"]
                           for d in get_json("/api/stella/discs", {"lang": self.lang}, 0 if stale else FOREVER)}
        return self._discs.get(did, f"#{did}")

    # community builds
    @property
    def builds(self) -> list[dict]:
        if self._builds is None:
            self.load_builds(TTL_BUILD_LIST)
        return self._builds

    def load_builds(self, ttl: float) -> list[dict]:
        allb = get_json("/api/builds", None, ttl)["builds"]
        if self.as_of:
            past = []
            for b in allb:
                if _parse_time(b["createdAt"]) > self.as_of:
                    continue
                b = dict(b, _cacheUpdatedAt=b.get("updatedAt"))
                if b.get("updatedAt") and _parse_time(b["updatedAt"]) > self.as_of:
                    b["updatedAt"] = b["createdAt"]  # the edit happened after as_of
                past.append(b)
            allb = past
        self._builds = allb
        return allb

    def build_detail(self, b: dict) -> dict:
        sid = b["shortId"]
        if sid not in self._build_detail:
            key = f"build_{sid}_{b.get('_cacheUpdatedAt', b.get('updatedAt', ''))}"
            self._build_detail[sid] = get_json(f"/api/builds/{urllib.parse.quote(sid)}", None, FOREVER, key)["build"]
        return self._build_detail[sid]


def _parse_time(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def age_bucket(b: dict, now: dt.datetime) -> int:
    """2 = updated within 90 days, 1 = within a year, 0 = older."""
    age = (now - _parse_time(b.get("updatedAt") or b["createdAt"])).days
    return 2 if age <= 90 else 1 if age <= 365 else 0


def build_weight(b: dict, now: dt.datetime) -> float:
    w = 1.0 + 0.5 * max(0, b.get("ratingScore") or 0)
    return w * {2: 2.0, 1: 1.0, 0: 0.5}[age_bucket(b, now)]


# ---------------------------------------------------------------- priority consensus
class Consensus:
    """Weighted community view of one trekker's potentials in one role."""

    def __init__(self, data: Data, tid: int, role: str, teammates: tuple[int, ...] = ()):
        self.tid, self.role = tid, role
        now = data.now
        picks = collections.defaultdict(float)
        tiers = collections.defaultdict(float)
        total = 0.0
        self.n = 0
        self.sources = []  # the community builds this view is based on: (build, weight, shared teammates)
        for b in data.builds:
            ids = b.get("trekkerIds") or []
            if tid not in ids:
                continue
            is_main = b.get("mainTrekkerId") == tid
            if is_main != (role == "main"):
                continue
            detail = data.build_detail(b)
            slot = next((s for s, v in (detail.get("slots") or {}).items()
                         if v and v.get("trekkerId") == tid), None)
            pots = (detail["slots"][slot].get("potentials") or []) if slot else []
            if not pots:
                continue
            shared = len(set(ids) & set(teammates))
            w = build_weight(b, now) * (1 + 0.5 * shared)
            total += w
            self.n += 1
            self.sources.append((b, w, shared))
            for p in pots:
                ref = p.get("ref")
                if not ref or ref.split(":")[0] not in ROLE_GROUPS[role]:
                    continue
                pr = p.get("priority") if p.get("priority") in TIER_VALUE else (
                    "core" if ref.split(":")[0].endswith("Core") else "medium")
                picks[ref] += w
                tiers[ref] += w * TIER_VALUE[pr]
        self.stats = {}  # ref -> (pick_rate, avg_tier_value)
        for ref, w in picks.items():
            self.stats[ref] = (w / total, tiers[ref] / w)

    @property
    def confidence(self) -> str:
        return "NONE" if self.n == 0 else ("LOW" if self.n < LOW_CONFIDENCE else "OK")

    def tier_of(self, ref: str) -> str | None:
        if ref not in self.stats:
            return None
        avg = self.stats[ref][1]
        return "core" if avg >= 2.5 else "medium" if avg >= 1.5 else "optional"

    def score(self, ref: str) -> float:
        pick, avg = self.stats.get(ref, (0.0, 0.0))
        return pick * avg

    def relative_tiers(self, refs) -> dict:
        """Rank normal/common refs by pick-rate x community tag: top third -> core (6), middle -> medium (5),
        rest -> optional (4). Refs with no community data -> None."""
        known = sorted((r for r in refs if r in self.stats), key=lambda r: -self.score(r))
        n = len(known)
        out = {r: ("core" if i < n / 3 else "medium" if i < 2 * n / 3 else "optional") for i, r in enumerate(known)}
        out.update({r: None for r in refs if r not in self.stats})
        return out

    def choose(self) -> dict:
        """-> {ref: tier} for the recommended picks."""
        core_g = ROLE_GROUPS[self.role][0]
        chosen = {}
        cores = sorted(((r, st) for r, st in self.stats.items()
                        if r.startswith(core_g + ":") and st[0] >= CORE_MIN_PICK),
                       key=lambda x: -x[1][0] * x[1][1])
        for r, _ in cores[:MAX_CORES]:
            chosen[r] = "core"
        normals = [r for r, (pick, _) in self.stats.items() if not r.startswith(core_g + ":") and pick >= PICK_MIN]
        chosen.update(self.relative_tiers(normals))
        return chosen


def plan_team(data: Data, ids: list[int]) -> dict:
    """ids = [main, sup1, sup2] -> plan with chosen tiers per slot."""
    plan = {"slots": {}}
    for s, tid in zip(SLOTS, ids):
        mates = tuple(i for i in ids if i != tid)
        c = Consensus(data, tid, role_of(s), mates)
        plan["slots"][s] = {"trekkerId": tid, "consensus": c, "chosen": c.choose()}
    team = {s: (v["trekkerId"], {r: TIER_LEVEL[t] for r, t in v["chosen"].items()})
            for s, v in plan["slots"].items()}
    plan["code"] = encode_code(slots_from_refs(team))
    return plan


def plan_spec(data: Data, plan: dict) -> dict:
    spec = {"slots": {}}
    for s, v in plan["slots"].items():
        tid = v["trekkerId"]
        spec["slots"][s] = {
            "trekker": data.char_name(tid),
            "potentials": [{"name": data.potential_name(tid, r), "ref": r, "tier": t, "level": TIER_LEVEL[t]}
                           for r, t in sorted(v["chosen"].items(), key=lambda x: -TIER_LEVEL[x[1]])],
        }
    spec["code"] = plan["code"]
    return spec


def format_plan(data: Data, plan: dict, md: bool = False) -> list[str]:
    lines = []
    for s, v in plan["slots"].items():
        tid, c = v["trekkerId"], v["consensus"]
        head = f"{s:<8} {data.char_name(tid)}  ({c.n} community builds, confidence {c.confidence})"
        lines.append(("- **" + head + "**") if md else head)
        by_tier = collections.defaultdict(list)
        core_g = ROLE_GROUPS[role_of(s)][0]
        for r, t in v["chosen"].items():
            pick = c.stats[r][0]
            bucket = "slot" if r.startswith(core_g + ":") else t
            by_tier[bucket].append((pick, f"{data.potential_name(tid, r)} {pick:.0%}"))
        labels = {"slot": "core pick", "core": "lv6 core", "medium": "lv5 med", "optional": "lv4 opt"}
        for tier in ("slot", "core", "medium", "optional"):
            items = [txt for _, txt in sorted(by_tier[tier], reverse=True)]
            if not items:
                continue
            lines.append(("    - " if md else "    ") + f"{labels[tier]:<10} " + ", ".join(items))
        if not v["chosen"]:
            lines.append(("    - " if md else "    ") + "(no community builds yet, often a new trekker: import a top-100 preset in game, or pick by hand with `encode`)")
    return lines


# ---------------------------------------------------------------- rankings
def fetch_ranking(mode: str, region: str, lang: str, ttl: float = TTL_RANKING) -> dict:
    path = "/api/boss-blitz-ranking" if mode == "blitz" else "/api/joint-drill-ranking"
    data = get_json(path, {"region": region, "lang": lang}, ttl)
    r = data.get("ranking")
    if not r:
        sys.exit(f"error: no {mode} ranking available for region {region}")
    save_snapshot(mode, region, r)
    return r


def _snapshot_key(mode: str, region: str, r: dict) -> str:
    if mode == "blitz":
        rot = (r.get("rotation") or {}).get("rotation")
        tag = f"rot{rot}" if rot is not None else f"t{r.get('refreshedAt')}"
    else:
        season = r.get("season")
        sid = season.get("id") if isinstance(season, dict) else season
        tag = f"season{sid}" if sid is not None else f"t{r.get('refreshedAt')}"
    return f"{mode}-{region.lower()}-{tag}"


PLAYER_FIELDS = ("nickname", "avatar")  # who a top-100 player is: never kept (the snapshots are public)


def scrub_ranking(r: dict) -> dict:
    """A ranking without player identities: only rank, score and teams are used."""
    return {**r, "entries": [{k: v for k, v in e.items() if k not in PLAYER_FIELDS} for e in r.get("entries") or []]}


def save_snapshot(mode: str, region: str, r: dict) -> None:
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    (SNAPSHOTS / f"{_snapshot_key(mode, region, r)}.json").write_text(json.dumps(scrub_ranking(r), ensure_ascii=False))


def snapshots(region: str, mode: str | None = None) -> list[Path]:
    return sorted(SNAPSHOTS.glob(f"{mode or '*'}-{region.lower()}-*.json"))


def latest_snapshot(mode: str, region: str) -> dict | None:
    """The most recently refreshed saved ranking of a mode (what the site calls the current event)."""
    best = None
    for p in snapshots(region, mode):
        r = json.loads(p.read_text())
        if best is None or (r.get("refreshedAt") or 0) >= (best.get("refreshedAt") or 0):
            best = r
    return best


RANKING_PAGES = {"blitz": BASE + "/boss-blitz-ranking", "drill": BASE + "/raids-ranking"}
MODE_NAMES = {"blitz": "Boss Blitz", "drill": "Joint Drill"}


def ranking_info(mode: str, r: dict, now: dt.datetime) -> dict:
    """What the site says about a ranking: when it's from, and whether its event is still running."""
    refreshed = dt.datetime.fromtimestamp(r["refreshedAt"], dt.timezone.utc) if r.get("refreshedAt") else None
    past, why = False, ""
    if mode == "blitz":
        rot = r.get("rotation") or {}
        start = _parse_time(rot["startTime"]) if rot.get("startTime") else None
        end = _parse_time(rot["endTime"]) if rot.get("endTime") else None
        if end and end < now:
            past, why = True, f"this rotation ended on {end:%Y-%m-%d}"
        elif start and refreshed and refreshed < start:
            past, why = True, (f"StellaBase last updated these rankings on {refreshed:%Y-%m-%d}, before this rotation "
                               f"started ({start:%Y-%m-%d}): the teams may be from the previous rotation")
        label = f"Rotation {rot['rotation']}" if rot.get("rotation") is not None else MODE_NAMES[mode]
        period = [rot.get("startTime"), rot.get("endTime")]
    else:
        season = r.get("season")
        label = (season.get("name") if isinstance(season, dict) else None) or MODE_NAMES[mode]
        period = [None, None]
        if not season:
            past, why = True, "no Joint Drill season is running; these are the last published rankings"
    if not past and refreshed and (now - refreshed).days > STALE_RANKING_DAYS:
        past, why = True, f"StellaBase hasn't updated this ranking since {refreshed:%Y-%m-%d}"
    return {"mode": mode, "name": MODE_NAMES[mode], "label": label, "url": RANKING_PAGES[mode],
            "refreshedAt": refreshed.isoformat() if refreshed else None, "period": period,
            "past": past, "pastReason": why, "players": r.get("total")}


def ranking_records(mode: str, r: dict) -> list[dict]:
    """Flatten a ranking into one record per (entry, mission team)."""
    recs = []
    if mode == "blitz":
        missions = (r.get("rotation") or {}).get("missions") or []
        for e in r.get("entries") or []:
            for i, t in enumerate(e.get("teams") or []):
                m = missions[i] if i < len(missions) else {"name": f"Mission {i + 1}", "weak": []}
                recs.append(_record("blitz", m["name"], m.get("weak") or [], e, t))
    else:
        season = r.get("season")
        name = (season.get("name") if isinstance(season, dict) else None) or "Joint Drill"
        for e in r.get("entries") or []:
            if e.get("team"):
                recs.append(_record("drill", name, [], e, e["team"]))
    return [x for x in recs if len(x["chars"]) == 3]


def _record(mode, mission, weak, entry, team) -> dict:
    return {
        "mode": mode, "mission": mission, "weak": weak, "rank": entry["rank"], "score": entry.get("score"),
        "chars": [c["id"] for c in team.get("chars") or []],
        "discs": [d["id"] for d in team.get("discs") or []],
        "notes": {n["name"].replace("Melody of ", ""): n.get("qty", 0) for n in team.get("notes") or []},
    }


def snapshot_records(region: str) -> list[dict]:
    recs = []
    for p in snapshots(region):
        mode = p.name.split("-")[0]
        recs += ranking_records(mode, json.loads(p.read_text()))
    return recs


def team_key(chars: list[int]) -> tuple:
    return (chars[0], tuple(sorted(chars[1:])))


def rank_weight(rank: int) -> float:
    """One top-100 use, worth 2.0 at rank 1 down to 1.01 at rank 100."""
    return 1 + (100 - rank) / 100


def aggregate_teams(recs: list[dict]) -> list[dict]:
    """Group records by team. Best first: score = sum of rank weights (usage weighted by rank)."""
    missions = list(dict.fromkeys(r["mission"] for r in recs))
    groups = collections.defaultdict(list)
    for r in recs:
        groups[team_key(r["chars"])].append(r)
    out = []
    for key, rs in groups.items():
        ranks = [r["rank"] for r in rs]
        used = {r["mission"] for r in rs}
        out.append({"key": key, "ids": [rs[0]["chars"][0]] + rs[0]["chars"][1:], "count": len(rs),
                    "best": min(ranks), "median": statistics.median(ranks), "records": rs,
                    "score": round(sum(rank_weight(x) for x in ranks), 2),
                    "missions": [m for m in missions if m in used]})
    out.sort(key=lambda t: (-t["score"], t["best"]))
    return out


def common_discs(data: Data, rs: list[dict]) -> str:
    sets = collections.Counter(tuple(r["discs"]) for r in rs if r["discs"])
    if not sets:
        return ""
    return ", ".join(data.disc_name(d) for d in sets.most_common(1)[0][0])


def common_notes(rs: list[dict]) -> str:
    tot = collections.Counter()
    for r in rs:
        tot.update(r["notes"])
    if not tot:
        return ""
    return ", ".join(f"{k} {v / len(rs):.0f}" for k, v in tot.most_common(5))


def community_discs(data: Data, ids: list[int]) -> str:
    now = data.now
    best = None
    for b in data.builds:
        if b.get("mainTrekkerId") == ids[0] and set(b.get("trekkerIds") or []) == set(ids):
            w = build_weight(b, now)
            if best is None or w > best[0]:
                best = (w, b)
    if not best:
        return ""
    d = data.build_detail(best[1])
    main = ", ".join(data.disc_name(x) for x in d.get("discsMain") or [])
    subs = ", ".join(data.disc_name(x) for x in d.get("discsSubs") or [])
    return f"main: {main}; sub: {subs}" if subs else main


# ---------------------------------------------------------------- trekker pictures
# Sources, tried in order for each picture: StellaBase, then the community wiki (only the head icon and the
# card art have a wiki equivalent). Whatever arrives is kept in IMAGES for good: the web tool only ever
# serves pictures from there (fetching a missing head on demand), so it works offline once they're local.
IMAGE_GIVE_UP = 10  # consecutive failures before a source counts as down
WIKI_FILES = "https://stellasora.miraheze.org/wiki/Special:FilePath/"
IMAGE_TYPES = {".png": "image/png", ".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
IMAGE_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"RIFF")  # png, jpeg, webp


def image_name(path: str) -> str | None:
    """Local file name for a picture path/URL or a /img/ request, or None if it isn't a plain image name."""
    name = urllib.parse.unquote(path).rstrip("/").rsplit("/", 1)[-1]
    if not name or name.startswith(".") or "\\" in name or Path(name).suffix.lower() not in IMAGE_TYPES:
        return None
    return name


def image_source(url: str) -> str:
    return "wiki" if url.startswith(WIKI_FILES) else "stellabase"


def wiki_url(trekker_name: str, suffix: str = ".png") -> str:
    return WIKI_FILES + urllib.parse.quote(trekker_name.replace(" ", "_") + suffix)


def image_sources(data: Data, details: bool = True) -> dict[str, list[str]]:
    """Local file name -> the URLs to try, in order, for every trekker picture. The UI's head icons come first.
    details=False lists only what the trekker list names (no per-trekker requests)."""
    out: dict[str, list[str]] = {}

    def add(path, wiki=None):
        name = image_name(path) if isinstance(path, str) else None
        if name:
            urls = out.setdefault(name, [BASE + path])
            if wiki and wiki not in urls:
                urls.append(wiki)

    for c in data.chars:
        add(c.get("portrait"), wiki_url(c["name"], "-head-xxl.png"))
    for c in data.chars:
        add(c.get("icon"), wiki_url(c["name"]))
    if details:
        for c in data.chars:
            d = data.character(c["id"])
            for path in [d.get("icon"), d.get("portrait"), d.get("background"), *(d.get("variants") or {}).values()]:
                add(path)
    return out


def _download(url: str) -> bytes:
    global _last_request
    wait = 0.3 - (time.time() - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.time()
    req = urllib.request.Request(url, headers={"user-agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


class ImageFetcher:
    """Tries a picture's sources in order and keeps the first real image in IMAGES. A source that fails
    IMAGE_GIVE_UP times in a row is skipped (for good, or for `retry` seconds). Thread-safe."""

    lock = threading.Lock()  # one writer per picture file

    def __init__(self, fetch=_download, retry: float | None = None):
        self.fetch, self.retry = fetch, retry
        self.streak: collections.Counter = collections.Counter()
        self.down_since: dict[str, float] = {}

    def is_down(self, source: str) -> bool:
        t = self.down_since.get(source)
        if t is None:
            return False
        if self.retry is not None and time.time() - t > self.retry:
            del self.down_since[source]
            self.streak[source] = IMAGE_GIVE_UP - 1  # one more try; a failure marks it down again
            return False
        return True

    def get(self, name: str, urls: list[str]) -> str | None:
        """Download `name` unless it's already kept. Returns the source used, "kept", or None on failure."""
        with self.lock:
            dest = IMAGES / name
            if dest.exists():
                return "kept"
            for url in urls:
                source = image_source(url)
                if self.is_down(source):
                    continue
                try:
                    body = self.fetch(url)
                    if not body.startswith(IMAGE_MAGIC):
                        raise ValueError("not a picture")
                except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                    self.streak[source] += 1
                    print(f"! picture {name} from {source} failed: {e}", file=sys.stderr)
                    if self.streak[source] >= IMAGE_GIVE_UP and source not in self.down_since:
                        self.down_since[source] = time.time()
                        print(f"! {self.streak[source]} pictures in a row failed: {source} looks down, skipping it",
                              file=sys.stderr)
                    continue
                self.streak[source] = 0
                IMAGES.mkdir(parents=True, exist_ok=True)
                tmp = dest.with_name(f".{dest.name}.part")
                tmp.write_bytes(body)
                tmp.replace(dest)
                return source
            return None


def download_images(data: Data, quiet: bool = False, fetch=_download, details: bool = True) -> dict:
    """Download every missing trekker picture into IMAGES (resumable: kept pictures are never fetched again).
    details=False: only the head icons and card art the site shows. Returns counts: skipped (already kept),
    stellabase / wiki (downloaded from), failed, and aborted=1 when every source went down."""
    fetcher = ImageFetcher(fetch)
    sources = image_sources(data, details)
    res = collections.Counter()
    for i, (name, urls) in enumerate(sources.items(), 1):
        if (IMAGES / name).exists():
            res["skipped"] += 1
            continue
        if all(fetcher.is_down(image_source(u)) for u in urls):
            res["failed"] += 1
            continue
        got = fetcher.get(name, urls)
        res[got or "failed"] += 1
        if got and not quiet:
            print(f"[{i}/{len(sources)}] {name} ({got})")
        if fetcher.down_since.keys() >= {"stellabase", "wiki"}:
            res["aborted"] = 1
            print("! every picture source is down, stopping. Run `ss.py images` later; it picks up where it stopped.",
                  file=sys.stderr)
            break
    res.pop("kept", None)
    return dict(res)


def cmd_images(a, data: Data) -> None:
    res = download_images(data)
    got = res.get("stellabase", 0) + res.get("wiki", 0)
    print(f"pictures in {IMAGES}: {got} downloaded ({res.get('stellabase', 0)} StellaBase, {res.get('wiki', 0)} wiki), "
          f"{res.get('skipped', 0)} already kept, {res.get('failed', 0)} failed"
          + (" (stopped early)" if res.get("aborted") else ""))
    if res.get("failed"):
        sys.exit(1)


# ---------------------------------------------------------------- commands
def team_label(data: Data, ids: list[int]) -> str:
    return f"{data.char_name(ids[0])} + {data.char_name(ids[1])} + {data.char_name(ids[2])}"


def meta_from_records(recs: list[dict]) -> list[tuple[str, list[dict], int, list[str]]]:
    """The event meta: ONE table over all of the event's missions, teams scored by top-100 usage
    weighted by rank. Teams used fewer than META_MIN_USES times are left out (one player's pick isn't
    a meta; they still show up around their trekkers). -> [(title, teams, hidden count, missions)]."""
    if not recs:
        return []
    missions = list(dict.fromkeys((x["mission"], tuple(x["weak"])) for x in recs))
    title = " · ".join(m + (f" (weak: {', '.join(w)})" if w else "") for m, w in missions)
    teams = aggregate_teams(recs)
    kept = [t for t in teams if t["count"] >= META_MIN_USES]
    return [(title, kept, len(teams) - len(kept), [m for m, _ in missions])]


def meta_tables(data: Data, mode: str, region: str) -> list[tuple[str, list[dict], int, list[str]]]:
    """The meta of the latest saved ranking (`refresh` saves a new one)."""
    r = latest_snapshot(mode, region)
    return meta_from_records(ranking_records(mode, r)) if r else []


def cmd_meta(a, data: Data) -> None:
    for mi, (title, teams, hidden, missions) in enumerate(meta_tables(data, a.mode, a.region), 1):
        print(f"\n== {mi}. {title}")
        if len(missions) > 1:
            print("missions: " + ", ".join(f"{i} = {m}" for i, m in enumerate(missions, 1)))
        multi = len(missions) > 1
        print(f"{'idx':<6}{'score':>6}{'uses':>5}{'best':>6}{'med':>6}  {'miss.  ' if multi else ''}team (main first)")
        for ti, t in enumerate(teams[:a.top], 1):
            ms = ",".join(str(missions.index(m) + 1) for m in t["missions"])
            print(f"{mi}.{ti:<4}{t['score']:>6.1f}{t['count']:>5}{t['best']:>6}{t['median']:>6.0f}  "
                  f"{f'{ms:<7}' if multi else ''}{team_label(data, t['ids'])}")
            if a.verbose:
                if d := common_discs(data, t["records"]):
                    print(f"{'':<30}discs: {d}")
                if n := common_notes(t["records"]):
                    print(f"{'':<30}melodies: {n}")
        if hidden:
            print(f"({hidden} team{'s' * (hidden > 1)} used by only one top-100 player hidden; "
                  f"they show up in their trekkers' alternatives)")
    print(f"\nNext: ss.py build <idx> --mode {a.mode}   (e.g. ss.py build 1.1)")


def _team_from_arg(a, data: Data) -> tuple[list[int], list[dict]]:
    arg = a.team.strip()
    if arg.replace(".", "").isdigit() and "." in arg:
        mi, ti = (int(x) for x in arg.split("."))
        tables = meta_tables(data, a.mode, a.region)
        try:
            t = tables[mi - 1][1][ti - 1]
        except IndexError:
            sys.exit(f"error: no team {arg} in the current {a.mode} meta (see ss.py meta)")
        return t["ids"], t["records"]
    names = [n for n in arg.split(",") if n.strip()]
    if len(names) != 3:
        sys.exit("error: give three trekkers, main first: \"Main,Support,Support\"")
    ids = [data.resolve(n) for n in names]
    recs = [r for r in snapshot_records(a.region) if team_key(r["chars"]) == team_key(ids)]
    return ids, recs


def print_build(data: Data, ids: list[int], recs: list[dict], as_json: bool = False) -> dict:
    plan = plan_team(data, ids)
    if as_json:
        print(json.dumps(plan_spec(data, plan), ensure_ascii=False, indent=2))
        return plan
    print(f"\nTeam: {team_label(data, ids)}")
    if recs:
        ranks = sorted(r["rank"] for r in recs)
        print(f"Rankings: used {len(recs)}x in top 100 (best #{ranks[0]})")
    discs = common_discs(data, recs) if recs else ""
    discs = discs or community_discs(data, ids)
    if discs:
        print(f"Discs: {discs}")
    if recs and (n := common_notes(recs)):
        print(f"Melodies (avg): {n}")
    print("\n".join(format_plan(data, plan)))
    print(f"\nCODE: {plan['code']}")
    return plan


def cmd_build(a, data: Data) -> None:
    ids, recs = _team_from_arg(a, data)
    print_build(data, ids, recs, a.json)


def cmd_auto(a, data: Data) -> None:
    for mi, (title, teams, _, _) in enumerate(meta_tables(data, a.mode, a.region), 1):
        if not teams:
            continue
        print(f"\n######## {mi}. {title}")
        t = teams[0]
        print_build(data, t["ids"], t["records"])


def cmd_decode(a, data: Data) -> None:
    d = decode_code(a.code)
    if not d:
        sys.exit("error: not a valid preset code")
    for s, (tid, refs) in refs_from_slots(d).items():
        print(f"{s:<8} {data.char_name(tid)}")
        for r, lv in sorted(refs.items(), key=lambda x: (not x[0].split(':')[0].endswith('Core'), -x[1])):
            tag = "core" if r.split(":")[0].endswith("Core") else f"lv {lv}"
            print(f"    {tag:<6} {data.potential_name(tid, r)}")


def cmd_retier(a, data: Data) -> None:
    d = decode_code(a.code)
    if not d:
        sys.exit("error: not a valid preset code")
    team = refs_from_slots(d)
    ids = [team[s][0] for s in SLOTS]
    new = {}
    print(f"Team: {team_label(data, ids)}")
    for s in SLOTS:
        tid, refs = team[s]
        c = Consensus(data, tid, role_of(s), tuple(i for i in ids if i != tid))
        lv = {}
        rows = []
        rel = c.relative_tiers([r for r in refs if not r.split(":")[0].endswith("Core")])
        for r in refs:
            t = rel.get(r)
            if r.split(":")[0].endswith("Core"):
                lv[r] = 1
                rows.append((7, f"core   {data.potential_name(tid, r)}"))
                continue
            lv[r] = TIER_LEVEL[t] if t else TIER_LEVEL["optional"]
            note = "" if t else "  (no community data)"
            rows.append((lv[r], f"lv {lv[r]}   {data.potential_name(tid, r)}{note}"))
        new[s] = (tid, lv)
        print(f"{s:<8} {data.char_name(tid)}  ({c.n} community builds, confidence {c.confidence})")
        for _, txt in sorted(rows, reverse=True):
            print(f"    {txt}")
    print(f"\nCODE: {encode_code(slots_from_refs(new))}")


def cmd_encode(a, data: Data) -> None:
    spec = json.loads(Path(a.spec).read_text())
    team = {}
    for s in SLOTS:
        v = spec["slots"][s]
        t = v.get("trekker", v.get("trekkerId"))
        tid = t if isinstance(t, int) else data.resolve(str(t))
        refs = {}
        for p in v.get("potentials") or []:
            ref = p.get("ref") or data.ref_for_name(tid, role_of(s), p["name"])
            lv = p.get("level") or TIER_LEVEL.get(p.get("tier", ""), TIER_LEVEL["optional"])
            refs[ref] = int(lv)
        team[s] = (tid, refs)
    print(encode_code(slots_from_refs(team)))


def team_candidates(data: Data, tid: int, recs: list[dict], owned: set[int] | None = None,
                    limit: int | None = None) -> list[dict]:
    """Teams around `tid`, best first: every team with `tid` as main (by score), then, only if there
    are none, teams where `tid` supports. `owned` keeps only teams made of owned trekkers.
    Each item: {ids, role, records, evidence, score}."""
    now = data.now
    for role in ("main", "support"):
        score = collections.defaultdict(float)
        rk = collections.defaultdict(list)
        cm = collections.defaultdict(int)
        order = {}
        for r in recs:
            ch = r["chars"]
            if (role == "main" and ch[0] == tid) or (role == "support" and tid in ch[1:]):
                k = team_key(ch)
                score[k] += RANKING_WEIGHT * rank_weight(r["rank"])
                rk[k].append(r)
                order.setdefault(k, ch)
        for b in data.builds:
            ids = b.get("trekkerIds") or []
            main = b.get("mainTrekkerId")
            if len(ids) != 3 or main not in ids or tid not in ids:
                continue
            if (role == "main") != (main == tid):
                continue
            ch = [main] + [i for i in ids if i != main]
            k = team_key(ch)
            score[k] += build_weight(b, now)
            cm[k] += 1
            order.setdefault(k, ch)
        keys = [k for k in score if owned is None or set(order[k]) <= owned]
        if not keys:
            continue
        keys.sort(key=lambda k: -score[k])  # stable: ties keep first-seen order, as max() did
        out = []
        for k in keys[:limit]:
            ev = []
            if rk[k]:
                modes = collections.Counter(r["mode"] for r in rk[k])
                best = min(r["rank"] for r in rk[k])
                ev.append(f"top-100 {len(rk[k])}x ({', '.join(f'{m} {n}' for m, n in modes.items())}; best #{best})")
            if cm[k]:
                ev.append(f"{cm[k]} community build{'s' * (cm[k] > 1)}")
            out.append({"ids": order[k], "role": role, "records": rk[k], "evidence": "; ".join(ev),
                        "score": round(score[k], 2)})
        return out
    return []


def pick_roster_team(data: Data, tid: int, recs: list[dict],
                     owned: set[int] | None = None) -> tuple[list[int], str, list[dict], str] | None:
    """Best team around `tid`: -> (ids, role, matching ranking records, evidence)."""
    c = team_candidates(data, tid, recs, owned, limit=1)
    return (c[0]["ids"], c[0]["role"], c[0]["records"], c[0]["evidence"]) if c else None


# ---------------------------------------------------------------- incremental roster / refresh
def slot_inputs(data: Data, tid: int, role: str) -> list:
    """Everything Consensus reads for one trekker in one role, in a comparable form."""
    return sorted([b["shortId"], b.get("updatedAt") or b["createdAt"], b.get("ratingScore") or 0,
                   age_bucket(b, data.now), sorted(b.get("trekkerIds") or [])]
                  for b in data.builds
                  if tid in (b.get("trekkerIds") or []) and (b.get("mainTrekkerId") == tid) == (role == "main"))


def team_fingerprint(data: Data, ids: list[int]) -> str:
    """Same fingerprint => same potentials and code. Covers the team, every community build that feeds
    each slot (id, edit time, rating, recency bucket, its trekkers), and the tiering parameters."""
    payload = {"v": ALGO_VERSION, "params": [PICK_MIN, CORE_MIN_PICK, MAX_CORES, LOW_CONFIDENCE, TIER_LEVEL],
               "team": ids, "slots": [slot_inputs(data, tid, role_of(s)) for s, tid in zip(SLOTS, ids)]}
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def plan_slots_json(data: Data, plan: dict) -> list[dict]:
    slots = []
    for s, v in plan["slots"].items():
        tid, c = v["trekkerId"], v["consensus"]
        core_g = ROLE_GROUPS[role_of(s)][0]
        pots = []
        for r, t in v["chosen"].items():
            is_core = r.startswith(core_g + ":")
            pots.append({"name": data.potential_name(tid, r), "ref": r, "tier": "slot" if is_core else t,
                         "level": None if is_core else TIER_LEVEL[t], "pick": round(c.stats[r][0], 3)})
        order = {"slot": 0, "core": 1, "medium": 2, "optional": 3}
        pots.sort(key=lambda p: (order[p["tier"]], -p["pick"]))
        slots.append({"slot": s, "id": tid, "name": data.char_name(tid), "element": data.char_element(tid),
                      "builds": c.n, "confidence": c.confidence, "potentials": pots,
                      "sources": source_list(c)})
    return slots


def source_list(c: Consensus) -> list[dict]:
    """The community builds behind a slot, most weight first: [{id, name, weight, shared}].
    Each links to stella.ennead.cc/community-builds/<id>."""
    out = [{"id": b["shortId"], "name": b.get("name") or b["shortId"], "weight": round(w, 2), "shared": shared}
           for b, w, shared in c.sources]
    out.sort(key=lambda x: -x["weight"])
    return out


def make_entry(data: Data, tid: int, recs: list[dict], old: dict | None, full: bool = False,
               pick: tuple | None = None) -> tuple[dict, bool]:
    """Roster entry for one trekker. Reuses `old`'s potentials and code when the fingerprint matches.
    `pick` overrides the team choice (alternatives, My box). -> (entry, recomputed?)"""
    base = {"tid": tid, "name": data.char_name(tid), "element": data.char_element(tid)}
    pick = pick or pick_roster_team(data, tid, recs)
    if not pick:
        return {**base, "none": True}, False
    ids, role, rrecs, evidence = pick
    fp = team_fingerprint(data, ids)
    if not full and old and old.get("fp") == fp and old.get("ids") == ids:
        slots, code, recomputed = old["slots"], old["code"], False
    else:
        plan = plan_team(data, ids)
        slots, code, recomputed = plan_slots_json(data, plan), plan["code"], True
    confs = [s["confidence"] for s in slots]
    ranks = sorted(r["rank"] for r in rrecs)
    return {**base, "role": role, "ids": ids, "label": team_label(data, ids), "evidence": evidence, "fp": fp,
            "code": code, "slots": slots,
            "confidence": "NONE" if "NONE" in confs else "LOW" if "LOW" in confs else "OK",
            "uses": len(rrecs), "bestRank": ranks[0] if ranks else None,
            "discs": (common_discs(data, rrecs) if rrecs else "") or community_discs(data, ids),
            "melodies": common_notes(rrecs) if rrecs else ""}, recomputed


def classify(old: dict | None, new: dict) -> str:
    if old is None:
        return "new trekker"
    if new.get("none") or old.get("none"):
        return "unchanged" if new.get("none") and old.get("none") else "data appeared" if old.get("none") else "data gone"
    if old["ids"] != new["ids"]:
        return "team changed"
    if old["code"] != new["code"]:
        return "build changed (same team)"
    if old["fp"] != new["fp"]:
        return "inputs changed, build same"
    return "unchanged"


def compute_roster(data: Data, recs: list[dict], prev: dict | None = None, full: bool = False,
                   stats: collections.Counter | None = None) -> tuple[dict, list]:
    """-> (entries by str(tid), changes [(trekker name, kind, detail)]). Only entries whose fingerprint
    changed are recomputed; the rest reuse `prev`. `stats` counts recomputed vs reused."""
    prev = prev or {}
    entries, changes = {}, []
    for c in data.chars:
        key = str(c["id"])
        old = prev.get(key)
        new, recomputed = make_entry(data, c["id"], recs, old, full)
        entries[key] = new
        if stats is not None and not new.get("none"):
            stats["recomputed" if recomputed else "reused"] += 1
        kind = classify(old, new)
        if kind != "unchanged":
            detail = ""
            if kind == "team changed":
                detail = f"{old['label']} -> {new['label']}"
            elif kind in ("build changed (same team)", "inputs changed, build same", "new trekker", "data appeared"):
                detail = new.get("label", "")
            changes.append((c["name"], kind, detail))
    return entries, changes


def state_path(region: str) -> Path:
    return DATA / f"state-{region.lower()}.json"


def load_state(region: str) -> dict:
    p = state_path(region)
    return json.loads(p.read_text()) if p.exists() else {}


def build_index(builds: list[dict]) -> dict:
    return {b["shortId"]: [b.get("updatedAt"), b.get("ratingScore") or 0] for b in builds}


def refresh(data: Data, region: str, full: bool = False, quiet: bool = False) -> dict:
    """Incremental refresh. Re-downloads only the small index endpoints (2 rankings + the build list).
    Build details are fetched only for new or edited builds, the trekker list only when an unknown
    trekker id appears, and only roster entries whose inputs changed are recomputed."""
    before = sum(NET.values())
    prev = load_state(region)
    for mode in ("blitz", "drill"):
        try:
            fetch_ranking(mode, region, data.lang, 0)
        except SystemExit as e:
            print(f"! skipping {mode} rankings: {e}", file=sys.stderr)
    recs = snapshot_records(region)
    builds = data.load_builds(0)
    seen = {i for r in recs for i in r["chars"]} | {i for b in builds for i in (b.get("trekkerIds") or [])}
    new_chars = data.ensure_known(seen)
    # The browser tool works offline from what's saved here, so everything it can need must be saved now:
    # every build's detail and every trekker's potentials (both cached for good, so normally 0 requests).
    for b in builds:
        data.build_detail(b)
    for c in data.chars:
        data.potentials(c["id"])
    prune_build_cache(builds)

    old_idx, new_idx = prev.get("builds", {}), build_index(builds)
    added = [k for k in new_idx if k not in old_idx]
    edited = [k for k in new_idx if k in old_idx and new_idx[k] != old_idx[k]]
    removed = [k for k in old_idx if k not in new_idx]

    work = collections.Counter()
    entries, changes = compute_roster(data, recs, prev.get("entries"), full, work)
    ids_by_name = {c["name"]: c["id"] for c in data.chars}
    log = prev.get("changelog", [])
    if prev:  # the first run "changes" everything; don't log that
        log += [{"at": data.now.isoformat(), "tid": ids_by_name.get(n), "name": n, "kind": k, "detail": d}
                for n, k, d in changes]
    state = {"version": ALGO_VERSION, "refreshedAt": data.now.isoformat(), "builds": new_idx,
             "entries": entries, "changelog": log[-300:]}
    DATA.mkdir(parents=True, exist_ok=True)
    state_path(region).write_text(json.dumps(state, ensure_ascii=False))
    report = {
        "first_run": not prev, "new_trekkers": [c["name"] for c in new_chars],
        "builds_added": len(added), "builds_edited": len(edited), "builds_removed": len(removed),
        "requests": sum(NET.values()) - before, "requests_by_kind": dict(NET),
        "changes": changes, "recomputed": work["recomputed"], "reused": work["reused"],
        "summary": dict(collections.Counter(k for _, k, _ in changes)),
    }
    if not quiet:
        print_report(report)
    return {"entries": entries, "report": report}


def build_cache_name(b: dict) -> str:
    return _cache_path(f"build_{b['shortId']}_{b.get('_cacheUpdatedAt', b.get('updatedAt', ''))}").name


def prune_build_cache(builds: list[dict]) -> int:
    """Delete saved build details that are no longer current (edited or deleted builds). -> files removed."""
    keep = {build_cache_name(b) for b in builds}
    gone = [f for f in CACHE.glob("build_*.json") if f.name not in keep]
    for f in gone:
        f.unlink()
    return len(gone)


def print_report(r: dict) -> None:
    print(f"network requests: {r['requests']}  |  community builds: +{r['builds_added']} new, "
          f"{r['builds_edited']} edited, {r['builds_removed']} removed  |  "
          f"trekkers recomputed: {r['recomputed']}, reused: {r['reused']}")
    if r["new_trekkers"]:
        print("new trekkers: " + ", ".join(r["new_trekkers"]))
    if r["first_run"]:
        print("first run: everything computed from scratch")
    elif not r["changes"]:
        print("no roster changes")
    for name, kind, detail in r["changes"]:
        print(f"  {name:<20} {kind}" + (f": {detail}" if detail else ""))


def write_roster(entries: dict, region: str, out: Path) -> None:
    md = [f"# Stella Sora roster codes ({region.upper()}, {dt.datetime.now():%Y-%m-%d %H:%M})\n",
          "Core picks are on/off. Other picks are ranked by community priority: top third = Lv 6, middle = 5, "
          "rest = 4. Data: stella.ennead.cc rankings + community builds.\n"]
    labels = {"slot": "core pick", "core": "lv6", "medium": "lv5", "optional": "lv4"}
    element = None
    for e in sorted(entries.values(), key=lambda e: (e["element"], e["name"])):
        if e["element"] != element:
            element = e["element"]
            md.append(f"\n## {element}\n")
        if e.get("none"):
            md.append(f"### {e['name']}\n\nNo data: not in any ranking snapshot or community build.\n")
            continue
        md.append(f"### {e['name']}" + (" (as support)" if e["role"] == "support" else "") + "\n")
        md.append(f"- Team: **{e['label']}**")
        md.append(f"- Evidence: {e['evidence']}")
        md.append(f"- Potential confidence: {e['confidence']}")
        if e["discs"]:
            md.append(f"- Discs: {e['discs']}")
        if e["melodies"]:
            md.append(f"- Melodies (avg): {e['melodies']}")
        md.append(f"- Code: `{e['code']}`\n")
        for sl in e["slots"]:
            md.append(f"- **{sl['slot']}: {sl['name']}** ({sl['builds']} community builds, {sl['confidence']})")
            groups = collections.defaultdict(list)
            for p in sl["potentials"]:
                groups[p["tier"]].append(f"{p['name']} {p['pick']:.0%}")
            for t in ("slot", "core", "medium", "optional"):
                if groups[t]:
                    md.append(f"    - {labels[t]}: " + ", ".join(groups[t]))
            if not sl["potentials"]:
                md.append("    - no community builds yet (often a new trekker): import a top-100 preset in game")
        md.append("")
    out.write_text("\n".join(md) + "\n")
    out.with_suffix(".json").write_text(json.dumps(sorted(entries.values(), key=lambda e: (e["element"], e["name"])),
                                                   ensure_ascii=False, indent=2))


def cmd_refresh(a, data: Data) -> None:
    res = refresh(data, a.region, a.full)
    out = Path(a.out)
    write_roster(res["entries"], a.region, out)
    print(f"wrote {out} and {out.with_suffix('.json')}")
    pics = download_images(data, quiet=True, details=False)  # only new trekkers' pictures: usually 0 requests
    got = pics.get("stellabase", 0) + pics.get("wiki", 0)
    if got or pics.get("failed"):
        print(f"pictures: {got} downloaded, {pics.get('failed', 0)} failed (run `ss.py images` to retry)")


# ---------------------------------------------------------------- browser tool
# The site runs these rules in the browser (web/src/engine/), on the files `export` writes, so it needs no
# server and never calls StellaBase. The Python versions below are the reference: tests/make_parity_fixtures.py
# records their answers and `node --test web/tests` checks that the JavaScript port gives the same ones.
def ranking_uses(recs: list[dict]) -> list[dict]:
    """Where a team's top-100 uses come from: [{mode, name, url, ranks}], one per mode."""
    out: dict[str, dict] = {}
    for r in recs:
        u = out.setdefault(r["mode"], {"mode": r["mode"], "name": MODE_NAMES[r["mode"]],
                                       "url": RANKING_PAGES[r["mode"]], "ranks": []})
        u["ranks"].append(r["rank"])
    for u in out.values():
        u["ranks"].sort()
    return list(out.values())


def plan_json(data: Data, ids: list[int], recs: list[dict], plan: dict | None = None) -> dict:
    plan = plan or plan_team(data, ids)
    ranks = sorted(r["rank"] for r in recs)
    return {
        "ids": ids, "label": team_label(data, ids), "code": plan["code"], "slots": plan_slots_json(data, plan),
        "uses": len(recs), "bestRank": ranks[0] if ranks else None, "rankings": ranking_uses(recs),
        "discs": (common_discs(data, recs) if recs else "") or community_discs(data, ids),
        "melodies": common_notes(recs) if recs else "",
    }


def web_meta(data: Data, mode: str, region: str) -> dict:
    """The Event meta tab: the latest saved ranking of `mode`, as one table across its missions."""
    r = latest_snapshot(mode, region)
    if not r:
        return {"info": None, "missions": []}
    out = []
    for title, teams, hidden, missions in meta_from_records(ranking_records(mode, r)):
        out.append({"title": title, "missions": missions, "hidden": hidden, "minUses": META_MIN_USES, "teams": [
            {"ids": t["ids"], "label": team_label(data, t["ids"]), "names": [data.char_name(i) for i in t["ids"]],
             "count": t["count"], "best": t["best"], "median": t["median"], "score": t["score"],
             "missions": [missions.index(m) + 1 for m in t["missions"]]} for t in teams[:15]]})
    return {"info": ranking_info(mode, r, data.now), "missions": out}


def web_team(data: Data, ids: list[int], recs: list[dict]) -> dict:
    """Any three trekkers, main first (Custom team, and a meta row)."""
    mine = [r for r in recs if team_key(r["chars"]) == team_key(ids)]
    return with_desc(data, plan_json(data, ids, mine))


def clean_desc(pt: dict) -> str:
    """Readable short description: fill &ParamN& (a level-scaled value shows as first-last), drop color
    tags, and turn ##Name#id# keyword markers into the plain name."""
    import re
    text = pt.get("shortDescription") or pt.get("description") or ""
    params = pt.get("params") or []

    def param(m):
        i = int(m.group(1)) - 1
        if i >= len(params):  # the game data sometimes numbers params past the list: use its text label
            words = [x for x in params if not re.fullmatch(r"[\d.%/+-]+", str(x))]
            return words[-1] if words else "?"
        vals = str(params[i]).split("/")
        return vals[0] if len(vals) == 1 else f"{vals[0]}-{vals[-1]}"
    text = re.sub(r"&Param(\d+)&", param, text)
    text = re.sub(r"</?color[^>]*>", "", text)
    return re.sub(r"##([^#]+)#\d+#", r"\1", text)


def with_desc(data: Data, res: dict) -> dict:
    """Copy of a result with each potential's short description added (for hover text)."""
    res = json.loads(json.dumps(res))
    for sl in res.get("slots", []):
        for pt in sl.get("potentials", []):
            g, i = pt["ref"].split(":")
            lst = data.potentials(sl["id"]).get(g) or []
            pt["desc"] = clean_desc(lst[int(i)]) if int(i) < len(lst) else ""
    return res


def web_character(data: Data, tid: int, recs: list[dict], owned: set[int] | None = None,
                  team: list[int] | None = None) -> dict:
    """The Trekkers tab: the best team around `tid` (or `team`), with up to 6 alternatives."""
    if owned is not None:
        owned = set(owned) | {tid}
    cands = team_candidates(data, tid, recs, owned, limit=6)
    if team:
        chosen = next((c for c in cands if team_key(c["ids"]) == team_key(team)), None)
        if chosen is None:  # a team outside the list: build it anyway
            rr = [r for r in recs if team_key(r["chars"]) == team_key(team)]
            chosen = {"ids": team, "role": "main" if team[0] == tid else "support", "records": rr,
                      "evidence": f"top-100 {len(rr)}x" if rr else "picked by you"}
    elif cands:
        chosen = cands[0]
    else:
        return {"none": True, "name": data.char_name(tid), "ownedFilter": owned is not None}
    pick = (chosen["ids"], chosen["role"], chosen["records"], chosen["evidence"])
    entry, _ = make_entry(data, tid, recs, None, pick=pick)
    entry = with_desc(data, entry)
    entry["rankings"] = ranking_uses(chosen["records"])
    entry["alternatives"] = [{"ids": c["ids"], "label": team_label(data, c["ids"]), "role": c["role"],
                              "evidence": c["evidence"], "active": team_key(c["ids"]) == team_key(chosen["ids"])}
                             for c in cands]
    entry["ownedFilter"] = owned is not None
    return entry


def web_potentials(data: Data, tid: int, role: str) -> list[dict]:
    out = []
    for g in ROLE_GROUPS[role]:
        for i, pt in enumerate(data.potentials(tid).get(g) or []):
            out.append({"ref": f"{g}:{i}", "name": pt.get("name", ""), "desc": clean_desc(pt),
                        "kind": "core" if g.endswith("Core") else "common" if g == "common" else "normal"})
    return out


def web_encode(body: dict) -> dict:
    team = {}
    for s, sl in zip(SLOTS, body["slots"]):
        refs = {}
        for pt in sl.get("potentials") or []:
            g = pt["ref"].split(":")[0]
            if g not in ROLE_GROUPS[role_of(s)]:
                raise ValueError(f"{pt['ref']} is not a {role_of(s)} potential")
            refs[pt["ref"]] = 1 if g.endswith("Core") else max(1, min(MAX_LEVEL, int(pt.get("level") or 1)))
        if sum(1 for r in refs if r.split(":")[0].endswith("Core")) > MAX_CORES:
            raise ValueError(f"at most {MAX_CORES} core potentials per trekker")
        team[s] = (int(sl["id"]), refs)
    return {"code": encode_code(slots_from_refs(team))}


def web_decode(data: Data, code: str, retier: bool) -> dict:
    d = decode_code(code)
    if not d:
        raise ValueError("not a valid preset code")
    team = refs_from_slots(d)
    ids = [team[s][0] for s in SLOTS]
    slots, new = [], {}
    for s in SLOTS:
        tid, refs = team[s]
        c = Consensus(data, tid, role_of(s), tuple(i for i in ids if i != tid)) if retier else None
        pots, lv = [], {}
        rel = c.relative_tiers([r for r in refs if not r.split(":")[0].endswith("Core")]) if retier else {}
        for r, old in refs.items():
            is_core = r.split(":")[0].endswith("Core")
            if retier and not is_core:
                t = rel.get(r)
                lv[r] = TIER_LEVEL[t] if t else TIER_LEVEL["optional"]
            else:
                lv[r] = old
            pots.append({"name": data.potential_name(tid, r), "ref": r, "tier": "slot" if is_core else None,
                         "level": None if is_core else lv[r], "old": None if is_core else old,
                         "noData": bool(retier and not is_core and rel.get(r) is None)})
        pots.sort(key=lambda p: (p["tier"] != "slot", -(p["level"] or 0)))
        new[s] = (tid, lv)
        slots.append({"slot": s, "id": tid, "name": data.char_name(tid), "element": data.char_element(tid),
                      "builds": c.n if c else None, "confidence": c.confidence if c else None, "potentials": pots,
                      "sources": source_list(c) if c else []})
    return {"ids": ids, "label": team_label(data, ids), "slots": slots,
            "code": encode_code(slots_from_refs(new)) if retier else code.strip()}


# ---------------------------------------------------------------- export: the site's data files
WEEKLY_CRON = (6, 0, 23)  # Sunday (weekday 6), 00:23 UTC: keep in step with .github/workflows/site.yml


def data_time(region: str) -> dt.datetime:
    """The time the saved data describes (the last refresh), to the millisecond as JavaScript keeps it.
    Recency weights are measured from here, not from the clock, so a week's results don't drift and the
    browser gets exactly what Python gets."""
    st = load_state(region)
    t = _parse_time(st["refreshedAt"]) if st.get("refreshedAt") else dt.datetime.now(dt.timezone.utc)
    return t.replace(microsecond=t.microsecond // 1000 * 1000)


def next_update(after: dt.datetime) -> dt.datetime:
    wd, hh, mm = WEEKLY_CRON
    t = after.astimezone(dt.timezone.utc).replace(hour=hh, minute=mm, second=0, microsecond=0)
    t += dt.timedelta(days=(wd - t.weekday()) % 7)
    return t if t > after else t + dt.timedelta(days=7)


def picture(path: str | None) -> str | None:
    """Site-relative URL of a kept picture, or None if it isn't kept."""
    name = image_name(path) if path else None
    return f"img/{name}" if name and (IMAGES / name).is_file() else None


def build_potentials(detail: dict) -> dict:
    """{trekker id: [[ref, priority], ...]} from a build detail: the first slot of each trekker, as Consensus reads it."""
    out = {}
    for v in (detail.get("slots") or {}).values():
        if v and v.get("trekkerId") is not None and str(v["trekkerId"]) not in out:
            out[str(v["trekkerId"])] = [[p.get("ref"), p.get("priority")] for p in v.get("potentials") or []]
    return out


def engine_data(data: Data, region: str) -> dict:
    """Everything the browser engine needs, in one file. No player names: rankings keep only rank and team."""
    chars = sorted(data.chars, key=lambda c: (c.get("element") or "", c["name"]))
    rankings, recs = [], []
    current = {m: latest_snapshot(m, region) for m in MODE_NAMES}
    for i, p in enumerate(snapshots(region)):
        mode = p.name.split("-")[0]
        r = json.loads(p.read_text())
        cur = current.get(mode)
        is_current = cur is not None and r.get("refreshedAt") == cur.get("refreshedAt") and \
            _snapshot_key(mode, region, r) == _snapshot_key(mode, region, cur)
        rankings.append({**ranking_info(mode, r, data.now), "key": p.stem, "current": is_current})
        for x in ranking_records(mode, r):
            recs.append({"snap": i, "mode": x["mode"], "mission": x["mission"], "weak": x["weak"], "rank": x["rank"],
                         "chars": x["chars"], "discs": x["discs"], "notes": x["notes"]})
    builds = []
    for b in data.builds:
        d = data.build_detail(b)
        builds.append({"id": b["shortId"], "name": b.get("name") or b["shortId"], "main": b.get("mainTrekkerId"),
                       "ids": b.get("trekkerIds") or [], "rating": b.get("ratingScore") or 0,
                       "at": b.get("updatedAt") or b["createdAt"], "p": build_potentials(d),
                       "dm": d.get("discsMain") or [], "ds": d.get("discsSubs") or []})
    discs = get_json("/api/stella/discs", {"lang": data.lang}, FOREVER)
    return {
        "version": ALGO_VERSION, "region": region.lower(), "now": data.now.isoformat().replace("+00:00", "Z"),
        "params": {"pickMin": PICK_MIN, "coreMinPick": CORE_MIN_PICK, "maxCores": MAX_CORES,
                   "lowConfidence": LOW_CONFIDENCE, "rankingWeight": RANKING_WEIGHT, "metaMinUses": META_MIN_USES},
        "chars": [{"id": c["id"], "name": c["name"], "element": c.get("element") or "?",
                   "head": picture(c.get("portrait")), "art": picture(c.get("icon"))} for c in chars],
        "potentials": {str(c["id"]): {g: [[pt.get("name", ""), clean_desc(pt)] for pt in lst or []]
                                      for g, lst in data.potentials(c["id"]).items()} for c in chars},
        "discs": {str(d["id"]): d["name"] for d in discs},
        "builds": builds, "rankings": rankings, "records": recs,
    }


def export_site(data: Data, region: str, out: Path, quiet: bool = False) -> dict:
    """Write the site's data into `out`: data/<region>/engine.json, data/<region>/status.json and img/.
    Reads only what refresh saved; never goes online."""
    before = sum(NET.values())
    engine = engine_data(data, region)
    st = load_state(region)
    status = {"refreshedAt": engine["now"], "nextUpdate": next_update(data.now).isoformat().replace("+00:00", "Z"),
              "schedule": "every Sunday", "changelog": st.get("changelog", [])[-100:],
              "builds": len(engine["builds"]), "rankings": [r for r in engine["rankings"] if r["current"]]}
    folder = out / "data" / region.lower()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "engine.json").write_text(json.dumps(engine, ensure_ascii=False, separators=(",", ":")))
    (folder / "status.json").write_text(json.dumps(status, ensure_ascii=False, separators=(",", ":")))
    img = out / "img"
    img.mkdir(parents=True, exist_ok=True)
    copied = 0
    for c in engine["chars"]:
        for rel in (c["head"], c["art"]):
            if rel:
                src, dest = IMAGES / rel.split("/", 1)[1], out / rel
                if not dest.exists() or dest.stat().st_size != src.stat().st_size:
                    dest.write_bytes(src.read_bytes())
                    copied += 1
    res = {"requests": sum(NET.values()) - before, "builds": len(engine["builds"]), "records": len(engine["records"]),
           "pictures": copied, "now": engine["now"], "folder": str(folder)}
    if not quiet:
        print(f"exported {res['builds']} community builds and {res['records']} ranking teams (data from "
              f"{engine['now']}) to {folder}; {copied} pictures copied; network requests: {res['requests']}")
    return res


def cmd_export(a, data: Data) -> None:
    export_site(Data(data.lang, now=data_time(a.region)), a.region, Path(a.out))


# ---------------------------------------------------------------- local web server (static files only)
WEB_DIST = HERE / "web" / "dist"
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json", ".map": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
    ".ico": "image/x-icon", ".webp": "image/webp", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
}
NOT_BUILT_PAGE = b"""<!DOCTYPE html><meta charset="utf-8"><title>JL's Stella Sora Builds</title>
<body style="font:16px/1.5 system-ui;max-width:640px;margin:60px auto;color:#2b2e4f">
<h1 style="color:#4b5082">The browser UI isn't built yet</h1>
<p>It's a Vue app in <code>web/</code> that needs a one-time build (Node.js required; see the README):</p>
<pre style="background:#4b5082;color:#ffde6d;padding:12px 16px;border-radius:4px">cd web
npm ci
npm run build</pre>
<p>Then restart <code>python3 ss.py serve</code>. <code>./start.sh</code> does all of this for you when
<code>npm</code> is available.</p>
<p>Working on the UI? Run <code>python3 ss.py export</code> once, then <code>npm run dev</code> in <code>web/</code>.</p>
</body>"""


def static_file(root: Path, url_path: str) -> Path | None:
    """The file under `root` that a URL path names, or None (missing, a folder, or outside `root`)."""
    rel = urllib.parse.unquote(url_path).lstrip("/") or "index.html"
    if "\\" in rel or "\0" in rel:
        return None
    try:
        root = root.resolve()
        f = (root / rel).resolve()
    except (OSError, ValueError):
        return None
    if f.suffix.lower() not in STATIC_TYPES or not f.is_relative_to(root) or not f.is_file():
        return None
    return f


def cmd_serve(a, data: Data) -> None:
    """The site, on this machine: the Vue build in web/dist plus freshly exported data. Static files only:
    the browser does the work, and nothing here goes online (run `refresh` for new data)."""
    import http.server
    import webbrowser

    if (WEB_DIST / "index.html").is_file():
        export_site(Data(data.lang, now=data_time(a.region)), a.region, WEB_DIST)

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status: int, body: bytes, ctype: str, cache: bool = False) -> None:
            self.send_response(status)
            self.send_header("content-type", ctype)
            self.send_header("cache-control", "max-age=604800" if cache else "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            f = static_file(WEB_DIST, u.path)
            if f:  # Vite fingerprints everything in assets/, so those can be cached for good
                return self._send(200, f.read_bytes(), STATIC_TYPES[f.suffix.lower()], cache=f.parent.name == "assets")
            if u.path in ("/", "/index.html"):
                return self._send(200, NOT_BUILT_PAGE, "text/html; charset=utf-8")
            self._send(404, b"not found", "text/plain; charset=utf-8")

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    url = f"http://127.0.0.1:{a.port}/"
    print(f"JL's Stella Sora Builds running at {url}  (Ctrl+C to stop)")
    if not a.no_open:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", default="en", help="ranking region: en, jp, kr, tw (default en)")
    ap.add_argument("--lang", default="en", help="text language (default en)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("meta", help="top-100 teams across the event's missions, weighted by rank")
    p.add_argument("--mode", choices=("blitz", "drill"), default="blitz")
    p.add_argument("--top", type=int, default=10)
    p.add_argument("-v", "--verbose", action="store_true", help="also show discs and melodies")
    p.set_defaults(fn=cmd_meta)

    p = sub.add_parser("build", help="priorities + code for one team")
    p.add_argument("team", help='"Main,Support,Support" or a meta index like 1.2')
    p.add_argument("--mode", choices=("blitz", "drill"), default="blitz", help="for meta indexes")
    p.add_argument("--json", action="store_true", help="print an editable spec instead (for encode)")
    p.set_defaults(fn=cmd_build)

    p = sub.add_parser("auto", help="build the top meta team")
    p.add_argument("--mode", choices=("blitz", "drill"), default="blitz")
    p.set_defaults(fn=cmd_auto)

    for name, hlp in (("refresh", "incremental update: fetch what changed, recompute affected trekkers"),
                      ("roster", "same as refresh (a code built around every trekker)")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("--out", default="roster.md")
        p.add_argument("--full", action="store_true", help="recompute every trekker, ignoring fingerprints")
        p.set_defaults(fn=cmd_refresh)

    p = sub.add_parser("retier", help="re-level a code's picks to 6/5/4 by community priority")
    p.add_argument("code")
    p.set_defaults(fn=cmd_retier)

    p = sub.add_parser("decode", help="show what a code contains")
    p.add_argument("code")
    p.set_defaults(fn=cmd_decode)

    p = sub.add_parser("encode", help="code from a spec JSON (see build --json)")
    p.add_argument("spec")
    p.set_defaults(fn=cmd_encode)

    p = sub.add_parser("images", help="download every trekker picture into data/images/ (only missing ones)")
    p.set_defaults(fn=cmd_images)

    p = sub.add_parser("export", help="write the browser tool's data files from the saved data (no network)")
    p.add_argument("--out", default=str(HERE / "web" / "public"),
                   help="folder to write data/ and img/ into (default web/public, which Vite copies into its build)")
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("serve", help="open the browser tool on this machine (no network)")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-open", action="store_true", help="don't open a browser tab")
    p.set_defaults(fn=cmd_serve)

    a = ap.parse_args()
    global OFFLINE
    OFFLINE = a.cmd not in ("refresh", "roster", "images")
    a.fn(a, Data(a.lang))


if __name__ == "__main__":
    main()

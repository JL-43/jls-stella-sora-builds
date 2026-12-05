"""Shared helpers for the tests and the history study. Everything runs from the local cache: no network."""
import collections
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ss  # noqa: E402

ss.OFFLINE = True  # the tests never reach StellaBase: a missing saved file is an error, not a download

_shared = {}


def offline_data(as_of: dt.datetime | None = None) -> "ss.Data":
    """A Data view of the past: only builds created by `as_of`, recency measured from `as_of`.
    Parsed JSON is shared between instances so replaying many weeks stays fast."""
    d = ss.Data("en", now=as_of, as_of=as_of)
    if not _shared:
        base = ss.Data("en")
        base.chars  # noqa: B018 - load
        for c in base.chars:
            base.potentials(c["id"])
        _shared.update(chars=base.chars, detail=base._detail, build_detail={})
    d._chars = _shared["chars"]
    d._detail = _shared["detail"]
    d._build_detail = _shared["build_detail"]
    d.load_builds(ss.FOREVER)
    return d


def build_history_range() -> tuple[dt.datetime, dt.datetime]:
    d = ss.Data("en")
    times = [ss._parse_time(b["createdAt"]) for b in d.load_builds(ss.FOREVER)]
    return min(times), max(times)


def weekly(start: dt.datetime, end: dt.datetime, step_days: int = 7):
    t = start
    while t <= end:
        yield t
        t += dt.timedelta(days=step_days)


def network_calls() -> int:
    return sum(ss.NET.values())


Counter = collections.Counter

"""History study: "if a team comp doesn't change, its best build doesn't change either" -- true?

Replays the community-build history week by week (offline, from the cache) and, for every trekker,
compares its roster entry with the previous week. Rankings are left out: past rankings can't be
re-downloaded, so only community data has history.

Run: python3 tests/study_team_stability.py
"""
import collections
import datetime as dt

from common import build_history_range, offline_data, ss, weekly


def diff_size(a: dict, b: dict) -> int:
    n = 0
    for sa, sb in zip(a["slots"], b["slots"]):
        la = {p["ref"]: (p["tier"], p["level"]) for p in sa["potentials"]}
        lb = {p["ref"]: (p["tier"], p["level"]) for p in sb["potentials"]}
        n += sum(1 for r in la.keys() | lb.keys() if la.get(r) != lb.get(r))
    return n


def main() -> None:
    start, end = build_history_range()
    prev = None
    tally = collections.Counter()
    examples = collections.defaultdict(list)
    size = collections.Counter()  # how many potentials differ when the build changed
    weeks = 0
    for t in weekly(start + dt.timedelta(days=7), end + dt.timedelta(days=1)):
        cur, _ = ss.compute_roster(offline_data(t), [], None, full=True)
        if prev:
            weeks += 1
            for k, e in cur.items():
                o = prev.get(k)
                if not o or o.get("none") or e.get("none"):
                    continue
                if o["ids"] != e["ids"]:
                    kind = "team changed"
                elif o["fp"] == e["fp"]:
                    kind = "same team, no new data"
                elif o["code"] == e["code"]:
                    kind = "same team, new data, build SAME"
                else:
                    kind = "same team, new data, build CHANGED"
                tally[kind] += 1
                if kind.endswith("CHANGED"):
                    size[diff_size(o, e)] += 1
                if kind.endswith("CHANGED") and len(examples[kind]) < 8:
                    examples[kind].append(f"{t:%Y-%m-%d} {e['name']}: {e['label']}")
        prev = cur
    same_team = sum(v for k, v in tally.items() if k.startswith("same team"))
    changed = tally["same team, new data, build CHANGED"]
    print(f"weeks replayed: {weeks}   trekker-weeks compared: {sum(tally.values())}")
    for k in ("team changed", "same team, no new data", "same team, new data, build SAME",
              "same team, new data, build CHANGED"):
        print(f"  {k:<36} {tally[k]:>5}")
    if same_team:
        print(f"\nP(build unchanged | team unchanged) = {1 - changed / same_team:.1%}")
    new_data = tally["same team, new data, build SAME"] + changed
    if new_data:
        print(f"P(build unchanged | team unchanged but new community builds) = "
              f"{tally['same team, new data, build SAME'] / new_data:.1%}")
    if size:
        print("\nwhen the build changed with the same team, potentials that differ (added/removed/re-levelled):")
        for n in sorted(size):
            print(f"  {n:>2}: {size[n]:>4}  {size[n] / sum(size.values()):.0%}")
    for k, ex in examples.items():
        print(f"\nexamples of '{k}':")
        for x in ex:
            print("  " + x)


if __name__ == "__main__":
    main()

"""Record the Python engine's answers so `node --test web/tests` can check the browser port gives the same ones.

Run from the project folder (no network; needs the saved data a refresh leaves):
    python3 tests/make_parity_fixtures.py && node --test web/tests

Writes web/tests/fixtures/engine.json (what `ss.py export` would write) and expected.json (inputs + answers).
"""
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ss  # noqa: E402

OUT = ss.HERE / "web" / "tests" / "fixtures"


def plain(x):
    """JSON round trip: what the browser would see (tuples become lists, key order kept)."""
    return json.loads(json.dumps(x, ensure_ascii=False))


def no_fp(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k != "fp"}


def main() -> None:
    ss.OFFLINE = True
    region = "en"
    data = ss.Data("en", now=ss.data_time(region))
    recs = ss.snapshot_records(region)
    rng = random.Random(20261205)
    ids = [c["id"] for c in data.chars]
    cases: dict[str, list] = {"character": [], "owned": [], "team": [], "decode": [], "retier": [], "meta": [],
                              "potentials": [], "encode": []}

    codes = []
    for tid in ids:
        res = ss.web_character(data, tid, recs)
        cases["character"].append({"tid": tid, "team": None, "out": no_fp(res)})
        if res.get("code"):
            codes.append(res["code"])
        for alt in res.get("alternatives", [])[1:]:
            r2 = ss.web_character(data, tid, recs, team=alt["ids"])
            cases["character"].append({"tid": tid, "team": alt["ids"], "out": no_fp(r2)})
    for _ in range(50):
        owned = sorted(rng.sample(ids, rng.randrange(3, len(ids))))
        tid = rng.choice(ids)  # may be outside the box: it always counts as owned
        res = ss.web_character(data, tid, recs, owned=set(owned))
        cases["owned"].append({"tid": tid, "owned": owned, "out": no_fp(res)})
    for mode in ("blitz", "drill"):
        meta = ss.web_meta(data, mode, region)
        cases["meta"].append({"mode": mode, "out": meta})
        for table in meta["missions"]:
            for t in table["teams"]:
                cases["team"].append({"ids": t["ids"], "out": ss.web_team(data, t["ids"], recs)})
    for _ in range(300):
        team = rng.sample(ids, 3)
        cases["team"].append({"ids": team, "out": ss.web_team(data, team, recs)})
    for code in codes:
        cases["decode"].append({"code": code, "out": ss.with_desc(data, ss.web_decode(data, code, False))})
        cases["retier"].append({"code": code, "out": ss.with_desc(data, ss.web_decode(data, code, True))})
    for _ in range(40):  # random codes: odd levels, unknown potentials
        team = {s: (rng.choice(ids), {}) for s in ss.SLOTS}
        for s in ss.SLOTS:
            core_g, normal_g, common_g = ss.ROLE_GROUPS[ss.role_of(s)]
            for i in rng.sample(range(ss.N_CORE), rng.randrange(0, 3)):
                team[s][1][f"{core_g}:{i}"] = 1
            for i in rng.sample(range(ss.N_NORMAL), rng.randrange(0, 7)):
                team[s][1][f"{normal_g}:{i}"] = rng.randrange(1, 7)
            for i in rng.sample(range(ss.N_COMMON), rng.randrange(0, 3)):
                team[s][1][f"{common_g}:{i}"] = rng.randrange(1, 7)
        code = ss.encode_code(ss.slots_from_refs(team))
        cases["decode"].append({"code": code, "out": ss.with_desc(data, ss.web_decode(data, code, False))})
        cases["retier"].append({"code": code, "out": ss.with_desc(data, ss.web_decode(data, code, True))})
    for bad in ("", "hello world", "AAAA", "!!!!"):
        cases["decode"].append({"code": bad, "out": None if ss.decode_code(bad) is None else "valid"})
    for tid in rng.sample(ids, 8):
        for role in ("main", "support"):
            cases["potentials"].append({"tid": tid, "role": role, "out": ss.web_potentials(data, tid, role)})
    for case in cases["character"][:30]:
        out = case["out"]
        if out.get("none"):
            continue
        body = {"slots": [{"id": sl["id"], "potentials": [{"ref": p["ref"], "level": p["level"]}
                                                          for p in sl["potentials"]]} for sl in out["slots"]]}
        cases["encode"].append({"body": body, "out": ss.web_encode(body)})
        body2 = json.loads(json.dumps(body))
        body2["slots"][0]["potentials"] += [{"ref": "mainCore:0"}, {"ref": "mainCore:1"}, {"ref": "mainCore:2"}]
        try:
            res = ss.web_encode(body2)
        except ValueError as e:
            res = {"error": str(e)}
        cases["encode"].append({"body": body2, "out": res})

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "engine.json").write_text(json.dumps(ss.engine_data(data, region), ensure_ascii=False))
    (OUT / "expected.json").write_text(json.dumps(plain(cases), ensure_ascii=False))
    print(f"wrote {OUT}: " + ", ".join(f"{len(v)} {k}" for k, v in cases.items()))


if __name__ == "__main__":
    main()

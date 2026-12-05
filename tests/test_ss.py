"""Run: python3 -m unittest discover -s tests -v   (from the project folder)

Needs a warm cache (run `python3 ss.py refresh` once). No network is used by the tests themselves:
the refresh tests swap the HTTP layer for an in-memory fake."""
import collections
import copy
import datetime as dt
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from common import Counter, build_history_range, network_calls, offline_data, ss, weekly

REAL_CACHE = ss.CACHE


class ShareCode(unittest.TestCase):
    def test_roundtrip_random(self):
        rng = random.Random(7)
        for _ in range(500):
            slots = {s: {"trekkerId": rng.randrange(1, 2**32),
                         "core": [rng.random() < .5 for _ in range(4)],
                         "normal": [rng.randrange(7) for _ in range(9)],
                         "common": [rng.randrange(7) for _ in range(3)]} for s in ss.SLOTS}
            self.assertEqual(ss.decode_code(ss.encode_code(slots)), slots)

    def test_rejects_garbage(self):
        for bad in ("", "garbage!", "AAAA", "@@@@"):
            self.assertIsNone(ss.decode_code(bad))

    def test_url_safe_alphabet(self):
        code = ss.encode_code({s: {"trekkerId": 0xFBFFFFFF, "core": [True] * 4, "normal": [6] * 9,
                                   "common": [6] * 3} for s in ss.SLOTS})
        self.assertEqual(ss.decode_code(code.replace("+", "-").replace("/", "_")), ss.decode_code(code))


class Incremental(unittest.TestCase):
    """Incremental results must be identical to a full recompute."""

    @classmethod
    def setUpClass(cls):
        cls.start, cls.end = build_history_range()

    def assertSameRoster(self, a: dict, b: dict):
        self.assertEqual(a.keys(), b.keys())
        for k in a:
            for field in ("ids", "code", "slots", "fp", "none"):
                self.assertEqual(a[k].get(field), b[k].get(field), f"trekker {a[k]['name']} field {field}")

    def test_incremental_equals_full_over_history(self):
        calls = network_calls()
        prev, checked = None, 0
        for t in weekly(self.start + dt.timedelta(days=14), self.end + dt.timedelta(days=1), 14):
            d = offline_data(t)
            incr, _ = ss.compute_roster(d, [], prev)
            full, _ = ss.compute_roster(offline_data(t), [], None, full=True)
            self.assertSameRoster(incr, full)
            prev, checked = incr, checked + 1
        self.assertGreater(checked, 10)
        self.assertEqual(network_calls(), calls, "history replay must not touch the network")

    def test_same_fingerprint_means_same_build(self):
        """The safety property behind skipping: whenever a trekker's fingerprint is unchanged
        week to week, its code is unchanged too."""
        prev, same_fp = None, 0
        for t in weekly(self.start + dt.timedelta(days=7), self.end + dt.timedelta(days=1)):
            cur, _ = ss.compute_roster(offline_data(t), [], None, full=True)
            if prev:
                for k, e in cur.items():
                    o = prev.get(k)
                    if o and not e.get("none") and not o.get("none") and o["fp"] == e["fp"]:
                        same_fp += 1
                        self.assertEqual(o["code"], e["code"], f"{e['name']} at {t:%Y-%m-%d}")
            prev = cur
        self.assertGreater(same_fp, 100)


class FakeSite:
    """In-memory stand-in for StellaBase, seeded from the real cache, counting requests."""

    def __init__(self):
        def cached(path, params=None):
            key = path + "?" + ss.urllib.parse.urlencode(params or {})
            return json.loads(ss._cache_path(key).read_text())

        def cached_key(key):
            return json.loads((REAL_CACHE / (key + ".json")).read_text())

        self.chars = cached("/api/stella/characters", {"lang": "en"})
        self.builds = cached("/api/builds")["builds"]
        self.details = {}
        for b in self.builds:
            p = ss._cache_path(f"build_{b['shortId']}_{b.get('updatedAt', '')}")
            if p.exists():
                self.details[b["shortId"]] = json.loads(p.read_text())
        self.char_detail = {c["id"]: cached(f"/api/stella/character/{c['id']}", {"lang": "en"}) for c in self.chars}
        self.discs = cached("/api/stella/discs", {"lang": "en"})
        # Rankings come from the saved snapshots: the ranking caches aren't kept (they're refetched weekly).
        self.blitz = {"ranking": ss.latest_snapshot("blitz", "en")}
        self.drill = {"ranking": ss.latest_snapshot("drill", "en")}
        self.calls = Counter()
        _ = cached_key

    def get_json(self, path, params=None, ttl=3600, key=None):
        cache_key = key or (path + "?" + ss.urllib.parse.urlencode(params or {}))
        store = self.store
        if cache_key in store and ttl != 0:
            return copy.deepcopy(store[cache_key])
        self.calls[path if not path.startswith("/api/builds/") else "build detail"] += 1
        ss.NET["fake"] += 1
        if path == "/api/stella/characters":
            data = {"__list": self.chars}
        elif path.startswith("/api/stella/character/"):
            data = self.char_detail[int(path.rsplit("/", 1)[1])]
        elif path == "/api/stella/discs":
            data = {"__list": self.discs}
        elif path == "/api/builds":
            data = {"builds": self.builds}
        elif path.startswith("/api/builds/"):
            data = self.details[path.rsplit("/", 1)[1]]
        elif path == "/api/boss-blitz-ranking":
            data = self.blitz
        elif path == "/api/joint-drill-ranking":
            data = self.drill
        else:
            raise AssertionError(path)
        data = copy.deepcopy(data)
        if isinstance(data, dict) and "__list" in data:
            data = data["__list"]
        store[cache_key] = data
        return copy.deepcopy(data)


class Refresh(unittest.TestCase):
    def setUp(self):
        self.site = FakeSite()
        self.site.store = {}
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.patches = [mock.patch.object(ss, "get_json", self.site.get_json),
                        mock.patch.object(ss, "CACHE", tmp), mock.patch.object(ss, "DATA", tmp),
                        mock.patch.object(ss, "SNAPSHOTS", tmp / "snapshots")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def run_refresh(self):
        self.site.calls.clear()
        res = ss.refresh(ss.Data("en"), "en", quiet=True)
        return res, dict(self.site.calls)

    def test_second_refresh_fetches_only_indexes(self):
        self.run_refresh()
        res, calls = self.run_refresh()
        self.assertEqual(calls, {"/api/boss-blitz-ranking": 1, "/api/joint-drill-ranking": 1, "/api/builds": 1})
        self.assertEqual(res["report"]["recomputed"], 0)
        self.assertEqual(res["report"]["changes"], [])

    def test_new_build_recomputes_only_affected(self):
        first, _ = self.run_refresh()
        # A new community build for an existing team appears.
        template = next(b for b in self.site.builds if b["shortId"] in self.site.details
                        and len(b.get("trekkerIds") or []) == 3)
        nb = dict(template, shortId="zzTEST1", createdAt=ss.dt.datetime.now(ss.dt.timezone.utc).isoformat(),
                  updatedAt=ss.dt.datetime.now(ss.dt.timezone.utc).isoformat(), ratingScore=5)
        self.site.builds.append(nb)
        self.site.details["zzTEST1"] = copy.deepcopy(self.site.details[template["shortId"]])
        res, calls = self.run_refresh()
        self.assertEqual(calls.get("build detail", 0), 1, "only the new build's detail is downloaded")
        affected = set(nb["trekkerIds"])
        for k, e in res["entries"].items():
            if e.get("none"):
                continue
            if not affected & set(e["ids"]):
                self.assertEqual(e["fp"], first["entries"][k]["fp"], f"{e['name']} should be untouched")
        self.assertLessEqual(res["report"]["recomputed"], sum(
            1 for e in res["entries"].values() if not e.get("none") and affected & set(e["ids"])) + 0)
        full, _ = ss.compute_roster(ss.Data("en"), ss.snapshot_records("en"), None, full=True)
        for k in full:
            self.assertEqual(full[k].get("code"), res["entries"][k].get("code"), full[k]["name"])

    def test_new_trekker_triggers_character_list_refetch(self):
        self.run_refresh()
        res, calls = self.run_refresh()
        self.assertNotIn("/api/stella/characters", calls, "no refetch while every id is known")
        # A new trekker is released: it shows up in a build before our cached list knows it.
        newc = dict(self.site.chars[0], id=999, name="Testa")
        self.site.chars.append(newc)
        self.site.char_detail[999] = copy.deepcopy(self.site.char_detail[self.site.chars[0]["id"]])
        tmpl = next(b for b in self.site.builds if b["shortId"] in self.site.details
                    and len(b.get("trekkerIds") or []) == 3)
        now = ss.dt.datetime.now(ss.dt.timezone.utc).isoformat()
        nb = dict(tmpl, shortId="zzTEST2", trekkerIds=[999] + tmpl["trekkerIds"][1:], mainTrekkerId=999,
                  createdAt=now, updatedAt=now)
        det = copy.deepcopy(self.site.details[tmpl["shortId"]])
        det["build"]["slots"]["main"]["trekkerId"] = 999
        det["build"]["trekkerIds"] = nb["trekkerIds"]
        self.site.builds.append(nb)
        self.site.details["zzTEST2"] = det
        res, calls = self.run_refresh()
        self.assertEqual(calls.get("/api/stella/characters"), 1)
        self.assertEqual(res["report"]["new_trekkers"], ["Testa"])
        self.assertIn("999", res["entries"])
        kinds = {n: k for n, k, _ in res["report"]["changes"]}
        self.assertEqual(kinds.get("Testa"), "new trekker")


class Features(unittest.TestCase):
    """Alternatives, My box, browser editing (encode) and potential descriptions."""

    @classmethod
    def setUpClass(cls):
        cls.data = offline_data()
        cls.recs = ss.snapshot_records("en")

    def test_first_alternative_is_the_default_pick(self):
        for c in self.data.chars:
            cands = ss.team_candidates(self.data, c["id"], self.recs)
            pick = ss.pick_roster_team(self.data, c["id"], self.recs)
            if not cands:
                self.assertIsNone(pick)
                continue
            self.assertEqual(cands[0]["ids"], pick[0], c["name"])
            scores = [x["score"] for x in cands]
            self.assertEqual(scores, sorted(scores, reverse=True), c["name"])
            self.assertTrue(all(c["id"] in x["ids"] for x in cands))

    def test_my_box_only_uses_owned_trekkers(self):
        rng = random.Random(3)
        ids = [c["id"] for c in self.data.chars]
        for _ in range(60):
            owned = set(rng.sample(ids, rng.randrange(3, len(ids))))
            tid = rng.choice(sorted(owned))
            for x in ss.team_candidates(self.data, tid, self.recs, owned):
                self.assertLessEqual(set(x["ids"]), owned)
        everyone = set(ids)
        for c in self.data.chars[:10]:
            self.assertEqual(ss.team_candidates(self.data, c["id"], self.recs, everyone),
                             ss.team_candidates(self.data, c["id"], self.recs))

    def test_encode_endpoint(self):
        body = {"slots": [{"id": 156, "potentials": [{"ref": "mainCore:0"}, {"ref": "mainNormal:2", "level": 6},
                                                     {"ref": "common:1", "level": 4}]},
                          {"id": 161, "potentials": [{"ref": "supportCore:1"}, {"ref": "supportNormal:0", "level": 5}]},
                          {"id": 149, "potentials": []}]}
        team = ss.refs_from_slots(ss.decode_code(ss.web_encode(body)["code"]))
        self.assertEqual(team["main"], (156, {"mainCore:0": 1, "mainNormal:2": 6, "common:1": 4}))
        self.assertEqual(team["support1"], (161, {"supportCore:1": 1, "supportNormal:0": 5}))
        self.assertEqual(team["support2"], (149, {}))
        too_many = json.loads(json.dumps(body))
        too_many["slots"][0]["potentials"] += [{"ref": "mainCore:1"}, {"ref": "mainCore:2"}]
        with self.assertRaises(ValueError):
            ss.web_encode(too_many)
        wrong_role = json.loads(json.dumps(body))
        wrong_role["slots"][1]["potentials"].append({"ref": "mainNormal:0", "level": 5})
        with self.assertRaises(ValueError):
            ss.web_encode(wrong_role)

    def test_descriptions_have_no_raw_placeholders(self):
        for c in self.data.chars:
            for g, lst in self.data.potentials(c["id"]).items():
                for pt in lst or []:
                    d = ss.clean_desc(pt)
                    self.assertNotIn("&Param", d, f"{c['name']} {pt['name']}")
                    self.assertNotIn("<color", d)
                    self.assertNotIn("##", d)


class EventMeta(unittest.TestCase):
    """Event meta = one table over all missions, weighted by rank, one-off teams left out."""

    @classmethod
    def setUpClass(cls):
        cls.data = offline_data()
        snaps = sorted(ss.SNAPSHOTS.glob("blitz-en-*.json"))
        if not snaps:
            raise unittest.SkipTest("no EN Boss Blitz snapshot in data/snapshots")
        cls.recs = ss.ranking_records("blitz", json.loads(snaps[-1].read_text()))

    def test_one_table_across_missions_sorted_by_weighted_use(self):
        tables = ss.meta_from_records(self.recs)
        self.assertEqual(len(tables), 1)
        title, teams, hidden, missions = tables[0]
        self.assertEqual(missions, list(dict.fromkeys(r["mission"] for r in self.recs)))
        for m in missions:
            self.assertIn(m, title)
        self.assertTrue(teams)
        self.assertTrue(all(t["count"] >= ss.META_MIN_USES for t in teams))
        scores = [t["score"] for t in teams]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for t in teams:
            self.assertAlmostEqual(t["score"], sum(ss.rank_weight(r["rank"]) for r in t["records"]), places=1)
            self.assertLessEqual(set(t["missions"]), set(missions))
        self.assertEqual(len(teams) + hidden, len({ss.team_key(r["chars"]) for r in self.recs}))

    def test_hidden_teams_stay_in_their_mains_trekker_tab(self):
        teams = ss.aggregate_teams(self.recs)
        shown = {t["key"] for t in ss.meta_from_records(self.recs)[0][1]}
        hidden = [t for t in teams if t["key"] not in shown]
        for t in hidden:
            self.assertLess(t["count"], ss.META_MIN_USES)
            cands = ss.team_candidates(self.data, t["ids"][0], self.recs)
            self.assertIn(t["key"], {ss.team_key(c["ids"]) for c in cands}, ss.team_label(self.data, t["ids"]))


class WebUiFiles(unittest.TestCase):
    """ss.py serves the Vite build in web/dist; nothing outside it may leak."""

    def test_static_file_stays_inside_the_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "dist"
            (root / "assets").mkdir(parents=True)
            (root / "index.html").write_text("<!DOCTYPE html>")
            (root / "assets" / "index-abc.js").write_text("x")
            (Path(tmp) / "secret.json").write_text("{}")
            self.assertEqual(ss.static_file(root, "/"), (root / "index.html").resolve())
            self.assertEqual(ss.static_file(root, "/assets/index-abc.js"), (root / "assets" / "index-abc.js").resolve())
            for bad in ("/../secret.json", "/%2e%2e/secret.json", "/assets/../../secret.json", "//etc/passwd",
                        "/assets", "/assets/", "/missing.js", "/assets/index-abc.js%00.png", "/..\\secret.json"):
                self.assertIsNone(ss.static_file(root, bad), bad)
            self.assertIsNone(ss.static_file(Path(tmp) / "not-built", "/"))  # -> the "not built yet" page


class Pictures(unittest.TestCase):
    def test_image_name_rejects_unsafe_paths(self):
        self.assertEqual(ss.image_name("/stella/assets/head_14101_XL.png"), "head_14101_XL.png")
        self.assertEqual(ss.image_name("/img/Karin_xl.png"), "Karin_xl.png")
        for bad in ("/img/", "/img/..", "/img/%2e%2e%2fss.py", "/img/.hidden.png", "/img/state.json", "/img/x.py"):
            self.assertIsNone(ss.image_name(bad), bad)

    PNG = b"\x89PNG\r\n\x1a\n"

    def test_sources_stellabase_first_then_wiki_for_heads_and_cards(self):
        data = offline_data()
        sources = ss.image_sources(data)
        heads = [ss.image_name(c["portrait"]) for c in data.chars]
        self.assertEqual(list(sources)[:len(heads)], heads)  # the UI's head icons come first
        karin = next(c for c in data.chars if c["name"] == "Karin")
        self.assertEqual(sources[ss.image_name(karin["portrait"])],
                         [ss.BASE + karin["portrait"], ss.WIKI_FILES + "Karin-head-xxl.png"])
        self.assertEqual(sources[ss.image_name(karin["icon"])], [ss.BASE + karin["icon"], ss.WIKI_FILES + "Karin.png"])
        snow = next(c for c in data.chars if " " in c["name"])
        self.assertIn(ss.WIKI_FILES + snow["name"].replace(" ", "_") + "-head-xxl.png",
                      sources[ss.image_name(snow["portrait"])])
        self.assertTrue(all(urls[0].startswith(ss.BASE) for urls in sources.values()))
        self.assertEqual(ss.picture(karin["portrait"]), "img/" + ss.image_name(karin["portrait"]))  # kept -> site URL
        self.assertIsNone(ss.picture("/stella/assets/not_kept_here.png"))

    def test_download_skips_kept_and_writes_new(self):
        data = offline_data()
        sources = ss.image_sources(data)
        names = list(sources)
        fetched = []

        def fake(url):
            fetched.append(url)
            if url in sources[names[2]]:  # every source of this one fails
                raise OSError("boom")
            return self.PNG + url.encode()

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ss, "IMAGES", Path(tmp)):
            (Path(tmp) / names[0]).write_bytes(b"old")
            res = ss.download_images(data, quiet=True, fetch=fake)
            self.assertEqual(res, {"skipped": 1, "failed": 1, "stellabase": len(names) - 2})
            self.assertEqual((Path(tmp) / names[0]).read_bytes(), b"old")  # kept copies are never replaced
            self.assertEqual((Path(tmp) / names[1]).read_bytes(), self.PNG + fetched[0].encode())
            self.assertFalse([f for f in Path(tmp).iterdir() if f.name.endswith(".part")])
            n = len(fetched)
            res = ss.download_images(data, quiet=True, fetch=fake)  # resumes: only the failed one again
            self.assertEqual(res, {"skipped": len(names) - 1, "failed": 1})
            self.assertEqual(fetched[n:], sources[names[2]])

    def test_falls_back_to_wiki_when_stellabase_is_down(self):
        data = offline_data()
        sources = ss.image_sources(data)
        calls = collections.Counter()

        def stellabase_down(url):
            calls[ss.image_source(url)] += 1
            if url.startswith(ss.BASE):
                raise OSError("HTTP Error 520")
            return self.PNG + b"wiki"

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ss, "IMAGES", Path(tmp)):
            res = ss.download_images(data, quiet=True, fetch=stellabase_down)
            with_wiki = [n for n, urls in sources.items() if len(urls) > 1]
            self.assertEqual(res, {"wiki": len(with_wiki), "failed": len(sources) - len(with_wiki)})
            self.assertEqual(calls["stellabase"], ss.IMAGE_GIVE_UP)  # then it's skipped, no more requests
            self.assertEqual(sorted(f.name for f in Path(tmp).iterdir()), sorted(with_wiki))

    def test_download_stops_when_every_source_is_down(self):
        data = offline_data()
        calls = []

        def down(url):
            calls.append(url)
            raise OSError("HTTP Error 520")

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ss, "IMAGES", Path(tmp)):
            res = ss.download_images(data, quiet=True, fetch=down)
            self.assertFalse(list(Path(tmp).iterdir()))
        self.assertEqual(len(calls), 2 * ss.IMAGE_GIVE_UP)  # heads try both sources, so both go down together
        self.assertEqual(res, {"failed": ss.IMAGE_GIVE_UP, "aborted": 1})

    def test_error_pages_are_never_kept(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ss, "IMAGES", Path(tmp)):
            f = ss.ImageFetcher(fetch=lambda url: b"<html>error code: 520</html>" if url.startswith(ss.BASE) else self.PNG)
            self.assertEqual(f.get("a.png", [ss.BASE + "/a.png", ss.WIKI_FILES + "A.png"]), "wiki")
            self.assertEqual(f.get("b.png", [ss.BASE + "/b.png"]), None)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["a.png"])
            self.assertEqual(f.get("a.png", [ss.BASE + "/a.png"]), "kept")

    def test_web_fetcher_retries_a_down_source_later(self):
        calls = []

        def down(url):
            calls.append(url)
            raise OSError("HTTP Error 520")

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ss, "IMAGES", Path(tmp)):
            f = ss.ImageFetcher(fetch=down, retry=600)
            for i in range(ss.IMAGE_GIVE_UP + 3):
                f.get(f"{i}.png", [ss.BASE + f"/{i}.png"])
            self.assertEqual(len(calls), ss.IMAGE_GIVE_UP)
            f.down_since["stellabase"] -= 601  # ten minutes later: one more try
            f.fetch = lambda url: self.PNG
            self.assertEqual(f.get("x.png", [ss.BASE + "/x.png"]), "stellabase")
            self.assertFalse(f.is_down("stellabase"))


class PublicSite(unittest.TestCase):
    """The public site: offline export, no player names, source links, the weekly schedule."""

    def test_export_never_goes_online_and_has_no_player_names(self):
        before = network_calls()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ss, "OFFLINE", True), \
                mock.patch.object(ss.urllib.request, "urlopen", side_effect=AssertionError("network used")):
            res = ss.export_site(ss.Data("en", now=ss.data_time("en")), "en", Path(tmp), quiet=True)
            engine = (Path(tmp) / "data" / "en" / "engine.json").read_text()
            self.assertTrue((Path(tmp) / "data" / "en" / "status.json").exists())
            for c in json.loads(engine)["chars"]:
                for rel in (c["head"], c["art"]):
                    if rel:
                        self.assertTrue((Path(tmp) / rel).is_file(), rel)
        self.assertEqual(res["requests"], 0)
        self.assertEqual(network_calls(), before)
        for field in ss.PLAYER_FIELDS:
            self.assertNotIn(f'"{field}"', engine)

    def test_snapshots_keep_no_player_names(self):
        for p in ss.SNAPSHOTS.glob("*.json"):
            for field in ss.PLAYER_FIELDS:
                self.assertNotIn(f'"{field}"', p.read_text(), p.name)
        r = {"refreshedAt": 1, "rotation": {"rotation": 99}, "entries": [{"rank": 1, "nickname": "x", "avatar": 2, "teams": []}]}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ss, "SNAPSHOTS", Path(tmp)):
            ss.save_snapshot("blitz", "en", r)
            saved = json.loads((Path(tmp) / "blitz-en-rot99.json").read_text())
        self.assertEqual(saved["entries"], [{"rank": 1, "teams": []}])

    def test_sources_are_exactly_the_builds_weighted(self):
        data = offline_data()
        recs = ss.snapshot_records("en")
        for c in data.chars[:12]:
            pick = ss.pick_roster_team(data, c["id"], recs)
            if not pick:
                continue
            plan = ss.plan_team(data, pick[0])
            for sl in ss.plan_slots_json(data, plan):
                cons = plan["slots"][sl["slot"]]["consensus"]
                self.assertEqual(len(sl["sources"]), cons.n)
                self.assertEqual({x["id"] for x in sl["sources"]}, {b["shortId"] for b, _, _ in cons.sources})
                weights = [x["weight"] for x in sl["sources"]]
                self.assertEqual(weights, sorted(weights, reverse=True))
                for x in sl["sources"]:
                    b = next(b for b in data.builds if b["shortId"] == x["id"])
                    self.assertIn(sl["id"], b["trekkerIds"])

    def test_next_update_is_the_coming_sunday(self):
        utc = dt.timezone.utc
        sat = dt.datetime(2026, 12, 5, 10, 0, tzinfo=utc)
        self.assertEqual(ss.next_update(sat), dt.datetime(2026, 12, 6, 0, 23, tzinfo=utc))
        sun_after = dt.datetime(2026, 12, 6, 0, 40, tzinfo=utc)
        self.assertEqual(ss.next_update(sun_after), dt.datetime(2026, 12, 13, 0, 23, tzinfo=utc))
        sun_before = dt.datetime(2026, 12, 6, 0, 10, tzinfo=utc)
        self.assertEqual(ss.next_update(sun_before), dt.datetime(2026, 12, 6, 0, 23, tzinfo=utc))

    def test_ranking_info_marks_past_events(self):
        now = dt.datetime(2026, 12, 5, tzinfo=dt.timezone.utc)
        ts = lambda *a: dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp()  # noqa: E731
        rot = {"rotation": 1, "startTime": "2026-12-01T04:00:00+08:00", "endTime": "2027-01-01T03:00:00+08:00"}
        live = ss.ranking_info("blitz", {"refreshedAt": ts(2026, 12, 4), "rotation": rot}, now)
        self.assertFalse(live["past"])
        early = ss.ranking_info("blitz", {"refreshedAt": ts(2026, 11, 25), "rotation": rot}, now)
        self.assertTrue(early["past"])
        self.assertIn("previous rotation", early["pastReason"])
        ended = ss.ranking_info("blitz", {"refreshedAt": ts(2026, 11, 2), "rotation": dict(
            rot, startTime="2026-10-01T04:00:00+08:00", endTime="2026-11-01T03:00:00+08:00")}, now)
        self.assertTrue(ended["past"])
        self.assertTrue(ss.ranking_info("drill", {"refreshedAt": ts(2026, 12, 4), "season": None}, now)["past"])
        self.assertFalse(ss.ranking_info("drill", {"refreshedAt": ts(2026, 12, 4), "season": {"id": 3, "name": "S3"}},
                                         now)["past"])


if __name__ == "__main__":
    unittest.main()

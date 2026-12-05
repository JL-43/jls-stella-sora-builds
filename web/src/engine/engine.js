// The build engine, in the browser: a straight port of the rules in ss.py (Consensus, plan_team,
// team_candidates, the event meta and the web_* results), run on the data file `ss.py export` writes once
// a week. No new logic lives here: change ss.py first, then mirror it, and run the parity test
// (python3 tests/make_parity_fixtures.py && node --test web/tests).
import {
  SLOTS, ROLE_GROUPS, MAX_LEVEL, MAX_CORES, roleOf, isCoreRef,
  encodeCode, decodeCode, slotsFromRefs, refsFromSlots,
} from "./codec.js";
import { pyRound, fmt0, sortBy, median, daysBetween, mostCommon } from "./py.js";

export const TIER_LEVEL = { core: 6, medium: 5, optional: 4 };
const TIER_VALUE = { core: 3, medium: 2, optional: 1 };
const AGE_FACTOR = { 2: 2.0, 1: 1.0, 0: 0.5 };
export const MODE_NAMES = { blitz: "Boss Blitz", drill: "Joint Drill" };
export const BUILD_URL = "https://stella.ennead.cc/community-builds/";

const teamKey = chars => `${chars[0]}|${chars.slice(1).sort((a, b) => a - b).join(",")}`;
const rankWeight = rank => 1 + (100 - rank) / 100;
const has = (obj, k) => k != null && Object.hasOwn(obj, k);

/** Weighted community view of one trekker's potentials in one role (ss.py Consensus). */
class Consensus {
  constructor(eng, tid, role, teammates = []) {
    this.tid = tid;
    this.role = role;
    this.p = eng.p;
    const mates = new Set(teammates);
    const groups = ROLE_GROUPS[role];
    const picks = new Map(), tiers = new Map();
    let total = 0;
    this.n = 0;
    this.sources = [];
    for (const b of eng.builds) {
      const ids = b.ids;
      if (!ids.includes(tid)) continue;
      if ((b.main === tid) !== (role === "main")) continue;
      const pots = b.p[String(tid)] || [];
      if (!pots.length) continue;
      const shared = [...new Set(ids)].filter(i => mates.has(i)).length;
      const w = eng.buildWeight(b) * (1 + 0.5 * shared);
      total += w;
      this.n += 1;
      this.sources.push([b, w, shared]);
      for (const [ref, priority] of pots) {
        if (!ref || !groups.includes(ref.split(":")[0])) continue;
        const pr = has(TIER_VALUE, priority) ? priority : isCoreRef(ref) ? "core" : "medium";
        picks.set(ref, (picks.get(ref) || 0) + w);
        tiers.set(ref, (tiers.get(ref) || 0) + w * TIER_VALUE[pr]);
      }
    }
    this.stats = new Map(); // ref -> [pick rate, average tier value]
    for (const [ref, w] of picks) this.stats.set(ref, [w / total, tiers.get(ref) / w]);
  }

  get confidence() {
    return this.n === 0 ? "NONE" : this.n < this.p.lowConfidence ? "LOW" : "OK";
  }

  score(ref) {
    const [pick, avg] = this.stats.get(ref) || [0, 0];
    return pick * avg;
  }

  /** Normal/common refs ranked by pick rate x community tag: top third core, middle medium, rest optional. */
  relativeTiers(refs) {
    const known = sortBy(refs.filter(r => this.stats.has(r)), r => -this.score(r));
    const n = known.length;
    const out = new Map(known.map((r, i) => [r, i < n / 3 ? "core" : i < (2 * n) / 3 ? "medium" : "optional"]));
    for (const r of refs) if (!this.stats.has(r)) out.set(r, null);
    return out;
  }

  /** -> Map(ref -> tier) for the recommended picks. */
  choose() {
    const coreG = ROLE_GROUPS[this.role][0] + ":";
    const chosen = new Map();
    const cores = sortBy([...this.stats].filter(([r, st]) => r.startsWith(coreG) && st[0] >= this.p.coreMinPick),
      ([, st]) => -st[0] * st[1]);
    for (const [r] of cores.slice(0, MAX_CORES)) chosen.set(r, "core");
    const normals = [...this.stats].filter(([r, [pick]]) => !r.startsWith(coreG) && pick >= this.p.pickMin).map(([r]) => r);
    for (const [r, t] of this.relativeTiers(normals)) chosen.set(r, t);
    return chosen;
  }
}

export class Engine {
  /** data: the parsed data/<region>/engine.json */
  constructor(data) {
    this.data = data;
    this.p = data.params;
    this.now = Date.parse(data.now);
    this.builds = data.builds;
    this.records = data.records;
    this.rankings = data.rankings;
    this.charById = new Map(data.chars.map(c => [c.id, c]));
    this._time = new Map(this.builds.map(b => [b, Date.parse(b.at)]));
  }

  get chars() { return this.data.chars; }

  charName(tid) { return this.charById.get(tid)?.name ?? `#${tid}`; }
  charElement(tid) { return this.charById.get(tid)?.element ?? "?"; }
  discName(did) { return this.data.discs[String(did)] ?? `#${did}`; }
  teamLabel(ids) { return ids.slice(0, 3).map(i => this.charName(i)).join(" + "); }

  potentialList(tid, group) { return this.data.potentials[String(tid)]?.[group] || []; }
  potentialName(tid, ref) {
    const [g, i] = ref.split(":");
    const lst = this.potentialList(tid, g);
    return +i < lst.length ? lst[+i][0] : ref;
  }
  potentialDesc(tid, ref) {
    const [g, i] = ref.split(":");
    const lst = this.potentialList(tid, g);
    return +i < lst.length ? lst[+i][1] : "";
  }

  ageBucket(b) {
    const age = daysBetween(this.now, this._time.get(b));
    return age <= 90 ? 2 : age <= 365 ? 1 : 0;
  }
  buildWeight(b) { return (1.0 + 0.5 * Math.max(0, b.rating || 0)) * AGE_FACTOR[this.ageBucket(b)]; }

  // ------------------------------------------------------------ plans
  planTeam(ids) {
    const slots = {};
    SLOTS.forEach((s, k) => {
      const tid = ids[k];
      const c = new Consensus(this, tid, roleOf(s), ids.filter(i => i !== tid));
      slots[s] = { trekkerId: tid, consensus: c, chosen: c.choose() };
    });
    const team = {};
    for (const s of SLOTS) {
      const v = slots[s];
      team[s] = [v.trekkerId, new Map([...v.chosen].map(([r, t]) => [r, TIER_LEVEL[t]]))];
    }
    return { slots, code: encodeCode(slotsFromRefs(team)) };
  }

  sourceList(c) {
    return sortBy(c.sources.map(([b, w, shared]) => ({ id: b.id, name: b.name, weight: pyRound(w, 2), shared })),
      x => -x.weight);
  }

  planSlotsJson(plan) {
    const order = { slot: 0, core: 1, medium: 2, optional: 3 };
    return SLOTS.map(s => {
      const { trekkerId: tid, consensus: c, chosen } = plan.slots[s];
      const coreG = ROLE_GROUPS[roleOf(s)][0] + ":";
      const pots = [...chosen].map(([r, t]) => {
        const core = r.startsWith(coreG);
        return { name: this.potentialName(tid, r), ref: r, tier: core ? "slot" : t,
                 level: core ? null : TIER_LEVEL[t], pick: pyRound(c.stats.get(r)[0], 3) };
      });
      return { slot: s, id: tid, name: this.charName(tid), element: this.charElement(tid), builds: c.n,
               confidence: c.confidence, potentials: sortBy(pots, p => [order[p.tier], -p.pick]),
               sources: this.sourceList(c) };
    });
  }

  // ------------------------------------------------------------ discs and melodies
  commonDiscs(rs) {
    const sets = new Map();
    for (const r of rs) if (r.discs.length) sets.set(r.discs.join(","), (sets.get(r.discs.join(",")) || 0) + 1);
    if (!sets.size) return "";
    return mostCommon(sets, 1)[0][0].split(",").map(d => this.discName(+d)).join(", ");
  }

  commonNotes(rs) {
    const tot = new Map();
    for (const r of rs) for (const [k, v] of Object.entries(r.notes)) tot.set(k, v + (tot.get(k) || 0));
    if (!tot.size) return "";
    return mostCommon(tot, 5).map(([k, v]) => `${k} ${fmt0(v / rs.length)}`).join(", ");
  }

  communityDiscs(ids) {
    const want = new Set(ids);
    let best = null;
    for (const b of this.builds) {
      const bs = new Set(b.ids);
      if (b.main !== ids[0] || bs.size !== want.size || ![...bs].every(i => want.has(i))) continue;
      const w = this.buildWeight(b);
      if (best === null || w > best[0]) best = [w, b];
    }
    if (!best) return "";
    const main = best[1].dm.map(d => this.discName(d)).join(", ");
    const subs = best[1].ds.map(d => this.discName(d)).join(", ");
    return subs ? `main: ${main}; sub: ${subs}` : main;
  }

  rankingUses(recs) {
    const out = new Map();
    for (const r of recs) {
      if (!out.has(r.mode)) {
        const page = this.rankings.find(x => x.mode === r.mode)?.url ?? null;
        out.set(r.mode, { mode: r.mode, name: MODE_NAMES[r.mode], url: page, ranks: [] });
      }
      out.get(r.mode).ranks.push(r.rank);
    }
    for (const u of out.values()) u.ranks.sort((a, b) => a - b);
    return [...out.values()];
  }

  // ------------------------------------------------------------ teams around a trekker
  /** Teams around `tid`, best first (ss.py team_candidates). owned: Set of ids or null. */
  teamCandidates(tid, owned = null, limit = null) {
    for (const role of ["main", "support"]) {
      const score = new Map(), rk = new Map(), cm = new Map(), order = new Map();
      for (const r of this.records) {
        const ch = r.chars;
        if ((role === "main" && ch[0] === tid) || (role === "support" && ch.slice(1).includes(tid))) {
          const k = teamKey(ch);
          score.set(k, (score.get(k) || 0) + this.p.rankingWeight * rankWeight(r.rank));
          if (!rk.has(k)) rk.set(k, []);
          rk.get(k).push(r);
          if (!order.has(k)) order.set(k, ch);
        }
      }
      for (const b of this.builds) {
        const ids = b.ids, main = b.main;
        if (ids.length !== 3 || !ids.includes(main) || !ids.includes(tid)) continue;
        if ((role === "main") !== (main === tid)) continue;
        const ch = [main, ...ids.filter(i => i !== main)];
        const k = teamKey(ch);
        score.set(k, (score.get(k) || 0) + this.buildWeight(b));
        cm.set(k, (cm.get(k) || 0) + 1);
        if (!order.has(k)) order.set(k, ch);
      }
      let keys = [...score.keys()].filter(k => owned === null || order.get(k).every(i => owned.has(i)));
      if (!keys.length) continue;
      keys = sortBy(keys, k => -score.get(k));
      return keys.slice(0, limit ?? undefined).map(k => {
        const recs = rk.get(k) || [];
        const ev = [];
        if (recs.length) {
          const modes = new Map();
          for (const r of recs) modes.set(r.mode, (modes.get(r.mode) || 0) + 1);
          const best = Math.min(...recs.map(r => r.rank));
          ev.push(`top-100 ${recs.length}x (${[...modes].map(([m, n]) => `${m} ${n}`).join(", ")}; best #${best})`);
        }
        const n = cm.get(k) || 0;
        if (n) ev.push(`${n} community build${n > 1 ? "s" : ""}`);
        return { ids: order.get(k), role, records: recs, evidence: ev.join("; "), score: pyRound(score.get(k), 2) };
      });
    }
    return [];
  }

  makeEntry(tid, [ids, role, rrecs, evidence]) {
    const plan = this.planTeam(ids);
    const slots = this.planSlotsJson(plan);
    const confs = slots.map(s => s.confidence);
    const ranks = rrecs.map(r => r.rank).sort((a, b) => a - b);
    return {
      tid, name: this.charName(tid), element: this.charElement(tid), role, ids, label: this.teamLabel(ids),
      evidence, code: plan.code, slots,
      confidence: confs.includes("NONE") ? "NONE" : confs.includes("LOW") ? "LOW" : "OK",
      uses: rrecs.length, bestRank: ranks.length ? ranks[0] : null,
      discs: (rrecs.length ? this.commonDiscs(rrecs) : "") || this.communityDiscs(ids),
      melodies: rrecs.length ? this.commonNotes(rrecs) : "",
    };
  }

  withDesc(res) {
    for (const sl of res.slots || []) for (const pt of sl.potentials || []) pt.desc = this.potentialDesc(sl.id, pt.ref);
    return res;
  }

  // ------------------------------------------------------------ what the tabs ask for
  /** Trekkers tab: the best team around `tid` (or `team`, ids main first), with up to 6 alternatives. */
  character(tid, { owned = null, team = null } = {}) {
    if (owned !== null) owned = new Set([...owned, tid]);
    const cands = this.teamCandidates(tid, owned, 6);
    let chosen;
    if (team) {
      chosen = cands.find(c => teamKey(c.ids) === teamKey(team));
      if (!chosen) { // a team outside the list: build it anyway
        const rr = this.records.filter(r => teamKey(r.chars) === teamKey(team));
        chosen = { ids: team, role: team[0] === tid ? "main" : "support", records: rr,
                   evidence: rr.length ? `top-100 ${rr.length}x` : "picked by you" };
      }
    } else if (cands.length) {
      chosen = cands[0];
    } else {
      return { none: true, name: this.charName(tid), ownedFilter: owned !== null };
    }
    const entry = this.withDesc(this.makeEntry(tid, [chosen.ids, chosen.role, chosen.records, chosen.evidence]));
    entry.rankings = this.rankingUses(chosen.records);
    entry.alternatives = cands.map(c => ({ ids: c.ids, label: this.teamLabel(c.ids), role: c.role,
      evidence: c.evidence, active: teamKey(c.ids) === teamKey(chosen.ids) }));
    entry.ownedFilter = owned !== null;
    return entry;
  }

  /** Any three trekkers, main first (Custom team and meta rows). */
  team(ids) {
    const recs = this.records.filter(r => teamKey(r.chars) === teamKey(ids));
    const plan = this.planTeam(ids);
    const ranks = recs.map(r => r.rank).sort((a, b) => a - b);
    return this.withDesc({
      ids, label: this.teamLabel(ids), code: plan.code, slots: this.planSlotsJson(plan),
      uses: recs.length, bestRank: ranks.length ? ranks[0] : null, rankings: this.rankingUses(recs),
      discs: (recs.length ? this.commonDiscs(recs) : "") || this.communityDiscs(ids),
      melodies: recs.length ? this.commonNotes(recs) : "",
    });
  }

  /** Code tools: what a code contains; with `retier`, its picks re-levelled 6/5/4 by community priority. */
  decode(code, retier = false) {
    const d = decodeCode(code);
    if (!d) throw new Error("not a valid preset code");
    const team = refsFromSlots(d);
    const ids = SLOTS.map(s => team[s][0]);
    const slots = [], next = {};
    for (const s of SLOTS) {
      const [tid, refs] = team[s];
      const c = retier ? new Consensus(this, tid, roleOf(s), ids.filter(i => i !== tid)) : null;
      const rel = retier ? c.relativeTiers([...refs.keys()].filter(r => !isCoreRef(r))) : new Map();
      const lv = new Map();
      let pots = [];
      for (const [r, old] of refs) {
        const core = isCoreRef(r);
        if (retier && !core) {
          const t = rel.get(r);
          lv.set(r, t ? TIER_LEVEL[t] : TIER_LEVEL.optional);
        } else {
          lv.set(r, old);
        }
        pots.push({ name: this.potentialName(tid, r), ref: r, tier: core ? "slot" : null,
                    level: core ? null : lv.get(r), old: core ? null : old,
                    noData: Boolean(retier && !core && rel.get(r) == null) });
      }
      pots = sortBy(pots, p => [p.tier !== "slot", -(p.level || 0)]);
      next[s] = [tid, lv];
      slots.push({ slot: s, id: tid, name: this.charName(tid), element: this.charElement(tid),
                   builds: c ? c.n : null, confidence: c ? c.confidence : null, potentials: pots,
                   sources: c ? this.sourceList(c) : [] });
    }
    return this.withDesc({ ids, label: this.teamLabel(ids), slots,
                           code: retier ? encodeCode(slotsFromRefs(next)) : code.trim() });
  }

  /** Potentials a trekker can take in a role (the "+ Add potential" list). */
  potentials(tid, role) {
    const out = [];
    for (const g of ROLE_GROUPS[role]) {
      this.potentialList(tid, g).forEach(([name, desc], i) => out.push({
        ref: `${g}:${i}`, name, desc, kind: g.endsWith("Core") ? "core" : g === "common" ? "common" : "normal" }));
    }
    return out;
  }

  /** Code for an edited result: {slots: [{id, potentials: [{ref, level}]}] x3}. Throws on a rule break. */
  encode(body) {
    const team = {};
    SLOTS.forEach((s, k) => {
      const sl = body.slots[k];
      const refs = new Map();
      for (const pt of sl.potentials || []) {
        const g = pt.ref.split(":")[0];
        if (!ROLE_GROUPS[roleOf(s)].includes(g)) throw new Error(`${pt.ref} is not a ${roleOf(s)} potential`);
        refs.set(pt.ref, g.endsWith("Core") ? 1 : Math.max(1, Math.min(MAX_LEVEL, Math.trunc(pt.level || 1))));
      }
      if ([...refs.keys()].filter(isCoreRef).length > MAX_CORES) {
        throw new Error(`at most ${MAX_CORES} core potentials per trekker`);
      }
      team[s] = [Math.trunc(sl.id), refs];
    });
    return { code: encodeCode(slotsFromRefs(team)) };
  }

  // ------------------------------------------------------------ event meta
  aggregateTeams(recs) {
    const missions = [...new Set(recs.map(r => r.mission))];
    const groups = new Map();
    for (const r of recs) {
      const k = teamKey(r.chars);
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(r);
    }
    const out = [];
    for (const [key, rs] of groups) {
      const ranks = rs.map(r => r.rank);
      const used = new Set(rs.map(r => r.mission));
      out.push({ key, ids: [rs[0].chars[0], ...rs[0].chars.slice(1)], count: rs.length, best: Math.min(...ranks),
                 median: median(ranks), records: rs, score: pyRound(ranks.reduce((a, x) => a + rankWeight(x), 0), 2),
                 missions: missions.filter(m => used.has(m)) });
    }
    return sortBy(out, t => [-t.score, t.best]);
  }

  /** The Event meta tab for `mode`: the latest saved ranking, one table across its missions. */
  meta(mode) {
    const snap = this.rankings.findIndex(r => r.mode === mode && r.current);
    if (snap < 0) return { info: null, missions: [] };
    const recs = this.records.filter(r => r.snap === snap);
    const { key, current, ...info } = this.rankings[snap]; // eslint-disable-line no-unused-vars
    if (!recs.length) return { info, missions: [] };
    const seen = new Map();
    for (const r of recs) {
      const k = JSON.stringify([r.mission, r.weak]);
      if (!seen.has(k)) seen.set(k, [r.mission, r.weak]);
    }
    const missionPairs = [...seen.values()];
    const title = missionPairs.map(([m, w]) => m + (w.length ? ` (weak: ${w.join(", ")})` : "")).join(" · ");
    const missions = missionPairs.map(([m]) => m);
    const teams = this.aggregateTeams(recs);
    const kept = teams.filter(t => t.count >= this.p.metaMinUses);
    return { info, missions: [{
      title, missions, hidden: teams.length - kept.length, minUses: this.p.metaMinUses,
      teams: kept.slice(0, 15).map(t => ({
        ids: t.ids, label: this.teamLabel(t.ids), names: t.ids.map(i => this.charName(i)), count: t.count,
        best: t.best, median: t.median, score: t.score, missions: t.missions.map(m => missions.indexOf(m) + 1),
      })),
    }] };
  }
}

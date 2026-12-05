export const clone = o => JSON.parse(JSON.stringify(o));

export const ROLE = { main: "Main", support1: "Support", support2: "Support" };
export const TIER_BY_LEVEL = { 6: "core", 5: "medium", 4: "optional" };
export const NEXT_LEVEL = { 6: 5, 5: 4, 4: 6 };
export const MODES = [{ id: "blitz", label: "Boss Blitz" }, { id: "drill", label: "Joint Drill" }];

// Changelog entries of this kind are counted but not shown (nothing visible changed).
export const QUIET_CHANGE = "inputs changed, build same";
export const kindClass = k => (k.startsWith("team") ? "team" : k.startsWith("build") ? "build" : "");

// Trekker ids whose team or build changed in the last `days` days (the UPD markers).
export function recentIds(changelog, days = 7) {
  const since = Date.now() - days * 864e5;
  return new Set(changelog.filter(c => Date.parse(c.at) >= since && c.kind !== QUIET_CHANGE).map(c => c.tid));
}

// A date as "Sun 6 Dec 2026" in the reader's own locale and time zone.
export const day = iso => (iso ? new Date(iso).toLocaleDateString(undefined,
  { weekday: "short", day: "numeric", month: "short", year: "numeric" }) : "");

// Up to `n` ranks as "#1, #4, #12 +5 more".
export const rankList = (ranks, n = 6) =>
  ranks.slice(0, n).map(r => `#${r}`).join(", ") + (ranks.length > n ? ` +${ranks.length - n} more` : "");

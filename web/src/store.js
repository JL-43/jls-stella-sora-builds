// The app's shared state and every action. Components read `store` and call the actions below.
// The work happens in the browser (engine/), on the weekly data files loaded once by api.js.
import { reactive, watch, markRaw } from "vue";
import { loadEngine, loadStatusFile } from "./api.js";
import { clone, NEXT_LEVEL, TIER_BY_LEVEL } from "./util.js";

const saved = (key, fallback) => {
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
};

export const store = reactive({
  tab: "chars", // chars | meta | custom | tools
  mode: "blitz", // event meta: blitz | drill
  chars: [], // [{id, name, element, head, art}] (head/art: picture URLs or null)
  charsError: "",
  owned: new Set(saved("owned", [])), // "My box"
  useBox: localStorage.getItem("useBox") === "1",
  editBox: false,
  changelog: [],
  refreshedAt: null, // when the data was fetched from StellaBase (the weekly run)
  nextUpdate: null,
  activeChip: null, // highlighted trekker in the grid
  activeMetaRow: null, // highlighted meta team ("id,id,id")
  // What the right-hand panel shows. kind: empty | loading | error | message | result | updates
  right: { kind: "empty" },
  potCache: {}, // "id:role" -> potentials that can be added
  meta: {}, // mode -> the Event meta tab's tables (worked out once per visit)
  metaError: "",
  toast: { msg: "", show: false },
});

// Same localStorage keys as the pre-Vue page, so existing boxes carry over.
watch(() => [...store.owned], ids => localStorage.setItem("owned", JSON.stringify(ids)));
watch(() => store.useBox, on => localStorage.setItem("useBox", on ? "1" : "0"));

// The engine and its data: loaded once, kept out of Vue's reactivity (it's big and never changes).
let enginePromise = null;
export const engine = () => (enginePromise ||= loadEngine().then(e => markRaw(e)));

/** Picture URL for a trekker: kind "head" (round icon) or "art" (card art). */
export const picture = (id, kind = "head") => store.chars.find(c => c.id === id)?.[kind] || null;

// ---------------------------------------------------------------- small helpers
let toastTimer;
export function toast(msg) {
  store.toast.msg = msg;
  store.toast.show = true;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (store.toast.show = false), 1300);
}

let rightSeq = 0; // only the latest request may fill the right panel
async function fillRight(loadingMsg, request, onResult) {
  const mine = ++rightSeq;
  store.right = { kind: "loading", msg: loadingMsg };
  try {
    const r = await request();
    if (mine === rightSeq) onResult(r);
  } catch (e) {
    if (mine === rightSeq) store.right = { kind: "error", msg: e.message || String(e) };
  }
}

let rev = 0; // bumps on every fresh result, so per-slot UI state (the add-potential picker) resets
function showResult(r, opts = {}) {
  store.right = { kind: "result", result: clone(r), orig: clone(r), opts, edited: false, rev: ++rev };
}

// ---------------------------------------------------------------- loading data
let charsLoading = null;
export function loadChars() {
  if (store.chars.length) return Promise.resolve();
  return (charsLoading ||= engine()
    .then(e => { store.chars = e.chars; store.charsError = ""; })
    .catch(e => { store.charsError = e.message; enginePromise = null; })
    .finally(() => { charsLoading = null; }));
}

export async function loadStatus() {
  try {
    const st = await loadStatusFile();
    store.changelog = st.changelog || [];
    store.refreshedAt = st.refreshedAt;
    store.nextUpdate = st.nextUpdate;
  } catch { /* the date line and UPD markers are optional */ }
}

/** Work out the Event meta for `mode` (once). */
export async function loadMeta(mode) {
  if (store.meta[mode]) return;
  try {
    store.meta[mode] = (await engine()).meta(mode);
    store.metaError = "";
  } catch (e) {
    store.metaError = e.message;
  }
}

// ---------------------------------------------------------------- builds
/** Best team around a trekker, or (with `team`, [main, support, support]) that specific team. */
export function openTrekker(id, { team = null, opts = null } = {}) {
  store.tab = "chars";
  store.activeChip = id;
  const name = store.chars.find(c => c.id === id)?.name || "";
  const owned = store.useBox ? new Set(store.owned) : null;
  return fillRight(team ? "Building that team…" : `Finding the best team around ${name}…`,
    async () => (await engine()).character(id, { owned, team }),
    r => {
      if (!r.none) return showResult(r, opts || { heading: `Built around ${name}` });
      store.right = r.ownedFilter
        ? { kind: "message", msg: `No known team for ${r.name} uses only trekkers in your box.`,
            small: 'Add more trekkers to your box, or turn off "Use my box".' }
        : { kind: "message", msg: `${r.name}: no ranking or community data yet.` };
    });
}

/** Any three trekkers, main first. */
export function buildTeam(ids, opts = {}) {
  return fillRight("Working out potential priorities…", async () => (await engine()).team(ids.map(Number)),
    r => showResult(r, opts));
}

/** Decode a preset share code; `retier` also re-levels its picks to 6/5/4. */
export function runCode(code, retier) {
  return fillRight(retier ? "Re-levelling picks…" : "Decoding…",
    async () => (await engine()).decode(code, retier),
    r => showResult(r, { heading: retier ? "Retiered preset (struck-through number = old level)" : "Decoded preset" }));
}

/** The weekly changelog (what the last runs changed). */
export function showChanges() {
  store.right = { kind: "updates" };
}

// ---------------------------------------------------------------- editing the shown result
const result = () => store.right.result;

export function cycleLevel(si, pi) {
  const p = result().slots[si].potentials[pi];
  if (p.tier === "slot") return toast("Core picks are on/off: × removes it");
  p.level = NEXT_LEVEL[p.level] ?? 6;
  p.tier = TIER_BY_LEVEL[p.level];
  return recode();
}

export function removePotential(si, pi) {
  result().slots[si].potentials.splice(pi, 1);
  return recode();
}

/** Potentials the trekker in `slot` can take in its role (cached). */
export async function potentialOptions(slot) {
  const role = slot.slot === "main" ? "main" : "support";
  const key = `${slot.id}:${role}`;
  store.potCache[key] ||= (await engine()).potentials(slot.id, role);
  return store.potCache[key];
}

/** Add potential `p` (from potentialOptions) to slot `si`. -> false if refused. */
export function addPotential(si, p) {
  const s = result().slots[si];
  const isCore = p.kind === "core";
  if (isCore && s.potentials.filter(x => x.tier === "slot").length >= 2) {
    toast("Max 2 core picks: remove one first");
    return false;
  }
  s.potentials.push({ ref: p.ref, name: p.name, desc: p.desc, tier: isCore ? "slot" : "optional",
                      level: isCore ? null : 4, pick: null });
  recode();
  return true;
}

async function recode() {
  const R = store.right;
  const body = { slots: R.result.slots.map(s => ({ id: s.id, potentials: s.potentials.map(p => ({ ref: p.ref, level: p.level })) })) };
  try {
    const { code } = (await engine()).encode(body);
    if (store.right !== R) return; // another result replaced this one meanwhile
    R.edited = JSON.stringify(R.result.slots) !== JSON.stringify(R.orig.slots);
    R.result.code = R.edited ? code : R.orig.code;
  } catch (e) {
    toast(e.message);
  }
}

export function resetEdits() {
  const R = store.right;
  R.result = clone(R.orig);
  R.edited = false;
  R.rev = ++rev;
}

// The in-game preset share code: a port of ss.py's encode_code / decode_code (which follow StellaBase's own
// encoder). 27 bytes, base64: 3 x u32 trekker ids, then per slot 4 x 1-bit core, 9 x 3-bit normal and
// 3 x 3-bit common levels (0-6).

export const SLOTS = ["main", "support1", "support2"];
export const ROLE_GROUPS = {
  main: ["mainCore", "mainNormal", "common"],
  support: ["supportCore", "supportNormal", "common"],
};
export const N_CORE = 4, N_NORMAL = 9, N_COMMON = 3;
export const CODE_BYTES = 27;
export const MAX_LEVEL = 6;
export const MAX_CORES = 2;

export const roleOf = slot => (slot === "main" ? "main" : "support");
export const isCoreRef = ref => ref.split(":")[0].endsWith("Core");

const B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=";

/** slots[slot] = {trekkerId, core: [bool]x4, normal: [int]x9, common: [int]x3} -> code */
export function encodeCode(slots) {
  const buf = new Uint8Array(CODE_BYTES);
  let pos = 0;
  const put = (value, bits) => {
    for (let i = bits - 1; i >= 0; i--) {
      if (Math.floor(value / 2 ** i) % 2) buf[pos >> 3] |= 1 << (7 - (pos & 7));
      pos++;
    }
  };
  const lvl = v => (!v || v < 0 ? 0 : Math.min(Math.trunc(v), MAX_LEVEL));
  for (const s of SLOTS) put(Math.max(0, Math.trunc(slots[s].trekkerId)), 32);
  for (const s of SLOTS) {
    const p = slots[s];
    for (let i = 0; i < N_CORE; i++) put(p.core[i] ? 1 : 0, 1);
    for (let i = 0; i < N_NORMAL; i++) put(lvl(p.normal[i]), 3);
    for (let i = 0; i < N_COMMON; i++) put(lvl(p.common[i]), 3);
  }
  return btoa(String.fromCharCode(...buf));
}

/** code -> slots (as encodeCode takes them), or null if it isn't a preset code. */
export function decodeCode(code) {
  let s = code.split(/\s+/).join("").replaceAll("-", "+").replaceAll("_", "/");
  if (!s || [...s].some(c => !B64.includes(c))) return null;
  s = s.padEnd(Math.ceil(s.length / 4) * 4, "=");
  let raw;
  try {
    raw = Uint8Array.from(atob(s), c => c.charCodeAt(0));
  } catch {
    return null;
  }
  if (raw.length < CODE_BYTES) return null;
  let pos = 0;
  const get = bits => {
    let v = 0;
    for (let i = 0; i < bits; i++) {
      v = v * 2 + ((raw[pos >> 3] >> (7 - (pos & 7))) & 1);
      pos++;
    }
    return v;
  };
  const ids = SLOTS.map(() => get(32));
  const out = {};
  SLOTS.forEach((s, k) => {
    out[s] = {
      trekkerId: ids[k],
      core: Array.from({ length: N_CORE }, () => get(1) === 1),
      normal: Array.from({ length: N_NORMAL }, () => Math.min(get(3), MAX_LEVEL)),
      common: Array.from({ length: N_COMMON }, () => Math.min(get(3), MAX_LEVEL)),
    };
  });
  if (!SLOTS.some(s => out[s].trekkerId)) return null;
  return out;
}

/** team[slot] = [trekkerId, Map(ref -> level)] -> slots. A listed potential is at least level 1. */
export function slotsFromRefs(team) {
  const out = {};
  for (const s of SLOTS) {
    const [tid, refs] = team[s];
    const [coreG, normalG, commonG] = ROLE_GROUPS[roleOf(s)];
    const levels = (group, n) =>
      Array.from({ length: n }, (_, i) => (refs.has(`${group}:${i}`) ? Math.max(1, refs.get(`${group}:${i}`)) : 0));
    out[s] = {
      trekkerId: tid,
      core: levels(coreG, N_CORE).map(v => v > 0),
      normal: levels(normalG, N_NORMAL),
      common: levels(commonG, N_COMMON),
    };
  }
  return out;
}

/** Inverse of slotsFromRefs: slot -> [trekkerId, Map(ref -> level)]; core refs get level 1. */
export function refsFromSlots(decoded) {
  const team = {};
  for (const s of SLOTS) {
    const p = decoded[s];
    const [coreG, normalG, commonG] = ROLE_GROUPS[roleOf(s)];
    const refs = new Map();
    p.core.forEach((on, i) => { if (on) refs.set(`${coreG}:${i}`, 1); });
    p.normal.forEach((v, i) => { if (v) refs.set(`${normalG}:${i}`, v); });
    p.common.forEach((v, i) => { if (v) refs.set(`${commonG}:${i}`, v); });
    team[s] = [p.trekkerId, refs];
  }
  return team;
}

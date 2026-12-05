// Small helpers that behave exactly like the Python built-ins the reference engine (ss.py) uses, so the
// browser gets the same numbers and the same order. web/tests/parity.test.js checks the whole port.

/** Python's round(x, n): rounds the exact binary value; only a true half goes to the even neighbour.
 * (x * 10**n can land on .5 when x isn't a half, e.g. 0.8875 is really 0.88749999..., so look at x's digits.) */
export function pyRound(x, n = 0) {
  if (!Number.isFinite(x)) return x;
  const digits = Math.abs(x).toFixed(Math.min(100, n + 30)); // exact enough to tell a true half
  const [ip, fp = ""] = digits.split(".");
  if (/^50*$/.test(fp.slice(n))) {
    const last = n ? fp[n - 1] : ip[ip.length - 1];
    if (+last % 2 === 0) return Math.sign(x) * Number(n ? `${ip}.${fp.slice(0, n)}` : ip); // keep the even digit
  }
  return Math.sign(x) * Number(Math.abs(x).toFixed(n)); // toFixed is exact, and rounds a half away from zero
}

/** Python's f"{x:.0f}" (round half to even). */
export const fmt0 = x => String(pyRound(x, 0));

/** Stable sort by a key (a number, or an array of numbers/booleans compared in order), ascending. */
export function sortBy(arr, key) {
  const cmp = (a, b) => {
    if (Array.isArray(a)) {
      for (let i = 0; i < a.length; i++) {
        const c = cmp(a[i], b[i]);
        if (c) return c;
      }
      return 0;
    }
    return a < b ? -1 : a > b ? 1 : 0;
  };
  return arr
    .map((v, i) => [key(v), i, v])
    .sort((x, y) => cmp(x[0], y[0]) || x[1] - y[1])
    .map(x => x[2]);
}

/** Python's statistics.median for numbers. */
export function median(xs) {
  const s = [...xs].sort((a, b) => a - b);
  const n = s.length;
  return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
}

/** Python's timedelta.days between two epoch-millisecond times (floored, as Python does). */
export const daysBetween = (laterMs, earlierMs) => Math.floor((laterMs - earlierMs) / 864e5);

/** Python's Counter.most_common(): highest count first, ties in first-seen order. */
export const mostCommon = (counts, n = Infinity) =>
  sortBy([...counts.entries()], ([, c]) => -c).slice(0, n);

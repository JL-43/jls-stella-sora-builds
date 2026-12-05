// The browser engine must give exactly the Python engine's answers.
//   python3 tests/make_parity_fixtures.py   (records Python's answers into web/tests/fixtures/)
//   node --test web/tests                   (replays them through web/src/engine/)
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { Engine } from "../src/engine/engine.js";
import { decodeCode } from "../src/engine/codec.js";

const dir = new URL("./fixtures/", import.meta.url);
if (!existsSync(new URL("expected.json", dir))) {
  throw new Error("no fixtures: run `python3 tests/make_parity_fixtures.py` first");
}
const engine = new Engine(JSON.parse(readFileSync(new URL("engine.json", dir), "utf8")));
const cases = JSON.parse(readFileSync(new URL("expected.json", dir), "utf8"));
const plain = x => JSON.parse(JSON.stringify(x));

// Compare everything; on a mismatch, say where.
function same(actual, expected, where) {
  try {
    assert.deepStrictEqual(plain(actual), expected);
  } catch (e) {
    e.message = `${where}\n${e.message}`;
    throw e;
  }
}

test("Trekkers tab: best team and every alternative", () => {
  for (const c of cases.character) same(engine.character(c.tid, { team: c.team }), c.out, `character ${c.tid} ${c.team}`);
});

test("My box: teams only from owned trekkers", () => {
  for (const c of cases.owned) same(engine.character(c.tid, { owned: new Set(c.owned) }), c.out, `owned ${c.tid}`);
});

test("Custom team and meta rows", () => {
  for (const c of cases.team) same(engine.team(c.ids), c.out, `team ${c.ids}`);
});

test("Event meta tables", () => {
  for (const c of cases.meta) same(engine.meta(c.mode), c.out, `meta ${c.mode}`);
});

test("Decode and retier", () => {
  for (const c of cases.decode) {
    if (c.out === null || c.out === "valid") {
      assert.equal(decodeCode(c.code) === null ? null : "valid", c.out, `decode validity ${JSON.stringify(c.code)}`);
    } else {
      same(engine.decode(c.code, false), c.out, `decode ${c.code}`);
    }
  }
  for (const c of cases.retier) same(engine.decode(c.code, true), c.out, `retier ${c.code}`);
});

test("Potential lists and encoding edits", () => {
  for (const c of cases.potentials) same(engine.potentials(c.tid, c.role), c.out, `potentials ${c.tid} ${c.role}`);
  for (const c of cases.encode) {
    let out;
    try { out = engine.encode(c.body); } catch (e) { out = { error: e.message }; }
    same(out, c.out, "encode");
  }
});

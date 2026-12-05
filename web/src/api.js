// The site's data: two static files that `ss.py export` writes and the weekly GitHub Actions run publishes.
// Nothing here talks to StellaBase; paths are relative so the site works under any folder (GitHub Pages).
import { Engine } from "./engine/engine.js";

const REGION = "en";

async function getJson(path) {
  const r = await fetch(path, { cache: "no-cache" }); // revalidate: the files change once a week
  if (!r.ok) {
    throw new Error(r.status === 404
      ? `${path} is missing. Run \`python3 ss.py export\` (see the README).`
      : `${path}: ${r.status} ${r.statusText}`);
  }
  return r.json();
}

/** -> Engine over data/<region>/engine.json */
export const loadEngine = async () => new Engine(await getJson(`data/${REGION}/engine.json`));

/** -> {refreshedAt, nextUpdate, schedule, changelog, builds, rankings} */
export const loadStatusFile = () => getJson(`data/${REGION}/status.json`);

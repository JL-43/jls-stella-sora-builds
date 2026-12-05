# JL's Stella Sora Builds

**Site: https://jl-43.github.io/jls-stella-sora-builds/**

Finds strong teams from the Boss Blitz and Joint Drill top 100, works out potential priorities from
community builds, and gives you a preset share code to paste into the game's preset Import.

Made by [JL-43](https://github.com/JL-43). Fan-made, not affiliated with the game's developers or publishers. Data comes from
[StellaBase](https://stella.ennead.cc); trekker pictures from StellaBase and the
[Stella Sora wiki](https://stellasora.miraheze.org).

## Using the site

- **Trekkers**: click a trekker to get the best team built around them, with a code.
  - **Other teams** lists up to 6 alternatives (best first). Click one to switch.
  - **My box**: press *Edit box*, click the trekkers you own, then tick *Only build teams from trekkers I own*.
    Your box is saved in your browser.
  - **UPD** marks trekkers whose team or build changed in the last 7 days.
- **Event meta**: the teams top-100 players use most in the current Boss Blitz or Joint Drill, across all the
  event's missions. Each use counts more the higher the player ranked. Teams only one top-100 player used are
  hidden (they still appear in that trekker's *Other teams*). A **Past season** note says when StellaBase's
  ranking is from an earlier event.
- **Custom team**: pick any 3 trekkers (main first).
- **Code tools**: paste a code. *Retier* keeps a top-100 player's potential picks but resets the levels to
  6/5/4, instead of everything at max. *Decode* shows what's in a code.
- **Every result** shows:
  - the main trekker's art and the code;
  - the top-100 uses, with a link to the StellaBase ranking;
  - for each trekker, **Based on N community builds**: the StellaBase builds behind its picks, with links.
- **Editing a result**: click a potential to cycle its level 6, 5, 4. × removes it and *+ Add potential* adds one.
  The code updates as you go, and *Reset* undoes your edits. Hover a potential to see what it does.

## How priorities are chosen

For each trekker in their role (main or support), the tool collects StellaBase community builds where they
play that role. Each build is weighted:
- by its rating;
- by recency: ×2 if updated in the last 90 days, ×0.5 if over a year old;
- by shared teammates: +50% per teammate in common with your team.

- **Core potentials** (on/off in the code): the 2 picked most often, if at least 30% of builds take them.
- **Other potentials**: those picked by at least 35% of builds. They're ranked by pick rate × the community's
  core/medium/optional tag: the top third get **Lv 6**, the middle third **Lv 5** and the rest **Lv 4**.

Confidence: **OK** means 3 or more builds, **LOW** 1–2 builds, **NONE** no builds (usually a brand-new trekker:
import a top-100 preset in game instead).

Teams around a trekker are ranked by top-100 use (weighted by rank, counted double) plus community builds.

## Updates: once a week, on Sunday

To go easy on StellaBase, the site never calls it. A GitHub Actions job
([.github/workflows/site.yml](.github/workflows/site.yml)) runs **every Sunday at 00:23 UTC**. It:
1. fetches what changed: 2 rankings and the community build list, plus details only for new or edited builds,
   usually a handful of requests;
2. commits the new data to this repo;
3. rebuilds and publishes the site.

The page then works entirely in your browser from that week's data. Results are computed as of the update
time, so they don't drift during the week. Pushes to `main` rebuild the site from the committed data,
without calling StellaBase.

Rankings are saved every week (without player names) in `data/snapshots/`. StellaBase only shows the
current event, so the saved copies let past events keep counting toward team picks.

## Running it locally

Needs Python 3.10+ for the data tools and Node.js for the UI (the version is in [.node-version](.node-version)).

```sh
./start.sh            # builds the UI if needed, then opens http://127.0.0.1:8765
```

Local runs use the data committed to the repo; they make **no requests** to StellaBase. To fetch new data
yourself (please not more than about once a week):

```sh
python3 ss.py refresh  # the only command that goes online, apart from `images`
```

### Command line

```sh
python3 ss.py meta [--mode blitz|drill] [-v]        # top teams across the event's missions, weighted by rank
python3 ss.py build 1.1                             # code for meta team 1.1
python3 ss.py build "Nazuna,Leafia,Gerie"           # or any team, main first
python3 ss.py auto [--mode drill]                   # code for the top meta team
python3 ss.py retier <code>                         # re-level a top-100 preset to 6/5/4
python3 ss.py decode <code>
python3 ss.py build "..." --json > my.json          # edit picks by hand, then:
python3 ss.py encode my.json
python3 ss.py refresh [--full]                      # fetch what changed; writes roster.md + roster.json
python3 ss.py images                                # download missing trekker pictures to data/images/
python3 ss.py export                                # write the site's data files into web/public/
```

## Working on the code

| Path | What it is |
|---|---|
| `ss.py` | data pipeline and CLI (Python stdlib only), and the **reference engine** |
| `web/src/engine/` | the same engine in JavaScript, run in the browser |
| `web/src/` | the Vue 3 + Vite UI. `store.js` holds the state and every action; components only render |
| `data/` | ranking snapshots (can't be re-downloaded), refresh state, trekker pictures |
| `.cache/` | saved StellaBase responses (community build details, trekker data) |
| `tests/` | Python tests; `make_parity_fixtures.py` records Python's answers for the JS parity test |

The JavaScript engine is a straight port of `ss.py`. Change the rules in `ss.py` first, mirror them in
`web/src/engine/engine.js`, and bump `ALGO_VERSION` in `ss.py`. CI then checks that the two still agree.

```sh
cd web && npm ci && cd ..                            # once
python3 ss.py export                                 # data for the dev server
npm --prefix web run dev                             # hot-reload UI on http://localhost:5173

python3 -m unittest discover -s tests                # Python tests, offline
python3 tests/make_parity_fixtures.py && node --test web/tests/   # browser engine == Python engine
python3 tests/study_team_stability.py                # does "same team => same build" hold? (history replay)
```

## Caveats

- The share-code format is StellaBase's reverse-engineered one, not an official spec. Import a code in game
  to confirm it works before relying on it.
- The first trekker in a ranking team is assumed to be the main.
- The tool only knows what StellaBase publishes. When StellaBase hasn't updated a ranking for the current
  event, the Event meta tab says so.

## License

Code: [MIT](LICENSE). Game names and pictures belong to their owners.

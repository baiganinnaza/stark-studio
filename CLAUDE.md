# CLAUDE.md

Stark: AR assembly instructions. An engineer loads a CAD assembly (STEP) into **Stark Studio**, gets
step-by-step assembly instructions, edits them, and exports a `.stark` package. **Stark Player**
(Unity, XREAL glasses) shows it as a 3D model on the workbench. Only Studio exists so far.

Make commits before a new function, deep changes in algorithm and structure.

```
studio/   Stark Studio: Python package `stark_studio` (OpenCascade + FastAPI + three.js editor)
spec/     stark-format-v1.md: the .stark format, the contract between Studio and Player
player/   rokid/: Android app for Rokid Glasses (Java, GLES2, only dep zxing core); Unity/XREAL placeholder
samples/  gearbox_module.step / .stark test assembly; fetch_open_samples.sh pulls 3rd-party STEPs into samples/open/ (gitignored)
```

## Commands

All run from `studio/`. A venv already exists at `studio/.venv`.

```bash
.venv/bin/pip install -e ".[dev]"          # install (Python 3.11+)
.venv/bin/pytest -q                        # all tests (~70 s, 43 tests; editor UI tests need a browser, see below)
.venv/bin/pytest -q -k nuts                # single test
.venv/bin/stark-studio serve               # editor at http://127.0.0.1:8040
.venv/bin/stark-studio process X.step -o out.stark [--up Y] [--llm]
.venv/bin/stark-studio sample gearbox.step # regenerate the test assembly
.venv/bin/stark-studio glasses devices|send <id|x.stark>   # Rokid Glasses over USB (adb)
../player/rokid/build.sh                   # Rokid APK: JVM tests + dist/stark-rokid-<ver>.apk
```

## Rokid Glasses (`device.py`, `player/rokid/`)

The firmware (YodaOS-Sprite, Android 12, user build) blocks `am`, `pm`, `cmd`, `dumpsys`, `input`
and `adb install` ("not allow package install!") over adb; only file ops and `monkey` work. So the
transfer is file-based: push `files/inbox/<name>.stark` and then `inbox/current.json` {file, sha256}
(each via `.part` + `mv`); the open app polls the signal and answers in `files/status.json`
(`loadedSha` / `error`). The APK is installed once via Rokid's phone app. Don't add commands that
need `am`/`pm`. The app is plain Java (`android.builtInKotlin=false`); `core/` stays free of Android
UI classes so it runs in JVM tests against `samples/gearbox_module.stark`.
Two 3D modes (menu «Модель»): head-locked (as in 0.2.2) and anchored to a printed A4 sheet with a QR
marker (`player/rokid/marker/stark-a4.pdf`, text `STARK:A4:<qr mm>:<anchor mm>`): `ArTracker` (Camera2)
→ `core/Marker` (zxing; full-frame acquisition, then tracking by rectifying the code region) →
`core/MarkerPose` (pose from 4 points, filter). Marker frame: mm, origin at QR center, X right, Y down
the sheet, Z into the table. `MarkerTest` renders synthetic camera frames and checks the recovered pose.
Wi‑Fi (since 0.3.0, `studio/stark_studio/link.py`, `spec/stark-link-v1.md`): a separate LAN server on
:8041 serves only the package sent with «На очки», guarded by a token from a QR code; the editor stays
on 127.0.0.1. The glasses read the QR with their camera (`ArTracker.qrListener` → `core/StudioLink.parse`)
or get `inbox/link.json` when a package is sent over USB while the link is on. `WifiLink` polls every
3 s and drops a downloaded package into `inbox/` + `current.json`, so loading is the same path as USB.

Docker: `docker compose up --build` from the repo root (workspace mounted at `./workspace`).

Secrets: real keys live only in the git-ignored `.env` at the repo root (template: `.env.example`; `./run-openrouter.sh` creates it). `stark_studio.cli.load_dotenv` reads it at startup. `.claude/settings.json` denies reading `.env*` and dumping env vars: never print, log or echo a key.

Env: `STARK_WORKSPACE` (projects dir, default `~/.stark-studio/projects`), `ANTHROPIC_API_KEY`
or `OPENROUTER_API_KEY` (LLM hints; templates are used without a key), `STARK_LLM_PROVIDER`
(`anthropic` | `openrouter`, default: by which key is set, Anthropic first), `STARK_LLM_MODEL`
(default `claude-opus-5-6` / `anthropic/claude-opus-5.6` on OpenRouter). OpenRouter is called via
stdlib `urllib` (OpenAI-compatible chat completions), no extra dependency.

There is no linter/formatter config; match the surrounding style.

## Pipeline (`project.run_pipeline`)

```
cad_import.read_step      STEP -> CadAssembly (XCAF tree, names, colors, transforms; identical parts share a shape_key)
geometry.normalize        -> Z up, mm, XY centered, sitting on z=0 (--up Y rotates first)
geometry.part_geoms       world-space meshes per part for collision
classify.classify         tags: "fastener" by name regex (ru/en/DIN/ISO/M6) or small elongated shape; shafts/rods never fasteners
planner.plan              assembly-by-disassembly: FCL collisions + physics.py equilibrium -> PlanResult.removals
steps.build_steps         reverse removals -> steps.json steps; fasteners attach to the part they hold
instruct.annotate         tool, checks (hold / from below / turn / loose), key access -> review
geometry.simplify_shapes  decimate to TRI_BUDGET (200k), fasteners harder
package.build_glb         one glTF node per part, node name = partId
hints.generate_hints      <=80-char hints ru/kk/en; LLM (Anthropic or OpenRouter) or templates
```

`server.py` (FastAPI, `/api/projects/...`) and `cli.py` are thin wrappers over `project.py`.
Projects are stored as `<workspace>/<id>/{source.step, model.glb, project.json}`; `project.json` is
written atomically via a `.tmp` file. `replan` discards the engineer's step edits.

### Planner rules (planner.py), the core and most-tuned logic

Overview, limits and measurements: `studio/docs/planner-1.0.md`. After any planner change run
`tools/verify_plan.py` (replays the finished steps independently: blocked / floating / early) and
`tools/eval_plans.py --diff` on real STEPs, not only pytest.

- Loop: find parts removable in a straight line without collision, pick by rules, remove, repeat.
  Directions: fastener symmetry axis first, then ±X/±Y/+Z, the part's own local axes, and **−Z last**
  (down through the table is allowed only for fasteners, e.g. nuts, or as a fallback).
- Priority: fasteners first (nuts before bolts, since threads aren't modeled), parts whose removal
  keeps the rest connected in the contact graph (nothing "floats"), enclosing parts (housings)
  after their contents, then top-most and small parts.
- Pairs that already overlap in the CAD model are recorded as `interferences`, ignored for collision,
  and the step gets `review` set. When nothing leaves in a straight line: one-turn path (`bent_path`), then
  down, then a whole unit (`free_group`), and only then a forced removal with `review: "не вынимается по прямой"`.
- A part tied by a still-installed screw is demoted (`bolted`): threads aren't modeled, geometry would allow it.
- `physics.Physics.unsupported(parts)` = parts that fall if not held (LP over contact forces). `loose` parts fall
  even in the finished product: a note about the CAD model, never a reason to reorder.
- `place_fasteners` runs last: fastener right after the last part it holds, nut after its bolt, hidden screw preloaded.
- `per_part_dir` is the first leg of the extraction; `per_part_path` (two waypoints) exists only for one-turn paths.
- Collision tolerance `tol=0.15` mm (meshes are shrunk); sample parts have 0.2 mm hole clearance.
- Scaling: 408 distinct parts ≈ 10 s (was 51 s), FCL dominates. Older measurements, bottlenecks and
  ranked speed-up options: `studio/docs/planner-performance.md`; benchmark: `studio/tools/bench_planner.py`.

## Coordinate systems (easy to get wrong)

- Internally (planner, geometry): **mm, Z up**.
- `.stark` / glTF: **meters, Y up**. Conversion is `geometry.Z_UP_TO_Y_UP` (x, y, z) -> (x, z, −y),
  plus ×0.001 (`package.TO_GLTF`, `steps.R_GLTF`).
- Insert paths are offsets from the final position in glTF scene coordinates; the last point is
  always `[0, 0, 0]`; paths may have a turn (3+ points). Short ones are stretched to `planner.MIN_SHOW_MM = 40`
  only while the part hits nothing, so the animation is visible.

## The .stark format is a contract

`spec/stark-format-v1.md` is the source of truth for the Player. When changing `package.py` or
`steps.py` output, update the spec too; a breaking change means a new `formatVersion`. Invariants
enforced by `package.validate` before export: every part has a glTF node and appears in exactly one
step (in `parts` or `fasteners[].partIds`), and every step has a `ru` hint. `hintKey` is stable and
independent of step id/order so hints survive reordering.

## Editor

`studio/stark_studio/editor/`: plain ES modules in `js/`, no build step, no npm. three.js and addons are
vendored under `editor/vendor/` (served locally on purpose; don't switch to a CDN); fonts and the Lucide
sprite (`icons.svg`) come from `tools/build_editor_assets.py` (add an icon: its `ICONS` list).
- `state.js` holds the data (`S`) and the event bus. **Every edit goes through `change()`**: it takes the undo
  snapshot, renumbers steps and schedules the autosave (`PUT /api/projects/{id}/steps`). Call `await flush()`
  before any request that reads steps from disk (send, export, hints, replan).
- `ops.js` moves parts between steps and keeps the format invariant (each part in exactly one step).
  Titles, template hints and checks mirror `steps.default_title`, `hints.template_hint`, `package.validate`.
- `viewer.js` 3D (renders on demand: call `redraw`/`restyle`), `panels.js`, `send.js` glasses + export,
  `home.js` project list, `hints.js`, `ui.js` toasts/dialogs/menus, `app.js` entry, routing (`#p=<id>`), keys.
- `hintStale` on a step is editor-only (composition changed after a handwritten hint); not exported.
- Color means something: cyan = current step, orange = fastener (same as on the glasses), yellow = check,
  red = error. Everything else stays gray. Approved mockup: `docs/redesign/mockup.html`.
- `tests/test_editor_ui.py` drives the real editor in Chromium (`STARK_TEST_BROWSER` or Playwright's own;
  skipped without it) and guards the transfer buttons: run it after any editor change.
New editor files must be covered by `[tool.setuptools.package-data]` in `pyproject.toml`.

## Constraints

- **NDA / privacy:** customer CAD never leaves the machine. The server binds to `127.0.0.1` by
  default (Docker publishes only on `127.0.0.1`). The LLM gets only product/part names, tools and
  fasteners, never geometry or the file. Keep it that way.
- Fast: the 17-part sample plans in under 1 s; the open AS1 / NEMA17 samples in ~1 s.
- `cad_import.fix_encoding` repairs mojibake in Cyrillic part names; tests rely on Cyrillic names.

## Conventions

- Docstrings, comments, user-facing strings, the README and the spec are in **Russian**; keep new ones
  in Russian. Hint languages are `ru`, `kk`, `en` (`hints.LANGS`).
- `from __future__ import annotations`, dataclasses, numpy arrays; project data is plain dicts / JSON
  (camelCase keys, matching the spec).
- Tests are end-to-end in `studio/tests/test_pipeline.py`: they build the sample STEP, run the real
  pipeline into a temp `STARK_WORKSPACE`, and check physical order (base → bearing → shaft → gear →
  housing → brackets with M4 bolts → cover with M6 bolts → handwheel). When you change planner
  behavior, add a small synthetic STEP case like `test_nuts_before_bolts_and_separate_step`.
- To check the planner on real-world data, run `samples/fetch_open_samples.sh` (from the repo
  root) and `stark-studio process` on the files in `samples/open/`. Expected results are in the README.

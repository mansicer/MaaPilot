# dsh-maapilot

DSH plugin: MaaPilot's panel (live emulator screen, what is running, daily, goals, recent commands, scheduled dailies)
inside DSH's right sidebar.

## How it is split

- **Backend: `maapilot monitor`** (default `http://127.0.0.1:8790`) serves data only, no web page:
  `/api/state`, `/api/screen.jpg`, `/api/stream` (H.264). It answers loopback `Host` headers only.
  Started with `--idle-exit 600` it exits by itself after 10 minutes with no request and no stream viewer.
- **Node half (`lib/index.js`)** mounts `/maapilot/*` on DSH's own web server (login required, owner only, GET/HEAD):
  - `/maapilot/api/*` is proxied to `<target>/api/*` (streamed, DSH cookies / auth headers not forwarded).
  - `/maapilot/_dsh/schedules`: DSH's own schedules whose prompt names `maapilot-daily`
    (time, status, next / last run; no prompt text or session ids).
  - `/maapilot/_dsh/backend`: `{state: 'up'|'starting'|'down'|'failed', launchable, detail}`.
  - If the backend is not answering and `launch` is configured, the plugin starts it once (concurrent requests share
    the start), waits up to 30 s, then proxies; otherwise `503` JSON `{error: 'down'|'starting'|'failed', detail}`.
    After a failed start it waits 10 s before trying again. A backend that is already up (started elsewhere) is just used.
    When the plugin is unloaded it stops only a process it started itself.
- **Browser half (`lib/client.js`)**: the "游戏画面" tab draws the whole panel itself with React (no iframe) from the
  endpoints above. Its buttons put a sentence into the Session's composer (draft only, never sent).
  Where the panels go depends on the tab's size (`layoutMode`): under a full-width screen when the tab is tall, beside a
  full-height screen when it is wide, under a shrunk screen otherwise, and not at all when the tab is too small (then only
  the alerts to act on show, as a chip on the screen). Data is pushed over `/api/events` (an `EventSource`) while the page is
  visible; when that address is missing or breaks (an older backend, a proxy that cuts it, 45 s of silence) the panel
  polls `/api/state` (every 2 s) and `/api/panels` (every 15 s, only while panels are shown) and tries the push again
  30 s later. When the emulator or the backend goes away after a real picture arrived, that picture stays, dimmed, with
  「画面停在 HH:MM」 and the usual message over it. Under `@media (pointer:coarse)` (phones) grips, menus and buttons grow
  to about 36 px and menus stay inside the screen. Each panel folds (click its title; folded shows one summary line), reorders by
  dragging its grip (pointer events, so mouse and touch; the others slide aside while dragging, the box auto-scrolls near
  its edges), and has a ⋯ menu (上移 / 下移 / 移除); "＋ 添加面板" adds a built-in or custom panel back. Which panels, their order and folding are
  per device, in `localStorage["dsh-maapilot.layout.v1"]` = `{order: [ids], collapsed: {id: true}, removed: ["custom:<id>"]}`
  (ids: `daily`, `goals`, `commands`, `sanity`, `events`, `custom:<id>`; default
  `["daily","goals","commands"]`; a custom panel neither stored nor removed on this device is appended). Nothing is
  written to the backend.

## Backend details (`maapilot monitor`)

- `GET /api/events`: Server-Sent Events. `event: state` / `event: panels` carry the same JSON as the two addresses below:
  once on connect, then only when it changed (`now` is not compared); `event: ping` every 15 s otherwise.
- `GET /api/state`: `{now, version, running, daily:{running, open, last}, goals, alerts, commands, screen:{source, at, detail, stream}}`.
  `goals[].progress`: `null | {done, total, gap, materials_short, unknown}` from the operator / depot snapshots (cached until they
  change): `done/total` counts steps (each promotion, the level, each skill level, mastery and module level; items for a
  material goal), both null when the snapshot lacks a targeted part (unknown, not zero); `gap` is what is still missing;
  `materials_short` the number of item kinds the depot lacks (0: covered; null: can't tell). `unknown` names parts the snapshot
  does not hold and the game's rules do not settle (mastery and modules need elite 2, mastery also skill level 7: below
  that they are 0 without reading). `alerts`: `[{kind, level, text, ask}]`
  (`level: "warn"`: `guard`, `handoff`, `daily_open`, `low_integrity`; `level: "info"`: `goal_due` within 3 days,
  `news`, `update` not yet told to the user), shown as a bar above the panels (a chip on the screen when there
  is no room for panels); clicking one drafts `ask`.
  `running` is the holder of the emulator lock (`since` = when it took the lock); `commands` are the newest entries of
  `private/log/`; `screen.source` is `live` / `file` (last screenshot file, emulator unreachable) / `demo` / `none`.
- `GET /api/panels`: data for the panels under the screen (layout, order and collapsed state live in the browser's
  localStorage; nothing here writes):
  ```
  {"builtin": {
     "sanity": null | {current, max, at, full_at|null,
                       annihilation: null | {orundum, cap, runs, capped, week}},
     "events": null | {at, items: [{title, start|null, end|null, kind: "event"|"maintenance"}]}},
   "custom": [{id, title, rows: [{label, value|null}], ask|null}]}
  ```
  `sanity` is the last snapshot (`private/state/sanity.json`; +1 per 6 min, `full_at` null when full), `annihilation`
  this game week's record. `events`: news-cache windows (`private/state/news.json`) not yet ended, soonest first, max 6.
  Each entry is null when there is no data, and one failing
  source never breaks the others. `custom` comes from `private/panels.json`, written by `maapilot panel add/remove`
  (agent-side); each row's `value` is resolved server-side from a fixed whitelist of read-only sources
  (`maapilot/tools/panels.py` `SOURCES`) and is already a short Chinese string (null = no data). Panel ids for layout:
  `daily`, `goals`, `commands`, `sanity`, `events`, `custom:<id>`. Old layouts may still name ids this version does not
  know (`stronghold`); they are kept but not drawn.
- `GET /api/screen.jpg`: latest frame (JPEG, about one per second over a read-only connection); 404 until there is one.
  Paused while someone watches the stream.
- `GET /api/stream`: H.264 as chunks of `[4-byte big-endian length][1-byte kind: 0 config, 1 key frame, 2 delta][Annex B]`;
  `503` + plain-text reason when it cannot start. `GET /`: `{"service": "maapilot-monitor", "api": [...]}`.
- Video: the scrcpy server (video only: no control channel, no audio) encodes H.264 inside the emulator; the panel decodes
  it with WebCodecs (needs a secure context: localhost or https). The server jar is downloaded from scrcpy's GitHub
  release into `.tools/scrcpy/` on first use and checked against a pinned sha256. All viewers share one encoder
  (at most 16); a viewer joining late gets the frames since the last key frame, and when that is too old (MuMu sends a
  key frame only at the start) the encoder restarts once. Defaults: 30 fps, 2 Mbit/s, long side 1280.
  If anything fails (no download, server won't start, no WebCodecs, stream broken) the panel falls back to screenshots
  and retries the stream after 10 s.
- The emulator comes from `private/config.yaml`; when its address changes (another emulator, setup redone) the backend
  notices within ~3 s and reconnects the screenshots and the video, no restart.
- Screenshots prefer the emulator's own capture when MaaFramework finds one (MuMu: ~15 ms instead of ~310 ms over adb).
- Measured on MuMu: 10 fps costs the emulator about 0.1 core, 30 fps about 0.45 core.
- `--host` other than loopback generates a token; requests without it get 403. Only loopback `Host` headers are served
  otherwise (DNS rebinding).

## Config

```yaml
target: http://127.0.0.1:8790          # where maapilot monitor listens
launch:                                # optional; without it the plugin never starts anything
  command: [C:/path/to/MaaPilot/.venv/Scripts/maapilot.exe, monitor, --idle-exit, "600"]   # argv, used as is (no shell)
  cwd: C:/path/to/MaaPilot
  env: {}                              # optional, merged over DSH's environment
```

## Installing

From the MaaPilot folder: `maapilot plugin install dsh` (every DSH profile with a UI; `--profile <name>` for one),
then restart DSH. `maapilot plugin status dsh` checks it, `maapilot plugin remove dsh` undoes it. Details: `docs/cli.md`「plugin」.

### By hand (fallback)

What the command does, if you need to do it yourself: either `dsh plugin add <path to this folder>` (needs pnpm), or in the profile folder:

1. `package.json`: add `"dsh-maapilot": "link:<path to this folder>"` to `dependencies`, and `"dsh-maapilot"`
   to `dsh.profile.bundles`.
2. Link the package into the profile's `node_modules/dsh-maapilot` (a symlink / junction to this folder).
3. Put the `launch` config in the profile's own `cordis.patch.yml`: a row with `id: maapilot` overrides the bundle's
   row, and patch rows replace the config wholesale, so restate `target` too:

   ```yaml
   - id: maapilot
     name: dsh-maapilot
     config:
       target: http://127.0.0.1:8790
       launch:
         command: [C:/path/to/MaaPilot/.venv/Scripts/maapilot.exe, monitor, --idle-exit, "600"]
         cwd: C:/path/to/MaaPilot
   ```

   Write the row at the top level (not under `insert:`; inserting the same id again is a different thing).
   Check with `maapilot plugin status dsh` (it composes the config files the way DSH does, so it also works for the
   desktop app's profile) or `dsh --profile <name> --dump-config` that there is one `id: maapilot` row carrying `launch`,
   then restart DSH.

## Tests

`node --test test/*.test.mjs` (or `npm test` here; `tests/test_dsh_client.py` runs it with the Python suite) checks the
pure helpers of `lib/client.js` (layout, schedules, summaries, goal lines), loaded the way DSH loads it, through
`exports.__test`.

`tests/test_dsh_e2e.py` drives the real tab in a browser (Playwright; skipped when it is not installed): `test/e2e/` holds
a fake DSH shell (`index.html`: a module loader and the few host services the tab uses, with DSH's own React read from the
installed DSH) and a fake server (`fake_dsh.py`: the `/maapilot/api/*` answers, changed by the tests; also runnable by
hand to look at the tab). It covers the four layouts, alerts, goal bars, folding, adding / removing, dragging, the push
and its fallback, the kept last picture and a phone. Run it without touching the project's environment:

```
uv run --no-project --with playwright==1.66.0 --with pytest --with-editable . python -m pytest -q tests/test_dsh_e2e.py
```

It uses the machine's Edge or Chrome, else Playwright's chromium; `MAAPILOT_E2E_HEADED=1` shows the window,
`MAAPILOT_E2E_REACT_DIR` points at DSH's React when it is not found. A real DSH is still the place to check the video
and the plugin's own proxy (`docs/harness-dev.md`).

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

## Backend details (`maapilot monitor`)

- `GET /api/state`: `{now, version, running, daily:{running, open, last}, goals, commands, screen:{source, at, detail, stream}}`.
  `running` is the holder of the emulator lock (`since` = when it took the lock); `commands` are the newest entries of
  `private/log/`; `screen.source` is `live` / `file` (last screenshot file, emulator unreachable) / `demo` / `none`.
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

## Installing by hand into a DSH profile

Either `dsh plugin add <path to this folder>` (needs pnpm), or by hand in the profile folder:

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
   Check with `dsh --profile <name> --dump-config` that there is one `id: maapilot` row carrying `launch`, then restart DSH.

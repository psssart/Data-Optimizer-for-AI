# Desktop app and sidecar

## Sidecar protocol (desktop app ↔ `dataopt serve`)

1. The app generates a random token (≥ 32 chars) and starts
   `dataopt serve --port 0 --exit-on-stdin-close` with `DATAOPT_TOKEN` in the environment
   (never on the command line).
2. The server binds `127.0.0.1` (non-loopback hosts are refused) and prints one JSON line
   on stdout: `{"event":"ready","host":"127.0.0.1","port":<n>,"pid":<n>,"api_version":"v1"}`.
   Logs go to stderr.
3. Requests to `/api/v1/*` need `Authorization: Bearer <token>`; only `/api/v1/health` is
   public. `Host` must be loopback; CORS allows only the Tauri origins and the Vite dev server.
4. Errors use `{"error": {"code": ..., "message": ...}}` (request validation errors: FastAPI's 422).
5. When the app exits or crashes, the server's stdin closes and it shuts down.

`dataopt openapi -o <file>` exports the schema used to generate the TypeScript client.

## Desktop app (`apps/desktop`)

- The Rust side (`src-tauri/src/backend.rs`) implements the handshake above. It starts the server
  on a background thread at launch and reports `starting | ready | failed` to the UI through the
  `backend_status` command and `backend-status` events. `restart_backend` restarts the server.
- Which server is started:
  1. `DATAOPT_SERVER_CMD` (path to a `dataopt` executable), if set.
  2. The bundled backend (the `backend/` resource, see [release.md](release.md#packaging-packagingbuild_backendpy-githubworkflowsreleaseyml)):
     `python -I -B -m dataopt.server.cli serve …`, with `DATAOPT_ENGINE_WHEELS` pointing at its
     `wheels/` unless already set, and `PYTHONHOME`/`PYTHONPATH` cleared (a launcher such as an AppImage may set both).
  3. Otherwise, in debug builds, `uv run --frozen --project backend dataopt serve …`. A release
     build without a bundled backend reports an error.
- On Windows the server starts without a console window. In release builds its stderr goes to
  `backend.log` in the app's log directory (Linux `~/.local/share/ai.dataoptimizer.desktop/logs`,
  macOS `~/Library/Logs/ai.dataoptimizer.desktop`, Windows `%LOCALAPPDATA%\ai.dataoptimizer.desktop\logs`),
  overwritten at each start; startup errors name it.
- The UI calls the API directly over HTTP with a typed client
  (`openapi-typescript` + `openapi-fetch`). The CSP allows `connect-src http://127.0.0.1:*`.
- Live job updates come from `GET /api/v1/jobs/events` (server-sent events). `EventSource`
  cannot send the auth header, so `src/api/sse.ts` reads the stream with `fetch` and reconnects
  with backoff; `JobsProvider` applies events with the pure reducer in `src/jobs/state.ts`.
- `npm run gen:api` regenerates `src/api/openapi.json` and `src/api/schema.d.ts` from the backend.
  Both are committed, so API changes show up in review.

Development (from `apps/desktop`):

| Command | Purpose |
|---|---|
| `npm run tauri dev` | Run the app with hot reload; the backend starts automatically. |
| `npm run check` | Type check, Prettier, and unit tests (vitest). |
| `cargo test` / `cargo clippy` (in `src-tauri`) | Sidecar launcher tests. |

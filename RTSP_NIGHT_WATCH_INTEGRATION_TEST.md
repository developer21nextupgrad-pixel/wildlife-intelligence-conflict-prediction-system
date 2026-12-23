# WICPS CCTV / Night Watch RTSP Integration Test

## Executive status

**Production dashboard test: NOT SAFE.** Using the production dashboard with the Render/Neon backend would write camera, schedule, detection, sighting, and possibly alert data. Do not use the Vercel dashboard for this test.

**Local test harness: prepared, not end-to-end verified.** It uses a separate PostGIS database and storage volumes, a private Compose network, an RTSP-only MediaMTX service, and an FFmpeg publisher. Proceed locally only after a real wildlife MP4 and local-only test environment values are supplied. No production service or database was contacted or changed.

**Render private-network test: blocked.** Same-region private service networking and TCP are plausible, but the exact Render service, region, DNS, firewall, and reachability were not tested. WICPS also rejects `.internal` hostnames before checking the allowlist. No security bypass or production change was made.

## A. Verified architecture and event flow

1. A local MP4 is bind-mounted read-only into FFmpeg. The publisher loops it in real time, encodes H.264, and publishes over RTSP/TCP to MediaMTX at `rtsp://mediamtx:8554/TEST-RTSP-01`.
2. An authorized administrator registers a camera through the CCTV API. Registration validates the RTSP URL, separates embedded credentials, encrypts the URL and credentials at rest, and returns a masked stream hint. New cameras start with monitoring undesired.
3. An operator starts monitoring. With `CCTV_WORKER_MODE=external`, the dedicated CCTV worker reconciles desired cameras from the database, revalidates the target, decrypts credentials in worker memory, and opens OpenCV/FFmpeg with RTSP/TCP and bounded timeouts.
4. The worker captures frames through a bounded queue, applies the existing animal detection pipeline and tracker, and uses per-track/species cooldowns. Reconnects are isolated to the camera worker.
5. A deduplicated CCTV event is persisted, with optional snapshot storage, an unverified sighting, and configured generic `AlertRule` side effects. CCTV does not automatically create a verified conflict incident.
6. When enabled and `ENVIRONMENT` is not `test`, the CCTV event is submitted non-blockingly to Night Watch. Night Watch persists/processes it, resolves range/zone context, evaluates the event timestamp against schedules, validates confidence/category, scores risk, applies fingerprint deduplication/cooldown, then may create an alert through WICPS's existing alert decision engine.
7. Night Watch may log an event without an alert when it is outside schedule, below confidence, low risk, zone-disabled, duplicate, or within cooldown. A successful CCTV detection does not guarantee an alert.
8. The dashboard reads CCTV, Night Watch status/dashboard, event, schedule, and alert APIs. The frontend mapper was updated to accept the current backend status/dashboard/event keys while retaining compatibility with the earlier response shape.

Night Watch evaluates the **event occurrence timestamp**, not the time at which a reviewer opens the dashboard. The default window is `23:00-06:00` in `Asia/Kolkata`; a range-specific schedule can be used in the isolated database to test outside those hours.

Range- and zone-scoped schedules coexist with global defaults. Camera metadata supplies the forest range; Night Watch resolves a matching risk zone from event coordinates where available and honors that zone's monitoring/configuration policy. Alert severity comes from the Night Watch risk result and existing alert decision engine. Escalation is governed by existing policies/sweeps; the local Compose stack disables its sweeper, so automatic escalation is intentionally not covered by this harness run.

## B. Relevant API endpoints and roles

All paths below are under `/api/v1` and require normal authentication. Route authorization is enforced by the backend.

| Endpoint | Role | Purpose |
|---|---|---|
| `GET /cctv/cameras` | operator | List cameras |
| `POST /cctv/cameras` | admin | Register a camera |
| `POST /cctv/cameras/{camera_id}/test-connection` | admin | Test RTSP connection |
| `POST /cctv/cameras/{camera_id}/start` | operator | Request monitoring |
| `POST /cctv/cameras/{camera_id}/stop` | operator | Stop monitoring |
| `GET /cctv/events` | operator | Inspect CCTV events |
| `GET /night-watch/status` | operator | Night Watch operational status |
| `GET /night-watch/dashboard` | operator | Event and alert summary |
| `GET /night-watch/events` | operator | Inspect Night Watch events |
| `GET /night-watch/schedules` | operator | List schedules |
| `POST /night-watch/schedules` | reviewer | Create a schedule; creates an audit entry |
| `PATCH /night-watch/schedules/{schedule_id}` | reviewer | Update a schedule; creates an audit entry |
| `GET /night-watch/alerts` | operator | List Night Watch alerts |
| `GET /night-watch/alerts/{alert_id}` | operator | Inspect alert and audit/delivery data |

Use the local dashboard only. The frontend API base must point at the local API, not Render.

## C. Environment configuration

The local script requires these process-local values. Supply local-only values and never reuse production credentials:

- `WICPS_TEST_POSTGRES_PASSWORD`
- `WICPS_TEST_AUTH_JWT_SECRET`
- `WICPS_TEST_ADMIN_EMAIL`
- `WICPS_TEST_ADMIN_PASSWORD`
- `WICPS_TEST_CCTV_CREDENTIALS_KEY`
- `WICPS_TEST_VIDEO` (or provide `-VideoPath` to the script)

For the local Vite dashboard, set `VITE_API_BASE_URL` to `http://127.0.0.1:8010/api/v1`.

The Compose file configures these non-secret application settings: `ENVIRONMENT`, `API_V1_PREFIX`, `DATABASE_URL`, `AUTH_ENABLED`, `CCTV_WORKER_MODE`, `CCTV_MAX_ACTIVE_CAMERAS`, `CCTV_WORKER_SYNC_INTERVAL_SECONDS`, `CCTV_CREDENTIALS_ENCRYPTION_KEY`, `CCTV_ALLOWED_HOSTS`, `CCTV_ALLOWED_CIDRS`, `NIGHT_WATCH_ENABLED`, `NIGHT_WATCH_DEFAULT_START_TIME`, `NIGHT_WATCH_DEFAULT_END_TIME`, `NIGHT_WATCH_DEFAULT_TIMEZONE`, `NIGHT_WATCH_AUTO_DISPATCH_ENABLED`, `NIGHT_WATCH_SWEEPER_ENABLED`, `WHATSAPP_PROVIDER_ENABLED`, `SMS_PROVIDER_ENABLED`, `AUTO_SEED_DEMO_DATA`, `STORAGE_BACKEND`, and `LOCAL_STORAGE_DIR`.

The test stack keeps `AUTH_ENABLED=true`, sets `CCTV_ALLOWED_HOSTS=mediamtx` with an empty CIDR list, and disables Night Watch automatic dispatch/sweeping and WhatsApp/SMS providers. Do not copy this test allowlist or test secrets into production configuration.

## D. Simulator architecture

- `docker-compose.rtsp-test.yml` defines a dedicated PostgreSQL 16 database with PostGIS and pgvector, backend, external CCTV worker, MediaMTX, and FFmpeg publisher. Its database image is built locally from `postgis/postgis:16-3.6` using `docker/rtsp-test/Dockerfile.postgis-pgvector`; pgvector is compiled from pinned upstream tag `v0.8.1`.
- The image build starts a temporary, disposable PostgreSQL instance only within the Docker build step, executes `CREATE EXTENSION postgis` and `CREATE EXTENSION vector` with `ON_ERROR_STOP`, then stops and removes that temporary data directory. This does not start the Compose services or access the persistent test database volume.
- The Compose project name used by the script is `wicps-nightwatch-rtsp-test`; test database and storage are in named volumes.
- MediaMTX accepts RTSP only, and the RTSP port is not published to the host. The API is published only on `127.0.0.1:8010`.
- FFmpeg uses `-stream_loop -1 -re`, H.264 (`libx264`), YUV420p, low-latency settings, and RTSP/TCP. The source MP4 is mounted read-only.
- Compose health checks cover the database, API, and RTSP publisher. The PowerShell script additionally runs `ffprobe` from the backend container against the private stream.
- The script supports `start`, `check`, `stop`, and `down`. It does not register cameras, create schedules, delete records, or remove named volumes.

The Compose database service keeps database name `wicps_test`, user `wicps_test`, required password variable `WICPS_TEST_POSTGRES_PASSWORD`, and named volume `wicps_rtsp_test_db`. Rebuilding its image does not remove or recreate this volume. Alembic migrations continue to issue the `CREATE EXTENSION IF NOT EXISTS` statements against the local test database at startup.

The image build passed and emitted `CREATE EXTENSION` for both `postgis` and `vector` in its disposable verification database. This verifies the built image's extension files and PostgreSQL runtime can install both extensions. The existing Compose database container was already running before this task and was not restarted or replaced, so it has not yet adopted the new image. Rebuilding does not remove or recreate the persistent test volume. No RTSP publisher was started by this task and no inference stream was decoded; FFmpeg/libx264 runtime compatibility remains unverified.

## E. Render networking compatibility

Render's documented private networking allows services in the same workspace and region to communicate over internal addresses; background workers can initiate outbound connections, and private services can use private TCP ports. WICPS's CCTV reader uses TCP transport, so RTSP/TCP is compatible in principle.

This is not a verified deployment result: the actual Render workspace, regions, service DNS names, firewall behavior, and TCP reachability were not inspected or tested. The current Render manifest has no MediaMTX service or region specified.

There is a concrete WICPS security blocker: `cctv_security.py` rejects hostnames ending in `.internal` before evaluating `CCTV_ALLOWED_HOSTS`. Therefore, an ordinary Render private hostname cannot be made acceptable by adding it to the current allowlist. Do not disable validation or broaden a CIDR to work around this. Any future staging/production-network test requires a reviewed, narrowly scoped security design and a separate staging database. No Render/Vercel/Neon configuration was changed.

## F. Security, side effects, and test isolation

- The simulator and API run on a private Docker network; no RTSP host port is exposed. Only the API is loopback-bound.
- `mediamtx` is an exact hostname allowlist entry for the isolated Compose network, not a wildcard. An exact allowed-host match skips DNS resolution checks, so this setting is safe only while the API and MediaMTX remain on this isolated network. The URL has no RTSP credentials. URL validation still runs at registration and again in the worker.
- The validator rejects loopback, metadata, link-local, multicast, unspecified, and reserved IPs; rejects `.internal` and `.local` names; permits private IPs only when explicitly covered by `CCTV_ALLOWED_CIDRS`; and validates resolved addresses unless a hostname is explicitly allowlisted.
- CCTV RTSP URLs and credentials are encrypted at rest with Fernet using `CCTV_CREDENTIALS_ENCRYPTION_KEY` (or a derived `AUTH_JWT_SECRET` fallback in the existing application). Raw URLs/credentials are not returned to the browser. The test script reports only probe metadata and avoids printing a credential-bearing URL.
- The database and filesystem storage are dedicated named volumes; `AUTO_SEED_DEMO_DATA=false`. No production database is referenced by this Compose configuration.
- Register only `TEST-RTSP-01` and use test-only forest-range/location metadata in this local database. The test script intentionally requires a human to create records through the authenticated local dashboard.
- CCTV integration can create sightings and generic alerts if matching rules exist. The local database has demo seeding disabled; do not import production rules or configure rules with officer/IoT dispatch for this test.
- Night Watch may create in-app alert records. External dispatch is disabled. Keep WhatsApp/SMS credentials absent and do not enable providers.
- The local sweeper is disabled, so automatic retries/escalation/notification sweep behavior is not covered. The provider status APIs can still be checked for disabled channels; a separate controlled local test would be needed to verify escalation without enabling external delivery.
- Schedule writes are audited. Create a range-scoped `TEST` schedule in the local database only; do not update a global schedule or any schedule in production.

## G. Files changed

- `docker-compose.rtsp-test.yml` - isolated local database, API, worker, MediaMTX, publisher, loopback-only API bind, and disabled external notifications.
- `docker/rtsp-test/Dockerfile.postgis-pgvector` - PostgreSQL 16/PostGIS base with pinned pgvector build and build-time extension creation smoke test.
- `docker/rtsp-test/mediamtx.yml` - RTSP-only MediaMTX setup for the test publishing path.
- `scripts/cctv-night-watch-test.ps1` - guarded local lifecycle and backend stream probe; never creates records or removes volumes.
- `src/utils/apiMappers.ts` - maps the current Night Watch backend response shape and keeps legacy compatibility; does not mislabel configured schedules as active.
- `src/services/apiBridge.ts` - routes Night Watch status/dashboard results through the mappers.
- `src/utils/apiMappers.test.ts` - current/legacy payload tests and schedule-count semantics regression.
- `backend/app/services/storage.py` - supports explicit settings when creating storage for a CCTV worker while retaining the cached zero-argument default.
- `backend/tests/test_cctv_live.py` - regression test exercises standalone manager camera startup with the default storage getter.
- `RTSP_NIGHT_WATCH_INTEGRATION_TEST.md` - this audit and local runbook.

No backend security logic, Render manifest, production frontend/backend, or database migration was changed.

## H. Validation and actual results

| Check | Result |
|---|---|
| `python -m unittest backend/tests/test_night_watch_core_unit.py -q` (Python 3.12) | Passed: 10 tests |
| `npx tsx --test src/utils/apiMappers.test.ts` | Passed: 11 tests after local dependency restore |
| `npm run lint` (`tsc --noEmit`) | Passed |
| `npm run build` | Passed; Vite reported non-blocking chunk-size/config warnings |
| `docker compose -f docker-compose.rtsp-test.yml config --quiet` | Passed with transient, non-production placeholder values; services resolved as expected |
| `docker compose -f docker-compose.rtsp-test.yml build --no-cache postgis` | Passed; built `wicps-rtsp-test-postgis-pgvector:16-3.6`; build-time SQL returned `CREATE EXTENSION` for both `postgis` and `vector` |
| `git diff --check` | Passed |
| Standalone CCTV worker startup regression test | Passed: 1 test |
| Full `test_cctv_live.py` run | 5 passed, 1 timing-sensitive multi-camera test initially missed its frame-count deadline; it passed when rerun alone |
| Simulator startup / live RTSP / frame capture / inference / events / alert / dashboard end-to-end | Not run |
| Automatic Night Watch escalation or external notification delivery | Not run; sweeper and providers disabled |
| Production connectivity or database checks | Not run; no production systems were contacted |

The initial TypeScript test attempt could not start because `tsx` was absent. Frontend dependencies were restored locally without changing package manifests/lockfiles, then the focused tests and type-check passed. A mapper test or application build is not evidence that the live RTSP/inference integration works.

The standalone CCTV worker startup error was traced to passing the unhashable Pydantic `Settings` model into the `lru_cache` wrapper for a zero-argument storage getter. `get_storage_backend(settings)` now uses the supplied settings directly; existing `get_storage_backend()` callers still use the cached default. The focused regression and the previously timing-sensitive test passed independently.

## I. Remaining blockers and unverified behavior

1. No wildlife MP4 exists in this checkout. `WICPS_TEST_VIDEO` or `-VideoPath` must point to a real local MP4.
2. The required local-only authentication/database/encryption values have not been supplied.
3. The Compose containers, RTSP publisher, backend decode, CCTV worker, model inference, Night Watch event processing, alert creation, and shutdown have not been exercised end to end.
4. A camera record must be registered manually in the local dashboard. Use an isolated test range and valid test coordinates. No production camera is created.
5. A reviewer must create an all-day range-specific Night Watch schedule in the local database for a 5-10-minute daytime test. The script does not create schedules.
6. A Night Watch alert is conditional on valid event data, schedule, confidence, range/zone policy, risk score, and dedup/cooldown. Do not force real notifications or lower production safeguards just to obtain an alert.
7. Render private networking and the `.internal` validator incompatibility need resolution before any Render-based staging test; production use additionally needs a separate database and explicit approval.

## J. Production configuration

**None is recommended or required for the local test.** Do not add a production MediaMTX service, alter production allowlists, change Render/Vercel deployment settings, or point the test dashboard at Neon.

If a later staging test is approved, provision a separate staging backend, worker, database, and UI. Before configuring RTSP, verify same-region private DNS and TCP connectivity in that exact workspace, then resolve the `.internal` validation issue through a security-reviewed code/config change. Do not reuse production data or secrets.

## K. Safe shutdown and rollback

1. Stop camera monitoring from the local dashboard/API first; verify the camera is offline/stopped.
2. Disable the `TEST` range schedule through the local dashboard if it should no longer apply. Schedule changes remain in the audit history.
3. Run `.\scripts\cctv-night-watch-test.ps1 -Action stop` to stop the publisher, MediaMTX, worker, API, and local database while retaining test volumes.
4. Run `.\scripts\cctv-night-watch-test.ps1 -Action down` to remove only the test containers and private network while retaining the isolated database/storage volumes.
5. No volume deletion is performed by the script. Preserve test records and audit history unless separately approved cleanup identifies only the dedicated local volumes and local test records.

Do not run these commands against any other Compose project, production system, or production database.

## L. 5-10 minute local Night Watch procedure

### Prerequisites

- Windows PowerShell and Docker Desktop running.
- A local wildlife MP4 and process-local values for the five required authentication/database/encryption variables; supply the MP4 through `WICPS_TEST_VIDEO` or `-VideoPath`.
- The local dashboard configured with `VITE_API_BASE_URL=http://127.0.0.1:8010/api/v1`.
- No production credentials, Render API URL, or Neon URL in the test shell/configuration.

### Procedure

1. Start the isolated stack:

   ```powershell
   .\scripts\cctv-night-watch-test.ps1 -Action start -VideoPath 'C:\path\to\wildlife.mp4'
   ```

   Continue only if it reports backend RTSP decode success. A failure is a stop condition; inspect only sanitized local service logs.

2. Start the frontend locally, bind it to loopback, and sign in with the local bootstrap admin. Confirm the UI is using `127.0.0.1:8010`, not Render.

3. Register a camera in the local CCTV UI:
   - Camera code/name: `TEST-RTSP-01`
   - Stream: `rtsp://mediamtx:8554/TEST-RTSP-01`
   - Range/district/location metadata: clearly test-only values
   - Coordinates: valid test coordinates selected for this isolated test
   - Do not add credentials to the URL.
   - Search the local test database first. If this code already exists, do not overwrite it; reuse it only after confirming it is a prior test record with matching stream/range details, otherwise stop and use a newly isolated local database.

4. As admin, run the camera connection test. As operator, start monitoring. Confirm the local camera status becomes connected and the worker reports frames. If it does not, stop here; do not substitute a production troubleshooting target.

5. As reviewer, check for an existing test-only schedule in the local database. Reuse it only if its range and window match. Otherwise create a schedule named with a `TEST` prefix using `scope_type=forest_range`, the same test range, `day_type=all`, `enabled=true`, local `Asia/Kolkata` timezone, and `00:00`-`23:59`. Do not modify global or pre-existing schedules.

6. In the local Night Watch view, filter to the test range and observe for 5-10 minutes. Check the CCTV event list, Night Watch status/dashboard, and recent Night Watch events. Verify event source, timestamp, confidence, processing status, schedule match/reason, risk score/category, and any alert link. Do not infer success solely from the RTSP probe.

7. If an event produces no alert, inspect its recorded decision explanation/status. Outside-schedule, low-confidence, low-risk, duplicate, or cooldown suppression can be correct behavior. Do not enable external delivery or weaken production rules.

8. Stop monitoring and execute the shutdown steps in section K. The test data and audit logs remain in the dedicated local volumes.

### Expected evidence

- Backend-side `ffprobe` confirms a decodable video stream.
- Camera worker status and frame counters confirm connection/capture.
- A CCTV detection event is visible if the model detects wildlife in sampled frames.
- A Night Watch event appears only if event submission and processing succeed.
- An in-app alert appears only if Night Watch risk/policy logic requires one.
- WhatsApp/SMS delivery remains disabled.

Only mark steps that were actually observed as passed. This checkout currently has **no live end-to-end test result**.

## References consulted

- Render private networking: <https://render.com/docs/private-network>
- MediaMTX documentation: <https://mediamtx.org/docs>
- Repository CCTV security, worker, integration, Night Watch service/task, API route, Compose, and Render configuration sources.

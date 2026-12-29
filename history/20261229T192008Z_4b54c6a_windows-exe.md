# windows-exe — SUCCESS

- commit: `4b54c6a` on `master` — update(auth, gui, users): 2 added, 7 modified, 1 deleted (+212/-28)
- run: https://github.com/bibo-crypto/Planning/actions/runs/52594595775
- event: push   |   report written: 2026-12-29 19:20 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-29 19:19:38  INFO      Startup: preparing user accounts (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-29 19:19:39  INFO      Startup: accounts ready (3 new)
2026-12-29 19:19:39  INFO      Startup: login window shown; building pages behind it
2026-12-29 19:19:39  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-29 19:19:41  INFO      Startup timing: database 0.01 s | page imports 0.01 s | widgets 2.00 s | total 2.01 s
2026-12-29 19:19:41  INFO      Planning started: all pages built (v1.3.11)
2026-12-29 19:19:44  INFO      Startup: preparing user accounts (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-29 19:19:44  INFO      Startup: accounts ready (0 new)
2026-12-29 19:19:44  INFO      Startup: login window shown; building pages behind it
2026-12-29 19:19:44  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-29 19:19:45  INFO      Startup timing: database 0.00 s | page imports 0.01 s | widgets 0.57 s | total 0.58 s
2026-12-29 19:19:45  INFO      Planning started: all pages built (v1.3.11)
```

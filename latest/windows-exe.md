# windows-exe — SUCCESS

- commit: `8d3377f` on `master` — update(biglietto-settings, docs): 3 modified (+86/-6)
- run: https://github.com/bibo-crypto/Planning/actions/runs/52596976600
- event: push   |   report written: 2026-12-29 19:33 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-29 19:32:52  INFO      Startup: preparing user accounts (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-29 19:32:52  INFO      Startup: accounts ready (3 new)
2026-12-29 19:32:52  INFO      Startup: login window shown; building pages behind it
2026-12-29 19:32:52  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-29 19:32:55  INFO      Startup timing: database 0.00 s | page imports 0.01 s | widgets 2.21 s | total 2.22 s
2026-12-29 19:32:55  INFO      Planning started: all pages built (v1.3.11)
2026-12-29 19:32:57  INFO      Startup: preparing user accounts (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-29 19:32:57  INFO      Startup: accounts ready (0 new)
2026-12-29 19:32:57  INFO      Startup: login window shown; building pages behind it
2026-12-29 19:32:57  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-29 19:32:58  INFO      Startup timing: database 0.00 s | page imports 0.01 s | widgets 0.50 s | total 0.51 s
2026-12-29 19:32:58  INFO      Planning started: all pages built (v1.3.11)
```

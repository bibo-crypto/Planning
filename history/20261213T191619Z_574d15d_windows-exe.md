# windows-exe — SUCCESS

- commit: `574d15d` on `claude-data-analysis` — Add data analysis module and production checks
- run: https://github.com/bibo-crypto/Planning/actions/runs/49151876475
- event: push   |   report written: 2026-12-13 19:16 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-13 19:15:59  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-13 19:16:00  INFO      Startup timing: database 0.02 s | page imports 0.22 s | widgets 1.56 s | total 1.80 s
2026-12-13 19:16:00  INFO      Planning started: all pages built (v1.3.11)
2026-12-13 19:16:02  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-13 19:16:03  INFO      Startup timing: database 0.01 s | page imports 0.21 s | widgets 0.50 s | total 0.73 s
2026-12-13 19:16:03  INFO      Planning started: all pages built (v1.3.11)
```

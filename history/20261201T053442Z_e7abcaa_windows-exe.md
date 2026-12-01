# windows-exe — SUCCESS

- commit: `e7abcaa` on `main` — fix(schedule): normalize batch end timestamps
- run: https://github.com/bibo-crypto/Planning/actions/runs/46583730909
- event: push   |   report written: 2026-12-01 05:34 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-01 05:34:19  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-01 05:34:21  INFO      Startup timing: database 0.01 s | page imports 0.12 s | widgets 1.77 s | total 1.90 s
2026-12-01 05:34:21  INFO      Planning started: all pages built (v1.3.11)
2026-12-01 05:34:23  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-01 05:34:23  INFO      Startup timing: database 0.01 s | page imports 0.16 s | widgets 0.37 s | total 0.54 s
2026-12-01 05:34:23  INFO      Planning started: all pages built (v1.3.11)
```

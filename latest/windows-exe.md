# windows-exe — SUCCESS

- commit: `e615de2` on `main` — fix(schedule): compare current time in UTC
- run: https://github.com/bibo-crypto/Planning/actions/runs/46588220985
- event: push   |   report written: 2026-12-01 06:11 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-01 06:11:28  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-01 06:11:31  INFO      Startup timing: database 0.03 s | page imports 0.26 s | widgets 2.06 s | total 2.35 s
2026-12-01 06:11:31  INFO      Planning started: all pages built (v1.3.11)
2026-12-01 06:11:33  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-01 06:11:34  INFO      Startup timing: database 0.03 s | page imports 0.31 s | widgets 0.67 s | total 1.01 s
2026-12-01 06:11:34  INFO      Planning started: all pages built (v1.3.11)
```

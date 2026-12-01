# windows-exe — SUCCESS

- commit: `cd84676` on `main` — test(schedule): cover UTC clock and incomplete duplicate ends
- run: https://github.com/bibo-crypto/Planning/actions/runs/46588253471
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
2026-12-01 06:11:16  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-01 06:11:19  INFO      Startup timing: database 0.02 s | page imports 0.19 s | widgets 2.02 s | total 2.23 s
2026-12-01 06:11:19  INFO      Planning started: all pages built (v1.3.11)
2026-12-01 06:11:21  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-01 06:11:21  INFO      Startup timing: database 0.01 s | page imports 0.24 s | widgets 0.53 s | total 0.78 s
2026-12-01 06:11:21  INFO      Planning started: all pages built (v1.3.11)
```

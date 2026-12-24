# windows-exe — SUCCESS

- commit: `1200a3e` on `main` — Add production folder import and improve planning analysis
- run: https://github.com/bibo-crypto/Planning/actions/runs/51634139362
- event: push   |   report written: 2026-12-24 17:28 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-24 17:27:36  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-24 17:27:38  INFO      Startup timing: database 0.00 s | page imports 0.01 s | widgets 1.65 s | total 1.66 s
2026-12-24 17:27:38  INFO      Planning started: all pages built (v1.3.11)
2026-12-24 17:27:40  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-24 17:27:40  INFO      Startup timing: database 0.00 s | page imports 0.01 s | widgets 0.40 s | total 0.40 s
2026-12-24 17:27:40  INFO      Planning started: all pages built (v1.3.11)
```

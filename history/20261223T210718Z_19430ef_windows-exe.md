# windows-exe — SUCCESS

- commit: `19430ef` on `fix/remove-stale-biglietti-test-720ee43` — fix(startup): remove openpyxl from background import warm-up
- run: https://github.com/bibo-crypto/Planning/actions/runs/51437733976
- event: push   |   report written: 2026-12-23 21:07 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-23 21:06:32  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-23 21:06:35  INFO      Startup timing: database 0.00 s | page imports 0.01 s | widgets 2.54 s | total 2.55 s
2026-12-23 21:06:35  INFO      Planning started: all pages built (v1.3.11)
2026-12-23 21:06:37  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-23 21:06:38  INFO      Startup timing: database 0.00 s | page imports 0.01 s | widgets 0.51 s | total 0.52 s
2026-12-23 21:06:38  INFO      Planning started: all pages built (v1.3.11)
```

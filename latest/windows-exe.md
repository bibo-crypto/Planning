# windows-exe — SUCCESS

- commit: `e6c352d` on `main` — fix(updater): finalize tag-only version validation
- run: https://github.com/bibo-crypto/Planning/actions/runs/46304105216
- event: push   |   report written: 2026-11-29 20:07 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-11-29 20:07:31  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 20:07:33  INFO      Startup timing: database 0.02 s | page imports 0.30 s | widgets 2.44 s | total 2.77 s
2026-11-29 20:07:33  INFO      Planning started: all pages built (v1.3.11)
2026-11-29 20:07:35  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 20:07:36  INFO      Startup timing: database 0.02 s | page imports 0.31 s | widgets 0.63 s | total 0.95 s
2026-11-29 20:07:36  INFO      Planning started: all pages built (v1.3.11)
```

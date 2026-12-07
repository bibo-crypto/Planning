# windows-exe — SUCCESS

- commit: `16e3c74` on `main` — fix(ci): make pytest runs and reports reliable
- run: https://github.com/bibo-crypto/Planning/actions/runs/47920664271
- event: push   |   report written: 2026-12-07 21:17 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-07 21:16:48  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-07 21:16:50  INFO      Startup timing: database 0.01 s | page imports 0.21 s | widgets 1.93 s | total 2.15 s
2026-12-07 21:16:50  INFO      Planning started: all pages built (v1.3.11)
2026-12-07 21:16:52  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-07 21:16:53  INFO      Startup timing: database 0.02 s | page imports 0.24 s | widgets 0.53 s | total 0.79 s
2026-12-07 21:16:53  INFO      Planning started: all pages built (v1.3.11)
```

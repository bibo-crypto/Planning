# windows-exe — SUCCESS

- commit: `a40194e` on `main` — fix(release): replace asset when tag release already exists
- run: https://github.com/bibo-crypto/Planning/actions/runs/46303970001
- event: push   |   report written: 2026-11-29 20:03 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-11-29 20:02:07  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 20:02:09  INFO      Startup timing: database 0.02 s | page imports 0.26 s | widgets 2.11 s | total 2.40 s
2026-11-29 20:02:09  INFO      Planning started: all pages built (v1.3.11)
2026-11-29 20:02:11  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 20:02:12  INFO      Startup timing: database 0.02 s | page imports 0.34 s | widgets 0.65 s | total 1.01 s
2026-11-29 20:02:12  INFO      Planning started: all pages built (v1.3.11)
```

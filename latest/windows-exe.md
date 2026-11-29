# windows-exe — SUCCESS

- commit: `9279ed4` on `main` — fix(release): harden dry-run version workflow
- run: https://github.com/bibo-crypto/Planning/actions/runs/46298557269
- event: push   |   report written: 2026-11-29 19:04 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-11-29 19:03:57  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 19:03:59  INFO      Startup timing: database 0.02 s | page imports 0.18 s | widgets 1.83 s | total 2.03 s
2026-11-29 19:03:59  INFO      Planning started: all pages built (v1.3.11)
2026-11-29 19:04:01  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 19:04:02  INFO      Startup timing: database 0.01 s | page imports 0.22 s | widgets 0.52 s | total 0.75 s
2026-11-29 19:04:02  INFO      Planning started: all pages built (v1.3.11)
```

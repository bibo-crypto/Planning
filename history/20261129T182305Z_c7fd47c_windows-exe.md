# windows-exe — SUCCESS

- commit: `c7fd47c` on `main` — fix(build): pin lxml to available Windows wheel
- run: https://github.com/bibo-crypto/Planning/actions/runs/46294726160
- event: push   |   report written: 2026-11-29 18:23 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-11-29 18:22:42  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 18:22:44  INFO      Startup timing: database 0.03 s | page imports 0.14 s | widgets 1.83 s | total 1.99 s
2026-11-29 18:22:44  INFO      Planning started: all pages built (v1.3.11)
2026-11-29 18:22:45  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 18:22:46  INFO      Startup timing: database 0.01 s | page imports 0.18 s | widgets 0.42 s | total 0.61 s
2026-11-29 18:22:46  INFO      Planning started: all pages built (v1.3.11)
```

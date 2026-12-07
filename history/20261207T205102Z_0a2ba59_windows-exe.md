# windows-exe — SUCCESS

- commit: `0a2ba59` on `ci-review-20261207-204211` — fix(ci): report interrupted pytest runs and timeouts
- run: https://github.com/bibo-crypto/Planning/actions/runs/47915682521
- event: push   |   report written: 2026-12-07 20:51 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-07 20:50:40  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-07 20:50:42  INFO      Startup timing: database 0.02 s | page imports 0.19 s | widgets 1.81 s | total 2.01 s
2026-12-07 20:50:42  INFO      Planning started: all pages built (v1.3.11)
2026-12-07 20:50:44  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-07 20:50:44  INFO      Startup timing: database 0.02 s | page imports 0.24 s | widgets 0.52 s | total 0.77 s
2026-12-07 20:50:44  INFO      Planning started: all pages built (v1.3.11)
```

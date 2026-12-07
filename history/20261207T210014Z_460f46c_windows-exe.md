# windows-exe — SUCCESS

- commit: `460f46c` on `ci-review-20261207-204211` — test(windows): isolate updater failure dialog
- run: https://github.com/bibo-crypto/Planning/actions/runs/47917310865
- event: push   |   report written: 2026-12-07 21:00 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-07 20:59:47  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-07 20:59:49  INFO      Startup timing: database 0.03 s | page imports 0.28 s | widgets 2.08 s | total 2.38 s
2026-12-07 20:59:49  INFO      Planning started: all pages built (v1.3.11)
2026-12-07 20:59:51  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-07 20:59:52  INFO      Startup timing: database 0.02 s | page imports 0.30 s | widgets 0.66 s | total 0.99 s
2026-12-07 20:59:52  INFO      Planning started: all pages built (v1.3.11)
```

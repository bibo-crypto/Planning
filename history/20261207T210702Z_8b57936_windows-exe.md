# windows-exe — SUCCESS

- commit: `8b57936` on `ci-review-20261207-204211` — test(windows): force direct updater launch path
- run: https://github.com/bibo-crypto/Planning/actions/runs/47918544148
- event: push   |   report written: 2026-12-07 21:07 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-07 21:06:37  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-07 21:06:40  INFO      Startup timing: database 0.03 s | page imports 0.18 s | widgets 2.91 s | total 3.11 s
2026-12-07 21:06:40  INFO      Planning started: all pages built (v1.3.11)
2026-12-07 21:06:42  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-07 21:06:43  INFO      Startup timing: database 0.01 s | page imports 0.24 s | widgets 0.53 s | total 0.78 s
2026-12-07 21:06:43  INFO      Planning started: all pages built (v1.3.11)
```

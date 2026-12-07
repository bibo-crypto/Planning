# windows-exe — SUCCESS

- commit: `8b57936` on `ci-review-20261207-204211` — CI: make pytest reports resilient to interrupted runs
- run: https://github.com/bibo-crypto/Planning/actions/runs/47920553985
- event: pull_request   |   report written: 2026-12-07 21:16 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-07 21:16:13  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-07 21:16:15  INFO      Startup timing: database 0.02 s | page imports 0.22 s | widgets 2.15 s | total 2.39 s
2026-12-07 21:16:15  INFO      Planning started: all pages built (v1.3.11)
2026-12-07 21:16:17  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-07 21:16:18  INFO      Startup timing: database 0.02 s | page imports 0.27 s | widgets 0.52 s | total 0.81 s
2026-12-07 21:16:18  INFO      Planning started: all pages built (v1.3.11)
```

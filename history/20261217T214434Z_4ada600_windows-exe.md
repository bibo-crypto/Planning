# windows-exe — SUCCESS

- commit: `4ada600` on `claude-data-analysis` — Update data analysis and production checks
- run: https://github.com/bibo-crypto/Planning/actions/runs/50164563360
- event: push   |   report written: 2026-12-17 21:44 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-17 21:44:12  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-17 21:44:14  INFO      Startup timing: database 0.02 s | page imports 0.28 s | widgets 2.05 s | total 2.35 s
2026-12-17 21:44:14  INFO      Planning started: all pages built (v1.3.11)
2026-12-17 21:44:16  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-17 21:44:17  INFO      Startup timing: database 0.02 s | page imports 0.32 s | widgets 0.48 s | total 0.81 s
2026-12-17 21:44:17  INFO      Planning started: all pages built (v1.3.11)
```

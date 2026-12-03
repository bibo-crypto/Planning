# windows-exe — SUCCESS

- commit: `cd84676` on `v1.4.3` — test(schedule): cover UTC clock and incomplete duplicate ends
- run: https://github.com/bibo-crypto/Planning/actions/runs/47178118919
- event: push   |   report written: 2026-12-03 18:52 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-12-03 18:52:07  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-03 18:52:13  INFO      Startup timing: database 0.01 s | page imports 0.11 s | widgets 5.88 s | total 6.01 s
2026-12-03 18:52:13  INFO      Planning started: all pages built (v1.3.11)
2026-12-03 18:52:15  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-12-03 18:52:16  INFO      Startup timing: database 0.03 s | page imports 0.30 s | widgets 0.66 s | total 0.99 s
2026-12-03 18:52:16  INFO      Planning started: all pages built (v1.3.11)
```

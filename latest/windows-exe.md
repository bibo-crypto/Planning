# windows-exe — SUCCESS

- commit: `404e75a` on `main` — test(validation): prove stale ZIP version is ignored
- run: https://github.com/bibo-crypto/Planning/actions/runs/46304197560
- event: push   |   report written: 2026-11-29 20:08 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-11-29 20:07:36  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 20:07:38  INFO      Startup timing: database 0.02 s | page imports 0.27 s | widgets 2.08 s | total 2.37 s
2026-11-29 20:07:38  INFO      Planning started: all pages built (v1.3.11)
2026-11-29 20:07:40  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 20:07:41  INFO      Startup timing: database 0.02 s | page imports 0.29 s | widgets 0.67 s | total 0.99 s
2026-11-29 20:07:41  INFO      Planning started: all pages built (v1.3.11)
```

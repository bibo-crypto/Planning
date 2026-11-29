# windows-exe — SUCCESS

- commit: `76e916a` on `main` — fix(ci): use portable package path in release validation
- run: https://github.com/bibo-crypto/Planning/actions/runs/46304044557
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
2026-11-29 20:02:52  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 20:02:54  INFO      Startup timing: database 0.02 s | page imports 0.25 s | widgets 1.96 s | total 2.23 s
2026-11-29 20:02:54  INFO      Planning started: all pages built (v1.3.11)
2026-11-29 20:02:56  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 20:02:57  INFO      Startup timing: database 0.02 s | page imports 0.29 s | widgets 0.64 s | total 0.95 s
2026-11-29 20:02:57  INFO      Planning started: all pages built (v1.3.11)
```

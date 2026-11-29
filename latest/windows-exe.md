# windows-exe — SUCCESS

- commit: `f56f31b` on `main` — fix(release): derive build version from git tag
- run: https://github.com/bibo-crypto/Planning/actions/runs/46298405181
- event: push   |   report written: 2026-11-29 19:03 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-11-29 19:02:49  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 19:02:52  INFO      Startup timing: database 0.03 s | page imports 0.27 s | widgets 2.29 s | total 2.59 s
2026-11-29 19:02:52  INFO      Planning started: all pages built (v1.3.11)
2026-11-29 19:02:54  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 19:02:54  INFO      Startup timing: database 0.02 s | page imports 0.29 s | widgets 0.64 s | total 0.95 s
2026-11-29 19:02:54  INFO      Planning started: all pages built (v1.3.11)
```

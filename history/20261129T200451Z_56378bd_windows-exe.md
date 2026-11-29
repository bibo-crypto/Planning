# windows-exe — SUCCESS

- commit: `56378bd` on `main` — test(updater): prove release tag overrides ZIP version
- run: https://github.com/bibo-crypto/Planning/actions/runs/46304069055
- event: push   |   report written: 2026-11-29 20:04 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2026-11-29 20:03:06  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 20:03:09  INFO      Startup timing: database 0.02 s | page imports 0.25 s | widgets 1.97 s | total 2.24 s
2026-11-29 20:03:09  INFO      Planning started: all pages built (v1.3.11)
2026-11-29 20:03:11  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2026-11-29 20:03:12  INFO      Startup timing: database 0.02 s | page imports 0.29 s | widgets 0.64 s | total 0.95 s
2026-11-29 20:03:12  INFO      Planning started: all pages built (v1.3.11)
```

# windows-exe — SUCCESS

- commit: `1e80dfd` on `feature/host-client-connection` — fix(installer): use per-user desktop shortcut
- run: https://github.com/bibo-crypto/Planning/actions/runs/53163863293
- event: push   |   report written: 2027-01-01 16:13 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2027-01-01 16:13:02  INFO      Startup: preparing user accounts (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2027-01-01 16:13:02  INFO      Startup: accounts ready (3 new)
2027-01-01 16:13:02  INFO      Startup: login window shown; building pages behind it
2027-01-01 16:13:02  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2027-01-01 16:13:04  INFO      Startup timing: database 0.00 s | page imports 0.01 s | widgets 1.92 s | total 1.93 s
2027-01-01 16:13:04  INFO      Planning started: all pages built (v1.3.11)
2027-01-01 16:13:06  INFO      Startup: preparing user accounts (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2027-01-01 16:13:06  INFO      Startup: accounts ready (0 new)
2027-01-01 16:13:06  INFO      Startup: login window shown; building pages behind it
2027-01-01 16:13:07  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2027-01-01 16:13:07  INFO      Startup timing: database 0.00 s | page imports 0.01 s | widgets 0.49 s | total 0.50 s
2027-01-01 16:13:07  INFO      Planning started: all pages built (v1.3.11)
```

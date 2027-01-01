# windows-exe — SUCCESS

- commit: `8d3377f` on `v1.5.2` — update(biglietto-settings, docs): 3 modified (+86/-6)
- run: https://github.com/bibo-crypto/Planning/actions/runs/53191073837
- event: push   |   report written: 2027-01-01 19:57 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | success | - |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **OK** — `Planning started` logged 2× (expected 2: empty profile, then restart)

```
2027-01-01 19:57:15  INFO      Startup: preparing user accounts (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2027-01-01 19:57:16  INFO      Startup: accounts ready (3 new)
2027-01-01 19:57:16  INFO      Startup: login window shown; building pages behind it
2027-01-01 19:57:16  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2027-01-01 19:57:20  INFO      Startup timing: database 0.01 s | page imports 0.01 s | widgets 3.25 s | total 3.26 s
2027-01-01 19:57:20  INFO      Planning started: all pages built (v1.3.11)
2027-01-01 19:57:22  INFO      Startup: preparing user accounts (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2027-01-01 19:57:22  INFO      Startup: accounts ready (0 new)
2027-01-01 19:57:22  INFO      Startup: login window shown; building pages behind it
2027-01-01 19:57:22  INFO      Planning v1.3.11 starting (data folder: D:\a\_temp\planning-smoke\LocalAppData\Planning)
2027-01-01 19:57:23  INFO      Startup timing: database 0.00 s | page imports 0.01 s | widgets 0.61 s | total 0.61 s
2027-01-01 19:57:23  INFO      Planning started: all pages built (v1.3.11)
```

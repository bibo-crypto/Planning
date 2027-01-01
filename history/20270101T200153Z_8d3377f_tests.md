# tests — SUCCESS

- commit: `8d3377f` on `v1.5.2` — update(biglietto-settings, docs): 3 modified (+86/-6)
- run: https://github.com/bibo-crypto/Planning/actions/runs/53191073897
- event: push   |   report written: 2027-01-01 20:01 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| pytest (3.12) | success | - |
| pytest (3.14) | success | - |

## pytest — test-reports-windows-py3.12

`1692 passed, 15 skipped, 14 warnings in 344.43s (0:05:44)`

Skipped (reason):

- `SKIPPED [1] tests\test_ci_report.py:131: ci/publish_report.sh runs on the Ubuntu runner (needs bash and git)`
- `SKIPPED [1] tests\test_ci_report.py:138: ci/publish_report.sh runs on the Ubuntu runner (needs bash and git)`
- `SKIPPED [1] tests\test_ci_report.py:149: ci/publish_report.sh runs on the Ubuntu runner (needs bash and git)`
- `SKIPPED [1] tests\test_ci_report.py:160: ci/publish_report.sh runs on the Ubuntu runner (needs bash and git)`
- `SKIPPED [1] tests\test_ci_report.py:171: ci/publish_report.sh runs on the Ubuntu runner (needs bash and git)`
- `SKIPPED [2] tests\test_machine_timeline_layout.py:49: screen is 1024 px wide, this test needs 1920 px`
- `SKIPPED [1] tests\test_machine_timeline_retention.py:108: UTC has no local/UTC offset to distinguish naive Excel timestamps`
- `SKIPPED [1] tests\test_overview_tables.py:151: screen is 1024 px wide, this test needs 1200 px`
- `SKIPPED [1] tests\test_regressions.py:1680: superseded by the standalone updater executable process`
- `SKIPPED [1] tests\test_regressions.py:1751: superseded by the standalone updater elevation launch`
- `SKIPPED [1] tests\test_regressions.py:1581: superseded by tests/test_update_system.py: PlanningUpdater.exe owns backup and rollback`
- `SKIPPED [1] tests\test_regressions.py:1626: superseded by the standalone updater; elevation is a standard runas launch`
- `SKIPPED [1] tests\test_regressions.py:1451: win32com is available in this environment`
- `SKIPPED [1] tests\test_updater_hardening.py:93: uses the POSIX process table; the Windows branch is not testable here`

## pytest — test-reports-windows-py3.14

`1692 passed, 15 skipped, 14 warnings in 299.37s (0:04:59)`

Skipped (reason):

- `SKIPPED [1] tests\test_ci_report.py:131: ci/publish_report.sh runs on the Ubuntu runner (needs bash and git)`
- `SKIPPED [1] tests\test_ci_report.py:138: ci/publish_report.sh runs on the Ubuntu runner (needs bash and git)`
- `SKIPPED [1] tests\test_ci_report.py:149: ci/publish_report.sh runs on the Ubuntu runner (needs bash and git)`
- `SKIPPED [1] tests\test_ci_report.py:160: ci/publish_report.sh runs on the Ubuntu runner (needs bash and git)`
- `SKIPPED [1] tests\test_ci_report.py:171: ci/publish_report.sh runs on the Ubuntu runner (needs bash and git)`
- `SKIPPED [2] tests\test_machine_timeline_layout.py:49: screen is 1024 px wide, this test needs 1920 px`
- `SKIPPED [1] tests\test_machine_timeline_retention.py:108: UTC has no local/UTC offset to distinguish naive Excel timestamps`
- `SKIPPED [1] tests\test_overview_tables.py:151: screen is 1024 px wide, this test needs 1200 px`
- `SKIPPED [1] tests\test_regressions.py:1680: superseded by the standalone updater executable process`
- `SKIPPED [1] tests\test_regressions.py:1751: superseded by the standalone updater elevation launch`
- `SKIPPED [1] tests\test_regressions.py:1581: superseded by tests/test_update_system.py: PlanningUpdater.exe owns backup and rollback`
- `SKIPPED [1] tests\test_regressions.py:1626: superseded by the standalone updater; elevation is a standard runas launch`
- `SKIPPED [1] tests\test_regressions.py:1451: win32com is available in this environment`
- `SKIPPED [1] tests\test_updater_hardening.py:93: uses the POSIX process table; the Windows branch is not testable here`

# tests — FAILURE

- commit: `962a9ff` on `main` — login tab added
- run: https://github.com/bibo-crypto/Planning/actions/runs/52398446507
- event: push   |   report written: 2026-12-28 22:34 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| pytest (3.12) | failure | Run pytest and write JUnit XML |
| pytest (3.14) | failure | Run pytest and write JUnit XML |

## pytest — test-reports-windows-py3.12

`1 failed, 1682 passed, 15 skipped, 14 warnings in 332.42s (0:05:32)`

Failed / errored:

- `FAILED tests/test_auth_login.py::test_pages_are_built_behind_the_login_window - assert (False)`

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

`1 failed, 1682 passed, 15 skipped, 14 warnings in 546.25s (0:09:06)`

Failed / errored:

- `FAILED tests/test_auth_login.py::test_pages_are_built_behind_the_login_window - assert (False)`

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

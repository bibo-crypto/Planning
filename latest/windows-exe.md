# windows-exe — FAILURE

- commit: `720ee43` on `fix/remove-stale-biglietti-test-720ee43` — feat(claude-on-main-7ccbed8, biglietto-settings, overview): 16 added,…
- run: https://github.com/bibo-crypto/Planning/actions/runs/51412872522
- event: push   |   report written: 2026-12-23 19:06 UTC

## Jobs

| job | result | failed steps |
|---|---|---|
| build-and-smoke-test | failure | Start packaged program smoke test |

## pytest

No pytest.log artifact for this run.

## Packaged EXE smoke test

- result: **CHECK** — `Planning started` logged 0× (expected 2: empty profile, then restart)

```
2026-12-23 19:00:26  DEBUG     Import warm-up: openpyxl could not be imported
Traceback (most recent call last):
  File "utility\warmup.py", line 33, in _import_chain
    importlib.import_module(name)
  File "importlib\__init__.py", line 90, in import_module
  File "<frozen importlib._bootstrap>", line 1387, in _gcd_import
  File "<frozen importlib._bootstrap>", line 1360, in _find_and_load
  File "<frozen importlib._bootstrap>", line 1331, in _find_and_load_unlocked
  File "<frozen importlib._bootstrap>", line 935, in _load_unlocked
  File "pyimod02_importers.py", line 457, in exec_module
  File "openpyxl\__init__.py", line 7, in <module>
  File "pyimod02_importers.py", line 457, in exec_module
  File "openpyxl\workbook\__init__.py", line 4, in <module>
  File "pyimod02_importers.py", line 457, in exec_module
  File "openpyxl\workbook\workbook.py", line 7, in <module>
  File "pyimod02_importers.py", line 457, in exec_module
  File "openpyxl\worksheet\worksheet.py", line 24, in <module>
  File "pyimod02_importers.py", line 457, in exec_module
  File "openpyxl\cell\__init__.py", line 3, in <module>
  File "pyimod02_importers.py", line 457, in exec_module
  File "openpyxl\cell\cell.py", line 26, in <module>
  File "pyimod02_importers.py", line 457, in exec_module
  File "openpyxl\styles\__init__.py", line 4, in <module>
  File "pyimod02_importers.py", line 457, in exec_module
  File "openpyxl\styles\alignment.py", line 5, in <module>
ImportError: cannot import name 'Bool' from partially initialized module 'openpyxl.descriptors' (most likely due to a circular import) (D:\a\Planning\Planning\dist\Planning\_internal\openpyxl\descriptors\__init__.py)
2026-12-23 19:02:57  DEBUG     Import warm-up: openpyxl could not be imported
Traceback (most recent call last):
  File "utility\warmup.py", line 33, in _import_chain
    importlib.import_module(name)
  File "importlib\__init__.py", line 90, in import_module
  File "<frozen importlib._bootstrap>", line 1387, in _gcd_import
  File "<frozen importlib._bootstrap>", line 1360, in _find_and_load
  File "<frozen importlib._bootstrap>", line 1331, in _find_and_load_unlocked
  File "<frozen importlib._bootstrap>", line 935, in _load_unlocked
  File "pyimod02_importers.py", line 457, in exec_module
  File "openpyxl\__init__.py", line 7, in <module>
  File "pyimod02_importers.py", line 457, in exec_module
  File "openpyxl\workbook\__init__.py", line 4, in <module>
  File "pyimod02_importers.py", line 457, in exec_module
```

Problem lines:

- `Traceback (most recent call last):`
- `Traceback (most recent call last):`

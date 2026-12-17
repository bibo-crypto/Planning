"""Write a corrected copy of a PRODUZIONE report (realigned rows, dyeing day filled in) and a log of the changes.

    python tools/fix_produzione.py PRODUZIONE.xlsx
    python tools/fix_produzione.py PRODUZIONE.xlsx -o PRODUZIONE_fixed.xlsx --log PRODUZIONE_fix_log.xlsx

The original file is only read.  See calculate/analysis/produzione_fix.py for exactly what is changed.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from calculate.analysis import layout_repair as lr  # noqa: E402
from calculate.analysis.produzione_fix import fix_workbook  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", help="the PRODUZIONE .xlsx to correct (it is not changed)")
    parser.add_argument("-o", "--output", help="corrected copy (default: <name>_fixed.xlsx next to the source)")
    parser.add_argument("--log", help="change log (default: <name>_fix_log.xlsx next to the source)")
    args = parser.parse_args(argv)
    try:
        report = fix_workbook(args.source, args.output, args.log)
    except (OSError, ValueError) as exc:
        print(f"Not done: {exc}", file=sys.stderr)
        return 1
    print(f"Read {report.rows_read:,} rows of {report.source.name}")
    print(f"  rows already in place            : {report.kinds.get(lr.OK, 0):,}")
    print(f"  time cells one column left, fixed : {report.kinds.get(lr.LEFT_SHIFT, 0):,}")
    print(f"  extra cells, realigned            : {report.kinds.get(lr.EXTRA_CELLS, 0):,}")
    print(f"  left untouched (did not prove)    : {report.kinds.get(lr.UNREPAIRABLE, 0):,}")
    print(f"  dyeing day filled from End        : {report.dates.get('filled', 0) + report.dates.get('number_moved', 0):,}")
    print(f"Corrected copy: {report.output}")
    print(f"Log           : {report.log}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

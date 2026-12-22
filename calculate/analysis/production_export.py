"""The production tables of the Data Analysis Excel export, laid out exactly as the Production page shows them.

The page shows, for the chosen month (or the whole period), a Months table, a Machines table and a Customers table with
the columns Runs / Kg / Re-dye / Water/kg / Consume acqua.  The export writes the same tables, in the same order, with the
same headers and the same rounding (numbers stay real numbers; the Excel number format shows them like the page does):

* ``Months``             -- the pinned "All months" row, then one row per month
* ``Machines``           -- the whole period
* ``Customers``          -- the whole period
* ``Machines by month``  -- what the Machines table shows for each month (a machine with no run that month: zeros)
* ``Customers by month`` -- what the Customers table shows for each month (customers with production in that month)
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

ALL_MONTHS = "All months"

# (field of the insights tables, header on the page, Excel number format that shows it the way the page does)
FIGURES = (
    ("runs", "Runs", "#,##0"),
    ("kg", "Kg", "#,##0"),
    ("redye_share", "Re-dye", "0.0%"),
    ("water_per_kg", "Water/kg", "0"),
    ("consume_acqua", "Consume acqua", "#,##0"),
)


@dataclass(frozen=True)
class ProductionSheet:
    title: str
    headers: tuple[str, ...]
    rows: tuple[tuple, ...]
    formats: tuple[str | None, ...]      # one per column; None = plain text


def _value(row, name: str):
    """A figure of one insights row as a plain number (None when it is empty, which the page shows as blank)."""
    if row is None:
        return 0                                     # no run in the period: the page shows zeros
    value = row[name]
    if value is None or value != value:
        return None
    return int(value) if name == "runs" else float(value)


def _figures(row) -> tuple:
    return tuple(_value(row, name) for name, _header, _fmt in FIGURES)


def _sorted_customers(pairs: list[tuple]) -> list[tuple]:
    """The Customers table order of the page: most re-dyed first, then most runs, then name."""
    def key(pair):
        name, row = pair
        share = row["redye_share"] if row is not None and row["redye_share"] == row["redye_share"] else 0
        return (row is None, -share, -(row["runs"] if row is not None else 0), name)
    return sorted(pairs, key=key)


def production_sheets(insights) -> list[ProductionSheet]:
    """Every production sheet of the export; a table with nothing to show is left out."""
    if insights is None:
        return []
    formats = (None,) + tuple(fmt for _n, _h, fmt in FIGURES)
    figure_headers = tuple(header for _n, header, _f in FIGURES)
    sheets: list[ProductionSheet] = []

    months = [(str(month), insights.months.loc[month]) for month in insights.months.index]
    if months:
        machines = insights.machines
        overall = (ALL_MONTHS, int(insights.runs_used),
                   float(machines["kg"].sum()) if not machines.empty else None,
                   insights.plant.get("redye_share"), insights.plant.get("water_per_kg"), insights.plant.get("consume_acqua"))
        overall = tuple(None if isinstance(v, float) and v != v else v for v in overall)
        rows = [overall] + [(name,) + _figures(row) for name, row in months]
        sheets.append(ProductionSheet("Months", ("Month",) + figure_headers, tuple(rows), formats))

    if not insights.machines.empty:
        rows = [(name,) + _figures(insights.machines.loc[name]) for name in insights.machines.index]
        sheets.append(ProductionSheet("Machines", ("Machine",) + figure_headers, tuple(rows), formats))
    if not insights.customers.empty:
        rows = [(name,) + _figures(row) for name, row in
                _sorted_customers([(name, insights.customers.loc[name]) for name in insights.customers.index])]
        sheets.append(ProductionSheet("Customers", ("Customer",) + figure_headers, tuple(rows), formats))

    by_month = insights.machines_by_month
    if months and not insights.machines.empty:
        rows = []
        for month, _row in months:
            for name in insights.machines.index:
                key = (month, name)
                rows.append((month, name) + _figures(by_month.loc[key] if key in by_month.index else None))
        sheets.append(ProductionSheet("Machines by month", ("Month", "Machine") + figure_headers, tuple(rows),
                                      (None,) + formats))

    monthly = insights.customer_monthly
    if monthly is None or monthly.empty:
        monthly = insights.customers_by_month
    if months and monthly is not None and not monthly.empty:
        rows = []
        for month, _row in months:
            pairs = [(name, row) for (row_month, name), row in monthly.iterrows() if str(row_month) == month]
            rows.extend((month, name) + _figures(row) for name, row in _sorted_customers(pairs))
        if rows:
            sheets.append(ProductionSheet("Customers by month", ("Month", "Customer") + figure_headers, tuple(rows),
                                          (None,) + formats))
    return sheets

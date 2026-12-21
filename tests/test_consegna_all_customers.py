"""One CONSEGNA rule for ELVY, MED and EL KAMAL (calculate/consegna.py).

The rule runs machine by machine.  The base is the machine's last delivery date (the Overview's Copertura fino al of the
colours already queued).  Up to 24 colours of the order on a machine are delivered 14 days after the base; more than that
after the days the dyeing takes (two colours a day, Fridays off) with no extra 14 days.  Rows dyed together are one colour,
every row of a machine gets the same date, a row without a machine is delivered 14 days from today.  The rule is exercised
on its own and end to end through the three Ordine pages.
"""
import datetime as dt
import time
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
import pytest

from calculate import situazione
from calculate.abbina_calculator import MACHINE_CODES
from calculate.consegna import (CONSEGNA_LEAD_DAYS, LEAD_COLOURS_LIMIT, ConsegnaPlanner, apply_order_consegna,
                                production_days_end)
from pipelines.ordine_kamal import OrdineKamalRow
from pipelines.ordini_elvy import OrdiniElvyRow, build_ordini_elvy_rows
from tests.test_elvy_conversion_prezzi import harness  # noqa: F401  (a fixture)
from tests.test_elvy_lot import _po_row
from tests.test_first_bagno_elvy_kamal import root  # noqa: F401  (a fixture)

MONDAY = dt.date(2026, 11, 9)
THURSDAY = dt.date(2026, 11, 12)


def test_the_lead_time_is_fourteen_days_and_twenty_four_colours_fit_in_it():
    assert CONSEGNA_LEAD_DAYS == 14 and LEAD_COLOURS_LIMIT == 24


def _many(count, machine=3308):
    """*count* different colours (each its own batch) on one machine."""
    return [(machine, ("colour", i)) for i in range(count)]


def test_a_row_without_a_machine_is_delivered_fourteen_days_from_today():
    planner = ConsegnaPlanner({}, today=MONDAY)
    assert planner.plan([(None, None), ("", None), ("not a machine", None)]) == [dt.date(2026, 11, 23)] * 3   # unreadable label: no machine


def test_up_to_twenty_four_colours_are_delivered_fourteen_days_after_the_machine_coverage():
    free = ConsegnaPlanner({}, today=MONDAY).plan(_many(24))
    assert free == [dt.date(2026, 11, 23)] * 24                          # a free machine: today + 14, whatever the count up to 24
    queued = ConsegnaPlanner({5: 8}, today=MONDAY).plan(_many(3, machine="3308"))      # machine 5 is busy until Thursday the 12th
    assert queued == [dt.date(2026, 11, 12) + dt.timedelta(days=14)] * 3


def test_the_base_is_the_coverage_of_the_colours_queued_before_the_order_not_of_the_new_ones():
    # 2 colours on machine 5 are done on Monday; the NEW colours do not move the base
    assert ConsegnaPlanner({5: 2}, today=MONDAY).plan(_many(2, machine=3308)) == [dt.date(2026, 11, 23)] * 2
    # 3 queued colours need a second day: Tuesday + 14
    assert ConsegnaPlanner({5: 3}, today=MONDAY).plan(_many(1, machine=3308)) == [dt.date(2026, 11, 24)]


def test_more_than_twenty_four_colours_take_the_dyeing_days_without_another_fourteen():
    plan = ConsegnaPlanner({}, today=MONDAY).plan(_many(25))
    # 25 colours = 13 dyeing days from Tuesday the 10th, Fridays (13th, 20th) off: the 13th day is Tuesday 24 November
    assert plan == [dt.date(2026, 11, 24)] * 25 and (plan[0] - MONDAY).days == 15
    sixty = ConsegnaPlanner({}, today=MONDAY).plan(_many(60))
    # 30 dyeing days, Fridays off (5 of them from Tuesday 10 Nov): 35 days after the base
    assert sixty == [MONDAY + dt.timedelta(days=35)] * 60 and sixty[0] == dt.date(2026, 12, 14)


def test_a_long_order_is_added_after_the_coverage_already_on_the_machine():
    plan = ConsegnaPlanner({5: 8}, today=MONDAY).plan(_many(60, machine=3308))        # base: Thursday 12 November
    assert plan == [production_days_end(dt.date(2026, 11, 12), 60)] * 60 and plan[0] > dt.date(2026, 12, 14)


def test_fridays_do_not_count_as_dyeing_days():
    # base Thursday: the first dyeing day is Friday (off), so 2 colours finish on Saturday, 4 colours on Sunday
    assert production_days_end(THURSDAY, 2) == dt.date(2026, 11, 14)
    assert production_days_end(THURSDAY, 4) == dt.date(2026, 11, 15)
    assert production_days_end(MONDAY, 60) == MONDAY + dt.timedelta(days=35)


def test_rows_dyed_together_are_one_colour_so_a_big_order_can_stay_inside_the_lead_time():
    items = [(3308, ("batch", i // 3)) for i in range(75)]                # 75 rows but 25 batches of 3 rows -> 25 colours
    assert ConsegnaPlanner({}, today=MONDAY).plan(items) == [dt.date(2026, 11, 24)] * 75
    items = [(3308, ("batch", i // 4)) for i in range(60)]                # 15 batches -> 15 colours -> fourteen days
    assert ConsegnaPlanner({}, today=MONDAY).plan(items) == [dt.date(2026, 11, 23)] * 60
    # a row without a batch key is a colour of its own
    assert ConsegnaPlanner({}, today=MONDAY).plan([(3308, None)] * 25) == [dt.date(2026, 11, 24)] * 25


def test_every_machine_is_judged_alone_with_its_own_coverage():
    items = _many(30, machine=3308) + _many(4, machine=3306)
    other = situazione.machine_number_from_label("3306")
    plan = ConsegnaPlanner({other: 10}, today=MONDAY).plan(items)
    long_machine, short_machine = plan[:30], plan[30:]
    assert set(long_machine) == {production_days_end(MONDAY, 30)}                      # the first machine is free, 30 colours > 24
    # the other machine has 10 colours queued: 5 dyeing days Mon-Thu + Sat (Friday off) = Saturday 14 Nov, then + 14 days
    assert set(short_machine) == {dt.date(2026, 11, 14) + dt.timedelta(days=14)}


def test_a_second_order_on_the_same_machine_starts_after_the_first_one():
    planner = ConsegnaPlanner({}, today=MONDAY)
    first = planner.plan(_many(4, machine=3308))
    second = planner.plan(_many(4, machine=3308))
    assert first == [dt.date(2026, 11, 23)] * 4 and second[0] > first[0]


def test_apply_order_consegna_gives_every_row_of_a_machine_the_same_midnight_date_and_the_day_before_for_riconsegna():
    rows = [OrdineKamalRow(macchina=3308), OrdineKamalRow(macchina=None), OrdineKamalRow(macchina=3308)]
    for index, row in enumerate(rows):
        row.bagno_group = ("g", index)
    apply_order_consegna(rows, {}, today=MONDAY)
    assert [r.data_consegna for r in rows] == [dt.datetime(2026, 11, 23)] * 3
    assert [r.data_riconsegna for r in rows] == [dt.datetime(2026, 11, 22)] * 3
    apply_order_consegna(rows, {5: 20}, today=MONDAY)             # a long queue pushes the machine out; the no-machine row stays
    assert rows[0].data_consegna == rows[2].data_consegna > dt.datetime(2026, 11, 23) and rows[1].data_consegna == dt.datetime(2026, 11, 23)


def test_kamal_rows_of_one_machine_batch_count_as_one_colour(monkeypatch):
    from pipelines.ordine_kamal import machine_batch_key

    same = [OrdineKamalRow(macchina=3308, coloredfm="11", titolo="80/2", batch_no=0) for _ in range(3)]
    other = OrdineKamalRow(macchina=3308, coloredfm="12", titolo="80/2", batch_no=0)
    again = OrdineKamalRow(macchina=3308, coloredfm="11", titolo="80/2", batch_no=1)           # same colour, the next machine batch
    nameless = OrdineKamalRow(macchina=3308, coloredfm="", colore_name="", titolo="80/2")
    assert len({machine_batch_key(r) for r in same}) == 1
    assert machine_batch_key(same[0]) != machine_batch_key(other) != machine_batch_key(again)
    assert machine_batch_key(nameless) is None


# ------------------------------------------------------------------------------ ELVY builder
@pytest.fixture()
def coverage_by_count(monkeypatch):
    """Deterministic coverage: N colours queued -> 2026-12-<N>."""
    monkeypatch.setattr(situazione, "machine_coverage_until", lambda count: f"2026-12-{int(count):02d}")


def _elvy_orders(count):
    rows = [_po_row("", pos=10 * (i + 1), colour=f"C{i}", coloredfm=str(100 + i), abbina="Machine 72 Cones") for i in range(count)]
    return rows


def test_the_elvy_builder_is_unchanged_without_machine_totals():
    out = build_ordini_elvy_rows(_elvy_orders(3))
    expected = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=14)
    assert {r.data_consegna for r in out} == {expected}


def test_the_elvy_builder_follows_machine_coverage_when_totals_are_given(coverage_by_count):
    machine = situazione.machine_number_from_label(str(MACHINE_CODES[72]))
    out = build_ordini_elvy_rows(_elvy_orders(3), machine_totals={machine: 4})        # 4 colours queued: covered until 2026-12-04
    assert [r.macchina for r in out] == [MACHINE_CODES[72]] * 3
    # the three new colours do not move the base: all three rows get coverage + 14 days
    assert [r.data_consegna for r in out] == [dt.datetime(2026, 12, 18)] * 3
    assert [r.data_riconsegna for r in out] == [dt.datetime(2026, 12, 17)] * 3


# ------------------------------------------------------------- the three Ordine pages, end to end
def _expected_consegna(machine_codes):
    """CONSEGNA the rule gives for the file's machine column when machine n already has n colours queued (the patched
    coverage of n colours is 2026-12-n): coverage + 14 days for a machine, today + 14 for a row without one."""
    out = []
    for code in machine_codes:
        number = situazione.machine_number_from_label(str(code)) if code else None
        out.append(dt.datetime(2026, 12, number) + dt.timedelta(days=14) if number
                   else dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=14))
    return out


BASELINE = {n: n for n in range(3, 13)}


def _column(ws, name):
    header = [c.value for c in ws[1]]
    return [ws.cell(r, header.index(name) + 1).value for r in range(2, ws.max_row + 1)]


def test_ordine_elvy_page_sends_the_machine_coverage_to_the_workbook_and_the_erp_file(harness, tmp_path, coverage_by_count):  # noqa: F811
    ui, root_window = harness
    erp_dir = tmp_path / "erp"
    erp_dir.mkdir()
    ui._run_po_conversion([tmp_path / "a.pdf", tmp_path / "b.pdf"], tmp_path, False, True, False, erp_dir, None,
                          machine_totals=BASELINE)
    for _ in range(20):
        root_window.update()
        time.sleep(0.01)
    assert ui.done == ([], 2)
    erp = openpyxl.load_workbook(erp_dir / "EXCEL PER ORDINE VENDITA EGITTO.xlsx")["Foglio1"]
    machines = _column(erp, "GRUPPO MACCHINA")
    expected = _expected_consegna(machines)
    assert _column(erp, "CONSEGNA") == expected
    assert _column(erp, "DATA RICONSEGNA") == [d - dt.timedelta(days=1) for d in expected]
    # the "Ordini ELVY" sheet of the order workbook shows the very same dates
    sheet = openpyxl.load_workbook(tmp_path / "Ordine_Elvy.xlsx")["Ordini ELVY"]
    assert _column(sheet, "CONSEGNA") == expected


def test_ordine_elvy_page_reads_the_overview_on_the_ui_thread_and_survives_a_failure(monkeypatch):
    import inspect

    from gui.workflows import purchase_orders

    source = inspect.getsource(purchase_orders.PurchaseOrderWorkflowMixin)
    assert "machine_totals_for_med()" in source and "machine_totals," in source   # read before the worker starts
    assert source.count("machine_totals=machine_totals") >= 3                      # both exporters + the ERP rows


def _kamal_tab(root_window, monkeypatch, provider=None):
    from gui.tabs import kamal_tab

    monkeypatch.setattr(kamal_tab, "load_settings", lambda: {})
    monkeypatch.setattr(kamal_tab, "save_settings", lambda prefs: None)
    return kamal_tab, kamal_tab.KamalTab(root_window, machine_totals_provider=provider)


def test_kamal_tab_takes_the_machine_totals_when_convert_is_pressed(root, monkeypatch, tmp_path):  # noqa: F811
    kamal_tab, tab = _kamal_tab(root, monkeypatch, provider=lambda: {5: 3})
    tab._pdf_paths, tab._output_path, tab._shared_dfm_path = [tmp_path / "x.pdf"], tmp_path / "o.xlsx", "dfm"
    with patch.object(kamal_tab.threading, "Thread") as thread:
        tab._on_convert()
    assert thread.called and tab._machine_totals_snapshot == {5: 3}


def test_kamal_tab_converts_even_when_the_overview_cannot_be_read(root, monkeypatch, tmp_path):  # noqa: F811
    def broken():
        raise RuntimeError("no schedule")

    kamal_tab, tab = _kamal_tab(root, monkeypatch, provider=broken)
    tab._pdf_paths, tab._output_path, tab._shared_dfm_path = [tmp_path / "x.pdf"], tmp_path / "o.xlsx", "dfm"
    with patch.object(kamal_tab.threading, "Thread") as thread:
        tab._on_convert()
    assert thread.called and tab._machine_totals_snapshot == {}


def test_kamal_conversion_writes_machine_coverage_dates_in_the_workbook_and_the_erp_file(root, monkeypatch, tmp_path, coverage_by_count):  # noqa: F811
    import pandas as pd

    from parsers.kamal_parser import KamalOrderRow

    kamal_tab, tab = _kamal_tab(root, monkeypatch)
    rows = [KamalOrderRow(reply_no="98", order_date="2026/07/20", sender_msg_no="MSG1", coloredfm="11", peso_kg=10),
            KamalOrderRow(reply_no="98", order_date="2026/07/20", sender_msg_no="MSG1", coloredfm="12", peso_kg=5)]
    monkeypatch.setattr(kamal_tab, "KamalParser", lambda path: SimpleNamespace(parse=lambda: rows))
    monkeypatch.setattr(kamal_tab, "load_dfm_entries_by_prefix", lambda prefix: [{"articolo": "C1700001", "titolo": "80/2"}])
    stock = pd.DataFrame([{"articolo": "G1700001", "titolo": "80/2", "partita": "777", "mag_rocche": 50, "mag_peso": 500.0}])
    monkeypatch.setattr(kamal_tab.magazino_logic, "load_magazino_snapshot", lambda prefix=None: (stock, []))
    monkeypatch.setattr(kamal_tab.lotti_logic, "load_lotti_snapshot", lambda prefix=None: (pd.DataFrame(), []))
    erp_dir, filato_dir = tmp_path / "erp", tmp_path / "filato"
    erp_dir.mkdir()
    filato_dir.mkdir()
    tab._pdf_paths, tab._output_path = [tmp_path / "x.pdf"], tmp_path / "Ordine_Kamal.xlsx"
    tab._kamal_erp_export_dir, tab._kamal_filato_export_dir = erp_dir, filato_dir
    tab._machine_totals_snapshot = BASELINE
    tab.after = lambda *a, **k: None
    tab._set_status = lambda text: None
    tab._run_conversion()

    erp = openpyxl.load_workbook(erp_dir / "EXCEL PER ORDINE VENDITA EGITTO.xlsx")["Foglio1"]
    expected = _expected_consegna(_column(erp, "GRUPPO MACCHINA"))
    assert _column(erp, "CONSEGNA") == expected
    sheet = openpyxl.load_workbook(tmp_path / "Ordine_Kamal.xlsx")["Ordine Kamal"]
    assert _column(sheet, "CONSEGNA") == expected


def test_a_kamal_conversion_without_machine_totals_keeps_today_plus_fourteen(root, monkeypatch, tmp_path):  # noqa: F811
    kamal_tab, tab = _kamal_tab(root, monkeypatch)
    assert tab._machine_totals_snapshot is None          # nothing taken yet -> the exporters keep the flat rule

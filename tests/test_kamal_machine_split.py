"""Ordine Kamal: a colour bigger than the largest machine is split over the FEWEST machines, and the client code is 3019.

The rule (owner): 1056 > 672, the largest machine -> take 672 off, see where the rest (384) fits, from the largest machine to the
smallest -> machines 672 and 384.  The rest goes to the smallest machine that holds it (730 -> 672 + 72).
"""
import random
from datetime import datetime

import openpyxl
import pytest

from calculate.abbina_calculator import MACHINE_CAPACITIES, plan_machine_batches
from parsers.kamal_parser import KamalOrderRow
from pipelines import ordine_kamal
from pipelines.ordine_kamal import CLIENTE_CODE, OrdineKamalRow, assign_ordine_kamal_machines, build_ordine_kamal_rows


def row(kg, color="11", titolo="50/1", source=-1):
    return OrdineKamalRow(coloredfm=color, titolo=titolo, peso_kg=kg, source_row_index=source)


# ------------------------------------------------------------------ the client code
def test_the_client_code_of_kamal_is_3019():
    assert CLIENTE_CODE == 3019 and OrdineKamalRow().cliente == 3019
    parsed = [KamalOrderRow(reply_no="1", order_date="2026/07/20", coloredfm="11", titolo="50/1", peso_kg=10)]
    assert build_ordine_kamal_rows(parsed, [{"articolo": "C1700001", "titolo": "50/1"}])[0].cliente == 3019


def test_the_client_code_reaches_the_workbook(tmp_path):
    from exporters.kamal_excel_exporter import KamalExcelExporter
    out = tmp_path / "k.xlsx"
    KamalExcelExporter([KamalOrderRow(titolo="50/1", colore_name="X", coloredfm="11", peso_kg=10, order_date="2026/10/20", reply_no="1")], out,
                       dfm_c170_entries=[]).export()
    sheet = openpyxl.load_workbook(out)["Ordine Kamal"]
    header = [c.value for c in sheet[1]]
    assert sheet.cell(row=2, column=header.index("CLIENTE") + 1).value == 3019


# ------------------------------------------------------------------ the plan
@pytest.mark.parametrize("total, plan", [
    (1056, [672, 384]), (730, [672, 72]), (700, [672, 32]), (1400, [672, 672, 56]), (1344, [672, 672]), (1345, [672, 672, 6]),
    (673, [672, 6]), (672, [672]), (385, [672]), (384, [384]), (5, [6]), (1056.5, [672, 672]), (2016, [672, 672, 672]),
])
def test_the_plan_takes_the_largest_machine_off_and_gives_the_rest_the_smallest_machine_that_holds_it(total, plan):
    assert plan_machine_batches(total) == plan


def test_the_plan_always_holds_the_quantity_with_the_fewest_machines():
    rng = random.Random(5)
    largest = MACHINE_CAPACITIES[-1]
    for _ in range(300):
        total = round(rng.uniform(1, 6000), 1)
        plan = plan_machine_batches(total)
        assert sum(plan) >= total - 1e-9
        assert len(plan) == -(-total // largest) or abs(len(plan) - total / largest) < 1       # ceil(total / largest)
        assert plan == sorted(plan, reverse=True) and all(c in MACHINE_CAPACITIES for c in plan)
        assert sum(plan) - total < largest                                                   # never a whole machine too many


# ------------------------------------------------------------------ the assignment
def test_one_line_of_1056_becomes_672_and_384():
    rows = [row(1056, source=0)]
    assign_ordine_kamal_machines(rows)
    assert [(r.peso_kg, r.abbina, r.batch_no) for r in rows] == [(672, "Machine 672 Cones", 0), (384, "Machine 384 Cones", 1)]
    assert [r.source_row_index for r in rows] == [0, 0]                                          # both come from the same PDF line
    assert rows[0].macchina != rows[1].macchina and None not in (rows[0].macchina, rows[1].macchina)


def test_lines_that_fit_exactly_are_not_cut():
    rows = [row(672, source=0), row(384, source=1)]
    assign_ordine_kamal_machines(rows)
    assert [(r.peso_kg, r.abbina) for r in rows] == [(672, "Machine 672 Cones"), (384, "Machine 384 Cones")] and len(rows) == 2


def test_a_line_that_straddles_two_machines_is_cut_in_two_and_keeps_its_place():
    rows = [row(400, source=0), row(300, source=1), row(30, source=2)]
    assign_ordine_kamal_machines(rows)
    assert [(r.peso_kg, r.abbina, r.source_row_index) for r in rows] == [
        (400, "Machine 672 Cones", 0), (272, "Machine 672 Cones", 1), (28, "Machine 72 Cones", 1), (30, "Machine 72 Cones", 2)]


def test_a_cut_line_keeps_every_other_field():
    original = OrdineKamalRow(coloredfm="11", titolo="50/1", peso_kg=1056, commento="PG-7-ORD.nr.2026(LETTER 98)", articolo_delta="C1700001",
                              data_consegna=datetime(2026, 12, 1), colore_name="Navy", order_no="28", sender_msg_no="55", source_row_index=3)
    rows = [original]
    assign_ordine_kamal_machines(rows)
    first, second = rows
    assert first.peso_kg == 672 and second.peso_kg == 384                                    # (the pipeline works on copies of an oversized line)
    for field in ("coloredfm", "titolo", "commento", "articolo_delta", "data_consegna", "colore_name", "order_no", "sender_msg_no", "cliente"):
        assert getattr(first, field) == getattr(second, field), field


def test_other_colours_and_unassigned_lines_keep_their_place_and_value():
    rows = [row(10, "22", source=0), row(1000, "11", source=1), row(5, "22", source=2), OrdineKamalRow(peso_kg=3, source_row_index=3)]
    assign_ordine_kamal_machines(rows)
    assert [(r.coloredfm, r.peso_kg, r.source_row_index) for r in rows] == [("22", 10, 0), ("11", 672, 1), ("11", 328, 1), ("22", 5, 2), ("", 3, 3)]
    # the repo groups only CONSECUTIVE lines of a colour: the two "22" lines are separated by colour 11, so each is its own group
    assert rows[0].abbina == "Machine 24 Cones" and rows[3].abbina == "Machine 6 Cones" and rows[4].abbina == ""    # no colour: untouched


def test_a_total_that_fits_the_largest_machine_is_not_changed():
    rows = [row(300), row(300), row(72)]
    assign_ordine_kamal_machines(rows)
    assert len(rows) == 3 and {r.abbina for r in rows} == {"Machine 672 Cones"} and [r.peso_kg for r in rows] == [300, 300, 72]


def test_quantities_and_machines_add_up_for_any_mix_of_lines():
    rng = random.Random(11)
    for _ in range(200):
        quantities = [round(rng.uniform(0.5, 900), 1) for _ in range(rng.randint(1, 8))]
        rows = [row(q, source=i) for i, q in enumerate(quantities)]
        assign_ordine_kamal_machines(rows)
        assert round(sum(r.peso_kg for r in rows), 3) == round(sum(quantities), 3)             # nothing lost, nothing added
        assert [r.source_row_index for r in rows] == sorted(r.source_row_index for r in rows)           # the order of the lines is kept
        plan = plan_machine_batches(sum(quantities))
        loads = {}
        for r in rows:
            loads[r.batch_no] = loads.get(r.batch_no, 0) + r.peso_kg
        assert len(loads) <= len(plan) and max(loads) < len(plan)
        for batch, load in loads.items():
            capacity = int(next(r.abbina for r in rows if r.batch_no == batch).split()[1])
            assert load <= capacity + 1e-6                                                      # no machine is overfilled


def test_the_earlier_whole_line_rule_can_be_switched_back_on(monkeypatch):
    monkeypatch.setattr(ordine_kamal, "SPLIT_OVER_FEWEST_MACHINES", False)
    rows = [row(400), row(300), row(30)]
    assign_ordine_kamal_machines(rows)
    assert [r.abbina for r in rows] == ["Machine 672 Cones", "Machine 384 Cones", "Machine 384 Cones"] and len(rows) == 3


# ------------------------------------------------------------------ the workbook
def test_the_workbook_shows_the_two_machines_and_the_two_lines(tmp_path):
    from exporters.kamal_excel_exporter import KamalExcelExporter
    out = tmp_path / "k.xlsx"
    parsed = [KamalOrderRow(titolo="50/1", colore_name="NAVY", coloredfm="11", peso_kg=1056, order_date="2026/10/20", reply_no="108"),
              KamalOrderRow(titolo="50/1", colore_name="RED", coloredfm="22", peso_kg=10, order_date="2026/10/20", reply_no="108")]
    KamalExcelExporter(parsed, out, dfm_c170_entries=[]).export()
    book = openpyxl.load_workbook(out)
    ordine = book["Ordine Kamal"]
    header = [c.value for c in ordine[1]]
    qty, group = header.index("Q.TA") + 1, header.index("GRUPPO MACCHINA") + 1
    lines = [(ordine.cell(row=r, column=qty).value, ordine.cell(row=r, column=group).value) for r in range(2, ordine.max_row + 1)]
    assert [q for q, _ in lines] == [672, 384, 10] and len({g for g, _ in lines[:2]}) == 2
    assert parsed[0].abbina == "Machine 672 Cones + Machine 384 Cones" and parsed[1].abbina == "Machine 24 Cones"
    raw = book["Kamal Order"]
    raw_header = [c.value for c in raw[1]]
    abbina_values = [raw.cell(row=r, column=raw_header.index("ABBINA") + 1).value for r in range(2, raw.max_row + 1)] if "ABBINA" in raw_header else None
    assert abbina_values is None or abbina_values[0] == "Machine 672 Cones + Machine 384 Cones"

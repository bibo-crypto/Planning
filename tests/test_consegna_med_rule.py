"""Ordine MED CONSEGNA: the machine-by-machine rule, the ABBIN batches and the customer's requested date."""
from datetime import date, datetime, timedelta

from calculate.consegna import production_days_end
from pipelines.ordine_med import OrdineMedRow, _colour_batch_keys, assign_consegna, compute_data_riconsegna

TODAY = datetime.now().date()


def _row(number, machine=3308, abbin=None, requested=None):
    return OrdineMedRow(riga=number, code_org="C1", titolo="", descr_col="", articolo="C1", colore=str(number), rocc=10,
                        abbin=abbin, consegna_input=requested, pt_grg="", pt_med="", polmoni="", cliente_note="",
                        nota_grg="", nota_col="", kg_note="", fabb="", prezz_note="", gruppo_macchina=machine)


def test_abbin_batches_are_one_colour_and_zero_is_a_colour_of_its_own():
    rows = [_row(1, abbin=0), _row(2, abbin=0), _row(3, abbin=5), _row(4, abbin=5), _row(5, abbin=5), _row(6, abbin=7), _row(7, abbin=5)]
    keys = _colour_batch_keys(rows)
    assert len(set(keys)) == 5 and keys[2] == keys[3] == keys[4] and keys[0] != keys[1] and keys[6] != keys[2]


def test_up_to_twenty_four_colours_are_delivered_fourteen_days_after_today_on_a_free_machine():
    rows = [_row(i) for i in range(1, 25)]
    assign_consegna(rows, {})
    assert {r.consegna.date() for r in rows} == {TODAY + timedelta(days=14)}


def test_more_than_twenty_four_colours_take_the_dyeing_days_and_every_row_gets_the_same_date():
    rows = [_row(i) for i in range(1, 61)]
    assign_consegna(rows, {})
    assert {r.consegna.date() for r in rows} == {production_days_end(TODAY, 60)}
    assert production_days_end(TODAY, 60) - TODAY >= timedelta(days=34)           # 30 dyeing days + the Fridays


def test_rows_dyed_together_do_not_push_the_order_past_the_lead_time():
    rows = [_row(i, abbin=1 + (i - 1) // 4) for i in range(1, 61)]                # 60 rows in 15 ABBIN batches
    assign_consegna(rows, {})
    assert {r.consegna.date() for r in rows} == {TODAY + timedelta(days=14)}


def test_the_customers_date_is_kept_when_later_and_replaced_when_earlier_or_empty():
    ours = TODAY + timedelta(days=14)
    rows = [_row(1, requested=datetime.combine(ours + timedelta(days=9), datetime.min.time())),
            _row(2, requested=datetime.combine(ours - timedelta(days=5), datetime.min.time())),
            _row(3, requested=None), _row(4, requested="")]
    assign_consegna(rows, {})
    compute_data_riconsegna(rows)
    assert [r.consegna.date() for r in rows] == [ours + timedelta(days=9), ours, ours, ours]
    assert rows[0].data_riconsegna.date() == ours + timedelta(days=8)


def test_each_machine_is_planned_alone():
    rows = [_row(i, machine=3308) for i in range(1, 31)] + [_row(40 + i, machine=3306) for i in range(1, 5)]
    assign_consegna(rows, {})
    assert {r.consegna.date() for r in rows[:30]} == {production_days_end(TODAY, 30)}
    assert {r.consegna.date() for r in rows[30:]} == {TODAY + timedelta(days=14)}

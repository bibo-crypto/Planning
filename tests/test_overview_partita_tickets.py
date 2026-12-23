"""Overview 'partita tickets': every Partita lands in ONE of Pronte da spedire / In attesa di filato / In Q.C / Da Tingere
(the rows that need a look are flagged 'Check'), counted by Partita."""
from datetime import datetime

import pandas as pd
import pytest

from gui.tabs import overview_tab as ov

NOW = datetime(2026, 12, 22, 9, 0)


def _row(partita, new_comment="", comment="", **kw):
    row = {"cliente": "MED", "articolo": "C010877S", "titolo": "0070", "codice": "1", "colore": "BLU", "ordine": "5481",
           "riga": "1", "partita": partita, "rocche": 10, "mc": "8", "bagno": "T1968", "new_comment": new_comment,
           "comment": comment, "cq": "", "data_qualita": None, "data_uscita": None}
    row.update(kw)
    return row


@pytest.fixture(autouse=True)
def timeline(monkeypatch):
    blocks = {"blocks": pd.DataFrame(columns=["bagno", "status"])}
    monkeypatch.setattr(ov.machine_timeline, "build_blocks", lambda situation, copertura, now=None: blocks["blocks"])
    return blocks


def _partite(frame):
    return sorted(frame["partita"].astype(str)) if not frame.empty else []


def _tickets(rows, copertura=None):
    return ov.build_overview_partita_tickets(pd.DataFrame(rows), copertura if copertura is not None else pd.DataFrame(), now=NOW)


def test_each_partita_is_in_exactly_one_ticket():
    rows = [
        _row("P-READY", "Pronto da spedire"),
        _row("P-QC", "C.Q", cq="OO"),
        _row("P-YARN", "Filato", comment="PG-X-PO-1"),
        _row("P-DYE", "In Macc."),
        _row("P-BLANK", ""),
    ]
    ready, shortage, qc, dyeing = _tickets(rows)
    assert _partite(ready) == ["P-READY"] and _partite(shortage) == ["P-YARN"] and _partite(qc) == ["P-QC"]
    assert _partite(dyeing) == ["P-BLANK", "P-DYE"]
    seen = [*_partite(ready), *_partite(shortage), *_partite(qc), *_partite(dyeing)]
    assert len(seen) == len(set(seen)) == 5


def test_a_blank_new_comment_is_flagged_check_and_a_dyeing_status_is_kept():
    _, _, _, dyeing = _tickets([_row("P-BLANK", ""), _row("P-DYE", "In Macc.")])
    status = dict(zip(dyeing["partita"], dyeing["new_comment"]))
    assert status["P-BLANK"] == "Check"
    assert status["P-DYE"] == "Check"          # "In Macc." without an active bagno on the Machine Timeline is not trusted


def test_a_dyeing_status_stays_when_the_machine_timeline_shows_the_bagno_running(timeline):
    timeline["blocks"] = pd.DataFrame([{"bagno": "T1968", "status": "running"}])
    _, _, _, dyeing = _tickets([_row("P-DYE", "In Macc.")])
    assert dyeing["new_comment"].tolist() == ["In Macc."]


def test_a_bagno_finished_on_the_machine_moves_the_partita_from_dyeing_to_qc(timeline):
    timeline["blocks"] = pd.DataFrame([{"bagno": "T1968", "status": "done"}])
    copertura = pd.DataFrame([{"bagno": "T1968", "batch_end": datetime(2026, 12, 20)}])
    _, _, qc, dyeing = _tickets([_row("P-DYE", "In Macc.", cq="OO")], copertura)
    assert dyeing.empty and _partite(qc) == ["P-DYE"]


def test_a_finished_bagno_that_quality_does_not_wait_for_is_flagged_check_not_dropped(timeline):
    timeline["blocks"] = pd.DataFrame([{"bagno": "T1968", "status": "done"}])
    _, _, qc, dyeing = _tickets([_row("P-DYE", "In Macc.")])            # not C.Q "OO": no ticket claims it
    assert qc.empty and _partite(dyeing) == ["P-DYE"] and dyeing["new_comment"].tolist() == ["Check"]


def test_ready_needs_no_invoice_and_a_quality_date_older_than_three_days():
    rows = [
        _row("P-OLD", "", cq="AA", data_qualita=datetime(2026, 12, 10)),
        _row("P-FRESH", "", cq="AA", data_qualita=datetime(2026, 12, 21)),
        _row("P-SHIPPED", "", cq="AA", data_qualita=datetime(2026, 12, 10), data_uscita=datetime(2026, 12, 15)),
    ]
    ready, _, _, dyeing = _tickets(rows)
    assert _partite(ready) == ["P-OLD"]
    assert "P-OLD" not in _partite(dyeing)                     # a Partita is never in two tickets


def test_a_partita_in_qc_is_not_also_ready_or_waiting_for_yarn():
    rows = [_row("P1", "C.Q", cq="OO", comment="PG-X-PO-1")]
    ready, shortage, qc, dyeing = _tickets(rows)
    assert _partite(qc) == ["P1"] and shortage.empty and ready.empty and dyeing.empty


def test_a_partita_no_ticket_claims_is_flagged_check_instead_of_disappearing():
    _, _, _, dyeing = _tickets([_row("P-ODD", "Qualcosa di nuovo")])
    assert _partite(dyeing) == ["P-ODD"] and dyeing["new_comment"].tolist() == ["Check"]


def test_the_cards_count_partite_not_rows():
    rows = [_row("P1", "Pronto da spedire"), _row("P1", "Pronto da spedire", colore="ROSSO"), _row("P2", "In Macc.")]
    ready, *_ = _tickets(rows)
    assert len(ready) == 2 and ov._partita_count(ready) == 1
    assert ov._partita_count(pd.DataFrame(rows)) == 2


def test_an_empty_situation_gives_four_empty_tickets():
    ready, shortage, qc, dyeing = ov.build_overview_partita_tickets(pd.DataFrame(), pd.DataFrame(), now=NOW)
    assert ready.empty and shortage.empty and qc.empty and dyeing.empty and list(dyeing.columns) == ov.DYEING_TICKET_COLUMNS

import pandas as pd

from calculate.situazione import compute_raw_yarn_matches


def test_filato_status_rows_are_matched_without_a_pgx_comment():
    rows = pd.DataFrame([
        {"articolo": "C010032S", "new_comment": "Filato", "rocche": 5},
        {"articolo": "C010032S", "new_comment": "C.Q", "rocche": 5},
    ])
    stock = pd.DataFrame([
        {"articolo": "G010032S", "partita": "P1", "mag_rocche": 5},
    ])

    matches = compute_raw_yarn_matches(rows, stock)

    assert matches.tolist() == ["G010032S / P1", ""]

from datetime import datetime

import pytest

from app.ingest.build import judge_factor, rename_map
from app.market.adjust import parse_subject, rights_factor


@pytest.mark.parametrize(
    "subject, kind, factor",
    [
        ("Bonus 1:1", "BONUS", 0.5),
        ("Bonus 1:2", "BONUS", 2 / 3),
        ("Bonus 3:1", "BONUS", 0.25),
        (
            "Face Value Split (Sub-Division) - From Rs 5/- Per Share To Re 1/- Per Share",
            "SPLIT",
            0.2,
        ),
        (
            "Face Value Split (Sub-Division) - From Rs10/- Per Share To Rs 2/- Per Share",
            "SPLIT",
            0.2,
        ),
        ("Scheme Of Arrangement - Bonus Ncrps 4:1", "OTHER", None),
        ("Bonus Ncrps 4:1", "OTHER", None),
        ("Demerger", "DEMERGER", None),
        ("Interim Dividend - Rs 5 Per Share", "DIVIDEND", None),
        ("Annual General Meeting", "OTHER", None),
        ("Buy Back", "OTHER", None),
    ],
)
def test_parse_subject(subject, kind, factor):
    action = parse_subject(subject)
    assert action.kind == kind
    assert action.factor == (pytest.approx(factor) if factor else None)


def test_rights_terms_and_factor():
    a = parse_subject("Rights 1:6 @ Premium Rs 49/-")
    assert (a.kind, a.ratio_new, a.ratio_held, a.premium) == ("RIGHTS", 1, 6, 49)
    # (6 x 120 + 1 x 50) / 7 = 110
    assert rights_factor(a, prev_close=120, face_value=1) == pytest.approx(110 / 120)
    # Issue price above market must not raise earlier prices.
    assert rights_factor(a, prev_close=40, face_value=1) == 1.0


def test_judge_factor():
    assert judge_factor({"BONUS"}, 0.5, 0.503) == (0.5, "applied")  # RELIANCE, Oct 2024
    assert judge_factor({"BONUS"}, 0.5, 1.01) == (1.0, "rejected")
    assert judge_factor({"DEMERGER"}, 1.0, 0.7) == (0.7, "estimated")
    assert judge_factor({"DEMERGER"}, 1.0, 1.01) == (1.0, "applied")


def test_rename_map_follows_chains_but_not_earlier_reuse():
    d = datetime
    got = rename_map([("A", "B", d(2022, 1, 1)), ("B", "C", d(2023, 1, 1))])
    assert ("A", d(2022, 1, 1), "C") in got and ("B", d(2023, 1, 1), "C") in got
    # B was retired before A took the name: A stays B.
    got = rename_map([("B", "Z", d(2021, 1, 1)), ("A", "B", d(2022, 1, 1))])
    assert ("A", d(2022, 1, 1), "B") in got

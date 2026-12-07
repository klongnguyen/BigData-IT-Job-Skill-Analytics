"""Tests for the posting feature rules, the SQLite layer and the dashboard pages."""

import numpy as np
import pandas as pd
import pytest

from skill_radar import db
from skill_radar.process import features as F


# ------------------------------------------------------------- features
@pytest.mark.parametrize("text, expected", [
    ("Acme | Remote (US) | Python", True),
    ("We are fully REMOTE", True),
    ("Onsite only, no remote", False),
    ("Remote: No", False),
    ("Remote work is not possible", False),
    ("Come to the office", False),
])
def test_remote_flag(text, expected):
    assert F.extract_features(text)["is_remote"] is expected


@pytest.mark.parametrize("text, expected", [
    ("$120k-$160k plus equity", 140.0),
    ("Salary: $95K", 95.0),
    ("$120,000 - $160,000", 140.0),
    ("$100-150k", 125.0),
    ("raised $20,000,000 in funding", None),        # funding, not pay
    ("We raised $5M", None),
    ("$10k stipend", None),                         # below the plausible annual range
    ("$900k", None),                                # above the plausible annual range
    ("no figures here", None),
])
def test_salary_usd_k(text, expected):
    assert F.salary_usd_k(text) == expected


def test_salary_flag_includes_other_currencies_but_usd_value_does_not():
    f = F.extract_features("London | £60k-£80k")
    assert f["has_salary"] is True and f["salary_usd_k"] is None


def test_seniority_and_contract_flags():
    f = F.extract_features("Senior Backend Engineer, contract, intern welcome")
    assert f["is_senior"] and f["is_contract"] and f["is_intern"] and not f["is_junior"]
    assert not F.extract_features("We build smart contract tooling")["is_contract"]
    assert not F.extract_features("Our staff is friendly")["is_senior"]


def test_location_prefers_the_earliest_city_in_the_header():
    assert F.locate("Foo | San Francisco or New York") == ("San Francisco", "NA")
    assert F.locate("Foo | NYC | Remote") == ("New York", "NA")
    assert F.locate("Foo | Europe | Python") == (None, "EU")
    assert F.locate("Foo | Remote | Python") == (None, "UNKNOWN")
    assert F.locate("x" * 300 + " London") == (None, "UNKNOWN")        # only the header counts


def test_company_is_the_first_field_of_pipe_postings_only():
    assert F.company_of("Acme (YC S12) | London | Python") == "Acme"
    assert F.company_of("Senior Software Engineer | London | Python") is None   # job title, not a company
    assert F.company_of("We are hiring Python developers in London") is None     # not pipe-formatted


# ------------------------------------------------------------ sqlite
def test_write_read_roundtrip_and_indexes(tmp_path):
    frame = pd.DataFrame({"a": [1, 2], "flag": [True, False], "name": ["x", None]})
    with db.session(tmp_path / "t.db") as conn:
        assert db.write_table(conn, "t", frame, indexes=["a"]) == 2
        db.kv_write(conn, "info", {"k": 1.5, "s": "text"})
    with db.session(tmp_path / "t.db", readonly=True) as conn:
        back = db.read_sql(conn, "SELECT * FROM t ORDER BY a")
        assert back.flag.tolist() == [1, 0] and back.name.isna().tolist() == [False, True]
        assert db.kv_read(conn, "info") == {"k": "1.5", "s": "text"}
        assert db.has_table(conn, "t") and not db.has_table(conn, "missing")
        with pytest.raises(Exception):
            conn.execute("DROP TABLE t")                                 # read-only connection must refuse writes


def test_readonly_requires_an_existing_database(tmp_path):
    with pytest.raises(FileNotFoundError):
        db.connect(tmp_path / "nope.db", readonly=True)


# ------------------------------------------------------------------- ui
@pytest.mark.parametrize("module", ["overview", "forecast", "infra"])
def test_every_dashboard_page_imports(module):
    """A syntax or import error in a page would stop the whole dashboard from starting."""
    import importlib
    importlib.import_module(f"skill_radar.ui.pages.{module}")


def test_forecast_direction_metrics():
    from skill_radar.ui.pages import forecast as FC
    table = pd.DataFrame({
        "base": [0.10, 0.10, 0.10, 0.10],
        # actual labels: Fading (-2 pp), Stable (0), Rising (+2 pp), Rising (+2 pp)
        "target_share": [0.08, 0.10, 0.12, 0.12],
        # predicted:     Fading, Stable, Stable, Rising
        "pred_share": [0.08, 0.10, 0.10, 0.12],
    })
    per_class, summary = FC.direction_metrics(table, "pred_share", band=1.0)
    by_lbl = per_class.set_index("label")
    assert by_lbl.loc["Fading", "precision"] == pytest.approx(1.0)
    assert by_lbl.loc["Fading", "recall"] == pytest.approx(1.0)
    assert by_lbl.loc["Stable", "precision"] == pytest.approx(0.5)
    assert by_lbl.loc["Stable", "recall"] == pytest.approx(1.0)
    assert by_lbl.loc["Rising", "precision"] == pytest.approx(1.0)
    assert by_lbl.loc["Rising", "recall"] == pytest.approx(0.5)
    assert summary["accuracy"] == pytest.approx(0.75)
    assert summary["macro_precision"] == pytest.approx((1.0 + 0.5 + 1.0) / 3)
    assert summary["macro_recall"] == pytest.approx((1.0 + 1.0 + 0.5) / 3)
    _, base = FC.direction_metrics(table, None, band=1.0)
    assert base["accuracy"] == pytest.approx(0.25)

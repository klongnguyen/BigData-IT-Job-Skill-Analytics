"""Tests for the skill taxonomy and the Spark flow (silver rules, gold SQL features, model protocol)."""

import numpy as np
import pandas as pd
import pytest

from skill_radar.flow import model as MD
from skill_radar.flow.silver import thread_month
from skill_radar.taxonomy import BY_ID, SKILLS, clean_html, extract_skills


def skills(text):
    return extract_skills(clean_html(text))


# --------------------------------------------------------------- taxonomy
@pytest.mark.parametrize("text, expected", [
    ("We use Swift.", {"swift"}),
    ("Built with Go.", {"go"}),
    ("Go to market, go-to-market strategy", set()),
    ("Node.js and jQuery.js", {"node", "jquery"}),                 # ".js" must not mean javascript
    ("Java. Not javascript", {"java", "javascript"}),
    ("PostgreSQL and MySQL, not NoSQL", {"postgresql", "mysql"}),  # "sql" must not fire inside names
    ("React Native app; React.js too", {"reactnative", "react"}),
    ("C++ and C# developers", {"cpp", "csharp"}),
    ("Spark SQL, pyspark", {"spark", "sql"}),
    ("our RAG pipeline.", {"rag"}),
    ("Kubernetes (k8s) on AWS", {"kubernetes", "aws"}),
    ("We are a great team", set()),
])
def test_extraction_rules(text, expected):
    assert set(skills(text)) == expected


def test_html_is_stripped_before_entities_are_decoded():
    raw = 'Acme | Remote<p>Python &#x2F; Django &amp; Postgres &lt;3 <a href="x">link</a>'
    cleaned = clean_html(raw)
    assert "<" not in cleaned.replace("<3", "") and "Python / Django & Postgres <3" in cleaned


def test_taxonomy_is_well_formed():
    assert len({s["id"] for s in SKILLS}) == len(SKILLS)
    assert all(s["aliases"] and s["category"] for s in SKILLS)
    assert BY_ID["python"]["se_tag"] == "python" and BY_ID["react"]["npm"] == "react"


# ------------------------------------------------------------ silver
def test_thread_month_uses_title_not_creation_date():
    assert thread_month("Ask HN: Who is hiring? (April 2011)", 1301529600) == "2011-04"     # created 2011-03-31
    assert thread_month("Ask HN: Who is hiring?", 1301529600) == "2011-03"


# ------------------------------------------------------------- model
def test_direction_label_uses_the_band():
    assert MD.label_of([1.5, 0.4, -0.2, -1.01]).tolist() == ["Rising", "Stable", "Stable", "Fading"]


def test_macro_f1_hand_calculation():
    obs = np.array(["Rising", "Stable", "Fading", "Stable"])
    pred = np.array(["Rising", "Rising", "Fading", "Stable"])
    # Rising p=0.5 r=1 f=2/3, Stable p=1 r=0.5 f=2/3, Fading f=1
    assert MD.macro_f1(obs, pred) == pytest.approx((2 / 3 + 2 / 3 + 1) / 3)


# ------------------------------------------------- spark (skipped without pyspark)
@pytest.fixture(scope="module")
def spark():
    pytest.importorskip("pyspark")
    import os, sys
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    from pyspark.sql import SparkSession
    session = SparkSession.builder.master("local[2]").appName("test").config("spark.ui.enabled", "false").getOrCreate()
    yield session
    session.stop()


def _toy_views(spark, n=14):
    """One skill with a known share path, its group, and an empty signal table."""
    periods = [str(p) for p in pd.period_range("2015Q3", periods=n, freq="Q")]
    share = np.round(0.05 + 0.002 * np.arange(n) + 0.004 * np.sin(np.arange(n)), 6)
    total = np.full(n, 1000)
    demand = pd.DataFrame({"period": periods, "skill": "python", "posts": (share * total).round().astype(int), "total": total, "share": share})
    spark.createDataFrame(demand).createOrReplaceTempView("demand_quarter")
    spark.createDataFrame(demand.rename(columns={"skill": "category"}).assign(category="language")).createOrReplaceTempView("category_quarter")
    spark.sql("SELECT period, skill, CAST(NULL AS DOUBLE) AS gh_share, CAST(NULL AS DOUBLE) AS npm_dl, CAST(NULL AS DOUBLE) AS se_share "
              "FROM demand_quarter").createOrReplaceTempView("signal_quarter")
    spark.createDataFrame([("python", "Python", "language", "Python", None, "python")],
                          "skill string, label string, category string, gh string, npm string, se_tag string").createOrReplaceTempView("skill")
    return share


def test_gold_feature_sql_matches_a_hand_calculation(spark):
    from skill_radar.flow import gold
    share = _toy_views(spark)
    sql = gold.SQL["features"].format(min_months=2, start="2015Q3", h=gold.HORIZON, min_t=gold.MIN_HISTORY - 1)
    f = spark.sql(sql).toPandas()
    row = f[(f.entity == "python") & (f.t == 9)].iloc[0]
    assert len(f[f.entity == "python"]) == len(share) - (gold.MIN_HISTORY - 1)       # rows only from t = 7
    base = share[6:10].mean()
    assert row.base == pytest.approx(base)
    assert row.dev_0 == pytest.approx(share[9] - base) and row.dev_2 == pytest.approx(share[7] - base)
    assert row.slope8 == pytest.approx(np.polyfit(np.arange(8), share[2:10], 1)[0])
    assert row.target_delta == pytest.approx(share[13] - base)                        # 4 quarters later
    assert f[(f.entity == "python") & (f.t == 10)].target_delta.isna().all()          # target not observed yet
    assert row.gh_have == 0 and row.gh_growth == 0                                    # missing signal stays neutral


def test_model_never_trains_on_targets_after_the_origin(spark):
    frame = spark.createDataFrame(pd.DataFrame({"t": range(7, 20), "target_delta": [0.1] * 9 + [None] * 4}))
    for c in (11, 14, 18):
        seen = MD.training_rows(frame, c).toPandas()
        assert len(seen) and (seen.t + MD.HORIZON).max() <= c


def test_series_ends_at_the_last_finished_quarter():
    import datetime as dt
    from skill_radar.flow.gold import last_complete_quarter
    assert last_complete_quarter(dt.date(2026, 12, 8)) == "2026Q3"     # Q4 still running
    assert last_complete_quarter(dt.date(2026, 10, 2)) == "2026Q3"     # September just finished
    assert last_complete_quarter(dt.date(2027, 2, 1)) == "2026Q4"

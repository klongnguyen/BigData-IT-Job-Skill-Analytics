"""[3] Gold: Spark SQL turns the silver tables into the analytic tables and the model's feature table.

Input   HDFS silver/posting, silver/gh_pr, silver/npm_month, silver/se_quarter, and the skill taxonomy (75 skills)
Output  HDFS gold/demand_quarter    share of postings mentioning each skill, per quarter        (Tổng quan, Dự báo)
        gold/category_quarter       same for the 7 skill groups (a posting counts once per group) (Tổng quan, Dự báo)
        gold/skill_year             postings per skill and year                                  (Tổng quan: xếp hạng)
        gold/signal_quarter         GitHub, npm, Stack Overflow activity per skill and quarter   (đặc trưng mô hình)
        gold/features               one row per (series, quarter): lags, trend, signals, target   (đầu vào MLlib)
Rules   quarters from 2015Q3 (gap-free) up to the last quarter whose three months are over; an older quarter needs >= 2
        monthly threads (HN skipped a few months).
"""

import datetime as dt
import time

from skill_radar.flow.spark import path
from skill_radar.taxonomy import SKILLS

START_QUARTER = "2015Q3"
MIN_MONTHS = 2
HORIZON = 4                    # quarters ahead: the forecast is one year out
MIN_HISTORY = 8                # a feature row needs 8 visible quarters (trend over two years)


def last_complete_month(today=None):
    today = today or dt.date.today()
    return (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")


def last_complete_quarter(today=None):
    """The newest quarter whose three months are all over. A quarter in progress has fewer postings and every
    share in it dips at once (2026Q4 with October and November only), which the model would read as a decline."""
    year, month = map(int, last_complete_month(today).split("-"))
    q = (month - 1) // 3 + 1
    if month % 3:                                   # the quarter of the last complete month is still running
        year, q = (year - 1, 4) if q == 1 else (year, q - 1)
    return f"{year}Q{q}"


SQL = {
    "demand_quarter": """
WITH quarter_total AS (
  SELECT quarter AS period, COUNT(*) AS total FROM post GROUP BY quarter
  HAVING COUNT(DISTINCT month) >= {min_months} AND quarter >= '{start}' AND quarter <= '{end}'),
mentions AS (
  SELECT quarter AS period, skill, COUNT(*) AS posts FROM post LATERAL VIEW explode(skills) e AS skill GROUP BY quarter, skill)
SELECT q.period, s.skill, COALESCE(m.posts, 0) AS posts, q.total, COALESCE(m.posts, 0) / q.total AS share
FROM quarter_total q CROSS JOIN skill s LEFT JOIN mentions m ON m.period = q.period AND m.skill = s.skill""",

    "category_quarter": """
WITH tagged AS (
  SELECT DISTINCT p.comment_id, p.quarter AS period, s.category
  FROM (SELECT comment_id, quarter, explode(skills) AS sk FROM post) p JOIN skill s ON s.skill = p.sk WHERE s.category <> 'other'),
counts AS (SELECT period, category, COUNT(*) AS posts FROM tagged GROUP BY period, category),
quarters AS (SELECT DISTINCT period, total FROM demand_quarter),
groups AS (SELECT DISTINCT category FROM skill WHERE category <> 'other')
SELECT q.period, g.category, COALESCE(c.posts, 0) AS posts, q.total, COALESCE(c.posts, 0) / q.total AS share
FROM quarters q CROSS JOIN groups g LEFT JOIN counts c ON c.period = q.period AND c.category = g.category""",

    "skill_year": """
SELECT CAST(substring(period, 1, 4) AS INT) AS year, skill, SUM(posts) AS posts, SUM(total) AS total
FROM demand_quarter GROUP BY substring(period, 1, 4), skill""",

    "signal_quarter": """
WITH gh AS (
  SELECT concat(substring(month, 1, 4), 'Q', CAST((CAST(substring(month, 6, 2) AS INT) + 2) / 3 AS INT)) AS period, language, COUNT(*) AS prs
  FROM gh_pr GROUP BY 1, 2),
gh_share AS (SELECT period, language, prs / SUM(prs) OVER (PARTITION BY period) AS gh_share FROM gh),
npm_q AS (
  SELECT package, concat(substring(month, 1, 4), 'Q', CAST((CAST(substring(month, 6, 2) AS INT) + 2) / 3 AS INT)) AS period,
         SUM(downloads) AS npm_dl, COUNT(DISTINCT month) AS n FROM npm_month GROUP BY 1, 2),
se AS (
  SELECT t.tag, t.quarter AS period, t.questions / a.questions AS se_share
  FROM se_quarter t JOIN se_quarter a ON a.quarter = t.quarter AND a.tag = '__all__' WHERE t.tag <> '__all__')
SELECT d.period, d.skill, g.gh_share, n.npm_dl, e.se_share
FROM demand_quarter d JOIN skill s ON s.skill = d.skill
LEFT JOIN gh_share g ON g.period = d.period AND g.language = s.gh
LEFT JOIN npm_q n ON n.period = d.period AND n.package = s.npm AND n.n = 3
LEFT JOIN se e ON e.period = d.period AND e.tag = s.se_tag""",

    # Each row describes one series at one quarter t using only quarters <= t, plus the target 4 quarters later.
    # Same features as the earlier numpy model: deviations of the last 3 quarters from the 4-quarter mean, the OLS slope
    # over 8 quarters, the mean itself, market size, and the growth of each community signal (last 4 vs previous 4 quarters).
    # GREATEST/LEAST skip NULLs in Spark, so a missing signal is handled by CASE before clipping, never inside it.
    "features": """
WITH series AS (
  SELECT d.skill AS entity, 'skill' AS kind, s.category, d.period, d.share, d.total, g.gh_share, g.npm_dl, g.se_share
  FROM demand_quarter d JOIN skill s ON s.skill = d.skill LEFT JOIN signal_quarter g ON g.skill = d.skill AND g.period = d.period
  UNION ALL
  SELECT concat('group:', category), 'group', category, period, share, total, NULL, NULL, NULL FROM category_quarter),
indexed AS (SELECT *, DENSE_RANK() OVER (ORDER BY period) - 1 AS t FROM series),
win AS (
  SELECT *,
    AVG(share) OVER w4 AS base,
    LAG(share, 1) OVER wo AS share_1, LAG(share, 2) OVER wo AS share_2,
    (SUM(t * share) OVER w8 - AVG(t) OVER w8 * SUM(share) OVER w8) / (SUM(t * t) OVER w8 - COUNT(*) OVER w8 * POW(AVG(t) OVER w8, 2)) AS slope8,
    AVG(gh_share) OVER w4 AS gh_now, AVG(gh_share) OVER wp AS gh_before,
    AVG(npm_dl) OVER w4 AS npm_now, AVG(npm_dl) OVER wp AS npm_before,
    AVG(se_share) OVER w4 AS se_now, AVG(se_share) OVER wp AS se_before,
    LEAD(share, {h}) OVER wo AS target_share, LEAD(period, {h}) OVER wo AS target_period
  FROM indexed
  WINDOW wo AS (PARTITION BY entity ORDER BY t),
         w4 AS (PARTITION BY entity ORDER BY t ROWS BETWEEN 3 PRECEDING AND CURRENT ROW),
         w8 AS (PARTITION BY entity ORDER BY t ROWS BETWEEN 7 PRECEDING AND CURRENT ROW),
         wp AS (PARTITION BY entity ORDER BY t ROWS BETWEEN 7 PRECEDING AND 4 PRECEDING))
SELECT entity, kind, category, period, t, share, total, base,
  share - base AS dev_0, share_1 - base AS dev_1, share_2 - base AS dev_2, slope8, LN(total) AS log_total,
  CAST(CASE WHEN kind = 'group' THEN 1 ELSE 0 END AS DOUBLE) AS is_group,
  CAST(CASE WHEN gh_now IS NOT NULL AND gh_before IS NOT NULL THEN LEAST(3, GREATEST(-3, LN((gh_now + 1e-4) / (gh_before + 1e-4)))) ELSE 0 END AS DOUBLE) AS gh_growth,
  CAST(CASE WHEN gh_now IS NOT NULL AND gh_before IS NOT NULL THEN 1 ELSE 0 END AS DOUBLE) AS gh_have,
  CAST(CASE WHEN npm_now IS NOT NULL AND npm_before IS NOT NULL THEN LEAST(3, GREATEST(-3, LN((npm_now + 1) / (npm_before + 1)))) ELSE 0 END AS DOUBLE) AS npm_growth,
  CAST(CASE WHEN npm_now IS NOT NULL AND npm_before IS NOT NULL THEN 1 ELSE 0 END AS DOUBLE) AS npm_have,
  CAST(CASE WHEN se_now IS NOT NULL AND se_before IS NOT NULL THEN LEAST(3, GREATEST(-3, LN((se_now + 1e-4) / (se_before + 1e-4)))) ELSE 0 END AS DOUBLE) AS se_growth,
  CAST(CASE WHEN se_now IS NOT NULL AND se_before IS NOT NULL THEN 1 ELSE 0 END AS DOUBLE) AS se_have,
  target_share, target_share - base AS target_delta, target_period
FROM win WHERE t >= {min_t}""",
}

ORDER = ["demand_quarter", "category_quarter", "skill_year", "signal_quarter", "features"]
OUTPUT = {"demand_quarter": ("Nhu cầu từng kỹ năng theo quý", "đếm tin nhắc tới mỗi kỹ năng, chia cho tổng số tin"),
          "category_quarter": ("Nhu cầu từng nhóm nghề theo quý", "một tin chỉ tính một lần cho mỗi nhóm"),
          "skill_year": ("Số tin theo kỹ năng và năm", "cộng dồn theo năm để xếp hạng"),
          "signal_quarter": ("Tín hiệu cộng đồng theo quý", "ghép GitHub, npm, Stack Overflow với từng kỹ năng"),
          "features": ("Bảng đặc trưng cho mô hình", "độ lệch, xu hướng 8 quý, tín hiệu và kết quả 4 quý sau")}


def register_inputs(spark, today=None):
    from pyspark.sql import types as T
    spark.read.parquet(path("silver", "posting")).createOrReplaceTempView("posting")
    spark.sql(f"SELECT * FROM posting WHERE month <= '{last_complete_month(today)}'").createOrReplaceTempView("post")
    for name in ["gh_pr", "npm_month", "se_quarter"]:
        spark.read.parquet(path("silver", name)).createOrReplaceTempView(name)
    fields = ["skill", "label", "category", "gh", "npm", "se_tag"]
    rows = [(s["id"], s["label"], s["category"], s.get("gh"), s.get("npm"), s.get("se_tag")) for s in SKILLS]
    spark.createDataFrame(rows, T.StructType([T.StructField(f, T.StringType()) for f in fields])).createOrReplaceTempView("skill")


def run(spark, today=None):
    register_inputs(spark, today)
    params = {"min_months": MIN_MONTHS, "start": START_QUARTER, "end": last_complete_quarter(today), "h": HORIZON, "min_t": MIN_HISTORY - 1}
    log = []
    for name in ORDER:
        t0 = time.time()
        frame = spark.sql(SQL[name].format(**params))
        frame.coalesce(1).write.mode("overwrite").parquet(path("gold", name))
        spark.read.parquet(path("gold", name)).createOrReplaceTempView(name)        # later queries read the stored table
        rows = spark.table(name).count()
        print(f"  {OUTPUT[name][0]}: {rows:,} dòng", flush=True)
        log.append({"step": "3. Tổng hợp dữ liệu", "tool": "Spark SQL", "input": "Dữ liệu đã làm sạch" if name != "features" else "Nhu cầu và tín hiệu theo quý",
                    "output": OUTPUT[name][0], "rows": rows, "unit": "dòng", "detail": OUTPUT[name][1], "seconds": round(time.time() - t0, 1)})
    return log

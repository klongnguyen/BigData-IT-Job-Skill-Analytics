"""[4] Model: Spark MLlib forecasts, one year ahead, whether each skill and skill group is rising, stable or fading.

Input   HDFS gold/features (built by Spark SQL in step 3)
Output  HDFS gold/forecast         forecast share 4 quarters ahead, change vs last year, direction, 80% range
        gold/backtest              every holdout prediction next to what really happened
        gold/model_score           MLlib vs simple baselines on the holdout
        gold/model_selection       the settings tried on the selection window
        gold/importance            what the final model relies on
How     Pipeline(StringIndexer -> OneHotEncoder -> VectorAssembler -> GBTRegressor) predicts the change of the share
        over the next 4 quarters relative to the last-year mean. The label is Rising / Fading when that change is
        beyond +-1 percentage point, Stable otherwise.
        Rolling origin, no look-ahead: at origin t the model trains only on rows whose target quarter is <= t.
        Settings (tree depth, with or without community signals) are chosen on origins whose targets are <= 2022Q4;
        origins after that are scored once (holdout). The final model is refit on all observed rows.
"""

import json
import time

import numpy as np
import pandas as pd

from skill_radar.flow.gold import HORIZON
from skill_radar.flow.spark import path

SELECTION_END = "2022Q4"
FIRST_ORIGIN_T = 11            # at least 12 visible quarters before the first scored origin
SELECTION_STRIDE = 3           # every third selection origin: each MLlib fit takes several seconds on one machine
BAND_PP = 1.0
MIN_SHARE = 0.01               # skills scored and labelled must average >= 1% of postings in the selection window
DEPTHS = (2, 3)
GBT_ITER, GBT_STEP = 40, 0.15
SEED = 42
LABELS = ["Fading", "Stable", "Rising"]
BASE_FEATURES = ["dev_0", "dev_1", "dev_2", "slope8", "base", "log_total", "is_group"]
SIGNAL_FEATURES = ["gh_growth", "gh_have", "npm_growth", "npm_have", "se_growth", "se_have"]
FEATURE_VI = {"dev_0": "Lệch quý gần nhất", "dev_1": "Lệch quý trước", "dev_2": "Lệch 2 quý trước", "slope8": "Độ dốc 8 quý",
              "base": "Mức trung bình năm qua", "log_total": "Quy mô thị trường", "is_group": "Là nhóm nghề",
              "gh_growth": "Tăng trưởng GitHub", "gh_have": "Có dữ liệu GitHub", "npm_growth": "Tăng trưởng npm", "npm_have": "Có dữ liệu npm",
              "se_growth": "Tăng trưởng Stack Overflow", "se_have": "Có dữ liệu Stack Overflow"}


def label_of(delta_pp, band=BAND_PP):
    delta_pp = np.asarray(delta_pp, dtype=float)
    return np.where(delta_pp > band, "Rising", np.where(delta_pp < -band, "Fading", "Stable"))


def macro_f1(obs, pred):
    scores = []
    for label in LABELS:
        tp = np.sum((obs == label) & (pred == label))
        fp, fn = np.sum((obs != label) & (pred == label)), np.sum((obs == label) & (pred != label))
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        scores.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    return float(np.mean(scores))


def pipeline(depth, use_signals):
    from pyspark.ml import Pipeline
    from pyspark.ml.feature import OneHotEncoder, StringIndexer, VectorAssembler
    from pyspark.ml.regression import GBTRegressor
    numeric = BASE_FEATURES + (SIGNAL_FEATURES if use_signals else [])
    return Pipeline(stages=[
        StringIndexer(inputCol="category", outputCol="category_idx", handleInvalid="keep"),
        OneHotEncoder(inputCols=["category_idx"], outputCols=["category_vec"]),
        VectorAssembler(inputCols=numeric + ["category_vec"], outputCol="features"),
        GBTRegressor(labelCol="target_delta", featuresCol="features", maxDepth=depth, maxIter=GBT_ITER, stepSize=GBT_STEP,
                     subsamplingRate=0.8, seed=SEED)])


def training_rows(feats, c):
    """Rows the model may learn from at origin c: their target quarter (t + HORIZON) is already observed at c."""
    from pyspark.sql import functions as F
    return feats.filter((F.col("t") + HORIZON <= c) & F.col("target_delta").isNotNull())


def backtest(feats, origins, depth, use_signals):
    """Fit at each origin on rows whose target is already observed, predict the rows at the origin."""
    from pyspark.sql import functions as F
    frames = []
    for c in origins:
        train = training_rows(feats, c)
        model = pipeline(depth, use_signals).fit(train)
        test = feats.filter((F.col("t") == c) & F.col("target_delta").isNotNull())
        frames.append(model.transform(test).select("entity", "kind", "category", "period", "target_period", "share", "base",
                                                   "target_share", "prediction").toPandas())
    out = pd.concat(frames, ignore_index=True)
    out["pred_share"] = out.base + out.prediction
    return out


def score(table, eligible, column="pred_share"):
    t = table[table.entity.isin(eligible)]
    obs = label_of((t.target_share - t.base) * 100)
    pred = label_of((t[column] - t.base) * 100)
    return {"macro_f1": round(macro_f1(obs, pred), 4), "accuracy": round(float(np.mean(obs == pred)), 4),
            "mae_pp": round(float((t[column] - t.target_share).abs().mean() * 100), 4), "n": int(len(t))}


def run(spark):
    from pyspark.sql import functions as F
    t0 = time.time()
    feats = spark.read.parquet(path("gold", "features")).cache()
    periods = feats.select("t", "period").distinct().toPandas().set_index("period").t
    sel_end_t, last_t = int(periods[SELECTION_END]), int(periods.max())
    hist = spark.read.parquet(path("gold", "demand_quarter")).filter(F.col("period") <= SELECTION_END).groupBy("skill").agg(F.avg("share").alias("m")).toPandas()
    eligible = set(hist[hist.m >= MIN_SHARE].skill)
    groups = set(feats.filter("kind = 'group'").select("entity").distinct().toPandas().entity)
    selection = list(range(FIRST_ORIGIN_T, sel_end_t - HORIZON + 1))[::SELECTION_STRIDE]
    holdout = list(range(sel_end_t, last_t - HORIZON + 1))

    grid = []
    for use_signals in (False, True):
        for depth in DEPTHS:
            s = score(backtest(feats, selection, depth, use_signals), eligible)
            grid.append({"depth": depth, "signals": use_signals, **s})
            print(f"  chọn tham số: depth={depth} tín hiệu={use_signals} macro-F1={s['macro_f1']:.3f}", flush=True)
    grid = pd.DataFrame(grid)
    best = grid.sort_values(["macro_f1", "mae_pp"], ascending=[False, True]).iloc[0]
    depth, use_signals = int(best.depth), bool(best.signals)
    grid["chosen"] = (grid.depth == depth) & (grid.signals == use_signals)

    t1 = time.time()
    bt = backtest(feats, holdout, depth, use_signals)
    bt["naive_share"] = bt.share                           # baseline: next year looks like the last quarter
    bt["eligible"] = bt.entity.isin(eligible | groups)
    scores = [{"model": "mllib_gbt", "name": "Spark MLlib GBT", **score(bt, eligible)},
              {"model": "naive_last", "name": "Giữ nguyên quý cuối", **score(bt, eligible, "naive_share")},
              {"model": "always_stable", "name": "Luôn đoán Ổn định", **score(bt.assign(stable=bt.base), eligible, "stable")}]
    rng = np.random.default_rng(SEED)
    sk = bt[bt.entity.isin(eligible)].reset_index(drop=True)
    obs, pred = label_of((sk.target_share - sk.base) * 100), label_of((sk.pred_share - sk.base) * 100)
    gains = []
    for _ in range(1000):                                   # bootstrap: is MLlib better than always guessing Stable?
        i = rng.integers(0, len(sk), len(sk))
        gains.append(macro_f1(obs[i], pred[i]) - macro_f1(obs[i], np.full(len(i), "Stable")))
    group_score = score(bt, groups)
    print(f"  holdout: macro-F1 {scores[0]['macro_f1']:.3f} (naive {scores[1]['macro_f1']:.3f}, luôn Ổn định {scores[2]['macro_f1']:.3f})", flush=True)

    t2 = time.time()
    train = feats.filter(F.col("target_delta").isNotNull())
    final = pipeline(depth, use_signals).fit(train)
    now = final.transform(feats.filter(F.col("t") == last_t)).select("entity", "kind", "category", "period", "share", "base", "prediction").toPandas()
    residual = bt.target_share - bt.pred_share
    q = {kind: residual[(bt.kind == kind) & bt.eligible].quantile([0.1, 0.9]).to_numpy() for kind in ("skill", "group")}
    target_period = str(pd.Period(now.period.iloc[0], freq="Q") + HORIZON)
    now["forecast_share"] = (now.base + now.prediction).clip(lower=0)
    now["delta_pp"] = (now.forecast_share - now.base) * 100
    now["direction"] = label_of(now.delta_pp)
    now["lo"] = (now.forecast_share + now.kind.map(lambda k: q[k][0])).clip(lower=0)
    now["hi"] = now.forecast_share + now.kind.map(lambda k: q[k][1])
    now["target_period"] = target_period
    now["eligible"] = now.entity.isin(eligible | groups)
    meta = final.transform(train.limit(1)).schema["features"].metadata["ml_attr"]["attrs"]
    names = {a["idx"]: a["name"] for kind in meta.values() for a in kind}
    imp = final.stages[-1].featureImportances.toArray()
    importance = pd.DataFrame({"feature": [names[i] for i in range(len(imp))], "importance": imp})
    group_vi = {"language": "Ngôn ngữ", "frontend": "Front-end", "backend": "Back-end", "data": "Dữ liệu", "ai": "AI/ML",
                "cloud": "Cloud/DevOps", "mobile": "Mobile", "other": "Khác"}
    importance["feature"] = importance.feature.map(lambda f: FEATURE_VI.get(f) or "Thuộc nhóm " + group_vi.get(f.replace("category_vec_", ""), f))

    info = {"selection_end": SELECTION_END, "horizon": HORIZON, "band_pp": BAND_PP, "depth": depth, "use_signals": use_signals,
            "selection_origins": len(selection), "holdout_origins": len(holdout), "holdout_first": bt.target_period.min(),
            "holdout_last": bt.target_period.max(), "eligible_skills": len(eligible), "gain_vs_stable": round(float(np.mean(gains)), 4),
            "gain_lo": round(float(np.quantile(gains, 0.025)), 4), "gain_hi": round(float(np.quantile(gains, 0.975)), 4),
            "group_macro_f1": group_score["macro_f1"], "last_period": now.period.iloc[0], "target_period": target_period,
            "gbt_iter": GBT_ITER, "train_rows": train.count()}
    for name, frame in {"forecast": now.drop(columns="prediction"), "backtest": bt, "model_score": pd.DataFrame(scores),
                        "model_selection": grid, "importance": importance,
                        "model_info": pd.DataFrame({"key": list(info), "value": [json.dumps(v) for v in info.values()]})}.items():
        spark.createDataFrame(frame).coalesce(1).write.mode("overwrite").parquet(path("gold", name))
    feats.unpersist()
    t3 = time.time()
    common = {"step": "4. Huấn luyện và dự báo", "tool": "Spark MLlib", "input": "Bảng đặc trưng cho mô hình", "unit": "dự báo"}
    q_end, q_target = f"quý {SELECTION_END[-1]}/{SELECTION_END[:4]}", f"quý {target_period[-1]}/{target_period[:4]}"
    return [{**common, "output": "Cấu hình mô hình tốt nhất", "rows": len(grid) * len(selection),
             "detail": f"thử {len(grid)} cấu hình trên dữ liệu đến {q_end}", "seconds": round(t1 - t0, 1)},
            {**common, "output": "Kết quả kiểm tra độ chính xác", "rows": len(bt),
             "detail": f"dự báo lại {len(holdout)} thời điểm chưa dùng khi huấn luyện, so với thực tế", "seconds": round(t2 - t1, 1)},
            {**common, "output": "Dự báo một năm tới", "rows": len(now), "detail": f"dự báo đến {q_target} cho {len(now)} kỹ năng và nhóm nghề",
             "seconds": round(t3 - t2, 1)}]

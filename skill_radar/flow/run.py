"""Run the whole Skill Radar flow on Spark + HDFS, or resume from a later step.

    python -m skill_radar.flow.run                 all five steps
    python -m skill_radar.flow.run --from gold     reuse bronze and silver already on HDFS
    python -m skill_radar.flow.run --from model    reuse gold tables, refit the model
    python -m skill_radar.flow.run --from serve    only rebuild gold.db

The run log (one row per step and output) and the silver counts are saved on HDFS after every step
(gold/run_log, gold/run_stats), so a resumed or failed run still shows the steps that finished.
"""

import argparse
import time

import pandas as pd

from skill_radar.flow import bronze, gold, model, serve, silver
from skill_radar.flow.spark import HDFS, check_cluster, get_spark, path

STEPS = ["bronze", "silver", "gold", "model", "serve"]
PREFIX = {"bronze": "1.", "silver": "2.", "gold": "3.", "model": "4."}


class RunLog:
    def __init__(self, spark):
        self.spark, hdfs = spark, HDFS(spark)
        self.rows = spark.read.parquet(path("gold", "run_log")).toPandas() if hdfs.exists(path("gold", "run_log")) else pd.DataFrame()
        self.stats = spark.read.parquet(path("gold", "run_stats")).toPandas().iloc[0].to_dict() if hdfs.exists(path("gold", "run_stats")) else {}

    def record(self, step, entries, stats=None):
        """Replace the rows of this step with the new ones and save at once."""
        old = self.rows[~self.rows.step.astype(str).str.startswith(PREFIX[step])] if len(self.rows) else self.rows
        self.rows = pd.concat([old, pd.DataFrame(entries)], ignore_index=True).sort_values("step", kind="stable").reset_index(drop=True)
        self.spark.createDataFrame(self.rows).coalesce(1).write.mode("overwrite").parquet(path("gold", "run_log"))
        if stats:
            self.stats.update(stats)
            frame = pd.DataFrame([{k: float(v) for k, v in self.stats.items()}])
            self.spark.createDataFrame(frame).coalesce(1).write.mode("overwrite").parquet(path("gold", "run_stats"))


def main(start="bronze"):
    check_cluster()
    t0 = time.time()
    spark = get_spark()
    log = RunLog(spark)
    todo = STEPS[STEPS.index(start):]
    if "bronze" in todo:
        print("[1/5] Lưu dữ liệu thô lên HDFS", flush=True)
        entry, _ = bronze.run(spark)
        log.record("bronze", [entry])
    if "silver" in todo:
        print("[2/5] Làm sạch dữ liệu (Spark)", flush=True)
        entries, stats = silver.run(spark)
        log.record("silver", entries, stats)
    if "gold" in todo:
        print("[3/5] Tổng hợp dữ liệu (Spark SQL)", flush=True)
        log.record("gold", gold.run(spark))
    if "model" in todo:
        print("[4/5] Huấn luyện và dự báo (Spark MLlib)", flush=True)
        log.record("model", model.run(spark))
    print("[5/5] Chuẩn bị dữ liệu cho dashboard", flush=True)
    facts = serve.run(spark, log.rows.to_dict("records"), log.stats)
    spark.stop()
    print(f"Xong sau {time.time() - t0:.0f} giây. {facts['postings']:,} tin, {facts['first_quarter']} đến {facts['last_quarter']}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--from", dest="start", choices=STEPS, default="bronze")
    main(parser.parse_args().start)

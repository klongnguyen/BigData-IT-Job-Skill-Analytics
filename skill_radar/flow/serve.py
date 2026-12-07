"""[5] Serve: copy the small gold tables from HDFS into SQLite (data/gold.db), the only file the dashboard reads.

Input   HDFS gold/* (analytic tables, forecast, model scores), silver samples, the run log of steps 1-5
Output  data/gold.db, rebuilt from scratch on every run (written to a temporary file, then swapped in)
Why     the dashboard must open instantly and also run where there is no Spark or HDFS (Streamlit Cloud).
"""

import json
import os
import time

import pandas as pd

from skill_radar import db
from skill_radar.flow.spark import HDFS, path
from skill_radar.taxonomy import SKILLS

GOLD_TABLES = ["demand_quarter", "category_quarter", "skill_year", "signal_quarter",
               "forecast", "backtest", "model_score", "model_selection", "importance"]
LABEL = {s["id"]: s["label"] for s in SKILLS}
GROUP_VI = {"language": "Ngôn ngữ", "frontend": "Front-end", "backend": "Back-end", "data": "Dữ liệu", "ai": "AI/ML",
            "cloud": "Cloud/DevOps", "mobile": "Mobile", "other": "Khác"}
REGION_VI = {"NA": "Bắc Mỹ", "EU": "Châu Âu", "APAC": "Châu Á, Thái Bình Dương", "UNKNOWN": "Không nêu"}


def _quarter(p):
    return f"Q{p[-1]}/{p[:4]}"


def _month(m):
    return f"{m[5:7]}/{m[:4]}"


def _name(entity):
    return "Nhóm " + GROUP_VI.get(entity[6:], entity[6:]) if entity.startswith("group:") else LABEL.get(entity, entity)


def _yes(flag):
    return "Có" if flag else "Không"


# (name, state, path on HDFS, description, 50-row sample query, how to show the sample to a reader)
DATASETS = [
    ("Tin tuyển dụng", "Đã làm sạch", ("silver", "posting"), "Mỗi dòng là một tin tuyển dụng Hacker News, kèm các kỹ năng nhận diện được",
     "SELECT month, author, skills, is_remote, has_salary, is_senior, region, substring(text, 1, 220) AS text FROM t ORDER BY month DESC LIMIT 50",
     lambda f: pd.DataFrame({"Tháng": f.month.map(_month), "Người đăng": f.author, "Kỹ năng nhận diện": [", ".join(LABEL.get(x, x) for x in k) for k in f.skills],
                             "Cho làm từ xa": f.is_remote.map(_yes), "Nêu mức lương": f.has_salary.map(_yes), "Tuyển cấp cao": f.is_senior.map(_yes),
                             "Khu vực": f.region.map(lambda r: REGION_VI.get(r, r)), "Nội dung (đoạn đầu)": f.text})),
    ("Pull request GitHub", "Đã làm sạch", ("silver", "gh_pr"), "Mỗi dòng là một pull request mở mới trong giờ lấy mẫu, kèm ngôn ngữ của dự án",
     "SELECT month, language FROM t ORDER BY month DESC LIMIT 50",
     lambda f: pd.DataFrame({"Tháng": f.month.map(_month), "Ngôn ngữ của dự án": f.language})),
    ("Lượt tải npm", "Đã làm sạch", ("silver", "npm_month"), "Lượt tải mỗi tháng của các gói JavaScript ứng với một kỹ năng",
     "SELECT package, month, downloads FROM t ORDER BY month DESC, downloads DESC LIMIT 50",
     lambda f: pd.DataFrame({"Gói": f.package, "Tháng": f.month.map(_month), "Lượt tải": f.downloads})),
    ("Câu hỏi Stack Overflow", "Đã làm sạch", ("silver", "se_quarter"), "Số câu hỏi mỗi quý theo từng chủ đề",
     "SELECT tag, quarter, questions FROM t ORDER BY quarter DESC, questions DESC LIMIT 50",
     lambda f: pd.DataFrame({"Chủ đề": f.tag.replace("__all__", "Tất cả câu hỏi"), "Quý": f.quarter.map(_quarter), "Số câu hỏi": f.questions})),
    ("Nhu cầu kỹ năng theo quý", "Đã tổng hợp", ("gold", "demand_quarter"), "Tỷ lệ tin nhắc tới mỗi kỹ năng, nền của mọi biểu đồ xu hướng",
     "SELECT period, skill, posts, total, share FROM t ORDER BY period DESC, posts DESC LIMIT 50",
     lambda f: pd.DataFrame({"Quý": f.period.map(_quarter), "Kỹ năng": f.skill.map(LABEL), "Số tin nhắc tới": f.posts, "Tổng số tin": f.total,
                             "Tỷ lệ (%)": (f.share * 100).round(2)})),
    ("Bảng đặc trưng cho mô hình", "Đã tổng hợp", ("gold", "features"), "Mỗi dòng mô tả một kỹ năng hoặc nhóm nghề tại một quý, cùng kết quả 4 quý sau",
     "SELECT entity, period, base, slope8, gh_growth, target_delta FROM t ORDER BY period DESC, base DESC LIMIT 50",
     lambda f: pd.DataFrame({"Kỹ năng hoặc nhóm": f.entity.map(_name), "Quý": f.period.map(_quarter), "Mức năm qua (%)": (f.base * 100).round(2),
                             "Xu hướng 8 quý (điểm %/quý)": (f.slope8 * 100).round(3), "Tăng trưởng GitHub": f.gh_growth.round(3),
                             "Thay đổi 4 quý sau (điểm %)": (f.target_delta * 100).round(2)})),
]


def run(spark, run_log, stats):
    t0 = time.time()
    hdfs = HDFS(spark)
    tables = {name: spark.read.parquet(path("gold", name)).toPandas() for name in GOLD_TABLES}
    info = spark.read.parquet(path("gold", "model_info")).toPandas()
    tables["model_info"] = info
    tables["skills"] = pd.DataFrame([{"skill": s["id"], "label": s["label"], "category": s["category"]} for s in SKILLS])
    catalog, previews = [], {}
    for i, (name, state, rel, note, sql, show) in enumerate(DATASETS):
        frame = spark.read.parquet(path(*rel))
        frame.createOrReplaceTempView("t")
        files, size, blocks = hdfs.usage(path(*rel))
        catalog.append({"id": i, "name": name, "state": state, "rows": frame.count(), "columns": len(frame.columns),
                        "files": files, "mb": round(size / 1e6, 2), "blocks": blocks, "note": note})
        previews[f"preview_{i}"] = show(spark.sql(sql).toPandas())
    raw = []
    for source in ["hn", "gharchive", "npm", "stackexchange"]:
        files, size, blocks = hdfs.usage(path("bronze", source))
        raw.append({"source": source, "files": files, "gb": round(size / 1e9, 3), "blocks": blocks})
    layers = []
    for layer in ["bronze", "silver", "gold"]:
        files, size, blocks = hdfs.usage(path(layer))
        layers.append({"layer": layer, "files": files, "mb": round(size / 1e6, 1), "blocks": blocks})
    dq = tables["demand_quarter"]
    facts = {"postings": int(stats.get("postings") or dq.drop_duplicates("period").total.sum()),
             "postings_in_series": int(dq.drop_duplicates("period").total.sum()), "skills": len(SKILLS),
             "first_quarter": dq.period.min(), "last_quarter": dq.period.max(), "n_quarters": int(dq.period.nunique()),
             "gh_events": stats.get("events"), "built_at": time.strftime("%Y-%m-%d %H:%M")}
    log = pd.DataFrame(run_log + [{"step": "5. Chuẩn bị cho dashboard", "tool": "SQLite", "input": "Kết quả tổng hợp và dự báo trên HDFS",
                                   "output": "Cơ sở dữ liệu nhỏ cho dashboard", "rows": len(tables), "unit": "bảng",
                                   "detail": "chép kết quả ra một file để dashboard mở nhanh", "seconds": round(time.time() - t0, 1)}])
    tmp = db.GOLD.with_suffix(".db.tmp")
    tmp.unlink(missing_ok=True)
    with db.session(tmp) as conn:
        for name, frame in tables.items():
            db.write_table(conn, name, frame)
        for name, frame in previews.items():
            db.write_table(conn, name, frame)
        db.write_table(conn, "catalog", pd.DataFrame(catalog))
        db.write_table(conn, "raw_source", pd.DataFrame(raw))
        db.write_table(conn, "hdfs_layer", pd.DataFrame(layers))
        db.write_table(conn, "pipeline_run", log)
        db.kv_write(conn, "facts", facts)
    os.replace(tmp, db.GOLD)
    print(f"  gold.db: {db.GOLD.stat().st_size / 1e6:.1f} MB, {len(tables) + len(previews) + 5} bảng", flush=True)
    return json.loads(json.dumps(facts, default=str))

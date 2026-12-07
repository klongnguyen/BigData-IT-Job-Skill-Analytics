"""Cached readers for gold.db, the only file the dashboard reads (built by step 5 of the Spark flow)."""

import json

import streamlit as st

from skill_radar import db

TABLES = ["skills", "demand_quarter", "category_quarter", "skill_year", "forecast", "backtest", "model_score",
          "model_selection", "importance", "catalog", "raw_source", "hdfs_layer", "pipeline_run"]


def is_ready():
    if not (db.GOLD.is_file() and db.GOLD.stat().st_size > 0):
        return False
    with db.session(db.GOLD, readonly=True) as conn:
        return all(db.has_table(conn, t) for t in ("forecast", "pipeline_run", "facts"))


@st.cache_data(show_spinner="Đang đọc dữ liệu…")
def _load(stamp):
    with db.session(db.GOLD, readonly=True) as conn:
        g = {name: db.read_sql(conn, f"SELECT * FROM {name}") for name in TABLES}
        g["facts"] = db.kv_read(conn, "facts")
        g["info"] = {k: json.loads(v) for k, v in db.kv_read(conn, "model_info").items()}
    skills = g["skills"]
    g["label"] = skills.set_index("skill").label.to_dict()
    g["category"] = skills.set_index("skill").category.to_dict()
    dq = g["demand_quarter"]
    g["demand_quarter"] = dq.assign(label=dq.skill.map(g["label"]), category=dq.skill.map(g["category"]))
    for name in ("forecast", "backtest"):
        f = g[name]
        g[name] = f.assign(eligible=f.eligible.astype(bool), label=[g["label"].get(e, e) for e in f.entity])
    return g


def load():
    return _load(db.GOLD.stat().st_mtime)


@st.cache_data(show_spinner=False)
def _preview(stamp, i):
    with db.session(db.GOLD, readonly=True) as conn:
        return db.read_sql(conn, f"SELECT * FROM preview_{int(i)}")


def preview(i):
    """50 sample rows of one collected dataset (taken from HDFS by step 5)."""
    return _preview(db.GOLD.stat().st_mtime, i)

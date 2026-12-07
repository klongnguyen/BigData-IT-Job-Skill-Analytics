"""Skill Radar dashboard.   python -m streamlit run skill_radar/app.py --server.port 8502

Reads only data/gold.db, which the Spark flow builds (python -m skill_radar.flow.run)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

from skill_radar.ui import data, theme
from skill_radar.ui.common import qtext
from skill_radar.ui.pages import forecast, infra, overview

PAGES = {
    "Tổng quan": (overview, "Xu hướng nghề nghiệp CNTT qua tin tuyển dụng"),
    "Dự báo": (forecast, "Kỹ năng và nhóm nghề trong một năm tới"),
    "Hạ tầng dữ liệu": (infra, "Spark, HDFS và dữ liệu đã thu thập"),
}


def main():
    st.set_page_config(page_title="Skill Radar · Xu hướng nghề nghiệp CNTT", page_icon="◈", layout="wide")
    st.markdown(theme.CSS, unsafe_allow_html=True)
    if not data.is_ready():
        st.markdown('<div class="hero">Skill Radar</div>', unsafe_allow_html=True)
        st.info("Chưa có dữ liệu. Bật HDFS rồi chạy `python -m skill_radar.flow.run`.")
        return
    g = data.load()
    with st.sidebar:
        st.markdown("### ◈ Skill Radar")
        names = list(PAGES)
        if "page" not in st.session_state and st.query_params.get("page") in names:
            st.session_state["page"] = st.query_params["page"]
        page = st.radio("Chuyên mục", names, key="page", label_visibility="collapsed", captions=[v[1] for v in PAGES.values()])
        st.query_params["page"] = page
        st.divider()
        f = g["facts"]
        st.caption(f"**Nguồn:** Hacker News, GitHub, npm, Stack Overflow\n\n**Giai đoạn:** {qtext(f['first_quarter'])} đến {qtext(f['last_quarter'])}\n\n"
                   f"**Xử lý:** Spark trên Hadoop HDFS")
    st.markdown(f'<div class="hero">{page}</div><div class="subtitle">{PAGES[page][1]}</div>', unsafe_allow_html=True)
    PAGES[page][0].render(g)


if __name__ == "__main__":
    main()

"""Trang Hạ tầng dữ liệu: dữ liệu đi qua những bước nào, dùng công nghệ gì, và các bảng đã thu thập."""

import pandas as pd
import streamlit as st

from skill_radar.ui import data, theme
from skill_radar.ui.common import n_fmt

SOURCE_VI = {"hn": ("Hacker News", "Tin tuyển dụng Ask HN Who is hiring, mỗi tháng một đợt, từ 2011"),
             "gharchive": ("GitHub", "Toàn bộ hoạt động công khai trên GitHub, lấy mẫu 1 giờ mỗi tháng, từ 2015"),
             "npm": ("npm", "Lượt tải hàng tháng của các thư viện JavaScript"),
             "stackexchange": ("Stack Overflow", "Số câu hỏi theo chủ đề mỗi quý")}
STEPS = [("1. Lưu dữ liệu thô", "HDFS", "Giữ nguyên dữ liệu tải về"), ("2. Làm sạch dữ liệu", "Spark DataFrame", "Lọc tin lỗi, nhận diện kỹ năng"),
         ("3. Tổng hợp dữ liệu", "Spark SQL", "Tính nhu cầu theo quý, tạo đặc trưng"), ("4. Huấn luyện và dự báo", "Spark MLlib", "Học từ quá khứ, dự báo năm tới"),
         ("5. Chuẩn bị cho dashboard", "SQLite", "Chép kết quả để web mở nhanh")]
LAYER_VI = {"bronze": "Dữ liệu thô", "silver": "Dữ liệu đã làm sạch", "gold": "Dữ liệu tổng hợp và kết quả dự báo"}


def _flow(g):
    run = g["pipeline_run"]
    theme.header("Dữ liệu đi qua 5 bước", "Bước sau dùng kết quả của bước trước. Bước 1 đến 4 chạy trên Spark và lưu trên HDFS.")
    cols = st.columns(len(STEPS))
    for col, (step, tool, job) in zip(cols, STEPS):
        seconds = run[run.step == step].seconds.sum()
        with col.container(border=True):
            st.markdown(f"**{step}**  \n{tool}")
            st.caption(f"{job}. Mất {seconds:.0f} giây.")
    table = run.assign(**{"Kết quả": [f"{n_fmt(r)} {u}" for r, u in zip(run.rows, run.unit)], "Thời gian (giây)": run.seconds.round(0).astype(int)})
    table = table.rename(columns={"step": "Bước", "tool": "Công nghệ", "input": "Dữ liệu vào", "output": "Dữ liệu ra", "detail": "Cách xử lý"})
    st.dataframe(table[["Bước", "Công nghệ", "Dữ liệu vào", "Dữ liệu ra", "Kết quả", "Cách xử lý", "Thời gian (giây)"]], hide_index=True, width="stretch")
    st.caption(f"Lần chạy gần nhất: {g['facts']['built_at']}. Tổng thời gian khoảng {run.seconds.sum() / 60:.0f} phút.")
    theme.header("Dung lượng lưu trên HDFS", "Hệ thống lưu trữ phân tán Hadoop, chạy trong Docker. File lớn được chia thành các khối 128 MB.")
    layers = g["hdfs_layer"].assign(layer=lambda f: f.layer.map(LAYER_VI))
    layers = layers.rename(columns={"layer": "Loại dữ liệu", "files": "Số file", "mb": "Dung lượng (MB)", "blocks": "Số khối"})
    st.dataframe(layers, hide_index=True, width="stretch")


def _datasets(g):
    raw = g["raw_source"]
    theme.header("Nguồn dữ liệu", "Dữ liệu thô tải về từ 4 nguồn công khai.")
    rows = [{"Nguồn": SOURCE_VI[r.source][0], "Nội dung": SOURCE_VI[r.source][1], "Số file": r.files,
             "Dung lượng": (f"{r.gb:.2f} GB" if r.gb >= 0.1 else f"{r.gb * 1000:.1f} MB").replace(".", ",")} for r in raw.itertuples()]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    catalog = g["catalog"].set_index("id")
    theme.header("Các bảng dữ liệu sau xử lý", "Chọn một bảng để xem 50 dòng mẫu.")
    pick = st.selectbox("Bảng dữ liệu", catalog.index.tolist(), format_func=lambda i: f"{catalog.name[i]} ({catalog.state[i].lower()})", key="infra_table")
    row = catalog.loc[pick]
    cols = st.columns(3)
    cols[0].metric("Số dòng", n_fmt(row.rows), border=True)
    cols[1].metric("Số cột", int(row.columns), border=True)
    cols[2].metric("Dung lượng", f"{row.mb:.1f} MB".replace(".", ","), border=True, help="Đã nén, lưu trên HDFS")
    st.caption(f"{row.note}.")
    st.dataframe(data.preview(pick), hide_index=True, width="stretch")


def render(g):
    tabs = st.tabs(["Quy trình xử lý", "Dữ liệu thu thập"])
    with tabs[0]:
        _flow(g)
    with tabs[1]:
        _datasets(g)

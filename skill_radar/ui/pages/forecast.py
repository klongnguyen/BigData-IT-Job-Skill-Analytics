"""Trang Dự báo: kỹ năng và nhóm nghề nào sẽ lên, đứng yên hay đi xuống trong một năm tới (Spark MLlib)."""

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from skill_radar.ui import theme
from skill_radar.ui.common import qdate, qtext

LABELS = ["Fading", "Stable", "Rising"]


def label_of(delta_pp, band):
    delta_pp = np.asarray(delta_pp, dtype=float)
    return np.where(delta_pp > band, "Rising", np.where(delta_pp < -band, "Fading", "Stable"))


def direction_metrics(table, column, band):
    """Precision, Recall, F1 per direction label plus macro, weighted and accuracy.

    table needs base, target_share and the prediction column; column=None scores the baseline that always says Stable."""
    obs = label_of((table.target_share - table.base) * 100, band)
    pred = np.full(len(obs), "Stable") if column is None else label_of((table[column] - table.base) * 100, band)
    rows = []
    for lab in LABELS:
        tp = int(np.sum((obs == lab) & (pred == lab)))
        n_pred, n_obs = int(np.sum(pred == lab)), int(np.sum(obs == lab))
        p = tp / n_pred if n_pred else 0.0
        r = tp / n_obs if n_obs else 0.0
        rows.append({"label": lab, "label_vi": theme.DIRECTION_VI[lab], "precision": p, "recall": r,
                     "f1": 2 * p * r / (p + r) if p + r else 0.0, "support": n_obs})
    per_class = pd.DataFrame(rows)
    w = per_class.support / max(per_class.support.sum(), 1)
    summary = {"macro_precision": float(per_class.precision.mean()), "macro_recall": float(per_class.recall.mean()),
               "macro_f1": float(per_class.f1.mean()), "weighted_precision": float((per_class.precision * w).sum()),
               "weighted_recall": float((per_class.recall * w).sum()), "weighted_f1": float((per_class.f1 * w).sum()),
               "accuracy": float(np.mean(obs == pred)) if len(obs) else 0.0, "n": int(len(obs))}
    return per_class, summary


def _colors():
    t = theme.tokens()
    return {"Rising": t["up"], "Stable": t["flat"], "Fading": t["down"]}


def _history_with_forecast(fig, hist, row, color, row_i=None, col_i=None, show_legend=False):
    """Quarterly history (4-quarter mean), then a dashed step to the forecast point with its 80% range."""
    kw = {"row": row_i, "col": col_i} if row_i else {}
    smooth = hist.posts.rolling(4, min_periods=4).sum() / hist.total.rolling(4, min_periods=4).sum()
    x_hist = qdate(hist.period)
    x_fc = qdate([row.target_period])[0]
    fig.add_trace(go.Scatter(x=x_hist, y=smooth * 100, mode="lines", name="Thực tế (TB 4 quý)", showlegend=show_legend,
                             line={"color": color, "width": 2.5}, hovertemplate="%{x|%Y}: %{y:.1f}%<extra></extra>"), **kw)
    fig.add_trace(go.Scatter(x=[x_hist[-1], x_fc], y=[row.base * 100, row.forecast_share * 100], mode="lines+markers", name="Dự báo",
                             showlegend=show_legend, line={"color": theme.tokens()["text"], "width": 2, "dash": "dash"},
                             marker={"size": [0, 9], "color": theme.tokens()["text"]},
                             error_y={"type": "data", "symmetric": False, "array": [0, (row.hi - row.forecast_share) * 100],
                                      "arrayminus": [0, (row.forecast_share - row.lo) * 100], "color": theme.tokens()["muted"], "thickness": 2, "width": 6},
                             hovertemplate="Dự báo %{y:.1f}%<extra></extra>"), **kw)


def _skills(g):
    info, fc, dq = g["info"], g["forecast"], g["demand_quarter"]
    fc = fc[(fc.kind == "skill") & fc.eligible].copy()
    counts = fc.direction.value_counts()
    cols = st.columns(3)
    for col, key in zip(cols, ["Rising", "Stable", "Fading"]):
        col.metric(f"Kỹ năng {theme.DIRECTION_VI[key].lower()}", int(counts.get(key, 0)), border=True,
                   help=f"Thay đổi dự báo vượt ±{theme.vn(info['band_pp'], 1)} điểm % so với trung bình năm qua" if key != "Stable" else "Thay đổi trong khoảng ±1 điểm %")
    shown = fc.assign(a=fc.delta_pp.abs()).nlargest(20, "a").sort_values("delta_pp")
    t = theme.tokens()
    fig = go.Figure(go.Bar(x=shown.delta_pp, y=shown.label, orientation="h", marker_color=[_colors()[d] for d in shown.direction],
                           customdata=np.column_stack([shown.base * 100, shown.forecast_share * 100]),
                           hovertemplate="<b>%{y}</b><br>Năm qua %{customdata[0]:.1f}% → dự báo %{customdata[1]:.1f}% số tin<br>%{x:+.2f} điểm %<extra></extra>"))
    for x in (info["band_pp"], -info["band_pp"]):
        fig.add_vline(x=x, line_dash="dot", line_color=t["muted"])
    theme.style(fig, height=520, legend=False, xtitle="Thay đổi dự báo so với trung bình năm qua (điểm %)")
    fig.update_xaxes(showgrid=True)
    fig.update_yaxes(showgrid=False)
    theme.header(f"Kỹ năng thay đổi nhiều nhất đến {qtext(info['target_period'])}", "20 kỹ năng có thay đổi dự báo lớn nhất. Xanh là lên, đỏ là xuống, xám là ổn định. Đường chấm là mốc ±1 điểm %.")
    theme.show(fig, "fc_skills")

    options = fc.sort_values("base", ascending=False).entity.tolist()
    skill = st.selectbox("Xem chi tiết một kỹ năng", options, format_func=g["label"].get, key="fc_skill")
    row = fc[fc.entity == skill].iloc[0]
    hist = dq[dq.skill == skill].sort_values("period")
    fig = go.Figure()
    _history_with_forecast(fig, hist, row, theme.category_color(g["category"][skill]), show_legend=True)
    theme.style(fig, height=360, ytitle="% tin tuyển dụng")
    fig.update_yaxes(ticksuffix="%", showgrid=True, rangemode="tozero")
    theme.header(f"{row.label}: lịch sử và dự báo",
                 f"Dự báo {theme.DIRECTION_VI[row.direction].lower()}, từ {theme.vn(row.base * 100, 1)}% lên {theme.vn(row.forecast_share * 100, 1)}% số tin. "
                 f"Khoảng 80% từ {theme.vn(row.lo * 100, 1)}% đến {theme.vn(row.hi * 100, 1)}%.")
    theme.show(fig, "fc_skill_detail")
    with st.expander("Bảng đầy đủ"):
        table = fc.sort_values("delta_pp", ascending=False).assign(
            Nhóm=lambda f: f.category.map(theme.CATEGORY_VI), Hướng=lambda f: f.direction.map(theme.DIRECTION_VI),
            **{"Năm qua (%)": lambda f: (f.base * 100).round(2), "Dự báo (%)": lambda f: (f.forecast_share * 100).round(2),
               "Thay đổi (điểm %)": lambda f: f.delta_pp.round(2), "Khoảng 80% (%)": lambda f: [f"{a * 100:.1f} đến {b * 100:.1f}" for a, b in zip(f.lo, f.hi)]})
        table = table.rename(columns={"label": "Kỹ năng"})[["Kỹ năng", "Nhóm", "Năm qua (%)", "Dự báo (%)", "Thay đổi (điểm %)", "Khoảng 80% (%)", "Hướng"]]
        st.dataframe(table, hide_index=True, width="stretch")
        st.download_button("Tải CSV", table.to_csv(index=False).encode("utf-8-sig"), file_name="du_bao_ky_nang.csv", mime="text/csv")


def _groups(g):
    info, fc, cq = g["info"], g["forecast"], g["category_quarter"]
    fc = fc[fc.kind == "group"].assign(category=lambda f: f.entity.str.replace("group:", "", regex=False))
    cats = [c for c in theme.CATEGORY_ORDER if c in set(fc.category)]
    cols = 4
    rows = -(-len(cats) // cols)
    titles = []
    for c in cats:
        r = fc[fc.category == c].iloc[0]
        titles.append(f"{theme.CATEGORY_VI[c]}: {theme.DIRECTION_VI[r.direction].lower()}")
    fig = make_subplots(rows=rows, cols=cols, subplot_titles=titles, horizontal_spacing=0.06, vertical_spacing=0.18)
    for i, cat in enumerate(cats):
        hist = cq[cq.category == cat].sort_values("period").tail(24)
        _history_with_forecast(fig, hist, fc[fc.category == cat].iloc[0], theme.category_color(cat), i // cols + 1, i % cols + 1)
    theme.style(fig, height=260 * rows + 40, legend=False, hover="x")
    fig.update_layout(margin={"l": 8, "r": 16, "t": 40, "b": 8})
    fig.update_yaxes(ticksuffix="%", showgrid=True)
    fig.update_xaxes(showgrid=False, tickformat="%Y", nticks=4)
    fig.update_annotations(font={"size": 13, "color": theme.tokens()["text"]})
    theme.header(f"Dự báo 7 nhóm nghề đến {qtext(info['target_period'])}", "Đường liền là 6 năm gần nhất, nét đứt là dự báo một năm tới, vạch dọc là khoảng 80%.")
    theme.show(fig, "fc_groups")
    table = fc.sort_values("delta_pp", ascending=False).assign(
        Nhóm=lambda f: f.category.map(theme.CATEGORY_VI), Hướng=lambda f: f.direction.map(theme.DIRECTION_VI),
        **{"Năm qua (%)": lambda f: (f.base * 100).round(1), "Dự báo (%)": lambda f: (f.forecast_share * 100).round(1),
           "Thay đổi (điểm %)": lambda f: f.delta_pp.round(2)})[["Nhóm", "Năm qua (%)", "Dự báo (%)", "Thay đổi (điểm %)", "Hướng"]]
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption("Tỷ lệ là % tin tuyển dụng cần ít nhất một kỹ năng của nhóm.")


def _reliability(g):
    info, scores, bt = g["info"], g["model_score"], g["backtest"]
    band = info["band_pp"]
    main = scores.set_index("model")
    cols = st.columns(4)
    cols[0].metric("Macro-F1 của MLlib", theme.vn(main.loc["mllib_gbt", "macro_f1"], 3), border=True,
                   help="Điểm đoán đúng hướng Tăng, Ổn định, Giảm, trung bình 3 nhãn. Cao hơn là tốt hơn")
    cols[1].metric("Đoán đúng hướng", theme.pct(main.loc["mllib_gbt", "accuracy"], 0), border=True, help="Tỷ lệ dự báo đúng nhãn")
    cols[2].metric("Mốc kiểm tra", info["holdout_origins"], border=True, help=f"Dự báo cho {qtext(info['holdout_first'])} đến {qtext(info['holdout_last'])}, chưa từng dùng khi huấn luyện")
    cols[3].metric("Hơn đoán bừa", f"{info['gain_vs_stable']:+.2f}".replace(".", ","), border=True,
                   help=f"Macro-F1 hơn cách luôn đoán Ổn định. Khoảng tin cậy 95%: {theme.vn(info['gain_lo'], 2)} đến {theme.vn(info['gain_hi'], 2)}")
    t = theme.tokens()
    order = scores.sort_values("macro_f1")
    left, right = st.columns(2)
    with left:
        fig = go.Figure(go.Bar(x=order.macro_f1, y=order.name, orientation="h",
                               marker_color=[t["up"] if m == "mllib_gbt" else t["flat"] for m in order.model],
                               text=order.macro_f1.map(lambda v: theme.vn(v, 3)), textposition="outside",
                               hovertemplate="<b>%{y}</b><br>Macro-F1 %{x:.3f}<extra></extra>"))
        theme.style(fig, height=300, legend=False, xtitle="Macro-F1 trên giai đoạn kiểm tra (cao hơn là tốt hơn)")
        fig.update_xaxes(showgrid=True, range=[0, order.macro_f1.max() * 1.25])
        fig.update_yaxes(showgrid=False)
        theme.header("So với cách đoán đơn giản", "Cột xanh là mô hình Spark MLlib đang dùng.")
        theme.show(fig, "fc_scores")
    with right:
        sk = bt[(bt.kind == "skill") & bt.eligible]
        obs, pred = label_of((sk.target_share - sk.base) * 100, band), label_of((sk.pred_share - sk.base) * 100, band)
        counts = pd.crosstab(pd.Categorical(obs, LABELS), pd.Categorical(pred, LABELS), dropna=False)
        pct = counts.div(counts.sum(axis=1).replace(0, np.nan), axis=0).fillna(0) * 100
        names = [theme.DIRECTION_VI[x] for x in LABELS]
        fig = go.Figure(go.Heatmap(z=pct.to_numpy(), x=names, y=names, colorscale=theme.sequential_scale(), zmin=0, zmax=100, xgap=3, ygap=3, showscale=False,
                                   text=[[f"{pct.iloc[i, j]:.0f}%<br>({counts.iloc[i, j]})" for j in range(3)] for i in range(3)], texttemplate="%{text}",
                                   hovertemplate="Thực tế %{y}, dự báo %{x}<br>%{z:.0f}% các trường hợp<extra></extra>"))
        theme.style(fig, height=300, legend=False, xtitle="Mô hình dự báo", ytitle="Thực tế")
        fig.update_xaxes(side="top", showgrid=False)
        fig.update_yaxes(autorange="reversed", showgrid=False)
        theme.header("Đoán đúng và sai ra sao", "Mỗi hàng là hướng thực tế. Ô chéo là đoán đúng.")
        theme.show(fig, "fc_confusion")
    left, right = st.columns(2)
    with left:
        per_class, summary = direction_metrics(sk, "pred_share", band)
        theme.header("Precision, Recall, F1 theo nhãn", f"Mô hình Spark MLlib trên {summary['n']} dự báo kiểm tra.")
        avg = pd.DataFrame([
            {"label_vi": "Trung bình Macro", "precision": summary["macro_precision"], "recall": summary["macro_recall"], "f1": summary["macro_f1"], "support": summary["n"]},
            {"label_vi": "Trung bình có trọng số", "precision": summary["weighted_precision"], "recall": summary["weighted_recall"], "f1": summary["weighted_f1"], "support": summary["n"]}])
        table = pd.concat([per_class.drop(columns="label"), avg], ignore_index=True).round(3)
        st.dataframe(table.rename(columns={"label_vi": "Nhãn", "precision": "Precision", "recall": "Recall", "f1": "F1-score", "support": "Số mẫu"}),
                     hide_index=True, width="stretch")
    with right:
        rows = []
        for name, column in [("Spark MLlib GBT (đang dùng)", "pred_share"), ("Giữ nguyên quý cuối", "naive_share"), ("Luôn đoán Ổn định", None)]:
            _, s_ = direction_metrics(sk, column, band)
            rows.append({"Mô hình": name, "Precision": s_["macro_precision"], "Recall": s_["macro_recall"], "Macro-F1": s_["macro_f1"],
                         "Accuracy": s_["accuracy"], "Số mẫu": s_["n"]})
        theme.header("So sánh giữa các mô hình", "Trung bình Macro trên cùng các dự báo kiểm tra.")
        st.dataframe(pd.DataFrame(rows).round(3), hide_index=True, width="stretch")
    left, right = st.columns(2)
    with left:
        imp = g["importance"].sort_values("importance").tail(10)
        fig = go.Figure(go.Bar(x=imp.importance, y=imp.feature, orientation="h", marker_color=theme.series_colors()[0],
                               hovertemplate="<b>%{y}</b><br>%{x:.3f}<extra></extra>"))
        theme.style(fig, height=340, legend=False, xtitle="Độ quan trọng")
        fig.update_xaxes(showgrid=True)
        fig.update_yaxes(showgrid=False)
        theme.header("Mô hình dựa vào đâu", "10 yếu tố mô hình dựa vào nhiều nhất khi dự báo.")
        theme.show(fig, "fc_importance")
    with right:
        sel = g["model_selection"].assign(**{"Tín hiệu cộng đồng": lambda f: np.where(f.signals.astype(bool), "Có", "Không"),
                                             "Được chọn": lambda f: np.where(f.chosen.astype(bool), "✓", "")})
        sel = sel.rename(columns={"depth": "Độ sâu cây", "macro_f1": "Macro-F1", "mae_pp": "Sai số (điểm %)"})
        theme.header("Chọn cấu hình", f"Thử trên {info['selection_origins']} mốc có kết quả đến {qtext(info['selection_end'])}, trước giai đoạn kiểm tra.")
        st.dataframe(sel[["Độ sâu cây", "Tín hiệu cộng đồng", "Macro-F1", "Sai số (điểm %)", "Được chọn"]], hide_index=True, width="stretch")
        st.caption(("Thêm tín hiệu GitHub, npm, Stack Overflow giúp mô hình đoán tốt hơn trên giai đoạn chọn." if info["use_signals"]
                    else "Tín hiệu GitHub, npm, Stack Overflow không giúp mô hình đoán tốt hơn trên giai đoạn chọn, nên mô hình chỉ dùng lịch sử tuyển dụng."))
    with st.expander("Cách mô hình được kiểm chứng"):
        st.markdown(
            f"- Mục tiêu: tỷ lệ tin nhắc tới kỹ năng sau {info['horizon']} quý, so với trung bình năm vừa qua. Thay đổi vượt ±{theme.vn(band, 1)} điểm % là Tăng hoặc Giảm.\n"
            f"- Mô hình: Gradient Boosted Trees của Spark MLlib, {info['gbt_iter']} cây, độ sâu {info['depth']}, huấn luyện trên {info['train_rows']:,} dòng của bảng đặc trưng.\n".replace(",", ".")
            + f"- Tại mỗi mốc, mô hình chỉ học từ những gì đã biết tại mốc đó. Cấu hình chọn bằng dữ liệu đến {qtext(info['selection_end'])}, sau đó chấm một lần trên {info['holdout_origins']} mốc tiếp theo.\n"
            f"- Chỉ chấm {info['eligible_skills']} kỹ năng chiếm từ 1% số tin trở lên. Với 7 nhóm nghề, macro-F1 là {theme.vn(info['group_macro_f1'], 3)}.\n"
            "- Dữ liệu là tin tuyển dụng Hacker News, thiên về công ty công nghệ ở Mỹ, không đại diện cho mọi thị trường.")


def render(g):
    tabs = st.tabs(["Kỹ năng", "Nhóm nghề", "Độ tin cậy"])
    with tabs[0]:
        _skills(g)
    with tabs[1]:
        _groups(g)
    with tabs[2]:
        _reliability(g)

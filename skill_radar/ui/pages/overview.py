"""Trang Tổng quan: xu hướng nghề nghiệp CNTT từ tin tuyển dụng, 2015 đến nay."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from skill_radar.ui import theme
from skill_radar.ui.common import n_fmt, qdate, qtext

MIN_SHARE = 0.01
TOP_RANK = 10


def _year_change(frame, key):
    """Share over the last 4 quarters, the 4 before, and the change in percentage points."""
    periods = sorted(frame.period.unique())
    now, before = periods[-4:], periods[-8:-4]
    def share(ps):
        sub = frame[frame.period.isin(ps)]
        return sub.groupby(key).posts.sum() / sub.drop_duplicates("period").total.sum()
    out = pd.DataFrame({"now": share(now), "before": share(before)}).fillna(0)
    out["change"] = (out.now - out.before) * 100
    return out, now


def _kpis(g):
    dq, cq, f = g["demand_quarter"], g["category_quarter"], g["facts"]
    skills, _ = _year_change(dq, "skill")
    skills = skills[(skills.now >= MIN_SHARE) | (skills.before >= MIN_SHARE)]
    groups, _ = _year_change(cq, "category")
    up, down, grp = skills.change.idxmax(), skills.change.idxmin(), groups.change.idxmax()
    cols = st.columns(5)
    cols[0].metric("Tin tuyển dụng", n_fmt(dq.drop_duplicates("period").total.sum()), border=True,
                   help=f"Hacker News Ask HN Who is hiring, {qtext(f['first_quarter'])} đến {qtext(f['last_quarter'])}")
    cols[1].metric("Kỹ năng theo dõi", f["skills"], border=True, help="Thuộc 7 nhóm nghề, nhận diện bằng từ khóa")
    cols[2].metric("Nhóm nghề tăng mạnh nhất", theme.CATEGORY_VI[grp], delta=f"{groups.change[grp]:+.1f} điểm %".replace(".", ","), border=True,
                   help="So 4 quý gần nhất với 4 quý trước đó")
    cols[3].metric("Kỹ năng tăng mạnh nhất", g["label"][up], delta=f"{skills.change[up]:+.1f} điểm %".replace(".", ","), border=True,
                   help="Chỉ xét kỹ năng có ít nhất 1% số tin")
    cols[4].metric("Kỹ năng giảm mạnh nhất", g["label"][down], delta=f"{skills.change[down]:+.1f} điểm %".replace(".", ","), border=True,
                   help="Chỉ xét kỹ năng có ít nhất 1% số tin")


def _groups(g):
    cq = g["category_quarter"].sort_values("period")
    fig = go.Figure()
    for cat in [c for c in theme.CATEGORY_ORDER if c in set(cq.category)]:
        sub = cq[cq.category == cat]
        smooth = sub.posts.rolling(4, min_periods=4).sum() / sub.total.rolling(4, min_periods=4).sum()
        fig.add_trace(go.Scatter(x=qdate(sub.period), y=smooth, mode="lines", name=theme.CATEGORY_VI[cat],
                                 line={"color": theme.category_color(cat), "width": 2.5},
                                 hovertemplate="%{y:.1%}<extra>" + theme.CATEGORY_VI[cat] + "</extra>"))
    theme.style(fig, height=420, hover="x unified", ytickformat=".0%", ytitle="% tin tuyển dụng")
    theme.time_range(fig)
    fig.update_yaxes(showgrid=True)
    theme.header("Xu hướng các nhóm nghề", "Tỷ lệ tin tuyển dụng cần ít nhất một kỹ năng của nhóm, trung bình 4 quý gần nhất.")
    theme.show(fig, "ov_groups")


def _movers(g):
    skills, now = _year_change(g["demand_quarter"], "skill")
    skills = skills[(skills.now >= MIN_SHARE) | (skills.before >= MIN_SHARE)]
    shown = pd.concat([skills.nlargest(8, "change"), skills.nsmallest(8, "change")]).drop_duplicates().sort_values("change")
    t = theme.tokens()
    fig = go.Figure(go.Bar(x=shown.change, y=[g["label"][s] for s in shown.index], orientation="h",
                           marker_color=[t["up"] if v > 0 else t["down"] for v in shown.change],
                           customdata=list(zip(shown.before * 100, shown.now * 100)),
                           hovertemplate="<b>%{y}</b><br>%{customdata[0]:.1f}% → %{customdata[1]:.1f}% số tin<br>%{x:+.2f} điểm %<extra></extra>"))
    fig.add_vline(x=0, line_color=t["axis"], line_width=1)
    theme.style(fig, height=460, legend=False, xtitle="Thay đổi so với 4 quý trước (điểm %)")
    fig.update_xaxes(showgrid=True)
    fig.update_yaxes(showgrid=False)
    theme.header("Kỹ năng tăng và giảm mạnh nhất năm qua", f"So 4 quý gần nhất ({qtext(now[0])} đến {qtext(now[-1])}) với 4 quý trước đó.")
    theme.show(fig, "ov_movers")


def _ranks(g):
    sy = g["skill_year"]
    sy = sy.assign(share=sy.posts / sy.total)
    wide = sy.pivot(index="year", columns="skill", values="share").sort_index()
    years = [y for y in wide.index if y >= 2016]
    ranks = wide.loc[years].rank(axis=1, ascending=False, method="first")
    top = list(ranks.loc[years[-1]].sort_values().index[:TOP_RANK])
    fig = go.Figure()
    for s in top:
        color = theme.category_color(g["category"][s])
        fig.add_trace(go.Scatter(x=years, y=ranks[s], mode="lines+markers", name=g["label"][s], showlegend=False,
                                 line={"color": color, "width": 2.2}, marker={"size": 7, "color": color},
                                 hovertemplate="%{x}: hạng %{y:.0f}<extra>" + g["label"][s] + "</extra>"))
        fig.add_annotation(x=years[-1], y=ranks[s].iloc[-1], text=g["label"][s], showarrow=False, xanchor="left", xshift=10,
                           font={"size": 12, "color": theme.tokens()["text"]})
    theme.style(fig, height=460, legend=False)
    fig.update_yaxes(autorange=False, range=[TOP_RANK + 6.5, 0.5], dtick=1, title="Hạng (1 = nhiều tin nhất)")
    fig.update_xaxes(tickvals=years, tickformat="d", range=[years[0] - 0.5, years[-1] + 1.6])
    theme.header("Xếp hạng kỹ năng qua các năm", f"{TOP_RANK} kỹ năng đứng đầu năm {years[-1]}, màu theo nhóm nghề. Năm cuối tính đến quý gần nhất.")
    theme.show(fig, "ov_ranks")


def _outlook(g):
    fc = g["forecast"]
    fc = fc[(fc.kind == "skill") & fc.eligible]
    shown = pd.concat([fc.nlargest(5, "delta_pp"), fc.nsmallest(5, "delta_pp")]).drop_duplicates("entity").sort_values("delta_pp")
    t = theme.tokens()
    color = {"Rising": t["up"], "Stable": t["flat"], "Fading": t["down"]}
    fig = go.Figure(go.Bar(x=shown.delta_pp, y=shown.label, orientation="h", marker_color=[color[d] for d in shown.direction],
                           hovertemplate="<b>%{y}</b><br>Dự báo thay đổi %{x:+.2f} điểm %<extra></extra>"))
    fig.add_vline(x=0, line_color=t["axis"], line_width=1)
    theme.style(fig, height=330, legend=False, xtitle="Thay đổi dự báo sau 4 quý (điểm %)")
    fig.update_xaxes(showgrid=True)
    fig.update_yaxes(showgrid=False)
    theme.header(f"Dự báo đến {qtext(g['info']['target_period'])}", "5 kỹ năng dự báo tăng và 5 kỹ năng dự báo giảm nhiều nhất. Chi tiết ở trang Dự báo.")
    theme.show(fig, "ov_outlook")


def render(g):
    _kpis(g)
    _groups(g)
    left, right = st.columns(2)
    with left:
        _movers(g)
    with right:
        _outlook(g)
    _ranks(g)

"""RetailSense AI dashboard (Streamlit).

    streamlit run frontend/app.py

The dashboard never touches the database: everything comes from the FastAPI backend,
and every request carries the admin's login token.

Interactive features:
  * quick date presets (Today, 7 / 30 / 90 days, this month, this year, custom)
  * live overview with a pause switch, adjustable refresh rate and pop-up alerts for new orders
  * trend chart with previous-period comparison, moving average and a zoom slider
  * click a category or region bar to drill into its products; product-mix treemap
  * customer map you can box- or lasso-select, with a CSV export of the selection
  * forecast controls: history length, confidence band, category comparison, scenario adjustment
  * one-click reports for yesterday, last week and last month
"""
import os
from datetime import date, datetime, timedelta

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st

API_URL = os.getenv("RETAILSENSE_API", "http://localhost:8080").rstrip("/")

# Chart colours: one fixed colour per thing, used the same way on every page.
BLUE, ORANGE, AQUA, YELLOW, MAGENTA, GREEN, VIOLET, RED = (
    "#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948")
GRAY = "#8a8984"
CATEGORICAL = [BLUE, ORANGE, AQUA, YELLOW, MAGENTA, GREEN, VIOLET, RED]
COLOR = {"actual": BLUE, "forecast": ORANGE, "arima": AQUA, "prophet": YELLOW}
SEGMENT_COLOR = {   # fixed per segment name, so a segment keeps its colour whatever else is shown
    "Champions": BLUE, "Loyal Customers": AQUA, "Potential Loyalists": YELLOW, "Occasional Buyers": VIOLET,
    "Low Spenders": MAGENTA, "At Risk": ORANGE, "Hibernating": RED, "Dormant": GREEN, "Lost": GRAY,
}

st.set_page_config(page_title="RetailSense AI", page_icon="📈", layout="wide")


# =========================================================================== API helpers
def logout(message: str | None = None) -> None:
    for key in list(st.session_state):
        del st.session_state[key]
    if message:
        st.session_state["login_message"] = message
    st.rerun()


def api(method: str, path: str, raw: bool = False, **kwargs):
    """Call the backend with the login token. An expired session sends the admin back to the login page."""
    headers = {"Authorization": f"Bearer {st.session_state.get('token', '')}"}
    try:
        response = requests.request(method, f"{API_URL}{path}", headers=headers, timeout=120, **kwargs)
    except requests.ConnectionError:
        st.error(f"Cannot reach the backend at {API_URL}. Start it with: uvicorn backend.main:app --port 8080")
        st.stop()
    if response.status_code == 401:
        logout("Your session has expired. Please log in again.")
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise RuntimeError(str(detail))
    return response.content if raw else response.json()


def get(path: str, **params):
    return api("GET", path, params={k: v for k, v in params.items() if v not in (None, "", "All")})


# =========================================================================== formatting and charts
def money(value: float, currency: str = "₹") -> str:
    return f"{currency}{value:,.0f}"


def money_short(value: float, currency: str = "₹") -> str:
    """Compact Indian format for narrow tiles: 44.10 L (lakh) or 1.25 Cr (crore)."""
    if abs(value) >= 1e7:
        return f"{currency}{value / 1e7:.2f} Cr"
    if abs(value) >= 1e5:
        return f"{currency}{value / 1e5:.2f} L"
    return money(value, currency)


def category_colors(names) -> dict:
    """The same colour for a category on every chart (assigned in alphabetical order)."""
    return {name: CATEGORICAL[i % len(CATEGORICAL)] for i, name in enumerate(sorted(names))}


def delta(pct: float | None) -> str | None:
    return None if pct is None else f"{pct:+.1f}%"


def style(fig: go.Figure, height: int = 340, unified: bool = True) -> go.Figure:
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=40, b=10), hovermode="x unified" if unified else "closest",
                      legend=dict(orientation="h", yanchor="top", y=-0.12, x=0), plot_bgcolor="rgba(0,0,0,0)")
    fig.update_yaxes(tickformat=",.0f", gridcolor="rgba(128,128,128,0.15)")
    fig.update_xaxes(gridcolor="rgba(128,128,128,0.10)")
    return fig


def chart(fig: go.Figure, height: int = 340, **kwargs):
    return st.plotly_chart(style(fig, height), use_container_width=True, **kwargs)


def hbar(names: list, values: list, label: str, height: int = 340, key: str | None = None,
         value_format: str = ",.0f"):
    """Horizontal bar chart, largest at the top. With a key, bars are clickable and the click is returned.
    Plotly dims the bars that were not clicked. The figure must stay the same between reruns,
    otherwise Streamlit forgets the click."""
    fig = go.Figure(go.Bar(x=values[::-1], y=names[::-1], orientation="h", marker_color=BLUE, name=label,
                           hovertemplate=f"%{{y}}: %{{x:{value_format}}}<extra></extra>"))
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=10, b=10), xaxis_title=label,
                      plot_bgcolor="rgba(0,0,0,0)")
    fig.update_xaxes(tickformat=value_format, gridcolor="rgba(128,128,128,0.15)")
    if key is None:
        st.plotly_chart(fig, use_container_width=True)
        return None
    return st.plotly_chart(fig, use_container_width=True, key=key, on_select="rerun", selection_mode="points")


def clicked(event, axis: str = "y") -> str | None:
    """The label of the bar the user clicked, if any."""
    try:
        points = event.selection.points
    except AttributeError:
        return None
    return points[0].get(axis) if points else None


def clear_selection(*keys: str) -> None:
    for key in keys:
        st.session_state.pop(key, None)


def remember_click(event, store: str, axis: str = "y") -> str | None:
    """Keep the last clicked bar in session state, so the pick survives later reruns."""
    label = clicked(event, axis)
    if label is not None:
        st.session_state[store] = label
    return st.session_state.get(store)


def snapshot(key: tuple, loader):
    """Data for clickable charts, kept until the filters change or the user presses Refresh.
    Live orders change the numbers every few seconds, and a chart whose figure changes
    loses the user's click, so these charts show a snapshot instead."""
    cache = st.session_state.setdefault("snapshots", {})
    if key not in cache:
        cache[key] = (datetime.now(), loader())
    return cache[key]


def refresh_snapshots() -> None:
    st.session_state.pop("snapshots", None)


# =========================================================================== login page
def login_page() -> None:
    left, middle, right = st.columns([1, 1.2, 1])
    with middle:
        st.title("📈 RetailSense AI")
        st.caption("Intelligent sales analytics and demand forecasting")
        if message := st.session_state.pop("login_message", None):
            st.warning(message)
        with st.form("login"):
            st.subheader("Admin login")
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Log in", type="primary", use_container_width=True)
        if submitted:
            try:
                response = requests.post(f"{API_URL}/auth/login", timeout=30,
                                         data={"username": username, "password": password})
            except requests.ConnectionError:
                st.error(f"Cannot reach the backend at {API_URL}. Is it running?")
                return
            if response.status_code == 200:
                st.session_state["token"] = response.json()["access_token"]
                st.session_state["username"] = response.json()["username"]
                st.rerun()
            else:
                st.error("Incorrect username or password.")


# =========================================================================== sidebar
PAGES = {"Overview": "🏠", "Products & Regions": "🛍️", "Customer Segments": "👥", "Forecasts": "🔮",
         "Reports": "📄", "Store & System": "⚙️"}
PRESETS = ["Today", "7 days", "30 days", "90 days", "This month", "This year", "Custom"]


def preset_range(preset: str, today: date) -> tuple[date, date] | None:
    days = {"Today": 0, "7 days": 6, "30 days": 29, "90 days": 89}
    if preset in days:
        return today - timedelta(days=days[preset]), today
    if preset == "This month":
        return today.replace(day=1), today
    if preset == "This year":
        return today.replace(month=1, day=1), today
    return None


def sidebar() -> tuple[str, dict]:
    with st.sidebar:
        st.title("📈 RetailSense AI")
        st.caption(f"Logged in as **{st.session_state['username']}**")
        page = st.radio("Page", list(PAGES), format_func=lambda p: f"{PAGES[p]}  {p}", label_visibility="collapsed")

        filters = {}
        if page in ("Overview", "Products & Regions"):
            options = get("/sales/filters")
            st.divider()
            st.subheader("Filters")
            today = date.today()
            preset = st.pills("Period", PRESETS, default="30 days", key="preset") or "30 days"
            picked = preset_range(preset, today)
            if picked is None:
                chosen = st.date_input("From - to", (today - timedelta(days=29), today), max_value=today)
                picked = chosen if isinstance(chosen, tuple) and len(chosen) == 2 else (chosen, chosen)
            filters["start"], filters["end"] = picked[0].isoformat(), picked[1].isoformat()
            st.caption(f"{picked[0]:%d %b %Y} – {picked[1]:%d %b %Y}")
            filters["category"] = st.selectbox("Category", ["All"] + options["categories"])
            filters["region"] = st.selectbox("Region", ["All"] + options["regions"])

        st.divider()
        if st.button("Log out", use_container_width=True):
            logout()
    return page, filters


# =========================================================================== page: overview
def live_today() -> None:
    """Re-runs on its own (see page_overview), so new orders appear without pressing refresh."""
    data = get("/sales/today")
    cur, today, last_week = data["currency"], data["today"], data["same_time_last_week"]
    recent = data["recent_orders"]

    # Pop-up alert for every order that arrived since the last refresh.
    seen = st.session_state.get("seen_orders")
    if seen is None:
        st.session_state["seen_orders"] = {o["order_id"] for o in recent}
    else:
        new = [o for o in recent if o["order_id"] not in seen]
        for o in reversed(new[:4]):
            st.toast(f"**New order {o['order_id']}** · {money(o['total'], cur)} · {o['customer']}, {o['region']}",
                     icon="🛒")
        if len(new) > 4:
            st.toast(f"…and {len(new) - 4} more new orders", icon="🛒")
        seen.update(o["order_id"] for o in recent)

    head, stamp = st.columns([3, 1])
    head.subheader(f"Today, live · {datetime.now():%A %d %B}")
    stamp.caption(f"🟢 Updated {datetime.now():%H:%M:%S}")

    def versus(key: str) -> str | None:
        return f"{today[key] - last_week[key]:+,.0f} vs last {datetime.now():%A} by now" if last_week["orders"] else None

    a, b, c, d = st.columns(4)
    a.metric("Revenue today", money(today["revenue"], cur), versus("revenue"), border=True)
    b.metric("Orders today", f"{today['orders']:,}", versus("orders"), border=True)
    c.metric("Customers today", f"{today['customers']:,}", versus("customers"), border=True)
    d.metric("Average order value", money(today["avg_order_value"], cur), versus("avg_order_value"), border=True)

    left, right = st.columns([3, 2])
    with left:
        hourly = pd.DataFrame(data["hourly"])
        now_hour = f"{datetime.now():%H}:00"
        fig = go.Figure(go.Bar(x=hourly["period"], y=hourly["revenue"], name="Revenue",
                               marker_color=[ORANGE if p == now_hour else BLUE for p in hourly["period"]],
                               customdata=hourly["orders"],
                               hovertemplate="%{x}: %{y:,.0f} from %{customdata} order(s)<extra></extra>"))
        fig.update_layout(title="Revenue by hour today (current hour in orange)", yaxis_title=f"Revenue ({cur})")
        chart(fig, 300)
    with right:
        st.markdown("**Latest orders**")
        table = pd.DataFrame(recent)
        if table.empty:
            st.info("No orders yet.")
        else:
            when = pd.to_datetime(table["order_date"])
            table["time"] = when.dt.strftime("%d %b %H:%M:%S")
            table[" "] = ["🆕" if (datetime.now() - t).total_seconds() < 120 else "" for t in when]
            st.dataframe(table[[" ", "time", "order_id", "customer", "region", "total"]], hide_index=True,
                         use_container_width=True, height=265,
                         column_config={"total": st.column_config.NumberColumn(f"Total ({cur})", format="%.0f"),
                                        " ": st.column_config.TextColumn(" ", width="small")})


def page_overview(filters: dict) -> None:
    controls = st.columns([1, 2, 3])
    live = controls[0].toggle("Live updates", value=True, help="Refresh today's numbers automatically")
    every = controls[1].select_slider("Refresh every", [5, 10, 30, 60], value=10, format_func=lambda s: f"{s} s",
                                      disabled=not live)
    st.fragment(live_today, run_every=every if live else None)()
    st.divider()

    data = get("/sales/summary", **filters)
    cur, now, change = data["currency"], data["current"], data["change_pct"]
    st.subheader(f"Selected period: {data['start']} to {data['end']}")
    a, b, c, d = st.columns(4)
    a.metric("Revenue", money(now["revenue"], cur), delta(change["revenue"]), border=True)
    b.metric("Orders", f"{now['orders']:,}", delta(change["orders"]), border=True)
    c.metric("Customers", f"{now['customers']:,}", delta(change["customers"]), border=True)
    d.metric("Average order value", money(now["avg_order_value"], cur), delta(change["avg_order_value"]), border=True)
    st.caption("Change is against the period of the same length just before the selected one.")

    opts = st.columns([2, 1, 1, 1])
    granularity = opts[0].segmented_control("Show revenue per", ["day", "week", "month"], default="day") or "day"
    compare = opts[1].toggle("vs previous period", value=True)
    smooth = opts[2].toggle("Moving average", value=False)
    zoom = opts[3].toggle("Zoom slider", value=False)

    trend = pd.DataFrame(get("/sales/trends", granularity=granularity, **filters))
    fig = go.Figure(go.Scatter(x=trend["period"], y=trend["revenue"], mode="lines+markers", name="Revenue",
                               line=dict(color=BLUE, width=2), marker=dict(size=5), customdata=trend["orders"],
                               hovertemplate="%{y:,.0f} from %{customdata} order(s)<extra>This period</extra>"))
    if compare:
        start, end = date.fromisoformat(data["start"]), date.fromisoformat(data["end"])
        length = (end - start).days + 1
        prev = pd.DataFrame(get("/sales/trends", granularity=granularity, category=filters.get("category"),
                                region=filters.get("region"), start=(start - timedelta(days=length)).isoformat(),
                                end=(start - timedelta(days=1)).isoformat()))
        n = min(len(prev), len(trend))
        if n:
            fig.add_trace(go.Scatter(x=trend["period"][-n:], y=prev["revenue"][-n:].values, mode="lines",
                                     name="Previous period", line=dict(color=GRAY, width=1.5, dash="dash"),
                                     customdata=prev["period"][-n:].values,
                                     hovertemplate="%{y:,.0f} on %{customdata}<extra>Previous</extra>"))
    if smooth and len(trend) > 2:
        window = {"day": 7, "week": 4, "month": 3}[granularity]
        fig.add_trace(go.Scatter(x=trend["period"], y=trend["revenue"].rolling(window, min_periods=1).mean(),
                                 mode="lines", name=f"{window}-{granularity} average", line=dict(color=ORANGE, width=2),
                                 hovertemplate="%{y:,.0f}<extra>Average</extra>"))
    fig.update_layout(title=f"Revenue per {granularity}", yaxis_title=f"Revenue ({cur})")
    fig.update_yaxes(rangemode="tozero")
    fig.update_xaxes(rangeslider_visible=zoom)
    chart(fig, 420 if zoom else 360)


# =========================================================================== page: products & regions
def page_products(filters: dict) -> None:
    st.header("Products & Regions")
    cur = "₹"
    period = (filters.get("start"), filters.get("end"))
    taken, categories_data = snapshot(("categories", *period, filters.get("region")), lambda: get(
        "/sales/categories", start=filters.get("start"), end=filters.get("end"), region=filters.get("region")))
    info, button = st.columns([5, 1])
    info.caption(f"Click a category or region bar to drill into its products. Figures as of {taken:%H:%M:%S}.")
    button.button("↻ Refresh", on_click=refresh_snapshots, use_container_width=True)

    a, b = st.columns(2)
    with a:
        st.subheader("Revenue by category")
        categories = pd.DataFrame(categories_data)
        if categories.empty:
            st.info("No sales in this period.")
            return
        event = hbar(categories["name"].tolist(), categories["revenue"].tolist(), f"Revenue ({cur})", 300,
                     key="cat_click")
        picked_category = remember_click(event, "pick_category")
    with b:
        st.subheader("Revenue by region")
        region_category = picked_category or filters.get("category")
        _, region_data = snapshot(("regions", *period, region_category), lambda: get(
            "/sales/regions", start=filters.get("start"), end=filters.get("end"), category=region_category))
        top_regions = pd.DataFrame(region_data).head(10)
        event = hbar(top_regions["name"].tolist(), top_regions["revenue"].tolist(), f"Revenue ({cur})", 300,
                     key="region_click")
        picked_region = remember_click(event, "pick_region")

    category = picked_category or filters.get("category")
    region = picked_region or filters.get("region")
    if picked_category or picked_region:
        chips = " · ".join(f"**{v}**" for v in (picked_category, picked_region) if v)
        left, right = st.columns([4, 1])
        left.info(f"Showing products for {chips}")
        right.button("Clear selection", on_click=clear_selection,
                     args=("cat_click", "region_click", "pick_category", "pick_region"),
                     use_container_width=True)

    st.subheader("Products")
    c1, c2, c3 = st.columns([1.2, 1.2, 2])
    which = c1.segmented_control("Show", ["Top", "Bottom"], default="Top") or "Top"
    rank_by = c2.segmented_control("Rank by", ["Revenue", "Units"], default="Revenue") or "Revenue"
    count = c3.slider("How many", 5, 30, 10)
    products = pd.DataFrame(get("/products/top", start=filters.get("start"), end=filters.get("end"),
                                category=category, region=region, limit=count, bottom=which == "Bottom",
                                sort=rank_by.lower()))
    if products.empty:
        st.info("No product sales for this selection.")
        return
    metric = "revenue" if rank_by == "Revenue" else "units"
    left, right = st.columns([3, 2])
    with left:
        hbar(products["name"].tolist(), products[metric].tolist(),
             f"Revenue ({cur})" if metric == "revenue" else "Units sold", max(300, 28 * len(products)))
    with right:
        st.dataframe(products[["name", "category", "units", "revenue"]], hide_index=True, use_container_width=True,
                     height=max(300, 28 * len(products)),
                     column_config={"revenue": st.column_config.ProgressColumn(
                         f"Revenue ({cur})", format="%.0f", min_value=0, max_value=float(products["revenue"].max())),
                         "units": st.column_config.NumberColumn("Units")})

    with st.expander("Product mix: click a category to zoom in, click the centre to zoom out", expanded=False):
        mix = pd.DataFrame(get("/products/top", start=filters.get("start"), end=filters.get("end"),
                               region=region, limit=500))
        if not mix.empty:
            fig = px.treemap(mix, path=[px.Constant("All products"), "category", "name"], values="revenue",
                             color="category", color_discrete_map=category_colors(mix["category"].unique()),
                             hover_data={"units": True, "revenue": ":,.0f"})
            fig.update_traces(hovertemplate="%{label}<br>Revenue %{value:,.0f}<extra></extra>", root_color="#f4f4f2")
            fig.update_layout(height=460, margin=dict(l=0, r=0, t=10, b=0))
            st.plotly_chart(fig, use_container_width=True)


# =========================================================================== page: segments
def page_segments() -> None:
    st.header("Customer Segments")
    data = get("/segments")
    if not data["segments"]:
        st.info("Segments have not been computed yet. Go to Store & System and press Retrain.")
        return
    cur, evaluation = data["currency"], data["evaluation"]
    st.caption(f"RFM + K-Means · K = {evaluation['k']} clusters · Silhouette Score {evaluation['silhouette']:.3f} · "
               f"{evaluation['customers']:,} customers · last computed {data['computed_at'].replace('T', ' ')}")

    segments = pd.DataFrame(data["segments"])
    for column, (_, row) in zip(st.columns(len(segments)), segments.iterrows()):
        column.metric(row["segment"], f"{row['customers']:,}", border=True,
                      help=f"Last order {row['avg_recency_days']:.0f} days ago, {row['avg_frequency']:.1f} orders, "
                           f"{money(row['avg_monetary'], cur)} spent on average")
        column.caption(f"{row['share']}% of customers · {money_short(row['total_revenue'], cur)} revenue")

    customers = pd.DataFrame(get("/segments/customers", limit=3000))
    left, right = st.columns([1, 2])
    with left:
        st.subheader("Pick a segment")
        event = hbar(segments["segment"].tolist(), segments["customers"].tolist(), "Customers", 300,
                     key="seg_click")
        picked_segment = remember_click(event, "pick_segment")
        if picked_segment:
            st.button(f"Show all segments (now: {picked_segment})", on_click=clear_selection,
                      args=("seg_click", "pick_segment", "seg_map"), use_container_width=True)
        metric = st.segmented_control("Bar length", ["Customers", "Revenue"], default="Customers", key="seg_metric")
        if metric == "Revenue":
            hbar(segments["segment"].tolist(), segments["total_revenue"].tolist(), f"Revenue ({cur})", 220)
    with right:
        st.subheader("Customer map")
        st.caption("Each dot is a customer. Drag a box or lasso around dots to list those customers below.")
        shown = customers if not picked_segment else customers[customers["segment"] == picked_segment]
        fig = go.Figure()
        for name in segments["segment"]:
            part = shown[shown["segment"] == name]
            if part.empty:
                continue
            fig.add_trace(go.Scattergl(
                x=part["recency_days"], y=part["monetary"], mode="markers", name=name,
                marker=dict(color=SEGMENT_COLOR.get(name, GRAY), size=(part["frequency"].clip(1, 60) ** 0.5) * 2.2 + 3,
                            opacity=0.7, line=dict(width=0.5, color="white")),
                customdata=part[["customer_id", "name", "frequency"]].values,
                hovertemplate="%{customdata[1]}<br>Last order %{x} days ago<br>Spent %{y:,.0f}"
                              "<br>%{customdata[2]} orders<extra>%{fullData.name}</extra>"))
        fig.update_layout(xaxis_title="Days since last order (recency)", yaxis_title=f"Total spent ({cur}, log scale)",
                          dragmode="lasso")
        fig.update_yaxes(type="log", tickvals=[10 ** e * m for e in range(1, 8) for m in (1, 2, 5)])
        event = st.plotly_chart(style(fig, 420, unified=False), use_container_width=True, key="seg_map",
                                on_select="rerun", selection_mode=("points", "box", "lasso"))
        lasso_ids = {p["customdata"][0] for p in (event.selection.points if event else []) if p.get("customdata")}

    st.subheader("Customer list")
    a, b = st.columns([2, 1])
    search = a.text_input("Search by name or e-mail", placeholder="e.g. patil")
    segment_filter = b.selectbox("Segment", ["All"] + segments["segment"].tolist(),
                                 index=(1 + segments["segment"].tolist().index(picked_segment)) if picked_segment else 0)
    listing = customers.copy()
    if lasso_ids:
        listing = listing[listing["customer_id"].isin(lasso_ids)]
        st.info(f"{len(listing):,} customers selected on the map.")
    if segment_filter != "All":
        listing = listing[listing["segment"] == segment_filter]
    if search:
        needle = search.strip().lower()
        listing = listing[listing["name"].str.lower().str.contains(needle) | listing["email"].str.contains(needle)]
    st.dataframe(listing.drop(columns=["customer_id"]), hide_index=True, use_container_width=True, height=320,
                 column_config={"monetary": st.column_config.NumberColumn(f"Spent ({cur})", format="%.0f"),
                                "recency_days": st.column_config.NumberColumn("Days since last order"),
                                "frequency": st.column_config.NumberColumn("Orders")})
    st.download_button(f"⬇ Download these {len(listing):,} customers (CSV)",
                       listing.drop(columns=["customer_id"]).to_csv(index=False).encode(),
                       file_name=f"customers_{(segment_filter if segment_filter != 'All' else 'all').replace(' ', '_').lower()}.csv",
                       mime="text/csv", disabled=listing.empty)

    with st.expander("How K was chosen: Elbow Method and Silhouette Score"):
        curves = pd.DataFrame(evaluation["curves"])
        a, b = st.columns(2)
        with a:
            fig = go.Figure(go.Scatter(x=curves["k"], y=curves["wcss"], mode="lines+markers", name="WCSS",
                                       line=dict(color=BLUE, width=2), marker=dict(size=8)))
            fig.add_vline(x=evaluation["k"], line_dash="dash", line_color="gray")
            fig.update_layout(title="Elbow curve: within-cluster sum of squares", xaxis_title="K")
            chart(fig, 300)
        with b:
            fig = go.Figure(go.Scatter(x=curves["k"], y=curves["silhouette"], mode="lines+markers",
                                       name="Silhouette", line=dict(color=BLUE, width=2), marker=dict(size=8)))
            fig.add_vline(x=evaluation["k"], line_dash="dash", line_color="gray")
            fig.update_layout(title="Silhouette Score (higher is better)", xaxis_title="K")
            style(fig, 300).update_yaxes(tickformat=".2f")
            st.plotly_chart(fig, use_container_width=True)
        st.caption("The dashed line marks the chosen K: the best Silhouette Score among K = 3 to 6, "
                   "the range that gives a usable number of segments.")


# =========================================================================== page: forecasts
def page_forecasts() -> None:
    st.header("Demand Forecasts")
    overview = get("/forecast")
    if not overview:
        st.info("Forecasts have not been trained yet. Go to Store & System and press Retrain.")
        return
    names = [o["category"] for o in overview]

    c1, c2, c3, c4 = st.columns([2, 2, 1, 2])
    category = c1.selectbox("Category", names)
    weeks = c2.slider("Weeks of history shown", 8, 104, 52, step=4)
    band = c3.toggle("95% range", value=True)
    adjust = c4.slider("Scenario: adjust forecast by", -30, 30, 0, step=5, format="%d%%",
                       help="For planning only, e.g. +10% for a planned promotion. The model's own forecast is "
                            "shown in the table.")

    data = get(f"/forecast/{category}", history_weeks=weeks)
    cur = data["currency"]
    history, forecast = pd.DataFrame(data["history"]), pd.DataFrame(data["forecast"])
    factor = 1 + adjust / 100
    planned = forecast[["predicted", "lower", "upper"]] * factor

    a, b, c, d = st.columns(4)
    a.metric("Model in use", data["model"].replace("_", " ").title(), border=True)
    b.metric("Test error (MAPE)", f"{data['mape']:.1f}%" if data["mape"] is not None else "n/a", border=True,
             help="Average % error on the weeks held back for testing; lower is better")
    c.metric(f"Next {len(forecast)} weeks", money(planned["predicted"].sum(), cur),
             f"{adjust:+d}% scenario" if adjust else None, border=True)
    if len(history) >= len(forecast):
        last = sum(history["revenue"][-len(forecast):])
        d.metric(f"Last {len(forecast)} weeks (actual)", money(last, cur),
                 delta(round((planned["predicted"].sum() - last) / last * 100, 1)) if last else None, border=True)

    fig = go.Figure()
    if band:
        fig.add_trace(go.Scatter(x=forecast["period"], y=planned["upper"], mode="lines", line=dict(width=0),
                                 showlegend=False, hoverinfo="skip"))
        fig.add_trace(go.Scatter(x=forecast["period"], y=planned["lower"], mode="lines", line=dict(width=0),
                                 fill="tonexty", fillcolor="rgba(235,104,52,0.18)", name="95% range", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=history["period"], y=history["revenue"], mode="lines", name="Actual sales",
                             line=dict(color=COLOR["actual"], width=2), hovertemplate="%{y:,.0f}<extra>Actual</extra>"))
    fig.add_trace(go.Scatter(x=forecast["period"], y=planned["predicted"], mode="lines+markers",
                             name="Forecast" + (f" ({adjust:+d}%)" if adjust else ""),
                             line=dict(color=COLOR["forecast"], width=2, dash="dash"), marker=dict(size=8),
                             hovertemplate="%{y:,.0f}<extra>Forecast</extra>"))
    fig.update_layout(title=f"{category}: weekly sales and forecast", yaxis_title=f"Revenue per week ({cur})")
    fig.update_yaxes(rangemode="tozero")
    chart(fig, 400)

    table = forecast.rename(columns={"period": "week starting", "predicted": "model forecast",
                                     "lower": "lower (95%)", "upper": "upper (95%)"})
    if adjust:
        table["scenario"] = planned["predicted"].round(0)
    st.dataframe(table, hide_index=True, use_container_width=True,
                 column_config={k: st.column_config.NumberColumn(format="%.0f")
                                for k in ("model forecast", "lower (95%)", "upper (95%)", "scenario")})

    evaluation = data["evaluation"] or {}
    holdout = evaluation.get("holdout")
    tab_test, tab_compare, tab_all = st.tabs(["Model test", "Compare categories", "All categories"])
    with tab_test:
        if holdout:
            st.caption("Both models were trained without the last weeks, then asked to predict them. "
                       "The one with the lower MAPE is used for the forecast above. Click a legend entry to hide it.")
            fig = go.Figure(go.Scatter(x=holdout["periods"], y=holdout["actual"], mode="lines+markers", name="Actual",
                                       line=dict(color=COLOR["actual"], width=2), marker=dict(size=8),
                                       hovertemplate="%{y:,.0f}"))
            for model in ("arima", "prophet"):
                if model in holdout:
                    fig.add_trace(go.Scatter(x=holdout["periods"], y=holdout[model], mode="lines+markers",
                                             name=model.upper() if model == "arima" else "Prophet",
                                             line=dict(color=COLOR[model], width=2, dash="dot"),
                                             marker=dict(size=8), hovertemplate="%{y:,.0f}"))
            fig.update_yaxes(rangemode="tozero")
            chart(fig, 320)
        elif evaluation.get("note"):
            st.info(f"Simple moving average used: {evaluation['note']}.")
    with tab_compare:
        chosen = st.multiselect("Categories to compare", names, default=names[:min(3, len(names))])
        fig = go.Figure()
        for i, name in enumerate(chosen):
            other = get(f"/forecast/{name}", history_weeks=weeks)
            color = category_colors(names)[name]                        # colour follows the category
            hist = pd.DataFrame(other["history"])
            fut = pd.DataFrame(other["forecast"])
            fig.add_trace(go.Scatter(x=hist["period"], y=hist["revenue"], mode="lines", name=name, legendgroup=name,
                                     line=dict(color=color, width=1.8), hovertemplate="%{y:,.0f}"))
            fig.add_trace(go.Scatter(x=fut["period"], y=fut["predicted"], mode="lines", name=f"{name} forecast",
                                     legendgroup=name, showlegend=False, line=dict(color=color, width=1.8, dash="dash"),
                                     hovertemplate="%{y:,.0f} (forecast)"))
        fig.update_layout(title="Weekly sales (solid) and forecast (dashed)", yaxis_title=f"Revenue per week ({cur})")
        fig.update_yaxes(rangemode="tozero")
        chart(fig, 380)
    with tab_all:
        rows = []
        for o in overview:
            arima, prophet = o["models"].get("arima", {}), o["models"].get("prophet", {})
            rows.append({"category": o["category"], "model selected": o["selected"],
                         "ARIMA MAPE (%)": arima.get("mape"), "ARIMA RMSE": arima.get("rmse"),
                         "Prophet MAPE (%)": prophet.get("mape"), "Prophet RMSE": prophet.get("rmse"),
                         "weeks of history": o["weeks_of_history"]})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
        st.caption(f"Last trained {overview[0]['computed_at'].replace('T', ' ')}. Retraining runs every night.")


# =========================================================================== page: reports
def show_report(report: dict) -> None:
    data, cur = report["data"], report["data"]["currency"]
    st.subheader(data["title"])
    st.caption(f"Compared with {data['compare_start']} to {data['compare_end']}")

    for column, kpi in zip(st.columns(len(data["kpis"])), data["kpis"]):
        value = money_short(kpi["current"], cur) if kpi["is_money"] else f"{kpi['current']:,}"
        column.metric(kpi["label"], value, delta(kpi["change_pct"]), border=True,
                      help=money(kpi["current"], cur) if kpi["is_money"] else None)

    a, b = st.columns(2)
    for column, fmt, label in ((a, "pdf", "⬇ Download PDF"), (b, "xlsx", "⬇ Download Excel")):
        content = api("GET", f"/reports/{report['report_id']}/download", raw=True, params={"format": fmt})
        column.download_button(label, content, use_container_width=True, key=f"dl-{report['report_id']}-{fmt}",
                               file_name=f"retailsense_{data['report_type']}_{data['start_date']}_to_{data['end_date']}.{fmt}")

    if not data["kpis"][1]["current"]:
        st.info("No orders were recorded in this period.")
        return

    trend = pd.DataFrame(data["trend"])
    fig = go.Figure(go.Bar(x=trend["period"], y=trend["revenue"], marker_color=BLUE, name="Revenue",
                           customdata=trend["orders"],
                           hovertemplate="%{x}: %{y:,.0f} from %{customdata} order(s)<extra></extra>"))
    fig.update_layout(title=f"Revenue per {data['trend_granularity']}", yaxis_title=f"Revenue ({cur})")
    chart(fig, 300)

    tabs = st.tabs(["Products", "Categories", "Regions", "Customers", "Forecast"])
    with tabs[0]:
        st.dataframe(pd.DataFrame(data["top_products"])[["name", "category", "units", "revenue"]],
                     hide_index=True, use_container_width=True)
    with tabs[1]:
        cats = pd.DataFrame(data["categories"])
        fig = px.pie(cats, names="name", values="revenue", hole=0.55, color="name",
                     color_discrete_map=category_colors(cats["name"]))
        fig.update_traces(textinfo="label+percent", hovertemplate="%{label}: %{value:,.0f}<extra></extra>")
        fig.update_layout(height=320, margin=dict(l=10, r=10, t=10, b=10), showlegend=False)
        st.plotly_chart(fig, use_container_width=True)
    with tabs[2]:
        regions = pd.DataFrame(data["regions"])
        hbar(regions["name"].tolist()[:12], regions["revenue"].tolist()[:12], f"Revenue ({cur})", 320)
    with tabs[3]:
        customers = data["customers"]
        st.markdown(f"**{customers['new']:,} new** and **{customers['returning']:,} returning** customers bought.")
        if data["segments"]:
            st.dataframe(pd.DataFrame(data["segments"]), hide_index=True, use_container_width=True)
    with tabs[4]:
        if data["forecast"]:
            st.markdown(f"Demand forecast for the week starting **{data['forecast'][0]['week_starting']}**")
            st.dataframe(pd.DataFrame(data["forecast"]).drop(columns=["week_starting"]),
                         hide_index=True, use_container_width=True)
        else:
            st.caption("No forecast available yet.")


def generate(kind: str, body: dict) -> None:
    with st.spinner("Building the report ..."):
        try:
            st.session_state["report"] = api("POST", "/reports", json={"report_type": kind, **body})
            st.toast("Report ready", icon="📄")
        except RuntimeError as exc:
            st.error(f"Could not generate the report: {exc}")


def page_reports() -> None:
    st.header("Reports")
    today = date.today()
    last_month_end = today.replace(day=1) - timedelta(days=1)

    st.markdown("**Quick reports**")
    q1, q2, q3, q4 = st.columns(4)
    if q1.button("📅 Yesterday", use_container_width=True):
        generate("daily", {"date": (today - timedelta(days=1)).isoformat()})
    if q2.button("🗓️ Last week", use_container_width=True):
        generate("weekly", {"date": (today - timedelta(days=7)).isoformat()})
    if q3.button("📆 Last month", use_container_width=True):
        generate("monthly", {"date": last_month_end.isoformat()})
    if q4.button("📈 This month so far", use_container_width=True):
        generate("custom", {"date": today.replace(day=1).isoformat(), "end_date": today.isoformat()})

    kinds = {"Daily": "daily", "Weekly": "weekly", "Monthly": "monthly", "Custom range": "custom"}
    with st.expander("Choose any period", expanded="report" not in st.session_state):
        choice = st.segmented_control("Report type", list(kinds), default="Daily") or "Daily"
        kind, body = kinds[choice], None
        if kind == "daily":
            day = st.date_input("Day", today - timedelta(days=1), max_value=today)
            body = {"date": day.isoformat()}
        elif kind == "weekly":
            day = st.date_input("Any day in the week", today - timedelta(days=7), max_value=today)
            monday = day - timedelta(days=day.weekday())
            st.caption(f"Week: Monday {monday:%d %b %Y} to Sunday {monday + timedelta(days=6):%d %b %Y}")
            body = {"date": day.isoformat()}
        elif kind == "monthly":
            months = [(today.replace(day=1) - pd.DateOffset(months=i)).date() for i in range(36)]
            month = st.selectbox("Month", months, index=1, format_func=lambda d: f"{d:%B %Y}")
            body = {"date": month.isoformat()}
        else:
            picked = st.date_input("From - to", (today - timedelta(days=13), today), max_value=today)
            if isinstance(picked, tuple) and len(picked) == 2:
                body = {"date": picked[0].isoformat(), "end_date": picked[1].isoformat()}
            else:
                st.caption("Pick both a start and an end date.")
        if st.button("Generate report", type="primary", disabled=body is None):
            generate(kind, body)

    if "report" in st.session_state:
        with st.container(border=True):
            show_report(st.session_state["report"])

    st.divider()
    st.subheader("Previously generated reports")
    history = get("/reports", limit=30)
    if not history:
        st.caption("None yet.")
        return
    table = pd.DataFrame(history)[["report_id", "title", "created_at"]]
    table["created_at"] = table["created_at"].str.replace("T", " ")
    event = st.dataframe(table, hide_index=True, use_container_width=True, on_select="rerun",
                         selection_mode="single-row", key="report_history",
                         column_config={"report_id": st.column_config.NumberColumn("#", width="small")})
    st.caption("Click a row to open that report.")
    rows = event.selection.rows if event else []
    if rows:
        report_id = int(table.iloc[rows[0]]["report_id"])
        if st.session_state.get("report", {}).get("report_id") != report_id:
            st.session_state["report"] = get(f"/reports/{report_id}")
            st.rerun()


# =========================================================================== page: store & system
def page_system() -> None:
    st.header("Store & System")
    status = get("/system/status")
    store, data = status["store"], status["data"]

    st.subheader("WooCommerce connection")
    a, b, c = st.columns(3)
    a.metric("Store URL", store["url"] or "not set", border=True)
    b.metric("REST API keys", "Set ✅" if store["api_keys_set"] else "Missing ❌", border=True)
    c.metric("Webhook secret", "Set ✅" if store["webhook_secret_set"] else "Missing ❌", border=True)
    st.caption("These are set in the .env file (WC_URL, WC_CONSUMER_KEY, WC_CONSUMER_SECRET, WC_WEBHOOK_SECRET).")
    st.code(f"{API_URL}/webhooks/woocommerce/order", language=None)
    st.caption("↑ Webhook delivery URL to enter in WooCommerce (copy button on the right).")

    a, b, c, d = st.columns(4)
    a.metric("Orders stored", f"{data['orders']:,}", border=True)
    b.metric("Customers", f"{data['customers']:,}", border=True)
    c.metric("Products", f"{data['products']:,}", border=True)
    d.metric("Last order at", data["last_order"][11:] if data["last_order"] else "none", border=True)
    sources = data["orders_by_source"]
    st.caption(f"Last order: {(data['last_order'] or 'none').replace('T', ' ')} · orders by source: "
               + ", ".join(f"{k}: {v:,}" for k, v in sources.items())
               + f" · last REST sync: {(store['last_sync'] or 'never').replace('T', ' ')}")

    left, right = st.columns(2)
    with left:
        with st.container(border=True):
            st.subheader("Sync with the store")
            st.write("Imports products and any new or changed orders through the WooCommerce REST API. "
                     "Live orders arrive by webhook on their own; use this for the first import.")
            full = st.checkbox("Re-import everything (slower)")
            if st.button("Sync now", disabled=not store["api_keys_set"]):
                with st.spinner("Talking to WooCommerce ..."):
                    try:
                        result = api("POST", "/sync/woocommerce", params={"full": full})
                        st.success(f"Synced {result['products']} products; orders: {result['orders']}")
                    except RuntimeError as exc:
                        st.error(str(exc))
    with right:
        with st.container(border=True):
            st.subheader("Retrain the models")
            models = status["models"]
            st.write(f"Segments last computed: **{models.get('segmentation', 'never').replace('T', ' ')}** "
                     f"(every {status['scheduler']['segmentation_every_minutes']} min).  \n"
                     f"Forecasts last trained: **{models.get('forecast', 'never').replace('T', ' ')}** "
                     f"(every night at {status['scheduler']['forecast_retrain_hour']:02d}:00).")
            what = st.segmented_control("Retrain", ["Both", "Segments only", "Forecasts only"], default="Both")
            if st.button("Retrain now"):
                with st.status("Retraining ...", expanded=True) as box:
                    try:
                        params = {"segments": what != "Forecasts only", "forecasts": what != "Segments only"}
                        st.write("Segmenting customers ..." if params["segments"] else "Skipping segments")
                        st.write("Training ARIMA and Prophet for every category ..." if params["forecasts"]
                                 else "Skipping forecasts")
                        result = api("POST", "/models/retrain", params=params)
                        box.update(label="Retraining finished", state="complete")
                        st.success(" · ".join(f"{k}: {v['status']}" for k, v in result.items()))
                    except RuntimeError as exc:
                        box.update(label="Retraining failed", state="error")
                        st.error(str(exc))

    st.subheader("Recent webhook deliveries")
    events = pd.DataFrame(status["webhooks"]["recent"])
    if events.empty:
        st.caption("No webhook has been received yet.")
    else:
        events["received_at"] = events["received_at"].str.replace("T", " ")
        outcome = st.multiselect("Show outcomes", sorted(events["outcome"].unique()),
                                 default=sorted(events["outcome"].unique()))
        st.dataframe(events[events["outcome"].isin(outcome)], hide_index=True, use_container_width=True)


# =========================================================================== main
def main() -> None:
    if "token" not in st.session_state:
        login_page()
        return
    page, filters = sidebar()
    try:
        if page == "Overview":
            page_overview(filters)
        elif page == "Products & Regions":
            page_products(filters)
        elif page == "Customer Segments":
            page_segments()
        elif page == "Forecasts":
            page_forecasts()
        elif page == "Reports":
            page_reports()
        else:
            page_system()
    except RuntimeError as exc:
        st.error(f"The backend reported a problem: {exc}")


main()

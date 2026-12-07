"""Streamlit entry point for the order profitability dashboard."""

from hashlib import sha256
from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from analysis_model import LEVERS, METRICS, REQUIRED, SEGMENTS, Portfolio, find_target, load_orders, segment_summary


LABELS = {
    "gross": "Gross sales", "discount": "Discounts", "refund": "Refunds",
    "revenue": "Retained revenue", "product_cost": "Product cost",
    "delivery": "Outbound delivery", "handling": "Return handling",
    "profit": "Contribution profit", "margin": "Contribution margin", "return_rate": "Return rate",
}
ASSUMPTIONS = (
    "Order count, order mix, units and product cost stay fixed. Discount recovery increases the charged price "
    "toward list price with no change in demand. Return prevention applies the same relative reduction to "
    "observed returns and saves their refund and eligible handling cost. A prevented return keeps the new "
    "charged price after discount recovery. Outbound savings apply to all orders. Intervention costs, changes "
    "in demand, stock recovery, taxes and overhead are outside the model. Validate feasibility and costs "
    "before acting. Historical differences between groups do not establish causation."
)


def money(value, precision=0):
    return f"₹{value:,.{precision}f}" if value >= 0 else f"−₹{-value:,.{precision}f}"


def rate(value):
    return "—" if value is None or pd.isna(value) else f"{value:.2f}%"


def points(value):
    return "—" if value is None else f"{value:+.2f} pp"


def clear_upload_state():
    for key in list(st.session_state):
        if key.startswith("selection_"):
            del st.session_state[key]


def filter_orders(orders):
    st.sidebar.header("Filters")
    st.sidebar.caption("All dashboard and scenario results use this selection.")
    selected = orders
    if "Order_Date" in orders:
        dates = orders["Order_Date"].dropna()
        if not dates.empty and st.sidebar.checkbox("Filter by order date", key="selection_use_date"):
            start, end = dates.min().date(), dates.max().date()
            window = st.sidebar.date_input(
                "Order date range", (start, end), min_value=start, max_value=end, key="selection_dates",
            )
            if len(window) != 2:
                st.info("Choose both a start and an end date.")
                st.stop()
            selected = selected.loc[selected["Order_Date"].between(*map(pd.Timestamp, window))]
    for column, label in SEGMENTS.items():
        if column in orders:
            choices = st.sidebar.multiselect(label, sorted(orders[column].unique()), key=f"selection_{column}")
            if choices:
                selected = selected.loc[selected[column].isin(choices)]
    status = st.sidebar.selectbox(
        "Return status", ("All orders", "Kept orders", "Returned orders"), key="selection_return_status",
    )
    if status != "All orders":
        selected = selected.loc[selected["Returned"].eq(status == "Returned orders")]
    return selected


def management_insights(orders, base, portfolio, dimensions):
    st.header("Management Insights")
    if base["gross"]:
        st.text(f"Discounts reduced gross sales by {money(base['discount'])} "
                f"({rate(100 * base['discount'] / base['gross'])}). Review where discounts and low "
                "contribution overlap before changing prices.")
    if portfolio.returns:
        burden = base["refund"] + portfolio.returned_handling
        st.text(f"Returns were {rate(base['return_rate'])} of orders. Refunds plus handling on returned "
                f"orders totaled {money(burden)}. This is the recorded return burden before intervention costs.")
        if "Return_Reason" in orders:
            reasons = orders.loc[orders["Returned"], "Return_Reason"]
            reasons = reasons.loc[reasons.ne("Unspecified")].value_counts()
            if not reasons.empty:
                st.text(f"Most frequently recorded return reason: {reasons.index[0]} "
                        f"({reasons.iloc[0]:,} orders). Check the underlying cases before choosing a fix.")
        if "Category" in dimensions and orders["Category"].nunique() > 1:
            counts = orders.loc[orders["Returned"], "Category"].value_counts()
            st.text(f"{counts.index[0]} accounted for {counts.iloc[0]:,} returns "
                    f"({rate(100 * counts.iloc[0] / portfolio.returns)} of all returns in this selection).")
    else:
        st.text("This selection contains no returned orders. Return prevention has no modeled benefit here.")
    if dimensions:
        dimension = "Category" if "Category" in dimensions else next(iter(dimensions))
        groups = segment_summary(orders, dimension)
        if len(groups) > 1:
            losses = groups.loc[groups["profit"].lt(0)]
            if not losses.empty:
                worst = losses.iloc[0]
                st.text(f"Largest contribution loss by {dimensions[dimension].lower()}: "
                        f"{worst[dimension]} ({money(worst['profit'])} across {worst['orders']:,} orders).")
            elif base["margin"] is not None and groups["margin"].notna().any():
                weak = groups.loc[groups["margin"].idxmin()]
                st.text(f"Lowest {dimensions[dimension].lower()} margin: {weak[dimension]} "
                        f"at {rate(weak['margin'])}, compared with {rate(base['margin'])} overall.")
    if "Campaign" in orders:
        campaigns = segment_summary(orders, "Campaign").dropna(subset=["discount_rate"])
        if len(campaigns) > 1:
            campaign = campaigns.loc[campaigns["discount_rate"].idxmax()]
            st.text(f"Highest effective campaign discount: {campaign['Campaign']} at "
                    f"{rate(campaign['discount_rate'])} of gross sales, with a {rate(campaign['margin'])} "
                    f"contribution margin across {campaign['orders']:,} orders.")
    if "on_time" in orders:
        comparison = orders.dropna(subset=["on_time"]).groupby("on_time")["Returned"].agg(["mean", "size"])
        if len(comparison) == 2:
            late, on_time = comparison.loc[False], comparison.loc[True]
            st.text(f"Late orders returned at {rate(100 * late['mean'])} ({late['size']:,.0f} timed orders), "
                    f"compared with {rate(100 * on_time['mean'])} for on-time orders ({on_time['size']:,.0f}). "
                    "Use this association to select cases for review.")


def overview(orders, portfolio, base, dimensions):
    st.header("Historical performance")
    for column, metric in zip(st.columns(4), ("gross", "revenue", "profit", "margin")):
        column.metric(LABELS[metric], rate(base[metric]) if metric == "margin" else money(base[metric]))
    volume, returns, satisfaction, delivery = st.columns(4)
    volume.metric("Orders", f"{len(orders):,}", help=f"{orders['Units'].sum():,.0f} units ordered.")
    returns.metric("Return rate", rate(base["return_rate"]), help=f"{portfolio.returns:,} returned orders.")
    rating = orders["Customer_Rating"].dropna() if "Customer_Rating" in orders else pd.Series(dtype=float)
    satisfaction.metric("Customer rating", f"{rating.mean():.2f} / 5" if len(rating) else "—",
                        help=f"Average of {len(rating):,} available ratings.")
    if "on_time" in orders:
        timed = orders["on_time"].dropna()
        delivery.metric("On-time delivery", rate(100 * timed.mean()) if len(timed) else "—",
                        help=f"{len(timed):,} orders have both a promise and an actual delivery time.")
    else:
        delivery.metric("On-time delivery", "—")

    management_insights(orders, base, portfolio, dimensions)
    st.subheader("Sales-to-profit reconciliation")
    keys = ("gross", "discount", "refund", "revenue", "product_cost", "delivery", "handling", "profit")
    chart = go.Figure(go.Waterfall(
        x=[LABELS[key] for key in keys],
        y=[base["gross"], -base["discount"], -base["refund"], 0,
           -base["product_cost"], -base["delivery"], -base["handling"], 0],
        measure=["absolute", "relative", "relative", "total", "relative", "relative", "relative", "total"],
        decreasing={"marker": {"color": "#b94c44"}}, totals={"marker": {"color": "#246868"}},
        hovertemplate="%{x}<br>₹%{y:,.2f}<extra></extra>",
    ))
    chart.update_layout(height=365, yaxis_title="INR", margin=dict(t=12, b=15))
    st.plotly_chart(chart, width="stretch", config={"displaylogo": False})
    with st.expander("How the measures reconcile"):
        st.markdown(
            "Gross sales are the recorded pre-discount amounts. Discounts equal gross sales minus recorded "
            "net sales. Net sales are the charged amounts before refunds. Returned orders receive a full "
            "refund of that charge. Retained revenue equals gross sales minus discounts and refunds. "
            "Contribution profit subtracts units × unit cost, outbound delivery and return handling from "
            "retained revenue. Product cost remains incurred on returns. Contribution margin divides profit "
            "by retained revenue and is unavailable at zero revenue. Return rate divides returned orders by "
            "all orders. Ratings and on-time delivery use available values. Delivery is on time when actual "
            "hours are at or below promised hours."
        )
        st.table(pd.DataFrame({"Measure": [LABELS[key] for key in METRICS],
                               "Amount": [money(base[key], 2) for key in METRICS]}))


def segments(orders, dimensions):
    st.header("Segment profitability")
    if not dimensions:
        st.info("Upload segment columns to break down performance by category, campaign, city, product or channel.")
        return
    dimension = st.selectbox("Group orders by", tuple(dimensions), format_func=dimensions.get, key="selection_group")
    summary = segment_summary(orders, dimension)
    st.caption("Chart shows up to eight groups with the lowest contribution and eight with the highest. "
               "The table includes every group and its order count.")
    display = pd.concat([summary.head(8), summary.tail(8)]).drop_duplicates(subset=dimension)
    chart = go.Figure(go.Bar(
        x=display["profit"], y=display[dimension].map(escape), orientation="h",
        marker_color=["#b94c44" if value < 0 else "#246868" for value in display["profit"]],
        customdata=display[["revenue", "orders", "return_rate"]],
        hovertemplate="Contribution ₹%{x:,.2f}<br>Retained revenue ₹%{customdata[0]:,.2f}"
                      "<br>Orders %{customdata[1]:,.0f}<br>Return rate %{customdata[2]:.2f}%<extra></extra>",
    ))
    chart.update_layout(height=max(300, len(display) * 29 + 100), xaxis_title="Contribution profit (INR)",
                        yaxis={"type": "category", "autorange": "reversed"}, margin=dict(t=10, b=15))
    st.plotly_chart(chart, width="stretch", config={"displaylogo": False})
    table = summary[[dimension, "orders", "revenue", "profit", "margin", "return_rate", "discount_rate"]]
    st.dataframe(
        table.rename(columns={dimension: dimensions[dimension], "orders": "Orders", "revenue": "Retained revenue",
                              "profit": "Contribution profit", "margin": "Margin (%)",
                              "return_rate": "Return rate (%)", "discount_rate": "Discount rate (%)"}),
        hide_index=True, width="stretch", column_config={
            "Retained revenue": st.column_config.NumberColumn(format="₹ %,.2f"),
            "Contribution profit": st.column_config.NumberColumn(format="₹ %,.2f"),
            "Margin (%)": st.column_config.NumberColumn(format="%.2f"),
            "Return rate (%)": st.column_config.NumberColumn(format="%.2f"),
            "Discount rate (%)": st.column_config.NumberColumn(format="%.2f"),
        },
    )
    comparable = summary.dropna(subset=["margin"]).nlargest(25, "revenue")
    if len(comparable) > 1:
        st.subheader("Return rate and contribution margin")
        st.caption("Up to 25 groups with the most retained revenue. Hover to inspect each group. "
                   "Differences reflect the observed order mix and can guide further investigation.")
        relationship = go.Figure(go.Scatter(
            x=comparable["return_rate"], y=comparable["margin"], mode="markers",
            marker={"color": "#246868", "size": 11},
            text=comparable[dimension].map(escape), customdata=comparable[["orders", "revenue"]],
            hovertemplate="%{text}<br>Return rate %{x:.2f}%<br>Contribution margin %{y:.2f}%"
                          "<br>Orders %{customdata[0]:,.0f}<br>Retained revenue ₹%{customdata[1]:,.2f}<extra></extra>",
        ))
        relationship.update_layout(height=340, xaxis_title="Return rate (%)", yaxis_title="Contribution margin (%)",
                                   margin=dict(t=12, b=15))
        st.plotly_chart(relationship, width="stretch", config={"displaylogo": False})


def scenarios(portfolio, base):
    st.header("What-if analysis")
    st.caption("Hypothetical results for the current filters. All settings start at the historical baseline.")
    columns = st.columns(3)
    prompts = ("Share of recorded discounts recovered", "Share of observed returns prevented",
               "Reduction in outbound delivery cost")
    adjustments = tuple(
        column.slider(prompt, 0, 100, 0, format="%d%%", key=f"selection_scenario_{index}") / 100
        for index, (column, prompt) in enumerate(zip(columns, prompts))
    )
    estimate = portfolio.scenario(adjustments)
    st.table(pd.DataFrame([
        {"Measure": LABELS[key], "Historical": rate(base[key]) if is_rate else money(base[key], 2),
         "Scenario": rate(estimate[key]) if is_rate else money(estimate[key], 2),
         "Change": ("—" if base[key] is None or estimate[key] is None else
                    points(estimate[key] - base[key]) if is_rate else money(estimate[key] - base[key], 2))}
        for key in (*METRICS, "margin", "return_rate") for is_rate in [key in {"margin", "return_rate"}]
    ]))
    with st.expander("Scenario assumptions"):
        st.write(ASSUMPTIONS)

    st.subheader("Goal seeking and intervention priorities")
    st.caption("Set operating limits for this selection. The defaults are planning examples.")
    limits = tuple(
        column.number_input(f"{lever} limit (%)", 0.0, 100.0, default, 0.1, format="%.1f",
                            key=f"selection_limit_{index}") / 100
        for index, (column, lever, default) in enumerate(zip(st.columns(3), LEVERS, (20.0, 25.0, 15.0)))
    )
    solo = []
    for index, (lever, limit) in enumerate(zip(LEVERS, limits)):
        isolated = portfolio.scenario(tuple(limit if other == index else 0 for other in range(3)))
        solo.append((lever, limit, isolated["profit"] - base["profit"]))
    solo.sort(key=lambda row: row[2], reverse=True)
    st.caption("Ranked by modeled profit gain when each intervention is applied alone at its limit. "
               "Pilot the highest-potential feasible changes and compare gains with implementation costs. "
               "Use the combined scenario for joint effects.")
    st.table(pd.DataFrame([{"Intervention": lever, "At limit": f"{limit:.1%}", "Profit gain": money(gain, 2)}
                           for lever, limit, gain in solo]))
    kind = st.radio("Target measure", ("Contribution margin", "Contribution profit"),
                    horizontal=True, key="selection_target_measure")
    metric = "margin" if kind == "Contribution margin" else "profit"
    if metric == "margin":
        target = st.number_input("Target contribution margin (%)", max_value=100.0,
                                 value=20.0, step=0.1, key="selection_goal_margin")
        format_target = rate
    else:
        target = st.number_input("Target contribution profit (INR)", min_value=-1e15, max_value=1e15,
                                 value=round(base["profit"], 2), step=1000.0, key="selection_goal_profit")
        format_target = money
    status, solution, maximum = find_target(portfolio, metric, target, limits)
    if status == "baseline":
        st.success("The historical selection already meets this target.")
    elif status == "unattainable":
        upper = format_target(maximum[metric]) if maximum[metric] is not None else "undefined at zero retained revenue"
        st.warning(f"Unattainable within these limits. The best modeled {kind.lower()} is {upper}.")
    elif status == "not_found":
        st.warning("The search did not find a verified combination. The model has not ruled out a solution.")
    else:
        result = portfolio.scenario(solution)
        st.success(f"Feasible within the model. Estimated {kind.lower()} reaches {format_target(result[metric])}.")
        st.table(pd.DataFrame({"Intervention": LEVERS, "Required change": [f"{value:.1%}" for value in solution]}))
        st.caption(f"Estimated profit {money(result['profit'], 2)} · margin {rate(result['margin'])} "
                   f"· return rate {rate(result['return_rate'])}")
    st.caption("The solver increases all interventions by the same fraction of their individual limits, "
               "then rounds up to 0.1 percentage point within each cap. Under these assumptions, profit "
               "and margin reach their maximum at the combined limits. The solution uses a balanced share "
               "of limits and does not optimize implementation cost.")


def main():
    st.set_page_config(page_title="Order Profitability", page_icon="📊", layout="wide")
    st.title("Order Profitability")
    st.caption("Management dashboard for sales, returns and contribution")
    st.sidebar.header("Order data")
    st.sidebar.caption("Public classroom app. Do not upload confidential or personal data.")
    upload = st.sidebar.file_uploader("Upload order CSV", type=["csv"], max_upload_size=10,
                                      key="upload", on_change=clear_upload_state)
    with st.sidebar.expander("Expected CSV format"):
        st.write("UTF-8, comma separated, one row per order. Column names are case-sensitive.")
        st.code("\n".join(REQUIRED), language=None)
        st.write("Amounts use INR and nonnegative numbers without currency symbols or thousands separators. "
                 "Net sales are after discounts and before refunds. Returned accepts Yes/No, True/False or 1/0. "
                 "Optional dates use YYYY-MM-DD and customer ratings use a 1–5 scale.")
    if upload is None:
        clear_upload_state()
        st.info("Upload a compatible order CSV from the sidebar to view the dashboard.")
        return
    content = upload.getvalue()
    fingerprint = (upload.name, sha256(content).digest())
    if st.session_state.get("selection_upload_identity") != fingerprint:
        clear_upload_state()
        st.session_state["selection_upload_identity"] = fingerprint
    try:
        orders, notes = load_orders(content)
    except ValueError as error:
        st.error(str(error))
        return
    for note in notes:
        st.warning(note)
    selected = filter_orders(orders).copy()
    st.caption(f"{len(selected):,} of {len(orders):,} valid orders selected · INR")
    if selected.empty:
        st.info("No orders match these filters. Clear or broaden the selection.")
        return
    if {"Promised_Delivery_Hours", "Actual_Delivery_Hours"} <= set(selected.columns):
        promised, actual = selected["Promised_Delivery_Hours"], selected["Actual_Delivery_Hours"]
        selected["on_time"] = actual.le(promised).astype("boolean").where(actual.notna() & promised.notna())
    dimensions = {key: value for key, value in SEGMENTS.items() if key in selected}
    portfolio = Portfolio.from_orders(selected)
    base = portfolio.scenario()
    historical, breakdown, planning = st.tabs(("Overview", "Segments", "Scenario planner"))
    with historical:
        overview(selected, portfolio, base, dimensions)
    with breakdown:
        segments(selected, dimensions)
    with planning:
        scenarios(portfolio, base)


if __name__ == "__main__":
    main()

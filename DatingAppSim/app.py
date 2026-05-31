"""
app.py -- A/B Test Analysis Dashboard
Run with:  streamlit run app.py

A product-data-science demonstration: a complete experiment-analysis workflow
on a simulated dating-app feature test, from sample-size planning through
segment-level readouts.
"""

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
import streamlit as st

from simulate import ExperimentConfig, simulate_experiment, true_effects
from analysis import (
    required_sample_size, achieved_power, proportion_test, cuped_adjust,
    peeking_simulation, naive_peeking_false_positive_rate,
    segment_analysis, benjamini_hochberg,
)

st.set_page_config(page_title="A/B Test Analysis — Smart Conversation Starters",
                   layout="wide", initial_sidebar_state="expanded")

# ---- light styling ----
st.markdown("""
<style>
  .stApp { background: #0f1419; }
  h1, h2, h3 { color: #e8eef2; font-family: 'Georgia', serif; }
  p, label, .stMarkdown { color: #c4ccd2; }
  .metric-card { background:#1a212b; border:1px solid #2a3540; border-radius:10px;
                 padding:18px 20px; }
  .ship { color:#4ade80; font-weight:600; }
  .nope { color:#f87171; font-weight:600; }
  .muted { color:#7c8893; font-size:0.85rem; }
  [data-testid="stSidebar"] { background:#141a21; }
</style>
""", unsafe_allow_html=True)

ACCENT = "#5b9bd5"
TREAT = "#5b9bd5"
CTRL = "#8b95a0"

PRIMARY = "replied_within_24h"
SECONDARY = "retained_d7"
GUARDRAIL = "reported_or_blocked"
METRIC_LABELS = {
    PRIMARY: "Reply within 24h (primary)",
    SECONDARY: "7-day retention (secondary)",
    GUARDRAIL: "Report/block rate (guardrail)",
}


@st.cache_data
def load(seed, n_users):
    cfg = ExperimentConfig(seed=seed, n_users=n_users)
    return simulate_experiment(cfg), true_effects(cfg), cfg


# ---------------- Sidebar ----------------
st.sidebar.title("Experiment controls")
st.sidebar.caption("A simulated experiment with known ground-truth effects, "
                   "so every method can be checked against the truth.")
seed = st.sidebar.number_input("Random seed", 0, 999, 13)
n_users = st.sidebar.select_slider("Total users in experiment",
                                   [5000, 10000, 20000, 40000, 80000], 40000)
alpha = st.sidebar.select_slider("Significance level (α)",
                                 [0.01, 0.05, 0.10], 0.05)
df, truth, cfg = load(seed, n_users)

st.sidebar.markdown("---")
st.sidebar.markdown("**Scenario**")
st.sidebar.caption(
    "New feature *Smart Conversation Starters* suggests an opener when a user "
    "opens a match. We test whether it lifts replies and retention without "
    "raising reports/blocks."
)

# ---------------- Header ----------------
st.title("Smart Conversation Starters — A/B Test Readout")
st.markdown(
    "<span class='muted'>Randomized 50/50 assignment · primary metric: reply "
    "within 24h · pre-registered guardrail: report/block rate</span>",
    unsafe_allow_html=True)

tabs = st.tabs(["① Plan (power)", "② Results", "③ CUPED", "④ Peeking",
                "⑤ Segments", "⑥ Decision"])

# ---------------- Tab 1: Power ----------------
with tabs[0]:
    st.header("Sample-size planning — done before the experiment")
    st.markdown(
        "Power analysis answers: *how many users do we need to reliably detect "
        "a lift worth shipping?* The minimum detectable effect (MDE) is a "
        "**product** decision — the smallest lift we'd act on.")
    c1, c2 = st.columns([1, 1.4])
    with c1:
        mde = st.slider("Minimum detectable effect (absolute pp)",
                        0.5, 5.0, 1.5, 0.1) / 100
        power_target = st.slider("Target power", 0.5, 0.95, 0.80, 0.05)
        n_req = required_sample_size(cfg.base_reply_rate, mde,
                                     alpha=alpha, power=power_target)
        st.markdown(f"<div class='metric-card'>Required <b>per group</b>:"
                    f"<h2 style='color:{ACCENT};margin:4px 0'>{n_req:,}</h2>"
                    f"<span class='muted'>total ≈ {2*n_req:,}</span></div>",
                    unsafe_allow_html=True)
        ach = achieved_power(cfg.base_reply_rate, mde, n_users // 2, alpha=alpha)
        st.markdown(f"<div class='metric-card' style='margin-top:12px'>"
                    f"Power at current N ({n_users//2:,}/group):"
                    f"<h2 style='color:{ACCENT};margin:4px 0'>{ach:.0%}</h2></div>",
                    unsafe_allow_html=True)
    with c2:
        mdes = np.arange(0.5, 5.01, 0.1) / 100
        ns = [required_sample_size(cfg.base_reply_rate, m, alpha=alpha,
                                   power=power_target) for m in mdes]
        fig = go.Figure(go.Scatter(x=mdes * 100, y=ns, mode="lines",
                                    line=dict(color=ACCENT, width=3)))
        fig.add_vline(x=mde * 100, line_dash="dash", line_color="#f0a868")
        fig.update_layout(
            title="Smaller effects cost more users (per group)",
            xaxis_title="Minimum detectable effect (pp)",
            yaxis_title="Required N per group",
            template="plotly_dark", height=420,
            paper_bgcolor="#0f1419", plot_bgcolor="#1a212b")
        st.plotly_chart(fig, use_container_width=True)
    st.info("Key idea: sample size is decided **before** looking at outcomes. "
            "Detecting smaller lifts requires disproportionately more users.")

# ---------------- Tab 2: Results ----------------
with tabs[1]:
    st.header("Primary & secondary results")
    res = {m: proportion_test(df, m, alpha=alpha)
           for m in [PRIMARY, SECONDARY, GUARDRAIL]}
    cols = st.columns(3)
    for col, m in zip(cols, [PRIMARY, SECONDARY, GUARDRAIL]):
        r = res[m]
        sig = ("<span class='ship'>significant</span>" if r["significant"]
               else "<span class='nope'>not significant</span>")
        guard_flag = ""
        if m == GUARDRAIL and r["significant"]:
            guard_flag = "<br><span class='nope'>⚠ guardrail moved</span>"
        col.markdown(
            f"<div class='metric-card'><b>{METRIC_LABELS[m]}</b><br>"
            f"<span class='muted'>control {r['control_rate']:.1%} → "
            f"treatment {r['treatment_rate']:.1%}</span>"
            f"<h2 style='color:{ACCENT};margin:6px 0'>{r['lift_abs']*100:+.2f} pp</h2>"
            f"<span class='muted'>95% CI [{r['ci_low']*100:+.2f}, "
            f"{r['ci_high']*100:+.2f}] · rel {r['lift_rel']:+.1%}</span><br>"
            f"p = {r['p_value']:.2e} · {sig}{guard_flag}</div>",
            unsafe_allow_html=True)

    st.markdown("### Lift estimates vs. ground truth")
    st.caption("Because the experiment is simulated, we can check that each "
               "confidence interval actually covers the true effect.")
    truth_map = {PRIMARY: truth["reply_rate_lift_abs"],
                 SECONDARY: truth["d7_retention_lift_abs"],
                 GUARDRAIL: truth["report_rate_effect_abs"]}
    fig = go.Figure()
    ys = [METRIC_LABELS[m] for m in [PRIMARY, SECONDARY, GUARDRAIL]]
    for i, m in enumerate([PRIMARY, SECONDARY, GUARDRAIL]):
        r = res[m]
        fig.add_trace(go.Scatter(
            x=[r["lift_abs"] * 100], y=[ys[i]], mode="markers",
            marker=dict(color=ACCENT, size=12),
            error_x=dict(type="data",
                         array=[(r["ci_high"] - r["lift_abs"]) * 100],
                         arrayminus=[(r["lift_abs"] - r["ci_low"]) * 100],
                         color=ACCENT, thickness=2, width=8),
            showlegend=False))
        fig.add_trace(go.Scatter(
            x=[truth_map[m] * 100], y=[ys[i]], mode="markers",
            marker=dict(color="#f0a868", size=11, symbol="x"),
            name="true effect" if i == 0 else None,
            showlegend=(i == 0)))
    fig.add_vline(x=0, line_dash="dot", line_color="#5a6570")
    fig.update_layout(template="plotly_dark", height=320,
                      xaxis_title="Absolute lift (pp)",
                      paper_bgcolor="#0f1419", plot_bgcolor="#1a212b",
                      legend=dict(orientation="h", y=1.15))
    st.plotly_chart(fig, use_container_width=True)

    # multiple comparisons
    pvals = [res[m]["p_value"] for m in [PRIMARY, SECONDARY]]
    rej = benjamini_hochberg(pvals, alpha=alpha)
    st.caption(f"Multiple-comparison check (Benjamini–Hochberg across the two "
               f"success metrics at α={alpha}): "
               f"{'both remain significant' if all(rej) else 'see adjusted results'}.")

# ---------------- Tab 3: CUPED ----------------
with tabs[2]:
    st.header("CUPED — variance reduction with pre-experiment data")
    st.markdown(
        "Some outcome noise is explained by how active a user already was "
        "*before* the test. CUPED subtracts that predictable part, shrinking "
        "variance and tightening confidence intervals — **without** biasing the "
        "estimate, because the covariate predates assignment.")
    plain = proportion_test(df, PRIMARY, alpha=alpha)
    cu = cuped_adjust(df, PRIMARY, "prior_week_sessions")
    c1, c2 = st.columns(2)
    c1.markdown(
        f"<div class='metric-card'><b>Without CUPED</b>"
        f"<h3 style='color:{CTRL}'>{plain['lift_abs']*100:+.2f} pp</h3>"
        f"<span class='muted'>CI width "
        f"{(plain['ci_high']-plain['ci_low'])*100:.2f} pp</span></div>",
        unsafe_allow_html=True)
    c2.markdown(
        f"<div class='metric-card'><b>With CUPED</b>"
        f"<h3 style='color:{ACCENT}'>{cu['lift_abs']*100:+.2f} pp</h3>"
        f"<span class='muted'>CI width "
        f"{(cu['ci_high']-cu['ci_low'])*100:.2f} pp · "
        f"variance −{cu['variance_reduction_pct']:.1f}%</span></div>",
        unsafe_allow_html=True)
    st.success(f"CUPED cut outcome variance by "
               f"{cu['variance_reduction_pct']:.1f}%. Equivalent to running a "
               f"larger experiment at no extra cost — the same precision with "
               f"fewer users, or more precision with the same users.")

# ---------------- Tab 4: Peeking ----------------
with tabs[3]:
    st.header("The peeking problem")
    st.markdown(
        "Checking for significance repeatedly as data arrives and stopping at "
        "the first p < α dramatically inflates false positives. This is one of "
        "the most common ways real experiments go wrong.")
    path, crossed = peeking_simulation(df, PRIMARY, n_looks=20, alpha=alpha,
                                       seed=seed)
    fig = go.Figure(go.Scatter(x=path["n_seen"], y=path["p_value"],
                               mode="lines+markers",
                               line=dict(color=ACCENT, width=2)))
    fig.add_hline(y=alpha, line_dash="dash", line_color="#f87171",
                  annotation_text=f"α = {alpha}")
    fig.update_layout(template="plotly_dark", height=360,
                      title="p-value as data accumulates (one experiment)",
                      xaxis_title="Users observed", yaxis_title="p-value",
                      paper_bgcolor="#0f1419", plot_bgcolor="#1a212b")
    st.plotly_chart(fig, use_container_width=True)

    with st.spinner("Simulating false-positive rate under the null…"):
        fpr = naive_peeking_false_positive_rate(
            cfg.base_reply_rate, min(n_users, 20000), n_looks=10,
            alpha=alpha, n_sims=300, seed=seed)
    c1, c2 = st.columns(2)
    c1.metric("False-positive rate, single test", f"{alpha:.0%}")
    c2.metric("False-positive rate, peeking 10×", f"{fpr:.0%}",
              delta=f"+{(fpr-alpha)*100:.0f}pp", delta_color="inverse")
    st.warning("Under **no true effect**, naive peeking flags a false win far "
               "more than α of the time. Fixes: commit to a fixed sample size, "
               "or use sequential methods (alpha-spending / always-valid "
               "inference) that budget the error across looks.")

# ---------------- Tab 5: Segments ----------------
with tabs[4]:
    st.header("Segment analysis")
    st.markdown(
        "An average effect can hide very different responses across user types "
        "— and occasionally a segment moves opposite to the whole "
        "(Simpson's paradox). Always check before shipping.")
    seg = segment_analysis(df, PRIMARY, alpha=alpha)
    fig = px.bar(seg, x="segment", y="lift_abs", color="significant",
                 color_discrete_map={True: ACCENT, False: "#8b95a0"},
                 labels={"lift_abs": "Absolute lift", "segment": ""})
    fig.update_layout(template="plotly_dark", height=380,
                      paper_bgcolor="#0f1419", plot_bgcolor="#1a212b",
                      yaxis_tickformat=".1%")
    fig.add_hline(y=0, line_color="#5a6570")
    st.plotly_chart(fig, use_container_width=True)
    show = seg.copy()
    for c in ["control_rate", "treatment_rate", "lift_abs", "lift_rel"]:
        show[c] = (show[c] * 100).round(2).astype(str) + (
            "%" if c.endswith("rel") else " pp")
    show["p_value"] = show["p_value"].apply(lambda v: f"{v:.2e}")
    st.dataframe(show, use_container_width=True, hide_index=True)
    st.info("Here the gain concentrates in newer users; power users are flat. "
            "That's an actionable product insight, not just a number — it "
            "suggests where the feature earns its keep.")

# ---------------- Tab 6: Decision ----------------
with tabs[5]:
    st.header("Ship / no-ship recommendation")
    r_p = proportion_test(df, PRIMARY, alpha=alpha)
    r_g = proportion_test(df, GUARDRAIL, alpha=alpha)
    primary_win = r_p["significant"] and r_p["lift_abs"] > 0
    guard_ok = not (r_g["significant"] and r_g["lift_abs"] > 0)
    practical = r_p["lift_abs"] >= 0.01  # 1pp practical bar

    decision = primary_win and guard_ok and practical
    st.markdown(
        f"<div class='metric-card'><h2>{'✅ Ship' if decision else '🟡 Hold'}"
        f"</h2></div>", unsafe_allow_html=True)
    st.markdown("#### Why")
    st.markdown(
        f"- Primary metric: **{r_p['lift_abs']*100:+.2f}pp** "
        f"({'significant' if r_p['significant'] else 'not significant'}, "
        f"p={r_p['p_value']:.1e}) — {'clears' if primary_win else 'fails'} "
        f"the statistical bar.\n"
        f"- Practical significance: lift "
        f"{'≥' if practical else '<'} 1pp threshold — "
        f"{'meets' if practical else 'below'} the bar worth shipping for.\n"
        f"- Guardrail (reports/blocks): "
        f"{'no significant harm' if guard_ok else '⚠ significant increase'} — "
        f"{'safe' if guard_ok else 'blocker'}.")
    st.caption("Statistical significance ≠ practical significance. A tiny but "
               "'significant' lift in a huge sample may not be worth the "
               "complexity of shipping and maintaining a feature.")

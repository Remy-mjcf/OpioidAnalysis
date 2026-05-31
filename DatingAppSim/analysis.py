"""
analysis.py
-----------
The statistical core. Each function is deliberately small and documented so the
reasoning is transparent and defensible in an interview.

Covered:
  1. Power analysis & sample-size planning (BEFORE looking at results)
  2. Two-proportion z-test with confidence interval on the lift
  3. Practical vs. statistical significance (minimum detectable effect)
  4. CUPED variance reduction using a pre-experiment covariate
  5. The peeking problem (why repeated significance checks inflate false positives)
  6. Segment analysis (heterogeneous effects / Simpson's-paradox guardrail)
  7. Multiple-comparison correction across metrics

Conventions: two-sided tests, alpha = 0.05 unless stated.
"""

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.power import NormalIndPower
from statsmodels.stats.proportion import proportions_ztest, proportion_confint


# ---------------------------------------------------------------------------
# 1. Power analysis -- done BEFORE the experiment to choose sample size.
# ---------------------------------------------------------------------------
def required_sample_size(baseline_rate, mde_abs, alpha=0.05, power=0.80):
    """Per-group sample size to detect an absolute lift `mde_abs` on a rate.

    MDE = Minimum Detectable Effect: the smallest lift we care to catch.
    Choosing it is a PRODUCT decision (what lift is worth shipping for),
    not a statistical one. Power = P(detect a true effect of size MDE).
    """
    p1, p2 = baseline_rate, baseline_rate + mde_abs
    # Cohen's h: the standardized effect size for two proportions.
    h = 2 * np.arcsin(np.sqrt(p2)) - 2 * np.arcsin(np.sqrt(p1))
    n = NormalIndPower().solve_power(
        effect_size=abs(h), alpha=alpha, power=power, alternative="two-sided"
    )
    return int(np.ceil(n))


def achieved_power(baseline_rate, mde_abs, n_per_group, alpha=0.05):
    p1, p2 = baseline_rate, baseline_rate + mde_abs
    h = 2 * np.arcsin(np.sqrt(p2)) - 2 * np.arcsin(np.sqrt(p1))
    return NormalIndPower().solve_power(
        effect_size=abs(h), nobs1=n_per_group, alpha=alpha, alternative="two-sided"
    )


# ---------------------------------------------------------------------------
# 2. Two-proportion z-test + CI on the absolute lift.
# ---------------------------------------------------------------------------
def proportion_test(df, metric, alpha=0.05):
    c = df[df.group == "control"][metric]
    t = df[df.group == "treatment"][metric]
    count = np.array([t.sum(), c.sum()])
    nobs = np.array([len(t), len(c)])

    stat, pval = proportions_ztest(count, nobs, alternative="two-sided")
    p_t, p_c = t.mean(), c.mean()
    lift_abs = p_t - p_c
    lift_rel = lift_abs / p_c if p_c else np.nan

    # CI on the difference of two proportions (unpooled SE).
    se = np.sqrt(p_t * (1 - p_t) / len(t) + p_c * (1 - p_c) / len(c))
    z = stats.norm.ppf(1 - alpha / 2)
    ci = (lift_abs - z * se, lift_abs + z * se)

    return {
        "metric": metric,
        "control_rate": p_c, "treatment_rate": p_t,
        "lift_abs": lift_abs, "lift_rel": lift_rel,
        "ci_low": ci[0], "ci_high": ci[1],
        "z_stat": stat, "p_value": pval,
        "significant": pval < alpha,
        "n_control": len(c), "n_treatment": len(t),
    }


# ---------------------------------------------------------------------------
# 3. CUPED -- Controlled-experiment Using Pre-Experiment Data.
# ---------------------------------------------------------------------------
def cuped_adjust(df, metric, covariate):
    """Reduce variance using a pre-experiment covariate.

    Intuition: some of the noise in the outcome is explained by how active a
    user already was. We subtract off that predictable part, shrinking variance
    WITHOUT biasing the treatment estimate (theta is estimated on pooled data
    and the covariate is pre-treatment, so it's independent of assignment).
    Smaller variance -> tighter CIs -> more power at the same sample size.
    """
    y = df[metric].values
    x = df[covariate].values
    theta = np.cov(y, x, ddof=1)[0, 1] / np.var(x, ddof=1)
    y_cuped = y - theta * (x - x.mean())

    adj = df.copy()
    adj["_cuped"] = y_cuped
    c = adj[adj.group == "control"]["_cuped"]
    t = adj[adj.group == "treatment"]["_cuped"]

    stat, pval = stats.ttest_ind(t, c, equal_var=False)
    lift = t.mean() - c.mean()
    se = np.sqrt(t.var(ddof=1) / len(t) + c.var(ddof=1) / len(c))
    z = stats.norm.ppf(0.975)

    var_reduction = 1 - np.var(y_cuped, ddof=1) / np.var(y, ddof=1)
    return {
        "metric": metric, "theta": theta,
        "lift_abs": lift, "ci_low": lift - z * se, "ci_high": lift + z * se,
        "p_value": pval, "significant": pval < 0.05,
        "variance_reduction_pct": 100 * var_reduction,
    }


# ---------------------------------------------------------------------------
# 4. The peeking problem -- why you can't keep checking for significance.
# ---------------------------------------------------------------------------
def peeking_simulation(df, metric, n_looks=20, alpha=0.05, seed=0):
    """Walk through the experiment in chunks, testing at each 'look'.

    Demonstrates that under repeated naive testing the chance of crossing
    p<alpha at SOME look is far above alpha, even when the data is real.
    The fix in practice: fixed horizon, or sequential methods (alpha spending).
    """
    rng = np.random.default_rng(seed)
    shuffled = df.sample(frac=1.0, random_state=seed).reset_index(drop=True)
    looks = np.linspace(len(shuffled) // n_looks, len(shuffled), n_looks).astype(int)

    rows, ever_crossed = [], False
    for k in looks:
        sub = shuffled.iloc[:k]
        res = proportion_test(sub, metric, alpha=alpha)
        crossed = res["p_value"] < alpha
        ever_crossed = ever_crossed or crossed
        rows.append({"n_seen": k, "p_value": res["p_value"],
                     "crossed_alpha": crossed, "lift_abs": res["lift_abs"]})
    return pd.DataFrame(rows), ever_crossed


def naive_peeking_false_positive_rate(baseline_rate, n_total, n_looks=10,
                                      alpha=0.05, n_sims=400, seed=1):
    """Under the NULL (no true effect), how often does naive peeking flag
    significance at least once? Should be ~alpha for a single test; peeking
    inflates it well above alpha."""
    rng = np.random.default_rng(seed)
    crossings = 0
    looks = np.linspace(n_total // n_looks, n_total, n_looks).astype(int)
    for _ in range(n_sims):
        # No effect: both groups share baseline_rate.
        g = rng.choice(["control", "treatment"], size=n_total)
        y = rng.binomial(1, baseline_rate, size=n_total)
        d = pd.DataFrame({"group": g, "m": y})
        for k in looks:
            sub = d.iloc[:k]
            cnt = np.array([sub[sub.group == "treatment"]["m"].sum(),
                            sub[sub.group == "control"]["m"].sum()])
            nob = np.array([(sub.group == "treatment").sum(),
                            (sub.group == "control").sum()])
            if min(nob) < 30:
                continue
            _, p = proportions_ztest(cnt, nob)
            if p < alpha:
                crossings += 1
                break
    return crossings / n_sims


# ---------------------------------------------------------------------------
# 5. Segment analysis -- heterogeneous effects & a Simpson's-paradox guard.
# ---------------------------------------------------------------------------
def segment_analysis(df, metric, alpha=0.05):
    rows = []
    for seg, sub in df.groupby("segment"):
        res = proportion_test(sub, metric, alpha=alpha)
        res["segment"] = seg
        res["n"] = len(sub)
        rows.append(res)
    return pd.DataFrame(rows)[
        ["segment", "n", "control_rate", "treatment_rate",
         "lift_abs", "lift_rel", "p_value", "significant"]
    ]


# ---------------------------------------------------------------------------
# 6. Multiple-comparison correction across metrics.
# ---------------------------------------------------------------------------
def benjamini_hochberg(pvals, alpha=0.05):
    """Control the false discovery rate across several metrics tested at once."""
    p = np.asarray(pvals)
    order = np.argsort(p)
    ranked = p[order]
    m = len(p)
    thresh = (np.arange(1, m + 1) / m) * alpha
    passed = ranked <= thresh
    cutoff = np.max(np.where(passed)[0]) if passed.any() else -1
    reject = np.zeros(m, dtype=bool)
    if cutoff >= 0:
        keep = order[: cutoff + 1]
        reject[keep] = True
    return reject


if __name__ == "__main__":
    from simulate import ExperimentConfig, simulate_experiment, true_effects
    cfg = ExperimentConfig()
    df = simulate_experiment(cfg)

    print("== Sample size planning ==")
    n_req = required_sample_size(cfg.base_reply_rate, 0.015)
    print(f"Per-group N to detect +1.5pp at 80% power: {n_req:,}")
    print(f"Achieved power with {len(df)//2:,}/group: "
          f"{achieved_power(cfg.base_reply_rate, 0.015, len(df)//2):.3f}")

    print("\n== Primary metric: reply rate ==")
    r = proportion_test(df, "replied_within_24h")
    print(f"lift {r['lift_abs']*100:.2f}pp  CI[{r['ci_low']*100:.2f},"
          f"{r['ci_high']*100:.2f}]  p={r['p_value']:.2e}")
    print(f"  true lift = {true_effects(cfg)['reply_rate_lift_abs']*100:.2f}pp")

    print("\n== CUPED ==")
    cu = cuped_adjust(df, "replied_within_24h", "prior_week_sessions")
    print(f"variance reduction {cu['variance_reduction_pct']:.1f}%  "
          f"CI[{cu['ci_low']*100:.2f},{cu['ci_high']*100:.2f}]")

    print("\n== Peeking false-positive rate (null) ==")
    fpr = naive_peeking_false_positive_rate(cfg.base_reply_rate, 20000,
                                            n_looks=10, n_sims=200)
    print(f"naive peeking FPR (should be >> 0.05): {fpr:.3f}")

    print("\n== Segments ==")
    print(segment_analysis(df, "replied_within_24h").to_string(index=False))

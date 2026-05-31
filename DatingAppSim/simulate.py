"""
simulate.py
-----------
Generates a realistic A/B experiment for a dating-app feature test.

Scenario
--------
The product team ships a new "Smart Conversation Starters" feature: when a user
opens a new match, the app suggests an opener tailored to the match's profile.
Hypothesis: the feature increases the share of matches that turn into a real
conversation (a reply within 24h), and lifts 7-day retention, without harming
the rate at which users report or block others.

Why simulation (and not only a real dataset)
---------------------------------------------
Real public A/B datasets rarely expose ground truth, so you can't verify that
your analysis recovers the true effect. By simulating with KNOWN effects we can
demonstrate that the statistical machinery is calibrated: the confidence
intervals cover the true lift, the power analysis predicts the right sample
size, etc. This is a stronger competence signal than running one t-test.

Everything downstream (analysis, dashboard) treats this output exactly like
real logged experiment data -- the simulator is only the data source.
"""

from dataclasses import dataclass, field
import numpy as np
import pandas as pd


@dataclass
class ExperimentConfig:
    n_users: int = 40_000
    # Ground-truth effects (what we'll try to recover):
    base_reply_rate: float = 0.22          # control: P(match -> conversation)
    reply_rate_lift_abs: float = 0.018     # +1.8pp absolute in treatment
    base_d7_retention: float = 0.41        # control 7-day retention
    d7_retention_lift_abs: float = 0.012   # +1.2pp absolute
    base_report_rate: float = 0.030        # guardrail metric (lower is better)
    report_rate_effect_abs: float = 0.0    # feature should NOT change this
    # Pre-experiment covariate (prior-week activity) used for CUPED:
    base_prior_activity_mean: float = 12.0
    prior_activity_sd: float = 6.0
    # How strongly the covariate predicts the outcome (drives CUPED's value):
    covariate_coupling: float = 2.2
    seed: int = 13
    # Segments to support segment-level analysis (Simpson-style checks):
    segments: tuple = ("new_user", "returning_user", "power_user")
    segment_probs: tuple = (0.35, 0.45, 0.20)
    # Treatment effect is heterogeneous across segments (realistic):
    segment_effect_multiplier: dict = field(default_factory=lambda: {
        "new_user": 1.8,        # new users benefit most from suggested openers
        "returning_user": 1.0,
        "power_user": 0.2,      # power users already know what to say
    })


def simulate_experiment(cfg: ExperimentConfig) -> pd.DataFrame:
    rng = np.random.default_rng(cfg.seed)
    n = cfg.n_users

    # Random 50/50 assignment (the core of a clean A/B test).
    group = rng.choice(["control", "treatment"], size=n, p=[0.5, 0.5])

    # User segment.
    segment = rng.choice(cfg.segments, size=n, p=cfg.segment_probs)

    # Pre-experiment covariate: prior-week sessions. Exists BEFORE the
    # experiment, so it cannot be affected by treatment -- valid for CUPED.
    prior_activity = rng.normal(
        cfg.base_prior_activity_mean, cfg.prior_activity_sd, size=n
    ).clip(0, None)

    # Standardize the covariate so its coupling is interpretable.
    z_prior = (prior_activity - prior_activity.mean()) / prior_activity.std()

    is_treat = (group == "treatment").astype(float)

    # --- Primary metric: reply rate (binary per user) ---
    seg_mult = np.array([cfg.segment_effect_multiplier[s] for s in segment])
    treat_lift = cfg.reply_rate_lift_abs * seg_mult * is_treat
    # Covariate raises the baseline probability (makes CUPED useful):
    cov_component = cfg.covariate_coupling * 0.06 * z_prior
    p_reply = (cfg.base_reply_rate + treat_lift + cov_component).clip(0.001, 0.999)
    replied = rng.binomial(1, p_reply)

    # --- Secondary metric: 7-day retention (binary) ---
    p_ret = (cfg.base_d7_retention
             + cfg.d7_retention_lift_abs * is_treat
             + cfg.covariate_coupling * 0.05 * z_prior).clip(0.001, 0.999)
    retained_d7 = rng.binomial(1, p_ret)

    # --- Guardrail metric: report/block rate (binary, should be flat) ---
    p_report = (cfg.base_report_rate
                + cfg.report_rate_effect_abs * is_treat).clip(0.0001, 0.5)
    reported = rng.binomial(1, p_report)

    df = pd.DataFrame({
        "user_id": np.arange(n),
        "group": group,
        "segment": segment,
        "prior_week_sessions": prior_activity.round(1),
        "replied_within_24h": replied,
        "retained_d7": retained_d7,
        "reported_or_blocked": reported,
    })
    return df


# Ground-truth lookup so the dashboard can show "truth vs. estimate".
def true_effects(cfg: ExperimentConfig) -> dict:
    # Effective average reply lift = base lift weighted by segment mix & multiplier
    seg_mix = dict(zip(cfg.segments, cfg.segment_probs))
    avg_mult = sum(seg_mix[s] * cfg.segment_effect_multiplier[s] for s in cfg.segments)
    return {
        "reply_rate_lift_abs": cfg.reply_rate_lift_abs * avg_mult,
        "d7_retention_lift_abs": cfg.d7_retention_lift_abs,
        "report_rate_effect_abs": cfg.report_rate_effect_abs,
    }


if __name__ == "__main__":
    cfg = ExperimentConfig()
    df = simulate_experiment(cfg)
    df.to_csv("experiment_data.csv", index=False)
    print(df.groupby("group")[["replied_within_24h", "retained_d7",
                               "reported_or_blocked"]].mean())
    print("\nTrue effects:", true_effects(cfg))
    print(f"\nSaved {len(df):,} rows to experiment_data.csv")

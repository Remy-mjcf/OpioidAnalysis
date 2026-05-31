# Methodology — the reasoning behind every choice

This document exists so you can defend every decision in the project. Read it
until each section is something you could explain at a whiteboard. The code is
the *what*; this is the *why*.

---

## 1. Why simulate the data?

Most public "A/B test" datasets don't expose the true effect, so you can never
check whether your analysis got the right answer. By generating the data with a
**known** lift (+2pp on reply rate, +1.2pp on retention, 0 on the guardrail),
this project can show that:

- the confidence intervals actually **cover** the true effect, and
- the power analysis predicts roughly the right sample size.

That's a calibration check — a stronger competence signal than running one
test on a black-box dataset. The trade-off, which you should name proactively
in an interview, is that simulation can't surprise you the way messy real data
can. The honest framing: *"I simulated it so I could verify the methods against
ground truth; the analysis code treats it exactly like logged experiment data."*

**Likely question:** *"Isn't simulated data a cop-out?"*
**Answer:** The methods are identical regardless of source; simulation just lets
me prove they're calibrated. I'd happily run the same pipeline on the Cookie
Cats retention dataset or real logs.

---

## 2. Power analysis and the MDE

**Power** = the probability of detecting a true effect of a given size. Standard
target is 80%. **MDE (minimum detectable effect)** = the smallest lift you'd
actually act on — a *product* decision, not a statistical one.

The workflow is: pick the MDE → pick power and α → solve for sample size,
**before** the experiment runs. For two proportions we convert the rates into a
standardized effect size (Cohen's *h*, using the arcsine-square-root transform)
and feed it to a normal-approximation power solver.

The key intuition to internalize: **detecting smaller effects costs
disproportionately more users** — roughly, required N scales with 1/MDE². Halve
the effect you want to catch, quadruple the sample.

**Likely question:** *"How did you choose the MDE?"*
**Answer:** It's the smallest lift worth the cost of building and maintaining the
feature — a conversation with PM/eng, not a statistical default. In the
dashboard it's a slider precisely because it's a judgment call.

---

## 3. Two-proportion z-test and the confidence interval

All three metrics are binary per user (replied or not, retained or not, reported
or not), so the natural test is a **two-proportion z-test**. The p-value answers:
*if there were truly no difference, how surprising is a gap this large?*

The CI is built on the **unpooled** standard error (each group's own variance),
which is the right choice for estimating the *difference* once you're past the
null. I report the absolute lift (percentage points) and the relative lift
(percent), because product stakeholders think in both and they can diverge.

**Likely question:** *"Why z-test and not a chi-square or Fisher's exact?"*
**Answer:** With tens of thousands of users per arm and non-tiny rates, the normal
approximation is excellent and the z-test gives a directly interpretable CI on
the lift. Fisher's exact matters at small samples; chi-square is equivalent here
but doesn't hand you a CI on the difference as cleanly.

---

## 4. Statistical vs. practical significance

With a large enough sample, a **trivially small** lift becomes statistically
significant. That doesn't make it worth shipping. The decision tab encodes a
**practical** threshold (here, ≥1pp) on top of the significance test. Always
separate "is it real?" (statistics) from "do we care?" (product).

**Likely question:** *"Your p-value is tiny — isn't that a clear win?"*
**Answer:** It's a clear *real* effect. Whether it's a *worthwhile* effect depends
on the practical bar — a 0.1pp lift can be significant at n=1M and still not
justify the feature's maintenance cost.

---

## 5. CUPED (variance reduction)

CUPED = "Controlled-experiment Using Pre-Experiment Data." The idea: part of the
noise in the outcome is explained by how active a user already was *before* the
test. We compute an adjusted outcome, `Y_adj = Y − θ·(X − X̄)`, where `X` is a
pre-experiment covariate (prior-week sessions) and `θ` comes from the
covariate's relationship to the outcome on the pooled data.

Two properties make it valuable:
- It **doesn't bias** the treatment estimate, because `X` is measured *before*
  assignment and is therefore independent of which group a user lands in.
- It **shrinks variance**, which tightens the CI — equivalent to a larger
  experiment at no extra cost. Here it removes ~10% of the variance; in industry
  10–50% is typical depending on how predictive the covariate is.

**Likely question:** *"Why doesn't subtracting the covariate bias the result?"*
**Answer:** Because the covariate is pre-treatment. Randomization makes it balanced
across arms in expectation, so the adjustment removes noise symmetrically rather
than shifting the groups apart.

---

## 6. The peeking problem

If you test for significance repeatedly as data arrives and stop the moment
p < α, you massively inflate the false-positive rate. Each look is another
chance to cross the line by luck. The project demonstrates this under the
**null** (no true effect): a single test is wrong ~5% of the time, but peeking
10 times flags a false "win" much more often (the simulation shows ~20%+).

The fixes:
- **Fixed horizon** — decide N in advance, look once.
- **Sequential methods** — alpha-spending (O'Brien–Fleming, Pocock) or
  "always-valid" inference that budgets the error rate across many looks so you
  *can* monitor continuously without inflating false positives.

**Likely question:** *"A stakeholder wants to call the test early because it's
already significant. What do you say?"*
**Answer:** Early significance is exactly what peeking manufactures by chance. I'd
either hold to the pre-registered sample size, or switch to a sequential design
that's valid under continuous monitoring — not eyeball it.

---

## 7. Segment analysis & Simpson's paradox

An average treatment effect can hide wildly different responses by subgroup. The
data here is built with a heterogeneous effect: new users benefit most, power
users barely at all. That's a realistic, actionable insight — it tells the
product team *where* the feature earns its keep.

The deeper hazard is **Simpson's paradox**: an effect can be positive in every
subgroup yet negative overall (or vice versa) if group sizes and base rates
interact. The discipline: always look at segments before shipping, and be
cautious about post-hoc segment hunting (which reintroduces multiple-comparison
risk).

**Likely question:** *"How do you avoid fooling yourself with segments?"*
**Answer:** Pre-register the segments you care about where possible, and treat
post-hoc segment findings as hypotheses to confirm in a follow-up, not
conclusions — otherwise you're back to multiple comparisons.

---

## 8. Multiple comparisons

Testing several metrics at once raises the chance that *at least one* looks
significant by luck. Benjamini–Hochberg controls the **false discovery rate**
(the expected share of false positives among the things you flagged), which is
the appropriate, less-conservative choice for screening multiple product metrics
(versus Bonferroni, which controls the family-wise error rate and is stricter).

---

## 9. The decision framework

Ship requires three things together:
1. **Statistical significance** on the primary metric (it's real),
2. **Practical significance** (the lift clears the threshold worth shipping for),
3. **Guardrail safety** (no significant harm to reports/blocks).

This mirrors how mature experimentation teams actually decide: a win on the
primary metric doesn't override a guardrail breach, and significance alone
doesn't override the practical bar.

---

## One-paragraph version (for the interview)

> I built an end-to-end product experiment on a simulated dating-app feature —
> simulated specifically so I could verify the analysis recovers the known
> effect. It covers the full lifecycle: power analysis to set sample size up
> front, a two-proportion test with CIs, CUPED to cut variance using
> pre-experiment data, a demonstration of why peeking inflates false positives,
> segment analysis that surfaces a heterogeneous effect concentrated in new
> users, and a ship decision that weighs statistical significance, practical
> significance, and a guardrail together. The point was to show I understand the
> machinery and the judgment calls, not just how to call a t-test.

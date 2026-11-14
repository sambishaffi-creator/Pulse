"""StudyPulse Learning Core (Layer 1).

Pure, dependency-free implementations of the algorithms that make StudyPulse
more than a study planner.  Nothing in this file touches the database, the
network or any AI provider, so every number can be reproduced by hand and the
whole module keeps working if every AI service is switched off.

Named algorithms
----------------
DWRM   Difficulty-Weighted Recency Mastery        -> estimate_mastery()
RAM    Retention-Adjusted Mastery (Ebbinghaus)     -> retention_factor(), estimate_mastery()
GPDW   Gap-Proportional Demand Weighting           -> gap_weight(), allocate_demand()
LR-SGP Learning-Rate Saturating Growth Projection  -> estimate_learning_rate(), project_readiness()
ESB    Evidence-Scaled Scenario Band               -> project_readiness()  (low / expected / high)
MSRI   Multi-Signal Risk Index                     -> compute_risk_index()
YJTC   Youden-J Threshold Calibration              -> calibrate_threshold()

(The Mamdani fuzzy urgency engine lives in scheduler.py and the BM25 passage
ranker in v13_engine.py; both are also AI-free.)
"""
import math
import statistics

CORE_VERSION = "core-v2.0"

# --------------------------------------------------------------------------
# Constants.  Each one is a design decision; the reason is written next to it.
# --------------------------------------------------------------------------

# Mastery target.  70% is the "A" boundary used by many Kenyan universities, so
# "mastered" means "at the level that earns the top grade".  It is configurable
# (SystemSetting) and can be re-fitted from real exam outcomes with
# calibrate_threshold() once a pilot has produced data.
MASTERY_THRESHOLD_DEFAULT = 70.0

# DWRM: a Hard question is worth more evidence of mastery than an Easy one.
DIFFICULTY_WEIGHT = {"Low": 0.7, "Medium": 1.0, "High": 1.4}
RECENCY_DECAY = 0.75           # each older attempt counts 75% as much as the one after it
VOLUME_REFERENCE_QUESTIONS = 8  # a quiz of 8+ questions is fully trusted; fewer is down-weighted
VOLUME_FLOOR = 0.35

# RAM: Ebbinghaus-style forgetting.  Half-life (stability) grows with every
# successful retrieval, which is the spacing effect in one line.
STABILITY_BASE_DAYS = 7.0
STABILITY_PER_SUCCESS_DAYS = 5.0
STABILITY_MAX_SUCCESSES = 8
SUCCESS_SCORE = 60.0           # a result at or above this counts as a successful retrieval
FORGETTING_LOSS_CAP = 0.30     # total forgetting removes at most 30% of mastery (relearning is cheaper than learning)

# GPDW
GAP_WEIGHT_BASE = 0.4          # a topic already at target still keeps 40% of its fuzzy demand (maintenance)
GAP_WEIGHT_SLOPE = 1.2         # a topic at 0% gets 160% of its fuzzy demand

# LR-SGP
PRIOR_LEARNING_RATE = 0.0020   # per focused minute; closes ~38% of a gap in 4 hours (the old fixed assumption)
PRIOR_STRENGTH = 3             # the prior counts as 3 observations when blending with the student's own data
PRIOR_COMPLETION = 0.8
MIN_GAP_FOR_RATE = 5.0         # ignore pairs whose starting gap is too small to measure learning
MIN_MINUTES_FOR_RATE = 10.0

LEVELS = ("low", "moderate", "high")


def clamp(value, lo=0.0, hi=100.0):
    return max(lo, min(hi, float(value)))


# ==========================================================================
# 1. DWRM + RAM  -  mastery
# ==========================================================================

def retention_factor(age_days, successes):
    """RAM: fraction of knowledge still retained `age_days` after the last evidence.

    R = 0.5 ** (age / S) where the half-life S grows with each successful retrieval.
    """
    successes = max(0, min(int(successes), STABILITY_MAX_SUCCESSES))
    stability = STABILITY_BASE_DAYS + STABILITY_PER_SUCCESS_DAYS * successes
    return 0.5 ** (max(0.0, float(age_days)) / stability), stability


def apply_forgetting(mastery, retention):
    """Effective mastery = M * (1 - cap * (1 - R)).  R=1 -> M; R=0 -> M*(1-cap)."""
    return mastery * (1.0 - FORGETTING_LOSS_CAP * (1.0 - retention))


def difficulty_adjusted_score(responses):
    """Score of one quiz re-weighted by question difficulty.

    `responses` is a list of (credit 0..1, difficulty label).  Returns 0..100 or
    None when there are no responses.
    """
    num = den = 0.0
    for credit, difficulty in responses:
        w = DIFFICULTY_WEIGHT.get(difficulty, 1.0)
        num += w * max(0.0, min(1.0, float(credit)))
        den += w
    return None if den == 0 else 100.0 * num / den


def estimate_mastery(evidence, now_age_days=None, fallback=0.0):
    """DWRM + RAM.

    evidence: list of dicts, NEWEST FIRST, each
        {"score": 0..100, "questions": int, "age_days": float}
      score is already difficulty-adjusted where response data exists.
    now_age_days: age of the newest evidence in days (defaults to evidence[0]["age_days"]).

    Returns a dict:
        mastery        reported mastery (raw weighted mean, then forgetting applied)
        raw_mastery    DWRM before forgetting
        retention      0..1
        stability_days half-life used
        uncertainty    0..1 (1 = no evidence)
        ci_low/ci_high 95% interval on raw mastery
        trend          newest score minus the weighted mean of the rest (points)
        n, n_eff       evidence count and effective sample size
    """
    if not evidence:
        base = clamp(fallback)
        return {"mastery": base, "raw_mastery": base, "retention": 1.0, "stability_days": STABILITY_BASE_DAYS,
                "uncertainty": 1.0, "ci_low": 0.0, "ci_high": 100.0, "trend": 0.0, "n": 0, "n_eff": 0.0,
                "algorithm": "DWRM+RAM", "has_evidence": False}

    weights, scores = [], []
    for rank, item in enumerate(evidence):
        volume = max(VOLUME_FLOOR, min(1.0, math.sqrt(max(1, int(item.get("questions", 1))) / VOLUME_REFERENCE_QUESTIONS)))
        weights.append((RECENCY_DECAY ** rank) * volume)
        scores.append(clamp(item["score"]))
    total_w = sum(weights)
    raw = sum(w * s for w, s in zip(weights, scores)) / total_w

    n_eff = (total_w ** 2) / sum(w * w for w in weights)
    variance = sum(w * (s - raw) ** 2 for w, s in zip(weights, scores)) / total_w
    sd = math.sqrt(variance) if n_eff >= 2 else 25.0          # one result tells us nothing about spread
    sd = max(sd, 5.0)                                          # never claim certainty from identical scores
    se = sd / math.sqrt(max(n_eff, 1.0))
    ci = 1.96 * se

    if len(scores) >= 2:
        rest_w = weights[1:]
        rest = sum(w * s for w, s in zip(rest_w, scores[1:])) / sum(rest_w)
        trend = scores[0] - rest
    else:
        trend = 0.0

    age = evidence[0].get("age_days", 0.0) if now_age_days is None else now_age_days
    successes = sum(1 for s in scores if s >= SUCCESS_SCORE)
    retention, stability = retention_factor(age, successes)
    reported = clamp(apply_forgetting(raw, retention))
    return {
        "mastery": round(reported, 2), "raw_mastery": round(clamp(raw), 2), "retention": round(retention, 4),
        "stability_days": stability, "uncertainty": round(min(1.0, ci / 40.0), 3),
        "ci_low": round(clamp(raw - ci), 2), "ci_high": round(clamp(raw + ci), 2),
        "trend": round(trend, 2), "n": len(scores), "n_eff": round(n_eff, 2),
        "algorithm": "DWRM+RAM", "has_evidence": True,
    }


# ==========================================================================
# 2. GPDW  -  how much time each unit deserves
# ==========================================================================

def gap_weight(mastery, threshold=MASTERY_THRESHOLD_DEFAULT):
    """GPDW multiplier.  g = (T - m)/T clipped to [0,1];  weight = 0.4 + 1.2*g.

    The fuzzy urgency engine treats everything below ~60% as 'fully weak', so a
    30% and a 5% unit receive the same urgency.  This weight restores the
    difference: it is proportional to how far the student is from the target.
    """
    t = max(1.0, float(threshold))
    g = max(0.0, min(1.0, (t - float(mastery)) / t))
    return GAP_WEIGHT_BASE + GAP_WEIGHT_SLOPE * g, g


def allocate_demand(units, fuzzy_fn, today, mastery_threshold=MASTERY_THRESHOLD_DEFAULT):
    """Compute weekly session demand for each unit and its share of the total.

    units: list of dicts with mastery, exam_date, difficulty_level (+ optional name/priority_score)
    fuzzy_fn(mastery, days_to_exam, difficulty, threshold) -> sessions/week (Mamdani engine)

    Returns a list of breakdown dicts in the same order as `units`.  Each carries
    the full arithmetic so a decision can be explained line by line.
    """
    rows = []
    for u in units:
        days = (u["exam_date"] - today).days if u.get("exam_date") else 999
        fuzzy = fuzzy_fn(u["mastery"], days, u.get("difficulty_level", "Medium"), mastery_threshold)
        weight, g = gap_weight(u["mastery"], mastery_threshold)
        rows.append({"name": u.get("name"), "mastery": float(u["mastery"]), "days_to_exam": days,
                     "difficulty": u.get("difficulty_level", "Medium"), "fuzzy_sessions": fuzzy,
                     "gap": round(g, 4), "gap_weight": round(weight, 4),
                     "weekly_sessions": round(fuzzy * weight, 3), "algorithm": "MFUI x GPDW"})
    total = sum(r["weekly_sessions"] for r in rows) or 1.0
    for r in rows:
        r["share"] = round(r["weekly_sessions"] / total, 4)
    return rows


def explain_slot(row, priority_score=None, rank=None, total_units=None):
    """One-sentence 'why this time' for a timetable slot, built from the real arithmetic."""
    parts = [f"Mastery {row['mastery']:.0f}% is {row['gap'] * 100:.0f}% of the way below your target"]
    if row["days_to_exam"] < 999:
        parts.append(f"exam in {row['days_to_exam']} day(s)")
    parts.append(f"fuzzy urgency {row['fuzzy_sessions']:.1f}/wk x gap weight {row['gap_weight']:.2f} = {row['weekly_sessions']:.1f} sessions/wk"
                 f" ({row['share'] * 100:.0f}% of the weekly demand)")
    if priority_score:
        parts.append(f"priority score {priority_score:.0f}")
    if rank and total_units and total_units > 1:
        parts.append(f"ranked {rank} of {total_units}")
    return "; ".join(parts) + "."


# ==========================================================================
# 3. LR-SGP + ESB  -  readiness projection
# ==========================================================================

def learning_rate_observation(before, after, minutes):
    """Per-minute learning rate implied by one 'quiz, study, quiz' interval.

    Learning closes a fraction of the remaining gap:  after = 100 - gap*exp(-k*minutes)
    so  k = -ln(1 - closed_fraction) / minutes.  Returns None when the interval
    cannot measure learning (tiny gap or almost no study time).
    """
    gap = 100.0 - float(before)
    if gap < MIN_GAP_FOR_RATE or float(minutes) < MIN_MINUTES_FOR_RATE:
        return None
    closed = max(0.0, min(0.95, (float(after) - float(before)) / gap))
    return -math.log(1.0 - closed) / float(minutes)


def estimate_learning_rate(observations):
    """LR-SGP step 1: the student's own learning rate, shrunk towards a prior.

    observations: list of (mastery_before, mastery_after, minutes_studied).
    k = (sum(k_i) + n0 * k_prior) / (n + n0)
    With no data the prior is used; as evidence accumulates the student's own
    speed takes over.  A student who studies hours but does not improve gets a
    rate near zero, which is exactly the point: time is not understanding.
    """
    rates = [r for r in (learning_rate_observation(*o) for o in observations) if r is not None]
    n = len(rates)
    k = (sum(rates) + PRIOR_STRENGTH * PRIOR_LEARNING_RATE) / (n + PRIOR_STRENGTH)
    return {"k": k, "n_observations": n, "personalised": n > 0,
            "uncertainty": 1.0 / math.sqrt(1 + n)}


def estimate_completion_rate(completed, missed):
    """Share of planned sessions the student actually does, shrunk towards 0.8."""
    return (completed + PRIOR_COMPLETION * PRIOR_STRENGTH) / (completed + missed + PRIOR_STRENGTH)


def _spend(masteries, minutes, k, completion):
    """Spend planned minutes where the gaps are (proportional to gap), saturating per topic."""
    gaps = [max(0.0, 100.0 - m) for m in masteries]
    total = sum(gaps) or 1.0
    out = []
    for m, gap in zip(masteries, gaps):
        share = minutes * gap / total
        out.append(100.0 - gap * math.exp(-k * completion * share))
    return out


def project_readiness(masteries, extra_minutes, learning_rate, completion, stabilities=None,
                      ages_days=None, days_to_exam=None):
    """LR-SGP + ESB.

    masteries      per-topic effective mastery now
    extra_minutes  additional focused study the student plans
    learning_rate  dict from estimate_learning_rate()
    completion     expected share of planned time actually done (0..1)

    Returns {"low", "expected", "high", "per_topic", "no_study_forecast"}.
    Scenarios (Evidence-Scaled Scenario Band):
        low       k * (1 - 0.8u)   and the student's own completion rate
        expected  k                and the student's own completion rate
        high      k * (1 + 0.8u)   and full completion
    where u = 1/sqrt(1+n) is the learning-rate uncertainty; the band narrows as
    the student produces more quiz/study evidence.
    """
    if not masteries:
        return {"low": 0.0, "expected": 0.0, "high": 0.0, "per_topic": [], "no_study_forecast": 0.0}
    k, u = learning_rate["k"], learning_rate["uncertainty"]
    expected = _spend(masteries, extra_minutes, k, completion)
    low = _spend(masteries, extra_minutes, k * (1 - 0.8 * u), completion)
    high = _spend(masteries, extra_minutes, k * (1 + 0.8 * u), 1.0)
    mean = lambda xs: sum(xs) / len(xs)
    # If the student does nothing more, forgetting continues until the exam.
    # factor(age) = 1 - cap*(1 - 0.5**(age/S)); the ratio of the factor on exam day to the
    # factor today is applied to today's effective mastery.
    forecast = None
    if days_to_exam is not None and stabilities and ages_days:
        decayed = []
        for m, s_days, a in zip(masteries, stabilities, ages_days):
            now_f = 1.0 - FORGETTING_LOSS_CAP * (1.0 - 0.5 ** (a / s_days))
            exam_f = 1.0 - FORGETTING_LOSS_CAP * (1.0 - 0.5 ** ((a + days_to_exam) / s_days))
            decayed.append(m * exam_f / now_f)
        forecast = mean(decayed)
    return {"low": round(clamp(mean(low)), 2), "expected": round(clamp(mean(expected)), 2),
            "high": round(clamp(mean(high)), 2), "per_topic": [round(clamp(x), 2) for x in expected],
            "no_study_forecast": round(clamp(forecast), 2) if forecast is not None else None}


def minutes_needed(masteries, target, learning_rate, completion, cap_minutes=6000, step=30):
    """Smallest planned study time (minutes, step 30) whose EXPECTED projection reaches `target`."""
    if not masteries:
        return None
    mean = lambda xs: sum(xs) / len(xs)
    if mean(masteries) >= target:
        return 0
    for minutes in range(0, cap_minutes + 1, step):
        if mean(_spend(masteries, minutes, learning_rate["k"], completion)) >= target:
            return minutes
    return None


# ==========================================================================
# 4. MSRI  -  risk
# ==========================================================================

RISK_WEIGHTS = {
    "mastery_gap": 0.25, "exam_pressure": 0.20, "priority_pressure": 0.15, "workload": 0.10,
    "engagement": 0.10, "coverage": 0.10, "behaviour": 0.10,
}


def exam_urgency(days):
    """0..100 urgency of an exam `days` away (same scale as the priority engine)."""
    if days is None or days >= 999:
        return 10.0
    if days <= 3:
        return 100.0
    if days <= 7:
        return 90.0
    if days <= 14:
        return 75.0
    if days <= 30:
        return 55.0
    if days <= 60:
        return 30.0
    return 10.0


def compute_risk_index(s):
    """MSRI: weighted blend of seven 0..100 factors.

    The central factor is `exam_pressure` = (mastery gap) x (exam urgency): being weak AND
    close to the exam is what actually produces failure, so the two are multiplied rather than added.

    s (signals, all per UNIT):
        mean_mastery            effective mastery averaged over topics
        topic_priorities        decision-engine priority scores (0..100) for the unit's topics
                                (these already contain trend, misconceptions, forgetting,
                                confidence mismatch, overdue reviews and academic debt)
        days_to_exam            int or None
        pending_minutes         scheduled work not yet done
        daily_capacity_minutes  what the student can study per day
        missed, completed       schedule entries for THIS unit
        days_since_activity     days since last quiz/study on this unit (None = never)
        topics_total, topics_assessed
        avg_seconds_per_question, recent_accuracy   (quiz behaviour)
        confidence_bias         mean(predicted - observed); > 0 means over-confident
    """
    reasons = []
    mean_mastery = clamp(s.get("mean_mastery", 0.0))
    f_gap = 100.0 - mean_mastery
    if mean_mastery < 50:
        reasons.append(f"Low mastery ({mean_mastery:.0f}%)")
    elif mean_mastery < MASTERY_THRESHOLD_DEFAULT:
        reasons.append(f"Mastery ({mean_mastery:.0f}%) is below the {MASTERY_THRESHOLD_DEFAULT:.0f}% target")

    days = s.get("days_to_exam")
    f_pressure = clamp((f_gap / 100.0) * exam_urgency(days))

    pri = list(s.get("topic_priorities") or [])
    f_pri = clamp(0.6 * max(pri) + 0.4 * (sum(pri) / len(pri))) if pri else 0.0
    if pri and max(pri) >= 65:
        reasons.append("At least one topic has a high priority score (trend, misconceptions, forgetting or overdue review)")

    pending = float(s.get("pending_minutes", 0.0) or 0.0)
    capacity = float(s.get("daily_capacity_minutes", 0.0) or 0.0)
    if days is not None and days < 999 and capacity > 0:
        available = max(1.0, days) * capacity * 0.7               # assume 70% of stated time is realistic
        f_load = clamp(100.0 * pending / available)
        if f_load >= 70:
            reasons.append("Scheduled work will not fit in the time left before the exam")
    else:
        f_load = 0.0

    missed, completed = int(s.get("missed", 0)), int(s.get("completed", 0))
    miss_rate = missed / (missed + completed) if (missed + completed) else 0.0
    since = s.get("days_since_activity")
    inactivity = 100.0 if since is None else clamp(100.0 * (since - 2) / 12.0)
    f_eng = clamp(0.6 * miss_rate * 100.0 + 0.4 * inactivity)
    if missed >= 3 or (missed and miss_rate >= 0.4):
        reasons.append(f"{missed} missed session(s) on this unit")
    if since is None or since >= 10:
        reasons.append("No recent activity on this unit")

    total, assessed = int(s.get("topics_total", 0)), int(s.get("topics_assessed", 0))
    f_cov = 100.0 * (1 - assessed / total) if total else 0.0
    if total and assessed < total:
        reasons.append(f"{total - assessed} of {total} topic(s) have never been assessed")

    behaviour = 0.0
    spq, acc = s.get("avg_seconds_per_question"), s.get("recent_accuracy")
    if spq is not None and acc is not None and spq < 8 and acc < 60:
        behaviour += 60.0
        reasons.append("Quizzes are being answered very quickly with low accuracy")
    bias = float(s.get("confidence_bias", 0.0) or 0.0)
    if bias > 20:
        behaviour += min(40.0, bias)
        reasons.append("Confidence is higher than actual quiz performance")
    f_beh = clamp(behaviour)

    factors = {"mastery_gap": f_gap, "exam_pressure": f_pressure, "priority_pressure": f_pri, "workload": f_load,
               "engagement": f_eng, "coverage": f_cov, "behaviour": f_beh}
    score = clamp(sum(RISK_WEIGHTS[k] * v for k, v in factors.items()))
    if days is not None and days <= 14:
        reasons.append(f"Exam is in {days} day(s)")
    elif days is not None and days <= 30:
        reasons.append("Exam is approaching")
    level = "high" if score >= 45 else "moderate" if score >= 28 else "low"
    return {"score": round(score, 1), "level": level, "reasons": reasons,
            "factors": {k: round(v, 1) for k, v in factors.items()},
            "weights": RISK_WEIGHTS, "algorithm": "MSRI"}


# ==========================================================================
# 5. YJTC  -  fit the mastery threshold from real outcomes (pilot)
# ==========================================================================

def calibrate_threshold(pairs, pass_mark=50.0, lo=40, hi=90):
    """Youden-J Threshold Calibration.

    pairs: list of (mastery_before_exam, final_exam_percentage).
    A student 'passes' when the exam percentage >= pass_mark.  The mastery
    threshold that best separates future passers from non-passers is the value
    maximising J = sensitivity + specificity - 1.
    Returns None when there are too few students or only one outcome class.
    """
    data = [(float(m), float(e) >= pass_mark) for m, e in pairs if m is not None and e is not None]
    positives = [m for m, ok in data if ok]
    negatives = [m for m, ok in data if not ok]
    if len(data) < 10 or not positives or not negatives:
        return None
    best = None
    for t in range(lo, hi + 1):
        sens = sum(1 for m in positives if m >= t) / len(positives)
        spec = sum(1 for m in negatives if m < t) / len(negatives)
        j = sens + spec - 1
        if best is None or j > best["j"] + 1e-12:
            best = {"threshold": float(t), "j": round(j, 4), "sensitivity": round(sens, 4), "specificity": round(spec, 4)}
    best["n"] = len(data)
    return best


def pearson(xs, ys):
    """Pearson correlation; None when undefined."""
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    sx, sy = statistics.pstdev(xs), statistics.pstdev(ys)
    if sx == 0 or sy == 0:
        return None
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    return sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / (len(xs) * sx * sy)


# ==========================================================================
# 6. WCI  -  compare two small groups honestly (pilot)
# ==========================================================================

def _betacf(a, b, x):
    """Continued fraction for the regularised incomplete beta function (Lentz's method)."""
    tiny = 1e-30
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-12:
            break
    return h


def _betainc(a, b, x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_cdf(t, df):
    """Cumulative distribution of Student's t with `df` degrees of freedom."""
    x = df / (df + t * t)
    p = 0.5 * _betainc(df / 2.0, 0.5, x)
    return 1.0 - p if t > 0 else p


def t_ppf(q, df):
    """Inverse of t_cdf by bisection (q between 0 and 1)."""
    lo, hi = -1e4, 1e4
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < q:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def welch_compare(a, b, confidence=0.95):
    """Difference in means (a minus b) with a Welch t confidence interval and Cohen's d.

    Welch's version does not assume the groups have equal spread, which suits two classes.  The interval uses
    the exact t distribution, not 1.96, because pilot groups are small and 1.96 would make the interval too narrow.
    Returns None when either group has fewer than 2 values or there is no variation at all.
    """
    a = [float(x) for x in a if x is not None]
    b = [float(x) for x in b if x is not None]
    if len(a) < 2 or len(b) < 2:
        return None
    ma, mb = statistics.fmean(a), statistics.fmean(b)
    va, vb = statistics.variance(a), statistics.variance(b)
    se2 = va / len(a) + vb / len(b)
    if se2 <= 0:
        return None
    df = se2 ** 2 / ((va / len(a)) ** 2 / (len(a) - 1) + (vb / len(b)) ** 2 / (len(b) - 1))
    crit = t_ppf(1 - (1 - confidence) / 2, df)
    diff, se = ma - mb, math.sqrt(se2)
    pooled = math.sqrt(((len(a) - 1) * va + (len(b) - 1) * vb) / (len(a) + len(b) - 2))
    return {"n_a": len(a), "n_b": len(b), "mean_a": round(ma, 2), "mean_b": round(mb, 2), "difference": round(diff, 2),
            "ci_low": round(diff - crit * se, 2), "ci_high": round(diff + crit * se, 2), "confidence": confidence,
            "df": round(df, 1), "cohens_d": round(diff / pooled, 2) if pooled > 0 else None,
            "ci_excludes_zero": (diff - crit * se > 0) or (diff + crit * se < 0)}

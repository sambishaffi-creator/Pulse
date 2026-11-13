"""
A small, dependency-free fuzzy logic toolkit.

This is deliberately NOT machine learning: there is no training data, no
gradient descent, no model that is "fit" to examples. Instead it implements
classical Mamdani-style fuzzy inference by hand:

    1. Fuzzification  - turn a crisp number (e.g. "mastery = 42") into
       degrees of membership in linguistic sets ("low", "medium", "high")
       using triangular/trapezoidal membership functions.
    2. Rule evaluation - apply a small, fully explicit set of IF-THEN rules
       written by the developer (e.g. "IF mastery is low AND exam is near
       THEN urgency is high").
    3. Defuzzification - combine the rule outputs back into a single crisp
       number using the centroid (center-of-gravity) method.

Every rule and membership function here is inspectable and explainable,
consistent with the project's constraint of using deterministic, rule-based
and fuzzy logic rather than opaque statistical/ML models (SRS Section 1.3,
2.5, 8.2).
"""
from typing import Dict, List, Tuple


def triangular(x: float, a: float, b: float, c: float) -> float:
    """Triangular membership function with feet at a and c, peak at b."""
    if a == b == c:
        return 1.0 if x == a else 0.0
    if x <= a or x >= c:
        return 0.0
    if a < x <= b:
        return (x - a) / (b - a) if b != a else 1.0
    if b < x < c:
        return (c - x) / (c - b) if c != b else 1.0
    return 0.0


def trapezoidal(x: float, a: float, b: float, c: float, d: float) -> float:
    """Trapezoidal membership function: rises a->b, flat b->c, falls c->d."""
    if x <= a or x >= d:
        return 0.0
    if a < x < b:
        return (x - a) / (b - a) if b != a else 1.0
    if b <= x <= c:
        return 1.0
    if c < x < d:
        return (d - x) / (d - c) if d != c else 1.0
    return 0.0


def clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


class FuzzyVariable:
    """A linguistic variable made of several named fuzzy sets, each defined
    by a membership function taking a crisp value and returning [0, 1]."""

    def __init__(self, name: str):
        self.name = name
        self.sets: Dict[str, callable] = {}

    def add_set(self, label: str, fn):
        self.sets[label] = fn
        return self

    def fuzzify(self, x: float) -> Dict[str, float]:
        return {label: fn(x) for label, fn in self.sets.items()}


def centroid_defuzzify(activations: List[Tuple[float, float]], domain_min=0.0, domain_max=100.0, steps=101) -> float:
    """
    Combine a list of (output_singleton_value, activation_strength) pairs
    into one crisp output using a discretised centroid method. Each rule
    contributes a small plateau of "activation_strength" height centered at
    "output_singleton_value"; the centroid of the combined fuzzy output
    surface is returned. This mirrors standard Mamdani defuzzification while
    staying simple enough to implement without any numerical libraries.
    """
    if not activations:
        return 0.0

    span = domain_max - domain_min
    step_size = span / (steps - 1) if steps > 1 else span
    numerator = 0.0
    denominator = 0.0

    for i in range(steps):
        x = domain_min + i * step_size
        # Aggregate membership at x = max over all rules whose singleton is
        # "close enough" to x, scaled by activation strength (this behaves
        # like a set of narrow triangular consequents merged by max-OR).
        agg = 0.0
        for value, strength in activations:
            width = span * 0.12 + 1e-6  # consequent triangle half-width
            membership = triangular(x, value - width, value, value + width)
            agg = max(agg, min(membership, strength))
        numerator += agg * x
        denominator += agg

    if denominator == 0:
        # No rule fired strongly enough; fall back to a weighted average of
        # singleton values by their (possibly tiny) activation strengths.
        total_strength = sum(s for _, s in activations)
        if total_strength == 0:
            return sum(v for v, _ in activations) / len(activations)
        return sum(v * s for v, s in activations) / total_strength

    return numerator / denominator

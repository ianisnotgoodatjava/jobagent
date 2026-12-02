"""Reply rates that stay honest when there are only a handful of replies.

A raw rate over a small group is mostly noise: three replies out of eight
reads as 38%, and the same desk next month is 0 of 6. So every rate here is
a Beta-Binomial posterior, shrunk toward the overall rate. The overall rate
counts as `strength` emails of prior evidence (PRIOR_EMAILS by default), so
a group of 8 moves less than a third of the way from the overall rate toward
its own raw rate, and a group of 200 moves almost all the way.

Every number comes with a 90% credible interval, and comparisons are stated
as a probability ("72% likely that Tuesday beats the rest"), never as a bare
difference. A claim is only made when that probability clears CLAIM, which is
strict on purpose: the reports test dozens of splits, so at 90% several
would clear by luck alone.

Pure arithmetic. No IO.
"""

import numpy as np
from scipy import stats as _stats

# How many emails' worth of weight the overall rate carries as a prior. At
# about one reply in eight, 20 emails is a prior of 2.5 replies -- enough to
# stop a 2-of-4 group reading as 50%, little enough that 60 emails can move
# the estimate most of the way to its own rate.
PRIOR_EMAILS = 20.0

# The probability a split must clear before anything is said about it. 0.95
# rather than 0.9: with ~40 comparisons, 0.9 expects four false claims.
CLAIM = 0.95

LEVEL = 0.90

_DRAWS = 40000


def prior(hits: int, trials: int, strength: float = PRIOR_EMAILS) -> tuple:
    """(alpha, beta) centred on the overall rate hits/trials."""
    rate = (hits + 0.5) / (trials + 1.0)        # never exactly 0 or 1
    return strength * rate, strength * (1 - rate)


def posterior(hits: int, trials: int, base: tuple) -> tuple:
    a, b = base
    return a + hits, b + (trials - hits)


def summary(hits: int, trials: int, base: tuple, level: float = LEVEL) -> dict:
    """The shrunk rate of one group, with its credible interval."""
    a, b = posterior(hits, trials, base)
    tail = (1 - level) / 2
    return {
        "n": int(trials),
        "hits": int(hits),
        "raw": hits / trials if trials else None,
        "rate": a / (a + b),
        "low": float(_stats.beta.ppf(tail, a, b)),
        "high": float(_stats.beta.ppf(1 - tail, a, b)),
    }


def compare(hits_a: int, n_a: int, hits_b: int, n_b: int, base: tuple,
            level: float = LEVEL, seed: int = 0) -> dict:
    """How group A's rate stands against group B's.

    `p_better` is the posterior probability that A's true rate is higher.
    `diff`, `low`, `high` are the difference A - B in rate points, with its
    credible interval.
    """
    rng = np.random.default_rng(seed)
    pa = rng.beta(*posterior(hits_a, n_a, base), _DRAWS)
    pb = rng.beta(*posterior(hits_b, n_b, base), _DRAWS)
    d = pa - pb
    tail = (1 - level) / 2
    return {
        "p_better": float((d > 0).mean()),
        "diff": float(d.mean()),
        "low": float(np.quantile(d, tail)),
        "high": float(np.quantile(d, 1 - tail)),
    }


def verdict(p_better: float, claim: float = CLAIM) -> str:
    """"higher", "lower", or "unclear" -- the only three things to say."""
    if p_better >= claim:
        return "higher"
    if p_better <= 1 - claim:
        return "lower"
    return "unclear"


def pooled_compare(strata: list[tuple], base: tuple, seed: int = 0) -> dict:
    """compare(), but within strata, so a split cannot ride on a confounder.

    `strata` is [(hits_a, n_a, hits_b, n_b), ...], one per stratum (a quarter
    of the year, say). Each stratum's difference is drawn from its own
    posteriors and the draws are averaged with weights proportional to the
    smaller arm, so a stratum where one side has 1 email counts for little.
    The question it answers: within the same period, does A still beat B?
    """
    rng = np.random.default_rng(seed)
    total, weight = np.zeros(_DRAWS), 0.0
    for hits_a, n_a, hits_b, n_b in strata:
        w = float(min(n_a, n_b))
        if w <= 0:
            continue
        pa = rng.beta(*posterior(hits_a, n_a, base), _DRAWS)
        pb = rng.beta(*posterior(hits_b, n_b, base), _DRAWS)
        total += w * (pa - pb)
        weight += w
    if not weight:
        return {"p_better": 0.5, "diff": 0.0, "low": 0.0, "high": 0.0,
                "weight": 0.0}
    d = total / weight
    return {"p_better": float((d > 0).mean()), "diff": float(d.mean()),
            "low": float(np.quantile(d, (1 - LEVEL) / 2)),
            "high": float(np.quantile(d, 1 - (1 - LEVEL) / 2)),
            "weight": weight}

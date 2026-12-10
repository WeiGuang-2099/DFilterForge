"""Measure the seed spread and the preference reading's power.

Reads the committed test scores of the base row and the three SFT seeds
(ready C4 items, strong exact) and writes three blocks:

- ``self_check``: each seed minus the base row and the three-seed mean
  minus it, rebuilt with the SFT headline's estimator
  (``docs/protocol.md``, Training rules, amended 2026-10-18), which must
  equal ``docs/results/sft-v1/headline.json``.
- ``seed_pairs``: seed 42 minus 17, 2026 minus 17 and 2026 minus 42,
  with that estimator and its reading.
- ``simulation``: how often the three-seed mean of each seed's DPO
  adapter minus its control on test C4, with the same estimator and
  vectors, reads a gain at true effects on a grid, under two noise
  models calibrated on the seeds, the matched model's rho assumed. It
  is read three ways: with the seed guard, the primary reading the
  preference-stage registration adopts (owner ruling of 2026-12-10),
  and, for comparison only, by the 2026-10-18 rule alone, which that
  registration rejected, and with a strict guard. The unmatched model
  is also rerun at other values of its tau, which three seed rates pin
  only loosely.

The seed pairs and the simulation read published test results, so both
are post hoc, and they decide nothing. The estimator is
``scripts/sft_headline.py``'s own, loaded by path; the simulation reads
its replicates with an integer form of it, which
``tests/test_dpo_power.py`` holds to it.

``--check`` rebuilds ``docs/decisions/evidence/dpo-power.json`` and
compares it byte for byte. Exit 0 on success, 1 on a mismatch, 2 when a
run is not scored, the rows answer different items, or the headline is
missing or does not hold the rebuild.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import importlib.util
import itertools
import json
import math
from pathlib import Path
import random
from statistics import NormalDist
from statistics import stdev
import sys
from types import ModuleType
from typing import Any

from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.errors import DFilterForgeError
from dfilterforge.score_summary import BOOTSTRAP_RESAMPLES
from dfilterforge.score_summary import BOOTSTRAP_SEED
from dfilterforge.score_summary import case_means
from dfilterforge.score_summary import HIGH_PERCENTILE
from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.score_summary import LOW_PERCENTILE
from dfilterforge.score_summary import MIN_DISCORDANT_CASES
from dfilterforge.score_summary import OutcomeV1


def _load_headline() -> ModuleType:
    """Loads scripts/sft_headline.py by path, for its rows and estimator."""
    spec = importlib.util.spec_from_file_location(
        "dpo_power_sft_headline", Path(__file__).with_name("sft_headline.py")
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/sft_headline.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# The SFT headline's rows and its Universe, whose paired() is the
# registered case-paired difference, interval, counts and reading.
headline = _load_headline()
BASE: str = headline.BASE
SEEDS: dict[int, str] = headline.SEEDS
CONDITION: str = headline.CONDITION
HEADLINE: Path = headline.OUTPUT

SCHEMA_VERSION = "dpo-power/1.0"
RESULTS = Path(__file__).resolve().parents[1] / "docs" / "results"
# Under docs/, beside results/.
OUTPUT = Path("decisions") / "evidence" / "dpo-power.json"
# Each pair reads the first seed minus the second.
PAIRS: tuple[tuple[int, int], ...] = ((42, 17), (2026, 17), (2026, 42))
GAIN, LOSS, INCONCLUSIVE = "gain", "loss", "inconclusive"
# paired()'s words for a positive, a negative and an unread difference:
# the headline's, so the self-check compares readings too.
WORDS = (GAIN, LOSS, INCONCLUSIVE)
DISAGREE = "seeds disagree, no conclusion"
# The primary reading as the preference-stage registration adopts it; the
# other two are shown for comparison only.
REGISTERED = "guard"
READINGS: dict[str, str] = {
    "rule": (
        "the SFT headline's reading rule (docs/protocol.md, Training"
        " rules, amended 2026-10-18) without the seed guard, the"
        " alternative the preference-stage registration rejected"
        " (docs/decisions/preference-stage.md, R2); shown for comparison"
        " only: a gain when the interval's low end is above 0 and at"
        " least 10 cases are discordant, a loss when its high end is"
        " below 0 with as many, else inconclusive"
    ),
    "guard": (
        "the primary reading as the preference-stage registration adopts"
        " it (docs/protocol.md, Preference stage; owner ruling of"
        " 2026-12-10): the 2026-10-18 rule, and no seed's difference has"
        " the sign opposite to the mean's, a seed at 0 not opposite; a"
        f" gain or loss that fails it reads {DISAGREE}"
    ),
    "strict": (
        "the 2026-10-18 rule, and every seed's difference has the mean's"
        " sign, 0 failing it; shown for comparison only"
    ),
}
SIMULATION_SEED = 20261210
SIMULATIONS = 5000
# True effects, on the case-mean scale of test C4 strong exact; 0 first.
GRID = (0.0, 0.025, 0.05, 0.075, 0.1, 0.125, 0.15, 0.175, 0.2)
POWER = 0.8
# The matched model's chance that an arm keeps its SFT adapter's outcome
# on an item. No committed run measures it: no two adapters were ever
# trained from one SFT adapter. 0.5 is halfway between arms that are the
# same model (1, where no false gain can occur) and arms whose items
# differ like those of independently trained seeds (0). The unmatched
# model is the more pessimistic of the two, and neither bounds the
# reading's error rates.
RHO = 0.5
# The unmatched model's tau is a point estimate from the SD of three seed
# rates, which pins it loosely, so that model is also rerun with no
# seed-level shift and with a larger one, its item chances unchanged.
# Each run costs as much as the calibrated one.
TAUS = (0.0, 1.0)
# Equal-probability slices of the normal shift, for expectations over it.
_NODES = 1000
# Bisection steps and upper ends for the shrinkage and the shift's SD.
_HALVINGS = 60
_MAX_SHRINKAGE = 1000.0
_TAU_HALVINGS = 24
_MAX_TAU = 4.0
_DIGITS = 6
_EXACT = OutcomeV1.STRONG_EXACT
_MISMATCH = 1
_FAILURE = 2

Items = dict[str, ItemOutcomeV1]
Shares = dict[str, float]
# Per item: whether the control solves it, whether the DPO arm does before
# any effect, and the coin the effect reads.
Arm = list[tuple[bool, bool, float]]


def _rows(results: Path) -> dict[str, Items]:
    """The base row's and each seed's ready C4 items, by run.

    Raises:
        DFilterForgeError: A run is not scored, or a seed answers other
            items or cases than the base row.
    """
    rows: dict[str, Items] = {}
    for run in (BASE, *SEEDS.values()):
        path = results / run / "scored" / "outcomes.jsonl"
        if not path.is_file():
            raise DFilterForgeError("run_not_scored", f"{run} is not scored")
        lines = path.read_text("utf-8").splitlines()
        parsed = (ItemOutcomeV1.model_validate_json(line) for line in lines)
        rows[run] = {
            item.item_id: item
            for item in parsed
            if item.condition == CONDITION and item.gold_status == "ready"
        }
    cases = {key: item.case_id for key, item in rows[BASE].items()}
    for run, items in rows.items():
        if {key: item.case_id for key, item in items.items()} != cases:
            raise DFilterForgeError(
                "rows_differ", f"{run} does not answer the base row's items"
            )
    return rows


def _exact(items: Items) -> Shares:
    """Per case, the share of its items that are strong exact."""
    return case_means(
        [
            (item.case_id, float(item.outcome is _EXACT))
            for item in items.values()
        ]
    )


def _mean(rows: Sequence[Shares]) -> Shares:
    """Averages the seeds' case shares, case by case, as the headline does."""
    return {key: sum(row[key] for row in rows) / len(rows) for key in rows[0]}


def _against_base(universe: Any, exact: Mapping[str, Shares]) -> dict[str, Any]:
    """Each seed minus the base row in seed order, and the mean minus it."""
    base = exact[BASE]
    mean = _mean([exact[run] for run in SEEDS.values()])
    return {
        "seeds": [
            {
                "seed": seed,
                "run": run,
                **universe.paired(exact[run], base, universe.ones, WORDS),
            }
            for seed, run in sorted(SEEDS.items())
        ],
        "mean": universe.paired(mean, base, universe.ones, WORDS),
    }


def _self_check(results: Path, rebuilt: Mapping[str, Any]) -> None:
    """Refuses a rebuild that the committed headline does not hold.

    Raises:
        DFilterForgeError: The headline is missing, or a seed's or the
            mean's difference to base, interval, case counts or reading
            is not the rebuild's.
    """
    path = results / HEADLINE
    if not path.is_file():
        raise DFilterForgeError("headline_missing", f"{path} is missing")
    committed: dict[str, Any] = json.loads(path.read_bytes())
    # The committed entries, cut to the keys the rebuild holds.
    held = {
        "seeds": [
            {key: row.get(key) for key in rebuilt["seeds"][0]}
            for row in committed.get("seeds", [])
        ],
        "mean": {
            key: committed.get("mean", {}).get(key) for key in rebuilt["mean"]
        },
    }
    if held != rebuilt:
        raise DFilterForgeError(
            "self_check_failed",
            f"{path} does not hold the seeds and mean rebuilt against base",
        )


def _seed_pairs(
    universe: Any, exact: Mapping[str, Shares]
) -> list[dict[str, Any]]:
    """Each pair of seeds on the same cases, the first minus the second."""
    return [
        {
            "first_seed": first,
            "second_seed": second,
            "first": SEEDS[first],
            "second": SEEDS[second],
            **universe.paired(
                exact[SEEDS[first]], exact[SEEDS[second]], universe.ones, WORDS
            ),
        }
        for first, second in PAIRS
    ]


class Resamples:
    """The registered interval's resamples, read from integer differences.

    Resample r of ``ratio_rate`` is the mean of the case differences that
    vector r draws. With every difference scaled to an integer by one
    positive factor, the drawn ones' sum orders the resamples alike and
    has the same sign, and the nearest-rank bounds are taken as
    ``score_summary`` takes them; its rounding to six digits moves no
    nonzero mean to 0 at these scales. So the reading is the 2026-10-18
    rule's, at a tenth of the cost.
    """

    def __init__(self, vectors: Sequence[Sequence[int]]) -> None:
        self.vectors = vectors
        self.low = math.ceil(LOW_PERCENTILE * len(vectors)) - 1
        self.high = math.ceil(HIGH_PERCENTILE * len(vectors)) - 1

    def read(self, differences: Sequence[int]) -> str:
        """Gain, loss or inconclusive, by the 2026-10-18 rule.

        Args:
            differences: Per case, in the vectors' case order, the case
                difference times one positive factor, as an integer.

        Returns:
            One of ``WORDS``.
        """
        if sum(1 for value in differences if value) < MIN_DISCORDANT_CASES:
            return INCONCLUSIVE
        get = differences.__getitem__
        ordered = sorted(sum(map(get, vector)) for vector in self.vectors)
        if ordered[self.low] > 0:
            return GAIN
        if ordered[self.high] < 0:
            return LOSS
        return INCONCLUSIVE


def guard(
    reading: str, seeds: Sequence[float], mean: float, strict: bool = False
) -> str:
    """The reading after the seed guard has seen each seed's difference.

    A gain or a loss stands only if no seed's DPO minus control, on the
    case-mean scale, has the sign opposite to the mean's; a seed at
    exactly 0 is not opposite. The strict variant, for comparison only,
    also stops it when a seed is at 0.

    Args:
        reading: The 2026-10-18 rule's reading of the three-seed mean.
        seeds: Each seed's difference, or one positive multiple of each.
        mean: The mean difference, or a positive multiple of it.
        strict: Whether every seed must be on the mean's side of 0.

    Returns:
        The reading, or ``DISAGREE`` for a gain or a loss that fails.
    """
    if reading == INCONCLUSIVE:
        return reading
    if strict:
        agree = all(seed * mean > 0 for seed in seeds)
    else:
        agree = all(seed * mean >= 0 for seed in seeds)
    return reading if agree else DISAGREE


@dataclass(frozen=True)
class Seeds:
    """The SFT seeds' ready C4 outcomes, item by item in item-id order.

    Attributes:
        cases: How many cases the items fall in.
        case_of: Each item's case, by its index in the sorted case ids.
        weights: Each item's share of a rate times ``scale``: an integer,
            so every sum of differences is exact.
        scale: The cases times the least common multiple of their item
            counts.
        solved: Per seed, in seed order, whether each item is strong
            exact.
    """

    cases: int
    case_of: tuple[int, ...]
    weights: tuple[int, ...]
    scale: int
    solved: tuple[tuple[bool, ...], ...]

    @property
    def shares(self) -> list[float]:
        """Each item's share of a rate on the case-mean scale."""
        return [weight / self.scale for weight in self.weights]

    def rate(self, solved: Sequence[bool]) -> float:
        """The case-mean rate of an arm that solves the items given."""
        return sum(w for w, y in zip(self.weights, solved) if y) / self.scale


def _seeds(rows: Mapping[str, Items], case_ids: Sequence[str]) -> Seeds:
    """The seeds' outcomes on the base row's items, for the simulation."""
    base = rows[BASE]
    keys = sorted(base)
    index = {case_id: position for position, case_id in enumerate(case_ids)}
    case_of = tuple(index[base[key].case_id] for key in keys)
    sizes = Counter(case_of)
    unit = math.lcm(*sizes.values())
    return Seeds(
        cases=len(case_ids),
        case_of=case_of,
        weights=tuple(unit // sizes[case] for case in case_of),
        scale=unit * len(case_ids),
        solved=tuple(
            tuple(rows[run][key].outcome is _EXACT for key in keys)
            for run in SEEDS.values()
        ),
    )


def _sigmoid(value: float) -> float:
    return 1 / (1 + math.exp(-value))


def _logit(chance: float) -> float:
    return math.log(chance / (1 - chance))


def _nodes() -> list[float]:
    """Standard normal quantiles at the middles of equal-probability slices."""
    normal = NormalDist()
    return [normal.inv_cdf((k + 0.5) / _NODES) for k in range(_NODES)]


def item_rates(seeds: Seeds) -> tuple[float, float, tuple[float, ...]]:
    """Each item's chance that a trained seed solves it.

    An item that ``k`` of the ``n`` seeds solve gets ``(k + a) / (n +
    2a)``, with the shrinkage ``a`` at which the expected number of items
    two seeds disagree on, the sum of ``2p(1 - p)``, is the observed mean
    over the seed pairs; with ``a`` at 0 it would be two thirds of it.

    Returns:
        That observed mean, ``a`` and each item's chance.
    """
    n = len(seeds.solved)
    counts = [sum(column) for column in zip(*seeds.solved)]
    pairs = list(itertools.combinations(seeds.solved, 2))
    observed = sum(
        sum(x != y for x, y in zip(first, second)) for first, second in pairs
    ) / len(pairs)

    def disagreement(a: float) -> float:
        chances = ((k + a) / (n + 2 * a) for k in counts)
        return sum(2 * p * (1 - p) for p in chances)

    low, high = 0.0, _MAX_SHRINKAGE
    for _ in range(_HALVINGS):
        middle = (low + high) / 2
        if disagreement(middle) < observed:
            low = middle
        else:
            high = middle
    a = (low + high) / 2
    return observed, a, tuple((k + a) / (n + 2 * a) for k in counts)


def seed_effect(
    rates: Sequence[float], shares: Sequence[float], target: float
) -> float:
    """The SD of a seed-level shift giving one adapter's rate SD ``target``.

    An adapter adds one normal shift of SD ``tau`` to every item's chance
    on the logit scale, then solves each item apart. Its rate's variance
    is the items' variance averaged over the shift plus the variance of
    its expected rate over the shift, both over the normal slices.
    Halving finds ``tau`` on [0, 4], kept to two decimals.
    """
    nodes = _nodes()
    logits = [_logit(rate) for rate in rates]

    def rate_sd(tau: float) -> float:
        means: list[float] = []
        within = 0.0
        for z in nodes:
            chances = [_sigmoid(logit + tau * z) for logit in logits]
            means.append(sum(s * c for s, c in zip(shares, chances)))
            within += sum(s * s * c * (1 - c) for s, c in zip(shares, chances))
        centre = sum(means) / len(means)
        between = sum((mean - centre) ** 2 for mean in means) / len(means)
        return math.sqrt(within / len(means) + between)

    low, high = 0.0, _MAX_TAU
    for _ in range(_TAU_HALVINGS):
        middle = (low + high) / 2
        if rate_sd(middle) < target:
            low = middle
        else:
            high = middle
    return round((low + high) / 2, 2)


class Model:
    """How each arm of a seed solves each item.

    Attributes:
        chances: Per seed, each item's chance that an arm solves it,
            before any shift.
        tau: The SD of the one normal shift each arm adds to every chance
            on the logit scale; 0 adds none.
    """

    def __init__(self, chances: Sequence[Sequence[float]], tau: float) -> None:
        self.chances = tuple(tuple(row) for row in chances)
        self.tau = tau
        # Only a shift needs the logits; a chance of 0 or 1 has none.
        self.logits = (
            tuple(
                tuple(_logit(chance) for chance in row) for row in self.chances
            )
            if tau
            else ()
        )

    def arm(self, rng: random.Random, seed: int) -> Sequence[float]:
        """One arm's chance to solve each item of ``seed``."""
        if not self.tau:
            return self.chances[seed]
        shift = rng.gauss(0.0, self.tau)
        return [_sigmoid(logit + shift) for logit in self.logits[seed]]

    def expected(self) -> tuple[tuple[float, ...], ...]:
        """Per seed, an arm's chance to solve each item, over its shift."""
        if not self.tau:
            return self.chances
        nodes = _nodes()
        return tuple(
            tuple(
                sum(_sigmoid(logit + self.tau * z) for z in nodes) / len(nodes)
                for logit in row
            )
            for row in self.logits
        )


def _replicate(rng: random.Random, model: Model, seeds: int) -> list[Arm]:
    """One replicate: each seed's two arms, drawn apart."""
    arms: list[Arm] = []
    for seed in range(seeds):
        control, treated = model.arm(rng, seed), model.arm(rng, seed)
        arms.append(
            [
                (rng.random() < c, rng.random() < t, rng.random())
                for c, t in zip(control, treated)
            ]
        )
    return arms


def _differences(
    seeds: Seeds, arms: Sequence[Arm], flips: Sequence[float]
) -> tuple[list[int], list[int]]:
    """DPO minus control, per case over the seeds and per seed.

    Both are integers: per case, a positive multiple of the seed-averaged
    case difference; per seed, ``scale`` times its difference on the
    case-mean scale. The DPO arm of seed s solves an item it fails when
    the item's coin falls below ``flips[s]``.
    """
    cases = [0] * seeds.cases
    totals: list[int] = []
    for arm, flip in zip(arms, flips):
        total = 0
        for item, (control, treated, coin) in enumerate(arm):
            change = int(treated or coin < flip) - int(control)
            if change:
                weight = seeds.weights[item] * change
                cases[seeds.case_of[item]] += weight
                total += weight
        totals.append(total)
    return cases, totals


def simulate(
    seeds: Seeds, model: Model, resamples: Resamples, simulations: int
) -> list[dict[str, Counter[str]]]:
    """Counts each kind of reading at each effect of the grid.

    Each replicate draws every seed's control and DPO arm once and applies
    every effect to that draw. An effect lets the DPO arm solve each item
    it fails with the chance that raises its expected rate by the effect.

    Returns:
        Per effect, in grid order, each kind's count of each reading.
    """
    rng = random.Random(SIMULATION_SEED)
    failing = [
        sum(s * (1 - c) for s, c in zip(seeds.shares, chances))
        for chances in model.expected()
    ]
    flips = [[delta / share for share in failing] for delta in GRID]
    counts: list[dict[str, Counter[str]]] = [
        {kind: Counter() for kind in READINGS} for _ in GRID
    ]
    for _ in range(simulations):
        arms = _replicate(rng, model, len(seeds.solved))
        for effect, chances in zip(counts, flips):
            cases, totals = _differences(seeds, arms, chances)
            _tally(effect, resamples.read(cases), totals)
    return counts


def _tally(
    effect: Mapping[str, Counter[str]], reading: str, totals: Sequence[int]
) -> None:
    """Counts one reading by the rule alone, the guard and the strict one.

    ``totals`` are the seeds' differences times ``scale``, so their sum is
    a positive multiple of the mean's.
    """
    mean = sum(totals)
    effect["rule"][reading] += 1
    effect["guard"][guard(reading, totals, mean)] += 1
    effect["strict"][guard(reading, totals, mean, strict=True)] += 1


def _power(
    counts: Sequence[Mapping[str, Counter[str]]], simulations: int
) -> dict[str, Any]:
    """Per kind of reading, the gain and loss shares at each effect."""
    power: dict[str, Any] = {}
    for kind in READINGS:
        points: list[dict[str, Any]] = []
        for delta, effect in zip(GRID, counts):
            gain = effect[kind][GAIN] / simulations
            error = math.sqrt(gain * (1 - gain) / simulations)
            points.append(
                {
                    "delta": delta,
                    "gain_share": round(gain, _DIGITS),
                    "gain_share_se": round(error, _DIGITS),
                    "loss_share": round(
                        effect[kind][LOSS] / simulations, _DIGITS
                    ),
                }
            )
        # At no effect every conclusion is false.
        power[kind] = {
            "false_gain_share": points[0]["gain_share"],
            "false_gain_share_se": points[0]["gain_share_se"],
            "false_loss_share": points[0]["loss_share"],
            "mde": next(
                (
                    point["delta"]
                    for point in points
                    if point["delta"] > 0 and point["gain_share"] >= POWER
                ),
                None,
            ),
            "points": points,
        }
    return power


def _disagreement(model: Model) -> float:
    """The items two arms of a seed are expected to disagree on, seed mean."""
    table = model.expected()
    return round(
        sum(sum(2 * c * (1 - c) for c in row) for row in table) / len(table),
        _DIGITS,
    )


def _simulation(
    seeds: Seeds, vectors: Sequence[Sequence[int]], simulations: int
) -> dict[str, Any]:
    """Calibrates both noise models on the seeds and reads their replicates.

    The unmatched model is also run at each value of ``TAUS``.
    """
    observed, shrinkage, rates = item_rates(seeds)
    seed_rates = [seeds.rate(solved) for solved in seeds.solved]
    tau = seed_effect(rates, seeds.shares, stdev(seed_rates))
    n = len(seeds.solved)
    # Keeping the adapter's outcome y with probability rho, else drawing
    # from the item's chance p, solves the item with chance
    # rho * y + (1 - rho) * p, each arm apart.
    models = {
        "matched": Model(
            [
                [RHO * y + (1 - RHO) * p for y, p in zip(solved, rates)]
                for solved in seeds.solved
            ],
            0.0,
        ),
        "unmatched": Model([rates] * n, tau),
    }
    by_tau = {value: Model([rates] * n, value) for value in TAUS}
    resamples = Resamples(vectors)
    solving = [sum(column) for column in zip(*seeds.solved)]
    return {
        "post_hoc": True,
        "note": (
            "Calibrated on the published test outcomes of the three SFT"
            " seeds, so post hoc. It describes how often the primary"
            " reading the preference stage registers (registered_reading),"
            " and two readings shown for comparison only, would read a"
            " gain or a loss under two assumed noise models; it decides"
            " nothing. The two models do not bracket the error rates: the"
            " matched model's rho is assumed, not measured, and the"
            " unmatched model's tau is a point estimate from three seed"
            " rates (tau_sensitivity)."
        ),
        "random_seed": SIMULATION_SEED,
        "simulations": simulations,
        "grid": list(GRID),
        "power_target": POWER,
        "mde_definition": (
            "per model and kind of reading, the smallest delta of the grid"
            " above 0 whose gain_share reaches power_target, so it is"
            " known to the grid's step; null when no delta of the grid"
            " reaches it"
        ),
        "effect": (
            "the DPO arm solves each item it fails with the chance that"
            " raises its expected rate by delta; each replicate draws its"
            " arms once and applies every delta to that draw"
        ),
        "readings": READINGS,
        "registered_reading": REGISTERED,
        "calibration": {
            "items_by_seeds_solving": [solving.count(k) for k in range(n + 1)],
            "seed_pair_item_disagreement": round(observed, _DIGITS),
            "shrinkage": round(shrinkage, _DIGITS),
            "item_chance_by_seeds_solving": [
                round((k + shrinkage) / (n + 2 * shrinkage), _DIGITS)
                for k in range(n + 1)
            ],
            "seed_rates": [round(rate, _DIGITS) for rate in seed_rates],
            "seed_rate_sd": round(stdev(seed_rates), _DIGITS),
        },
        "models": {
            "matched": {
                "rho": RHO,
                "expected_arm_item_disagreement": _disagreement(
                    models["matched"]
                ),
                "description": (
                    "both arms start from the seed's SFT adapter: on each"
                    " item an arm keeps the adapter's outcome with"
                    " probability rho, else draws it from the item's"
                    " chance, apart from the other arm. rho is assumed,"
                    " not measured: 0.5 is halfway between identical arms"
                    " (1) and arms whose items differ like independently"
                    " trained seeds' (0)"
                ),
            },
            "unmatched": {
                "tau": tau,
                "expected_arm_item_disagreement": _disagreement(
                    models["unmatched"]
                ),
                "description": (
                    "the arms differ like independently trained seeds: each"
                    " arm adds one normal shift of SD tau to every item's"
                    " chance on the logit scale, tau giving one adapter's"
                    " rate the SD of the three seeds' rates. So tau is a"
                    " point estimate from three rates, and three rates fit"
                    " both no seed-level shift (tau 0) and a much larger"
                    " one. As tau grows, this model's false gains and"
                    " losses rise and its minimum detectable effect grows"
                    " (tau_sensitivity). It is the more pessimistic of the"
                    " two models, not a bound on the reading's error rates"
                ),
            },
        },
        "results": {
            name: _power(
                simulate(seeds, model, resamples, simulations), simulations
            )
            for name, model in models.items()
        },
        "tau_sensitivity": {
            "description": (
                "the unmatched model rerun with tau at each value, its item"
                " chances unchanged; its run at the calibrated tau is"
                " results.unmatched"
            ),
            "runs": [
                {
                    "tau": value,
                    "expected_arm_item_disagreement": _disagreement(model),
                    "results": _power(
                        simulate(seeds, model, resamples, simulations),
                        simulations,
                    ),
                }
                for value, model in by_tau.items()
            ],
        },
    }


def build(results: Path, simulations: int = SIMULATIONS) -> dict[str, Any]:
    """Computes the evidence from the committed scores under ``results``.

    Raises:
        DFilterForgeError: A run is not scored, the rows answer different
            items, or the headline is missing or does not hold the
            rebuild.
    """
    rows = _rows(results)
    universe = headline.Universe(rows[BASE])
    exact = {run: _exact(items) for run, items in rows.items()}
    against_base = _against_base(universe, exact)
    _self_check(results, against_base)
    seeds = _seeds(rows, universe.case_ids)
    # canonical_json writes the keys sorted, whatever their order here.
    return {
        "base_run": BASE,
        "bootstrap": {
            "seed": BOOTSTRAP_SEED,
            "low_percentile": LOW_PERCENTILE,
            "high_percentile": HIGH_PERCENTILE,
            "resamples": BOOTSTRAP_RESAMPLES,
            "min_discordant_cases": MIN_DISCORDANT_CASES,
        },
        "cases": len(universe.case_ids),
        "condition": CONDITION,
        "items": len(rows[BASE]),
        "metric": "strong_exact",
        "schema_version": SCHEMA_VERSION,
        "seed_pairs": {
            "post_hoc": True,
            "note": (
                "One recipe's three training seeds against each other, read"
                " after every test score was public. The interval covers"
                " case sampling with the adapters fixed, not the training"
                " seed."
            ),
            "pairs": _seed_pairs(universe, exact),
        },
        "self_check": {
            "headline": f"docs/results/{HEADLINE.as_posix()}",
            **against_base,
        },
        "simulation": _simulation(seeds, universe.vectors, simulations),
        "sources": {
            f"docs/results/{run}/scored/outcomes.jsonl": file_sha256(
                results / run / "scored" / "outcomes.jsonl"
            )
            for run in rows
        },
        "split": "test",
    }


def _replicates(text: str) -> int:
    """A replicate count for ``--simulations``: an integer of at least 1."""
    count = int(text)
    if count < 1:
        raise argparse.ArgumentTypeError("needs at least one replicate")
    return count


def main(argv: Sequence[str] | None = None) -> int:
    """Writes or checks the evidence; returns the exit status."""
    parser = argparse.ArgumentParser(
        description="Write the DPO power evidence."
    )
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--simulations",
        type=_replicates,
        default=SIMULATIONS,
        help="replicates per noise model; the committed file uses the default",
    )
    args = parser.parse_args(argv)
    output = args.results.parent / OUTPUT
    try:
        document = build(args.results, args.simulations)
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    data = (canonical_json(document) + "\n").encode("utf-8")
    # Bytes, so a Windows checkout writes and compares what CI does.
    if args.check:
        if output.is_file() and output.read_bytes() == data:
            return 0
        print(
            f"{output} differs from its rebuild; run without --check to"
            " write it",
            file=sys.stderr,
        )
        return _MISMATCH
    output.write_bytes(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""How often does the "clearly behind Nifty" learning rule chase luck?

Runs factory.py's real gate (multiplicity_sharpe_floor, RULES) on simulated
strategies whose true gap to Nifty is known, looked at weekly as report() does.
Write-up: docs/research/Q9_small_group_learning.md. Read-only, seeded.

USAGE: python3 tools/analyze_small_group_learning.py
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import factory

GAP_VOL = 0.00705     # daily st. dev. of mom_nifty100_lb90 minus Nifty, 79 live days
N_TRIALS = 20000
N_TESTS = 2           # adjustable strategies live on 2026-12-27
START = factory.RULES["min_days_on_rung"]
SEED = 11


def first_replacement(gaps):
    """Per trial, the day of the first weekly report that replaces it (0: never)."""
    days = np.arange(1, gaps.shape[1] + 1)
    mean = np.cumsum(gaps, axis=1) / days
    sd = np.sqrt(np.maximum(np.cumsum(gaps ** 2, axis=1) / days - mean ** 2, 1e-12))
    sharpe = mean / sd * np.sqrt(252)
    out = np.zeros(len(gaps), dtype=int)
    for day in range(START, gaps.shape[1] + 1, 5):
        floor = factory.multiplicity_sharpe_floor(day, N_TESTS, factory.RULES["promotion_alpha"])
        out[(out == 0) & (sharpe[:, day - 1] <= -floor)] = day
    return out


def main():
    rng = np.random.default_rng(SEED)
    print("true gap to Nifty   replaced at first look   within 1 year   within 2 years")
    for yearly in (0.10, 0.0, -0.10, -0.20, -0.30, -0.50):
        gaps = rng.standard_normal((N_TRIALS, 504)) * GAP_VOL + yearly / 252
        day = first_replacement(gaps)
        hit = [np.mean((day > 0) & (day <= d)) for d in (START, 252, 504)]
        print(f"{yearly:+16.0%}   {hit[0]:22.1%}   {hit[1]:13.1%}   {hit[2]:14.1%}")
        if yearly == 0:
            idx = np.flatnonzero(day)
            parent = np.array([gaps[i, :day[i]].mean() for i in idx])
            child = rng.standard_normal((len(idx), START)).mean(axis=1) * GAP_VOL
            luck = np.mean(child > parent)
    print(f"\nA replacement that is no better than its equally edgeless parent still "
          f"beats the parent's record {luck:.0%} of the time.")


if __name__ == "__main__":
    main()

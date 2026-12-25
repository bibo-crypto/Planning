"""Thresholds of the checks.  Defaults suit the dyeing plant's daily rhythm; every check reads them from here."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class AnalysisSettings:
    now: datetime = None  # type: ignore[assignment]  # set in __post_init__-free way by ``make``
    example_limit: int = 5            # evidence lines per finding
    recent_days: int = 60             # "recent" for a row problem (it still affects today's work)
    stale_days: int = 2               # a daily source older than this is stale
    min_plausible_years_back: int = 10
    max_plausible_years_ahead: int = 2
    duplicate_share_medium: float = 0.05     # share of duplicate rows that makes it a medium finding
    run_min_minutes: float = 3.0      # a production run shorter than this is suspicious
    run_max_hours: float = 48.0       # ... and longer than this
    notification_family_open: int = 10      # open notifications of one family that point at a root cause
    notification_open_days: int = 30        # an alert open this long is being ignored
    # --- production insights (decisions) ---
    min_runs: int = 30                      # fewer runs than this and a machine/customer is not judged
    theoretical_gap_pct: float = 20.0       # median run this far from its theoretical time -> recalibrate
    alarms_factor: float = 1.5              # alarms per run above this multiple of the plant mean
    water_factor: float = 2.0               # water per kg above this multiple of the median machine
    redye_factor: float = 2.0               # customer re-dye share above this multiple of the plant share ...
    redye_min_points: float = 0.05          # ... and at least this many points (0.05 = 5%) above it
    month_min_runs: int = 100               # a month with fewer runs is too thin to compare
    month_redye_factor: float = 1.25        # latest month's re-dye share vs the mean of the earlier months ...
    month_redye_points: float = 0.02        # ... and at least this many points above it
    soon_days: int = 14                     # an order due within this many days is "due soon"
    redye_codice_suffixes: tuple = ("RI", "AR", "AY")   # a Codice ending like this is a re-dye (also without a new Dispo)
    redye_disabled_rules: tuple = ()        # re-dye rules switched off on the Production page (insights.redye_rule_keys)
    blind_bath_suffix: str = "T.C"          # a Codice ending like this is a blind bath: neither production nor re-dye


def make(now: datetime | None = None, **overrides) -> AnalysisSettings:
    return AnalysisSettings(now=now or datetime.now(), **overrides)

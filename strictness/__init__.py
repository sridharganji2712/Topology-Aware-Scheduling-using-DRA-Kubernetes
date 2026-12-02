"""Strictness policies (H4): wait for the better tier, or fall back? One self-contained file per policy.

  ID  file              rule                                                        old label (docs/06, docs/08)
  A   immediate.py      best tier feasible now (baseline: today's behaviour)        A
  B   completion.py     min E[wait_k] + est * factor_k (running jobs replayed)      D
  C   completion_q.py   B with a queue-aware E[wait] (jobs ahead replayed too)      D+   (headline policy)

Every policy file has the same function names (Place, Wait, factor, tier_task, placements, best, feasible_tiers,
expected_wait, tier_quality, guarded, _decide, decide) and imports nothing from this package; common.py holds only
the simulator-side helpers.

CAUTION when reading old reports: in docs/06, docs/08 and results/strictness-20261122-*.json the letters B and C meant
the removed policies "delay" and "expected_wait". The IDs above were re-assigned on 2026-11-28 (old D -> B, D+ -> C).
Removed on 2026-11-28 (no result worth keeping): delay (old B), expected_wait (old C), skirental (old F),
skirental_rand (old F_r).
  D   rl.py             learned wait-or-fall-back in the dilemma state (plan 11, called "E" there). Decision rule
                        and training hook only; NOT in POLICIES until a trained model exists (plan 11 P5).
  E   completion_q_cap.py  C with a break-even cap on voluntary waiting (no k qualified: results/waitcap-20261129-044009)
  F   always_wait.py    strict baseline: wait for tier 0 until it frees or W_max (2026-11-29; NOT the removed skirental)
"""
from . import always_wait, completion, completion_q, completion_q_cap, immediate
from .common import C_BY_CLASS, Cfg, Place, Wait, factor, is_place, is_wait   # noqa: F401

_ALL = (immediate, completion, completion_q, completion_q_cap, always_wait)
POLICIES = {m.NAME: m for m in _ALL}
IDS = {m.ID: m.NAME for m in _ALL}                                                # {"A": "immediate", ...}
# old report labels -> today's IDs (only the policies that existed in the old reports)
NEW_FROM_OLD_LABEL = {m.OLD_LABEL: m.ID for m in (immediate, completion, completion_q)}   # {"A": "A", "D": "B", "D+": "C"}

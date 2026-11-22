"""Strictness policies (H4): wait for the better tier, or fall back? Each module exposes NAME and decide(...).

  A immediate      best tier feasible now                                   (baseline: today's behaviour)
  B delay          tier 1, or the best feasible tier once waited >= D       (Zaharia et al. 2010; Slurm --switches)
  C expected_wait  max score_k - alpha * E[wait_k]                          (weighted sum, for comparison)
  D completion     min E[wait_k] + est * factor_k                           (moldable jobs, full information)
  D+ completion_q  D with a queue-aware E[wait] (jobs ahead replayed)       (plan 07 FU5)
  F skirental      fall back once waited >= est * (factor_2 - factor_1)     (break-even, own estimate only)
  F_r skirental_rand  F with a random threshold B ln(1 + (e-1) u)           (plan 07 FU6, e/(e-1)-competitive)
  E learned / RL   not implemented: no training data (see docs/06)
"""
from . import completion, completion_q, delay, expected_wait, immediate, skirental, skirental_rand
from .common import C_BY_CLASS, Cfg, Place, Wait, factor

POLICIES = {m.NAME: m for m in (immediate, delay, expected_wait, completion, skirental, completion_q, skirental_rand)}

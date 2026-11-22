"""A: immediate. Best tier feasible now (today's behaviour: DRA firstAvailable, Kueue 'preferred'). Baseline."""
from .common import Place, Wait, guarded

NAME = "immediate"


def _decide(job, now, inv, running, cfg, feas):
    return Place(feas[0]) if feas else Wait(None)


decide = guarded(_decide)

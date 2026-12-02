"""Scoring policy: TOPOLOGY FIRST - topology quality only: highest bottleneck bandwidth (cost table) wins; ties go
to the first node/device.

Ignores what the choice does to later jobs, so it can break up intact roots that a bigger job needed
(measured: p95 wait +63 vs default DRA at medium load).
"""
from scorer import candidates, quality

NAME = "topology_first"


def rank(inv, task, rng):
    return sorted(candidates(inv, task),
                  key=lambda p: (-quality(p), p.node, [g.index for g in p.gpus]))

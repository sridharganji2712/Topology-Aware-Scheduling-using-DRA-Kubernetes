"""Topology quality only: highest bottleneck bandwidth (cost table) wins; ties go to the first node/device.

Ignores what the choice does to later jobs, so it can break up intact roots that a bigger job needed.
"""
from .inventory import candidates, quality

NAME = "topology_first"


def rank(inv, task, rng):
    return sorted(candidates(inv, task),
                  key=lambda p: (-quality(p), p.node, [g.index for g in p.gpus]))

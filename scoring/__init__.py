"""Placement scorers. Each module exposes NAME and rank(inv, task, rng) -> placements, best first."""
from . import best_fit, dra_default, frag_aware, plain_first_fit, random_fit, topology_first

SCORERS = {m.NAME: m for m in (plain_first_fit, dra_default, random_fit, topology_first, best_fit, frag_aware)}

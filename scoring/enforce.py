"""Enforce a scorer's ranking on the STOCK scheduler: pinned firstAvailable alternatives + the generator's ladder.

Verified mechanics (CLAUDE.md, 2026-11-04):
  - CEL cannot see device.name, but can pin exact GPUs by the published uuid attribute (driver name = node here)
  - at most 8 firstAvailable alternatives
  - the scheduler adds (8 - position) to a node's score for the alternative it can satisfy -> the node holding the
    scorer's top pick is preferred; if those GPUs were taken meanwhile, the claim falls through to the next pick,
    and finally to the generator's own ladder (root -> node), so hard requirements never change.
"""
import copy

import claimgen

MAX_ALTS = 8


def pinned_alternative(name, p, body):
    drv = p.gpus[0].driver
    uuids = ", ".join(f'"{g.uuid}"' for g in p.gpus)
    alt = dict(copy.deepcopy(body), name=name, count=len(p.gpus))
    alt["selectors"] = [{"cel": {"expression": f'device.driver == "{drv}" && device.attributes["{drv}"].uuid in [{uuids}]'}}]
    return alt


def scored_claim(task, ranked, caps, k=3):
    """-> (spec.devices, report). ranked: placements best first (from any scorer)."""
    devices, rep = claimgen.compile_task(dict(task, locality=task.get("locality", "preferred")), caps)
    req = devices["requests"][0]
    cons = devices.get("constraints", [])
    if "exactly" in req:                         # single-step claim -> make it a one-entry ladder
        step = rep["alternatives"][0]
        req = {"name": req["name"], "firstAvailable": [dict(name=step, **req["exactly"])]}
        cons = [dict(c, requests=[f"{req['name']}/{step}" if r == req["name"] else r for r in c["requests"]]) for c in cons]
    ladder = req["firstAvailable"]
    body = {key: v for key, v in ladder[0].items() if key not in ("name", "selectors", "count")}
    pins = [p for p in ranked if all(g.uuid for g in p.gpus)][:max(0, min(k, MAX_ALTS - len(ladder)))]
    alts = [pinned_alternative(f"pick{i + 1}", p, body) for i, p in enumerate(pins)]
    for i, p in enumerate(pins):
        if p.nic is not None and p.nic_aligned:   # tie the shared NIC to the pinned GPUs' root
            cons.append({"requests": [f"{req['name']}/pick{i + 1}", "nic"], "matchAttribute": claimgen.PCIE})
    out = dict(devices, requests=[{"name": req["name"], "firstAvailable": alts + ladder}] + devices["requests"][1:])
    if cons:
        out["constraints"] = cons
    rep["alternatives"] = [a["name"] for a in alts] + rep["alternatives"]
    rep["pinned"] = [p.describe() for p in pins]
    return out, rep

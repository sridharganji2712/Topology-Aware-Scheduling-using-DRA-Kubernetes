# 09 — Phase 5: live controller (trimmed scope)

*Plan text as given by the user on 2026-11-22 (pasted into the Claude Code session). Saved to the repository in step P0; tables were re-flowed into markdown from the pasted tab-separated text, the content is unchanged.*

For Claude Code, working in `~/dra-lab` on the branch `strategies`. Read `docs/04-handover.md`, `05-strategies-and-pipeline.md` (§1 design decisions), `06-strategies-results.md` and `08-followups-results.md` first.

| | |
|---|---|
| Date | 2026-11-22 |
| Goal | Run the pipeline live: a plain pod is admitted, held at a scheduling gate, decided by D+, given a generated ResourceClaim, released, and allocated by the unmodified kube-scheduler |
| Policy | D+ only (plus A as a control). Other policies are compared in the simulator already |
| Not in scope | Running every policy live; emulating placement-dependent runtimes on mock GPUs; packaging for production |

## 0. Rules

- Stay on `strategies`. One commit per step (P0 … P6), step ID in the message.
- First commit the plan docs: copy 05-strategies-and-pipeline.md, 07-followups.md and this file into docs/ and commit them (P0). Plans must be traceable from git.
- Never overwrite files in `results/`.
- Offline guards stay green after every step: all tests, `topo.py selftest`, the reproducibility guard, and the rule-4 check from 07.
- Stop at the first failure; diagnose before retrying. Don't loosen a test.
- Make test scripts fail on a non-zero pytest exit code (lesson from FU3).
- Record every deviation, with the reason, in the results doc (P6).
- Don't change `simulate.py` or any `strictness/` decision logic for Phase 5. The controller must call the same `decide()` code the simulator uses. If it needs a new input, add an adapter in the controller.

## 1. Design (fixed; agreed in plan 05 §1)

| Decision | Detail |
|---|---|
| One claim with tiers | Never several claims per pod |
| Decide on live state | ResourceSlices + status.allocation of every ResourceClaim (explain.py's `live_inventory()`). DRA has no dry-run allocation |
| Hold with schedulingGates | Gate name `topo.lab/placement`. A gate can only be added at creation and only removed afterwards, so it must be added at admission |
| Claim created only after the decision | A ResourceClaim's spec is immutable. The pod references `<pod-name>-topo` from admission; the claim object is created when the controller decides |
| No scheduler change | Enforcement through pinned firstAvailable picks (scoring/enforce.py), then the generator ladder as fallback |
| Task spec from annotations | See §2 |

```
kubectl apply pod (annotations)
   │
   ▼ P2  admission mutation
      + spec.schedulingGates: [{name: topo.lab/placement}]
      + spec.resourceClaims: [{name: topo, resourceClaimName: <pod>-topo}]
      + containers[i].resources.claims: [{name: topo}]
   │
   ▼ P3  controller (out-of-cluster, kubeconfig context kind-dra-lab)
      gated pods in FIFO order (creationTimestamp)
      claimgen.py → ladder;  explain.py → feasible tiers + reasons;  strictness D+ → Place(k) | Wait(t)
      │
      ├── Wait  → annotate the reason; re-run on pod finished/deleted, claim deallocated, timer
      ▼
      Place(k) → frag_aware + enforce.py → create claim <pod>-topo (ownerReference → pod)
                 → remove the gate → wait until claim.status.allocation is set (serialised)
   │
   ▼  stock kube-scheduler allocates → kubelet → driver → CDI env in the container
```

## 2. Pod interface

Annotations (all under `topo.lab/`):

| Annotation | Values | Required |
|---|---|---|
| topo.lab/class | training \| io_heavy \| inference \| generic | yes (opts the pod in) |
| topo.lab/gpus | integer | yes |
| topo.lab/nic | true \| false | no (default false) |
| topo.lab/locality | required \| preferred | no (default preferred) |
| topo.lab/runtime | seconds, e.g. 1200 | no (estimation chain falls back to the class default) |
| topo.lab/container | container name that gets the claim | no (default: first container) |
| topo.lab/policy | completion_q \| immediate | no (default completion_q = D+). Used only for the A control in L5 |

Set by the controller (for the demo and for H2 live):

| Annotation / event | Content |
|---|---|
| topo.lab/decision | wait or place:<tier> |
| topo.lab/reason | explain.py's reason for every infeasible tier, e.g. `root: n1 constraint best pci0000:00: gpus 1/2, nic 1/1; …` |
| topo.lab/ewait | E[wait] per tier and the two completion estimates D+ compared |
| A Kubernetes Event on the pod | One per decision, same text |

Pods without `topo.lab/class` are not touched.

## 3. Steps

### P0. Commit the plans

Copy 05, 07 and 09 into docs/, commit.

### P1. Cluster back up

- Check whether the image already exists: `docker images local/dra-example-driver:lab`. If it does, bootstrap.sh's network steps can be skipped (record this).
- If the network is needed: diagnose WSL DNS (handover §14.2: proxy.golang.org via 1.1.1.1 timed out). Check /etc/resolv.conf and /etc/wsl.conf (generateResolvConf). Ask the user before changing system files outside ~/dra-lab.
- `python3 topo.py up` → `python3 topo.py status` → `python3 topo.py test`.
- Re-run SC1–SC3: `python3 topo.py test SC1 SC2 SC3`.

Done when: 52/52 PASS, and SC1–SC3 give the same outcomes as handover §10. Save the results file.

### P2. Admission mutation

Option 1 (preferred, no TLS server): MutatingAdmissionPolicy (CEL).

- Check that the API is served on v1.37: `kubectl api-resources | grep -i mutatingadmissionpolicies`, and which version (v1, v1beta1, …).
- If served: a MutatingAdmissionPolicy + MutatingAdmissionPolicyBinding that matches pod CREATE with the topo.lab/class annotation, and applies the three additions from §1 (gate, resourceClaims entry, container resources.claims). Claim name = `object.metadata.name + "-topo"`.
- Pods created with generateName have no name yet at admission: reject such pods with a clear message in v1 (record as a limitation), unless the API exposes the final name.

Option 2 (fallback): a validating-free mutating webhook in Python (stdlib http.server + ssl, JSONPatch response), running in the cluster as a Deployment:

- Self-signed CA and serving cert generated by a script in controller/certs/; caBundle patched into the MutatingWebhookConfiguration.
- Image local/topo-webhook:lab, loaded with kind load docker-image.
- failurePolicy: Ignore, objectSelector/namespaceSelector limited to the demo namespace topo-demo, so a broken webhook can't block the cluster.

Pure function + tests either way: put the mutation logic in controller/mutate.py (pod dict → patch or CEL expressions) and unit-test it offline: opted-in pod gets all three additions; pod without the annotation is unchanged; topo.lab/container picks the right container; an existing resourceClaims list is appended to, not replaced.

Done when: kubectl apply of an annotated pod in topo-demo shows the gate, the claim reference and the container claim; the pod is SchedulingGated; no claim object exists yet.

### P3. Controller

controller/run.py, out-of-cluster (kubeconfig context kind-dra-lab). Use the Python kubernetes client if it can be installed into .venv; otherwise kubectl … -o json through subprocess. Record which.

Loop:

- Triggers: watch pods in topo-demo (added, deleted, phase change) and ResourceClaims (allocation changes), plus timers from Wait(until). Also a periodic resync every 10 s as a safety net.
- Snapshot: live inventory (`explain.live_inventory()`), running topo pods (start time + runtime estimate), gated pods in FIFO order by creationTimestamp.
- For each gated pod, in FIFO order: build the task spec from annotations → claimgen ladder → explain per tier → strictness decide() with the pod's policy (D+ by default) → write the §2 annotations and an Event.
- On Place(k):
  - frag_aware picks the placement in tier k; enforce.py builds the claim: pinned picks in tier k first, then the generator ladder from tier k down.
  - Create the claim `<pod>-topo` with an ownerReference to the pod (so deleting the pod deletes the claim).
  - Remove the gate (patch spec.schedulingGates to the list without topo.lab/placement).
  - Serialise: don't decide the next pod until this claim has status.allocation (timeout 60 s → log, continue). This prevents two decisions pinning the same devices.
- Time units: seconds. Config file controller/config.yaml: w_max: 1800, class defaults (training 1800, io_heavy 1200, inference 600, generic 900 s), c per class as in the simulator.
- Required pods only ever get tier 1 (same guard as the simulator).

Adapter, not new logic: convert live objects into the exact inputs decide() already takes. Unit-test the adapter offline with recorded JSON snapshots (tests/fixtures/live/): the decisions on a snapshot must equal what the simulator's functions return for the equivalent inventory.

Done when: the adapter tests pass, and on the live cluster an annotated pod with tier 1 free is placed on tier 1 immediately (L3 below).

### P4. Live scenarios

New scenario group in `topo.py test` (IDs L1–L7, namespace topo-demo), or a separate controller/demo.py if topo.py's structure makes that awkward (record which). Every pod: busybox:1.36, `sh -c "env; sleep <runtime>"`, so it completes on its own. Blockers are ordinary topo pods placed through the controller.

Important: GPUs are mock, so a pod's run time does not depend on its placement. These scenarios test the mechanism and the decisions, not JCT. State this in the report.

The blocking state used by L4–L7 (check it against the real topology with explain.py first, and adjust if needed):

- Tier 1 for "2 GPUs + NIC" needs 2 free GPUs on one root that has a NIC. Only n1 :00 and n2 :00 qualify (n3 has one GPU per root).
- Blockers: hold 3 of 4 GPUs on n1 :00 and 3 of 4 on n2 :00, as generic pods. One blocker on n2 runs 60 s; the others run 3600 s.
- Tier 2 (node) stays feasible: e.g. n1 has 4 free GPUs on :80 plus the NIC on :00.

| ID | Setup | Pod under test | Expected |
|---|---|---|---|
| L1 | Empty cluster | — | Gate/claim mechanics on a trivial pod: gate present at admission, no claim until decided, claim created with ownerReference, gate removed, GPU_DEVICE_* env equals the allocated devices |
| L2 | Empty cluster | io_heavy, 2 GPUs + NIC, preferred, runtime 1200 | place:root immediately; GPUs and NIC on one root |
| L3 | Blocking state | Same pod, runtime 1200, policy D+ | wait (D+ compares ≈ 60 + 1200 = 1260 against ≈ 1200 × factor₂; with c = 0.3 and GPU–NIC across roots 0.65, factor₂ ≈ 1.16 → ≈ 1394). Stays gated until the 60 s blocker finishes, then place:root on n2 :00 |
| L4 | Blocking state | Same pod, policy A (topo.lab/policy: immediate) | place:node immediately (tier 2) |
| L5 | Blocking state | Same pod, runtime 60, policy D+ | place:node immediately (≈ 60 + 60 = 120 against ≈ 70: waiting doesn't pay) |
| L6 | Blocking state | Same pod, locality required | wait regardless of runtime; place:root after the 60 s blocker finishes; never tier 2 |
| L7 | Blocking state, but the 60 s blocker replaced by a 3600 s one | Same pod as L3 | wait, and the topo.lab/reason annotation names the failing stage per node (H2 live); falls back to tier 2 only when W_max is reached (shorten W_max to 120 s for this scenario via config, and record it) |

Before running, compute the expected decisions for L3–L7 with the offline code on the equivalent inventory, and put those numbers in the report next to the live ones. If the computed factors differ from the rough numbers above, trust the code and say so.

Checks per scenario:

- Decision annotation, and the time the gate was removed.
- Allocated devices and roots (claim.status.allocation).
- Container GPU_DEVICE_* / NIC env equals the allocation.
- After deleting the pod, its claim is gone.
- Repeat L3–L6 three times each. Report how many runs matched.

### P5. Re-run everything offline

All tests, selftest, reproducibility guard, rule-4 check. Then `topo.py test` once more on the live cluster (52/52 with the controller running, to show it doesn't disturb pods without the annotation).

### P6. Report: docs/10-phase5-results.md

- What was built (files, how the mutation was done: Option 1 or 2, client library used), tests passed.
- Deviations, with reasons.
- P1: cluster rebuild, 52/52, SC1–SC3.
- L1–L7: expected (computed offline) vs live, per run, with timestamps of admission, decision and gate removal.
- H2 live: example topo.lab/reason texts against the scheduler's own message for the same state.
- Limitations: mock GPUs (mechanism only, no runtime effect); out-of-cluster controller; serialised decisions; generateName handling; single namespace.
- Exact commands to reproduce, and how to tear down (`topo.py down`).

## Done when

| Step | Done when |
|---|---|
| P0 | Plans committed in docs/ |
| P1 | 52/52 PASS and SC1–SC3 as in handover §10 |
| P2 | Mutation unit tests pass; an annotated pod is gated with the claim reference and no claim object |
| P3 | Adapter tests pass; L1 and L2 pass live |
| P4 | L1–L7 pass; L3–L6 pass 3 of 3 runs each (or every mismatch is explained) |
| P5 | All offline guards green; 52/52 with the controller running |
| P6 | 10-phase5-results.md written |

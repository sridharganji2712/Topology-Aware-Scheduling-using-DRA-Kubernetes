# Strategies and pipeline: implementation and verification plan

*Plan text as given by the user on 2026-11-22 (pasted into the Claude Code session). Saved to the repository in step P0 of plan 09; tables were re-flowed into markdown from the pasted tab-separated text, the content is unchanged.*

For Claude Code, working in `~/dra-lab`. Read `docs/04-handover.md` first; this document builds on it.

| | |
|---|---|
| Project | CS754 Major Project: topology-aware DRA scheduling (NIT Karnataka) |
| Date | 2026-11-22 |
| Builds on | 04-handover.md (52/52 live, generator, 6 scorers, simulation, SC1–SC3) |
| Goal | Implement every strategy below, test each one, verify the results, and write a report |

## 0. Rules for this task

- Work inside WSL (`cd ~/dra-lab`). Before anything else, fix file modes and line endings (handover §14.2).
- Commit the untracked results first: `git add results/results-20261105-*` and commit them. Then create a branch: `git checkout -b strategies`.
- Never overwrite existing files in `results/`. New runs write new timestamped files.
- Reproducibility guard. With `--perf-model off --policy immediate`, `simulate.py` must reproduce `results/scoring-20261104-151349.md` exactly (except the timestamp line). Check this after every change to `simulate.py`.
- Stop at the first failure. Diagnose and fix before moving on. Don't loosen a test to make it pass.
- Commit once per phase, with a message naming the phase.
- The names in this document are proposals. The author of this plan has not seen the current `simulate.py`. Read the real code first and adapt the module, function and field names to it. Record every deviation in the report (§9).
- The cluster is deleted and WSL DNS was broken on 2026-11-22. Phases 0–4 are offline and need neither. Only Phase 5 needs the cluster.

## 1. The decided pipeline

```
Plain Pod/Job YAML  (+ annotations: class, gpus, nic, locality, expected-runtime)
   │
   ▼  [Phase 5] mutating webhook: adds schedulingGate + resourceClaims ref "<pod>-topo"
Task spec ──► claimgen.py ──► tier ladder   e.g. [root, node] or [partition, share, whole]
   │
   ▼  live state: ResourceSlices + allocations of existing ResourceClaims
scoring/inventory.py ──► candidate placements per tier
   │
   ▼  [Phase 1] feasibility check (H2)
explain.py ──► per tier and per node: feasible now? if not, which request / selector / constraint fails, and why
   │
   ▼  [Phase 2–3] strictness policy (H4)
strictness/<policy>.py ──► Place(tier k)  or  Wait(until t)      (re-run on: arrival, completion, timer)
   │
   ▼  scoring/frag_aware.py picks the placement inside tier k
scoring/enforce.py ──► ResourceClaim  firstAvailable [pinned picks in tier k, allowed fallback tiers]
   │                   then remove the schedulingGate
   ▼
Stock kube-scheduler v1.37 (unchanged) allocates ──► pod runs
```

Design decisions behind this flow (do not change without asking the user):

| Decision | Reason |
|---|---|
| One claim with tiers (firstAvailable), never several separate claims | Separate claims would each be allocated and hold devices, and they would race each other |
| Evaluate against live state; do not "ask DRA" | DRA has no dry-run allocation API. A claim is allocated only when a pod uses it, and then it is committed. Server dry-run checks the schema only |
| Hold pods with schedulingGates | Kubernetes has no built-in "wait for a better spot". A claim's spec is immutable, so the claim is created only once the decision is made. A pod may reference a claim name that does not exist yet |
| No scheduler modification | Enforcement goes through pinned firstAvailable alternatives (handover §6.4) |
| Task spec from pod annotations in v1 | The Job/Pod → task-spec extractor (hybrid rules + LLM) stays optional future work |

## 2. All strategies to implement

### 2.1 Strictness policies (wait or back off)

All policies share one interface:

```python
decide(job, now, inv, running, cfg) -> Place(tier) | Wait(until)
```

Shared definitions:

- q_k = placement quality of the best placement in tier k (existing `quality()`: 1.0 on one root, lower when a path crosses roots).
- factor_k = (1 - c) + c / q_k = slowdown of tier k relative to the ideal tier (performance model, §3).
- waited = now - job.arrived.
- Guards, applied in every policy:
  - required jobs only ever have tier 1. They never fall back; they only wait.
  - If waited >= W_max, take the best feasible tier (starvation cap). Default W_max = 120.

| Arm | Module | Rule | Origin / why it's included |
|---|---|---|---|
| A: immediate | strictness/immediate.py | Best tier feasible now | Today's behaviour; same as DRA firstAvailable and Kueue "preferred". Baseline |
| B(D): delay scheduling | strictness/delay.py | Tier 1 if feasible. Otherwise wait until waited >= D, then best feasible tier. Sweep D ∈ {5, 10, 20} | Zaharia et al., EuroSys 2010; Slurm `--switches=N@max-time`. Baseline |
| C: expected-wait score | strictness/expected_wait.py | Choose the tier with the best score_k - α·E[wait_k], where score_k is the frag_aware score of the tier's best placement. Sweep α ∈ {0.005, 0.01, 0.02}. If the chosen tier is not feasible now, wait | Weighted-sum alternative; included to show why an arbitrary weight is weaker than D/F |
| D: completion time (moldable) | strictness/completion.py | Choose the tier with the smallest E[wait_k] + est × factor_k. If that tier is not feasible now, wait | Cirne & Berman (moldable jobs). Full-information comparison |
| F: ski-rental threshold | strictness/skirental.py | Tier 1 if feasible. Otherwise fall back once waited >= est × (factor_2 - factor_1). Set a timer for that moment | Classic online algorithm, deterministic break-even (2-competitive). Main proposed policy: needs only the job's own runtime estimate, not other jobs' |
| E: learned / RL | — | Not implemented | No training data. State this in the report |

E[wait_k] (used by C and D): 0 if tier k is feasible now. Otherwise, replay the running jobs' estimated end times in order (release their GPUs into a copy of the inventory) until tier k becomes feasible for this job; E[wait_k] is that time minus now. Cap it at W_max.

Worked check for F (also a unit test): est = 50, c = 0.4, q_1 = 1.0, q_2 = 0.4 → factor_1 = 1.0, factor_2 = 0.6 + 1.0 = 1.6 → threshold = 50 × 0.6 = 30.

### 2.2 Placement inside a tier

frag_aware (λ = 0.5) picks the placement inside the chosen tier, for every policy. This keeps the fragmentation work and makes the policies comparable.

### 2.3 Runtime estimation (fallback chain)

Module `strictness/estimate.py`:

- New job's runtime: annotation → history median (last k = 5 runs with the same key) → class default.
- History key = (namespace, job name or image, GPU count).
- Class defaults: training 45, io_heavy 40, inference 25, generic 30 (simulator time units).
- Running job's remaining time: reported progress elapsed × (1 - p) / p if available → est - elapsed → if already past its estimate, remaining = elapsed (heavy-tail rule).
- In the simulator, est for every job (own and others) is base × lognormal(0, σ) × bias, with a seeded RNG so every arm sees the same noise per seed.

## 3. Performance model (new in the simulator)

Today the job duration does not depend on placement, so waiting can never pay off. Add:

actual_runtime = base × ((1 - c) + c / q)

| Parameter | Value |
|---|---|
| c by class | training 0.4, io_heavy 0.3, inference 0.1, generic 0.0 |
| Cost table change | GPU–NIC cross_root → 0.65 × same_root (Red Hat, 2026-10-28: aligned 194.6 Gbit/s vs same-NUMA different-root 127.1 Gbit/s on A100 + ConnectX-6). Keep GPU–GPU values as they are, and keep the "illustrative" caveat |
| Flag | `--perf-model {on,off}`. off must reproduce the old report exactly (rule 4) |

Put the cost-table change behind the perf model too (or a separate `--cost-table` flag), so off stays identical to the old run.

Job fields to add: base, c, est, tiers, arrived. Map simulator job types to classes: multi-GPU jobs without a NIC → training; jobs with a NIC → io_heavy; 1-GPU jobs → generic (or inference if the simulator models partitions). Record the mapping you use.

## 4. Simulator changes

- Timer events. Add a timer event type so B, C, D and F wake up at their deadlines (and at re-evaluation points).
- Decision loop. On every event (arrival, completion, timer), scan the queue in FIFO order with backfill, as today. For each job call `policy.decide(...)`. On Place(tier), frag_aware picks the placement; on Wait(until), schedule a timer at until.
- CLI flags: `--policy {immediate,delay,expected_wait,completion,skirental,all}`, `--delay D`, `--alpha α`, `--wmax`, `--sigma σ`, `--bias b`, `--perf-model {on,off}`, plus the existing `--seeds`, `--tasks`.
- Output: `results/strictness-<time>.md` and `.json`, same style as the existing scoring report.

## 5. Feasibility check (H2): explain.py

Input: a claim YAML plus an inventory (live ResourceSlices + allocations, or topology.yaml offline, through scoring/inventory.py).

Narrow the candidate set step by step, per node, and report the first stage that empties it:

1. DeviceClass exists
2. DeviceClass CEL
3. Request selectors (CEL)
4. Count / allocationMode: All
5. Consumable capacity left
6. Device taints (without matching tolerations)
7. matchAttribute constraints
8. Each firstAvailable alternative, separately

CEL: write a small evaluator covering only the patterns the lab emits: `device.driver ==`, `device.driver in [...]`, `device.attributes[...].<attr> ==`, `device.capacity[...].memory.compareTo(quantity(...))`, `... .uuid in [...]`, joined with `&&` / `||` and parentheses. For an unsupported expression, report "unsupported expression" instead of guessing.

Output: for each node: {request, stage, reason}. Add a CLI command `topo.py explain <claim.yaml> [--offline]` and a JSON output.

Golden tests (offline, empty cluster unless a hold is stated). Expected reasons follow from topology.yaml; check them against the real file:

| Case | Expected reason (essence) |
|---|---|
| C1: 9 GPUs | count: every node has fewer than 9 matching devices (n1 has 8) |
| C2: model == "H100" | selector matches 0 devices on every node |
| C3: class topo-missing | DeviceClass does not exist |
| C4: GPU on :10 + NIC, same root | n3: selector matches gpu-1 (:10), but constraint pcieRoot with nic fails (no NIC on :10); other nodes: selector matches 0 |
| C5: All on n2, 1 GPU held | All: 1 of 4 matching devices already allocated |
| S5d: 5 GPUs + NIC, same root | constraint: largest same-root group with a NIC is 4 (n1 :00, n2 :00), less than 5 |
| F2: holds on n1 :00 and n2 :00 | constraint: no root with a NIC has enough free GPUs left |
| G2: as S5d via the generator | same as S5d |
| G11: memory ≥ 100Gi | selector matches 0 devices (all GPUs are 80Gi) |
| S3c: 9th partition claim | no free partition device left on n4 (8 allocated) |
| S3e: 2nd 48Gi share | capacity: 32Gi memory left on n5 gpu-0, less than 48Gi requested |
| B8b: 2nd 60G ingress | capacity: 40G ingress left on the NIC, less than 60G requested |

Positive control: every scenario that the live run allocated must come back feasible from explain.py, on at least the node it was placed on in `results/results-20261105-025110.md`.

## 6. Phases

| Phase | Work | Done when |
|---|---|---|
| 0. Baseline | Fix modes and line endings; commit untracked results; branch; run `python3 topo.py selftest` and `python3 simulate.py` | selftest ends "selftest: all good"; the new scoring report is identical to scoring-20261104-151349.md except the timestamp |
| 1. Feasibility check | explain.py, CEL subset, `topo.py explain`, tests | All §5 golden tests and the positive control pass |
| 2. Perf model + policies | §3, §4, all five policies in strictness/, unit tests | Unit tests (§7.1) pass; `--perf-model off --policy immediate` still reproduces the old report |
| 3. Estimation | strictness/estimate.py (§2.3), noise injection, unit tests | Unit tests pass; with σ = 0 and bias = 1, est == base for every job |
| 4. Experiments | E1–E5 (§8) | Reports written in results/; the sanity checks in §7.2 hold |
| 5. Live controller (optional, needs the cluster) | Webhook + gate + claim creation, reusing claimgen.py, inventory.py, explain.py, enforce.py, strictness/ | See §7.3 |

## 7. Verification

### 7.1 Unit tests (tests/, run with `python3 -m pytest -q`)

- Performance model: c = 0 → factor 1 for any q; q = 1 → factor 1 for any c; c = 0.4, q = 0.4 → 1.6.
- F threshold: the worked check in §2.1 gives 30.
- A: never returns Wait when some tier is feasible.
- B: waits while waited < D and tier 1 is infeasible; places at waited >= D.
- D: with tier 1 freeing at now + 10, est = 50, factor_2 = 1.6: waiting costs 10 + 50 = 60 vs falling back 0 + 80 = 80 → Wait. With tier 1 freeing at now + 40: 90 vs 80 → Place(tier 2).
- F: with est small enough that the threshold is 0, it falls back immediately.
- Guards: a required job never gets Place(tier 2); any policy places once waited >= W_max.
- E[wait]: on a hand-built inventory with known running jobs, the replay gives the expected time.
- Estimation chain: each fallback level is used when the previous one is missing.
- Determinism: the same seed gives the same report twice.

### 7.2 Sanity checks on experiment results

- With c = 0 for all jobs (E3), F and D should behave like A (waiting never pays), up to noise.
- With σ = 0, D should be at least as good as A on mean JCT at medium load. If not, investigate before reporting.
- The paired difference of A against itself is exactly 0.
- No required job is ever placed on a fallback tier, in any arm.
- Every policy respects W_max: max wait of preferred jobs ≤ W_max plus one event gap.

### 7.3 Live checks (Phase 5 only)

- `python3 topo.py up`, then `python3 topo.py test` → 52/52 PASS again.
- Re-run SC1–SC3 → same outcomes as handover §10.
- A new scenario per policy: hold GPUs so tier 1 is busy, release them after T, and check that the pod stays gated and then lands on tier 1 (F with a long job) or falls back at once (A).
- Check that a gated pod's claim does not exist until the decision, and that the gate is removed afterwards.

## 8. Experiments

All runs: 50 seeds, 60 tasks; medium (mean gap 7) and high (mean gap 4) load; paired difference vs A with 95% CI (1.96·sd/√n), * where the CI excludes 0.

| ID | What | Settings |
|---|---|---|
| E1 | Compare all policies | A, B(5/10/20), C(α sweep), D, F; σ = 0, bias = 1 |
| E2 | Estimation noise | D and F (A and B as reference); σ ∈ {0, 0.5, 1.0} × bias ∈ {1, 2, 5} |
| E3 | Sensitivity to communication fraction | scale all c by {0, 0.5, 1, 1.5} |
| E4 | W_max sensitivity | W_max ∈ {60, 120, 240} for D and F |
| E5 | Regression | `--perf-model off --policy immediate` equals the old report |

Metrics:

- Primary: mean and p95 JCT (wait + actual runtime); mean slowdown (JCT / base).
- New counters: % of jobs placed on tier 1; number of fallbacks; mean wait of jobs that fell back; number of timer wake-ups.
- Kept: mean / p95 / strict wait; % multi-GPU on one root; % GPU+NIC on one root; mean quality; free capacity; strict violations.

Hypothesis H4: a wait-aware policy (F or D) lowers mean JCT compared with immediate fallback (A) for communication-heavy jobs, and F stays robust when runtime estimates are noisy.

## 9. Report to write: docs/06-strategies-results.md

- What was built: files, CLI commands, tests (counts passed).
- Every deviation from this plan, and why.
- Phase 0 reproducibility result.
- Feasibility check: table of golden cases with the produced reason; positive-control result.
- E1–E5 tables (absolute values and paired differences), plus a short interpretation per experiment.
- Verdict on H2 and H4: supported / partly / not supported, with the numbers.
- Limitations: mock GPUs; illustrative GPU–GPU cost values; the performance model is assumed, not measured; the simulator's random node choice for default DRA (handover §14.2).
- Exact commands to reproduce every table.

## 10. Out of scope for this task

- The driver patch (NVLink, NUMA, model and memory tiers).
- The LLM-based workload extractor.
- Group B batch 2 scenarios.
- Measuring a real cost table (needs real multi-GPU hardware).
- Multi-pod (gang) jobs: they need DRAWorkloadResourceClaims, which is OFF on the lab cluster.

## 11. References used for the strategies

- Zaharia et al., "Delay Scheduling", EuroSys 2010 (policy B)
- Slurm `sbatch --switches=<count>[@max-time]` (policy B, production precedent)
- Cirne & Berman, moldable job scheduling (policy D)
- Ski-rental / online break-even (policy F)
- Tsafrir, Etsion, Feitelson, system-generated runtime predictions for backfilling, IEEE TPDS 2007 (estimation)
- Kueue Topology-Aware Scheduling: podset-required-topology (wait) vs podset-preferred-topology (immediate fallback)
- Red Hat Developer, "How DRA can improve performance of distributed LLM inference workloads with RDMA and SR-IOV", 2026-10-28 (GPU–NIC cost ratio)
- Santos et al., "Sakkara", IEEE TNSM 2026 (related work: inter-node topology, soft constraints relax immediately)
- Weng et al., Fragmentation Gradient Descent, USENIX ATC 2023 (frag_aware)

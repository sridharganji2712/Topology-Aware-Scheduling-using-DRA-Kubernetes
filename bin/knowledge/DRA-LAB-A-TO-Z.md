# DRA Topology Lab: A to Z

**Topology-Aware Pod Scheduling in Kubernetes via DRA ResourceClaim Generation and Scoring**
CS754 Major Project · Ganji Sridhar Babu (252CS012), M.Tech CSE, NIT Karnataka, Surathkal · Guide: Prof. Annappa B

*Written for: anyone who needs the whole project in one place: you (the author), your guide, an examiner, or a future assistant session picking up the work. It goes from the idea, through every decision and phase, to the technical design, the functional behaviour, the results and the open work. Every number is taken from a results file or document in this repository; section 22 maps each claim to its evidence. Snapshot date: 2026-11-24.*

---

## Contents

1. [The project in one page](#1-the-project-in-one-page)
2. [Background: Kubernetes, device plugins and DRA](#2-background-kubernetes-device-plugins-and-dra)
3. [The original proposal, and how it changed](#3-the-original-proposal-and-how-it-changed)
4. [Timeline: how the project took shape](#4-timeline-how-the-project-took-shape)
5. [Decision log](#5-decision-log)
6. [Architecture](#6-architecture)
7. [The virtual lab (technical)](#7-the-virtual-lab-technical)
8. [How the lab works (functional)](#8-how-the-lab-works-functional)
9. [DRA capability study and results](#9-dra-capability-study-and-results)
10. [Claim generator (Gap 1)](#10-claim-generator-gap-1)
11. [Feasibility check, `explain.py` (H2)](#11-feasibility-check-explainpy-h2)
12. [Placement scoring and enforcement (Gap 2, H3)](#12-placement-scoring-and-enforcement-gap-2-h3)
13. [Strictness policies: wait or fall back (H4)](#13-strictness-policies-wait-or-fall-back-h4)
14. [Statistics and follow-ups (FU1–FU7)](#14-statistics-and-follow-ups-fu1fu7)
15. [Testing and verification](#15-testing-and-verification)
16. [Hypotheses: final verdicts](#16-hypotheses-final-verdicts)
17. [Verified technical facts](#17-verified-technical-facts)
18. [Limitations and threats to validity](#18-limitations-and-threats-to-validity)
19. [Open work and the road ahead](#19-open-work-and-the-road-ahead)
20. [How to run and reproduce everything](#20-how-to-run-and-reproduce-everything)
21. [Lessons learned and gotchas](#21-lessons-learned-and-gotchas)
22. [Repository map, knowledge folder and evidence index](#22-repository-map-knowledge-folder-and-evidence-index)
23. [References](#23-references)
24. [Glossary](#24-glossary)

---

## 1. The project in one page

**Problem.** Kubernetes schedules pods onto nodes. Machine-learning jobs need GPUs, and *where* those GPUs sit matters:
- Two GPUs under the same PCIe root talk faster than two on different roots.
- A GPU and a network card on the same root move data faster than ones that cross the CPU interconnect.
- A small inference job wastes most of a whole 80 GB GPU.

Kubernetes' new **Dynamic Resource Allocation (DRA)** lets drivers publish each device's attributes (memory, model, PCIe root). Jobs then ask for devices through a **ResourceClaim**. Two gaps remain:

| Gap | Statement | This project's answer |
|---|---|---|
| **Gap 1** | Nothing turns a workload's needs into the *right* ResourceClaim (selectors, constraints, fallbacks) | **Claim generator** (`claimgen.py`): task spec → topology-aware claim with a fallback ladder |
| **Gap 2** | DRA does not rank possible placements by topology quality. On each node it takes the *first* device set that fits | **Scorer + enforcement** (`scoring/`): enumerate placements from the cluster's ResourceSlices, rank them, and make the stock scheduler use the winner by pinning those exact GPUs as the first `firstAvailable` alternative |

Two further contributions grew out of the work:
- **Feasibility check** (`explain.py`): when a claim cannot be satisfied, it says *why* (which node, request, stage and numbers). The scheduler only says "cannot allocate all claims".
- **Strictness policies** (`strictness/`): if the best topology is busy, should a job **wait** for it or **fall back** now? Seven policies, ranging from delay scheduling and expected completion time to ski-rental, were compared in a performance-aware simulator.

**How it was evaluated.**
- A **virtual multi-GPU cluster** on a laptop: kind (Kubernetes in Docker), Kubernetes v1.37, and the **real, unmodified upstream DRA driver** `kubernetes-sigs/dra-example-driver`, which publishes mock GPUs and NICs with PCIe-root topology.
- **52 live scenarios** test every DRA claim shape and the project's tools. Then a **seeded discrete-event simulator** runs thousands of jobs per experiment, analysed with paired 95% CIs and Holm correction.

**Headline results.**

| # | Result | Evidence |
|---|---|---|
| 1 | 52/52 live scenarios pass: DRA claim shapes, negative cases, advanced features, generator golden tests, scorer demo | `results/results-20261105-025110.md` |
| 2 | **H1:** generator claims put multi-GPU jobs on one PCIe root **64.3%** of the time vs **26.6%** for a plain claim, with 0 broken strict jobs (plain: ~8.4 per run) | `results/scoring-20261104-151349.md` |
| 3 | **H3:** the fragmentation-aware scorer beats default DRA at medium load: mean wait −13%, strict-job wait −23%, free capacity +29%, all significant. Greedy topology alone *hurts* (p95 wait +63) | same |
| 4 | **Live enforcement:** the unmodified kube-scheduler allocated **exactly** the scorer's pinned GPUs. In the demo state default DRA blocked the next strict job in 7/7 runs; the scorer kept it runnable | `results/results-20261104-152219.md`, `repeats.log` |
| 5 | **H2:** `explain.py` explains 15/15 Pending claims with node, request, stage and numbers; the scheduler was specific for 1/15. Positive control 63/63, negative 15/15 | `docs/06`, `docs/08` |
| 6 | **H4:** waiting pays only when communication matters. D (expected completion) −3.15 ± 1.66 mean JCT at high load (Holm p = 0.0002); D+ (queue-aware) is the only policy with a Holm-significant gain for two-tier jobs at default settings (−4.55 ± 2.44, −7.9%) | `results/strictness-20261122-144220.md`, `docs/08` |

**What is not done yet:**
- **Phase 5:** a live controller with scheduling gates.
- **The Job/Pod YAML extractor:** designed, not built.
- **The driver patch:** NVLink, NUMA and model attributes, needed for slide scenarios 1 and 4.
- **A real-GPU cost table.** GPUs are mocks, so no speedup is claimed anywhere.

---

## 2. Background: Kubernetes, device plugins and DRA

### 2.1 Scheduling in one paragraph
A Kubernetes cluster has a control plane (API server, scheduler, controllers) and worker nodes, each running a **kubelet**. A pod is submitted to the API server. The **kube-scheduler** filters nodes that can run it, scores them, and binds the pod to one. The kubelet then starts the containers.

### 2.2 The old way: device plugins
A device plugin advertises only a **count**, e.g. `nvidia.com/gpu: 8`. The scheduler sees a number: no model, no memory, no topology. It cannot tell two GPUs on one PCIe root from two GPUs on different roots.

### 2.3 The new way: Dynamic Resource Allocation (DRA, GA in v1.34+, used here at v1.37)

| Object | Who writes it | What it is |
|---|---|---|
| **ResourceSlice** | The driver (per node) | The node's devices with **attributes** (e.g. `index`, `uuid`, `model`, `resource.kubernetes.io/pcieRoot`) and **capacity** (e.g. `memory: 80Gi`, `compute: 100`) |
| **DeviceClass** | Cluster admin | A named kind of device, defined by a CEL selector (e.g. "every device of drivers gpu-n1, gpu-n2, gpu-n3") |
| **ResourceClaim** | The user (or our generator) | "I need devices": one or more **requests** (class, count, CEL selectors, capacity), **constraints** (e.g. `matchAttribute`: all devices share one attribute value), optional **config** for the driver |
| **ResourceClaimTemplate** | The user | A template that creates one claim per pod |
| **DeviceTaintRule** | Admin | Marks devices unhealthy (NoSchedule / NoExecute), like node taints |

Key claim features used in this project:
- **CEL selectors:** e.g. `device.capacity["drv"].memory.compareTo(quantity("16Gi")) >= 0`.
- **`matchAttribute`:** e.g. all GPUs and the NIC share one `pcieRoot`. This is how topology is expressed.
- **`allocationMode: All`:** every matching device on the node.
- **`firstAvailable`:** an ordered list of up to 8 alternatives. The scheduler takes the first one that fits and records it as `request/alternative`, e.g. `gpus/root`.
- **Partitionable devices** (KEP-4815): a GPU published as slices sharing counters.
- **Consumable capacity** (KEP-5075): several claims share one device by memory/compute or bandwidth.
- **Admin access:** a monitoring claim may use devices already in use (namespace label required).
- **CDI:** after allocation, the kubelet calls the driver (`NodePrepareResources`). The driver writes a **CDI spec**, and the container runtime injects the device into the container. In this lab that means environment variables like `GPU_DEVICE_0=gpu-0`.

### 2.4 Why topology matters, and what DRA does about it
`resource.kubernetes.io/pcieRoot` is a **standard** attribute name, so a GPU from one driver and a NIC from another can be compared with `matchAttribute`.

But the allocator is **first-fit with backtracking**: it tries devices in published order and returns the **first** combination that satisfies the claim. It never compares alternatives. Upstream device scoring is an open enhancement (KEP issue #4970). The only built-in DRA scoring prefers nodes that satisfy an earlier `firstAvailable` alternative: `score += 8 − position` in `computeScore`, `dynamicresources.go` at v1.37.0.

---

## 3. The original proposal, and how it changed

The proposal (`proposal/252CS012_MAJOR.pdf`) had these parts:

**Literature survey:** EdgeOptimizer, RDMA load-balanced scheduling, HTAS, DACS, the Kubernetes edge scheduler, KCSS, KDDQN. All of them work on node-level or numeric metrics; none uses DRA's structured device topology.

**Gaps:**
1. Nothing translates a task into the right claim.
2. DRA does not rank feasible allocations.
3. Existing schedulers ignore device topology.
4. Little work combines claim generation and scoring on DRA.

**Workflow:** Task → Claim Generator → DRA → "returns suitable positions" → Scoring/Ranking module.

**Scenarios of benefit:**
1. Multi-GPU training over NVLink.
2. IO-heavy task, GPU on the same PCIe root as its data.
3. Small inference job on a right-sized GPU slice.
4. Mixed-generation cluster with minimum-capability claims.
5. Distributed job needing a GPU plus a nearby NIC.

**Implementation plan:**
1. Cluster availability.
2. Build the generator.
3. Build the scoring module.
4. Simulator evaluation with NVIDIA Mokka.
5. Real-hardware evaluation.

**What changed, and why:**

| Proposal | What the work found | Change |
|---|---|---|
| DRA "returns suitable positions" for an external scorer | DRA returns **one** allocation, the first fit. There is no candidate list, and no dry-run allocation API | The scorer enumerates candidates itself from the ResourceSlices and **enforces** its pick through the claim (uuid-pinned `firstAvailable` alternatives) |
| Simulate with NVIDIA Mokka | Replaced, at the user's request, by a kind cluster running the real upstream DRA driver | Real DRA code path end to end, mock devices |
| Scenarios 1–5 | Only `pcieRoot` is published by the unpatched driver | Scenarios 2, 3, 5 tested; 1 (NVLink) and 4 (mixed generation) parked until a driver patch |
| A generator plus a scorer | The scheduler gives no reason for a rejection; the "wait or fall back" choice decides much of the benefit | Two contributions added: the feasibility check (H2) and the strictness policies (H4) |
| The task as a description | The user decided that tasks arrive as Kubernetes Job/Pod YAML | An extractor (rules + LLM) was designed; v1 of the pipeline reads pod annotations |

---

## 4. Timeline: how the project took shape

| Date | Phase | What happened | Commits |
|---|---|---|---|
| ≤ 2026-11-03 | Inherited lab | A first lab (`topo.py`, `topology.yaml`, `scenarios.yaml`, `bootstrap.sh`, `CLAUDE.md`) existed, with edits by GitHub Copilot: fragmentation scenarios F1/F2. Cluster built: 31 devices, 10/10 initial scenarios | — |
| 2026-11-03 | Review + reset | Copilot's claims were audited against the result files. Found: the first F1/F2 run had failed; F1 was later pinned to n1; code changed after the last run. From here on Claude is the only agent. `git init`; CLAUDE.md facts fixed (8 driver pods, not 10) | `810bd55`, `92df951` |
| 2026-11-03 | Phase 1 / group A | Coverage map from upstream `demo/examples` and live feature gates; design agreed (default-on gates first, one Python scenario kind per feature). A1–A10 core claim shapes: 10/10 | `61b5c8f` |
| 2026-11-04 | Phase 1 / group C | Negative cases C1–C5, requiring `PodScheduled=Unschedulable`. Finding: the scheduler names no reason (motivates H2) | `d4c988a` |
| 2026-11-04 | Phase 1 / group B, batch 1 | `firstAvailable`, admin access, device taints, NIC bandwidth: 10/10 (B3c fixed by timing from the server's `timeAdded`) | `4c11ca7` |
| 2026-11-04 | Re-scoping | Proposal PDF read; Mokka dropped; the "DRA returns positions" correction; build order agreed (generator → scorer → harness → driver patch); batch 2 skipped | — |
| 2026-11-04 | Generator | Design reviewed (explicit class, count never shrinks, drop unenforceable steps, `firstAvailable` ladder); `claimgen.py`; golden tests G1–G11: 11/11; regression 37/37 | `1935ac1` |
| 2026-11-04 | Design discussions | Tasks arrive as Job/Pod YAML → hybrid rules + LLM extractor (designed). A pasted architecture critiqued: keep Python, no Go/CRD rewrite, "inferred → soft only". Verified: CEL cannot read `device.name`; uuid pinning works; at most 8 alternatives; `computeScore` source read. A pasted "strictness" reframing critiqued: Tiresias/Dally precedents, Score plugins rank nodes not devices | — |
| 2026-11-04 | Scoring + docs | Six scorers, `enforce.py`, `simulate.py` (50 seeds, paired CIs), live demo SC1–SC3, F1u, env check in F1/F2; manual guide (dry-run verified), scoring report, slide raw data; full regression **52/52** | `88c7192` |
| 2026-11-05 | Evidence | Full regression 52/52 again; SC1–SC3 re-run | `278abb8` |
| 2026-11-22 | Handover | `docs/04-handover.md` (complete technical handover); cluster deleted; WSL DNS problem noted | `a679435` |
| 2026-11-22 | Strategies, Phases 0–4 (branch `strategies`) | Plan 05. Phase 0 baseline (simulation reproduces exactly). Phase 1 `explain.py` (H2). Phase 2 performance model + policies A/B/C/D/F + timer events. Phase 3 runtime estimation chain. Phase 4 experiments E1–E5 → `docs/06` | `74e4b74`, `999ae58`, `25eb474`, `f008f7b`, `35b6188` |
| 2026-11-22 | Follow-ups FU1–FU7 | Plan 07: text fixes; subgroup analysis; Holm correction; model-consistency test (4,500 verdicts, 0 disagreements); new policies D+ and F_r; full re-run → `docs/08` (134 tests) | `088327d` … `6109f13` |
| 2026-11-22 | P0 | Plans 05, 07, 09 committed to `docs/` | `4e7d7df` |
| 2026-11-24 | Knowledge snapshot | This folder and document | (not committed) |
| next | Phase 5 | Live controller: MutatingAdmissionPolicy/webhook adds a scheduling gate; a controller runs generator → explain → D+ → scorer → creates the claim → removes the gate (plan `docs/09`) | — |

Branches: `main` (up to `278abb8`) and `strategies` (current, `4e7d7df`).

---

## 5. Decision log

Each row: the decision, the alternatives considered, and why this one was chosen.

### 5.1 Lab and method
| # | Decision | Alternatives | Why |
|---|---|---|---|
| L1 | Test **upstream DRA** with the **real** `dra-example-driver` on **kind** | NVIDIA Mokka simulator; KWOK fake nodes; NVIDIA's DRA driver | Exercises the real code path (ResourceSlice → scheduler → kubelet → driver prepare → CDI) on a 16 GB laptop with no GPUs |
| L2 | **Two Helm releases per node** (GPU profile, NIC profile), each with its **own driver name** (`gpu-n1.example.com` …), pinned by label `lab-node=<n>` | One driver for the cluster | Upstream chart settings apply per release, so every node can have its own topology without patching the driver |
| L3 | **No driver patch** for now; topology = `resource.kubernetes.io/pcieRoot` only | Patch now for NVLink/NUMA/model | Keep the lab on unmodified upstream; the patch comes after the core contributions (user decision 2026-11-04) |
| L4 | `topology.yaml` is the only file the user edits; **expected results are computed from it** in code | Hand-written expectations | Changing the topology keeps every test meaningful |
| L5 | A PASS requires allocation as expected **and** pod Running **and** the container's `GPU_DEVICE_*`/NIC env equal to the allocation | Allocation only | Proves the driver actually prepared exactly those devices |
| L6 | Negative cases must reach `PodScheduled=False, reason=Unschedulable` | A timeout | Proves the scheduler decided, not that we stopped waiting early |
| L7 | Default-on feature gates only (groups A, B, C); alpha features (group D) deferred | Rebuild with alpha gates | Stability; alpha features not needed for the thesis |
| L8 | One Python scenario kind per feature (`alloc_all`, `negative`, `taint`, …) | Generic YAML + expect blocks | User's choice |
| L9 | Group B batch 2 (extended resource, device status, health, binding conditions) **skipped** | Finish it first | Not needed for the thesis claims (user decision) |
| L10 | Git from day one, one commit per phase; results never overwritten | — | Traceability for the thesis |

### 5.2 Claim generator
| # | Decision | Alternatives | Why |
|---|---|---|---|
| G1 | A **rule-based compiler** with three inspectable steps (profile table → capability discovery → emit) | ML / LLM generating YAML | Deterministic, reproducible, explainable. An LLM may never write claim YAML (it could invent attributes or invalid CEL) |
| G2 | **Explicit `class`** in the task spec | Infer the class from free text | The knowledge base stays visible; inference is the extractor's job |
| G3 | **The GPU count never changes**; fallbacks relax topology only | Shrink the count (e.g. 5 → 2, as in B1c) | Changing a training job's size changes its behaviour: the user's decision, not ours |
| G4 | Ladder steps whose attribute no driver publishes are **dropped with a reason** | Fail, or assume | The same task spec automatically uses NVLink once the patch publishes it |
| G5 | `preferred` → `firstAvailable` ladder; `required` → best enforceable step only | Separate claims per tier | One claim, scheduler-native fallback; separate claims would each hold devices and race |
| G6 | NVLink attribute reserved as **one shared domain**, `topology.lab.example.com/nvlinkDomain` | Per-driver names | `matchAttribute` needs an identical qualified name on every device |
| G7 | Inferred needs give **soft** preferences only; `required` only from explicit evidence | Hard constraints from inference | Don't invent hard topology requirements from, say, GPU count alone |
| G8 | Keep **Python**; no Go/Kubebuilder CRD rewrite; a thin integration layer later | Full CRD controller now | The research value is in translation and ranking, not plumbing |

### 5.3 Task input (extractor)
| # | Decision | Why |
|---|---|---|
| X1 | Tasks are submitted as **Kubernetes Job/Pod YAML**; the system must extract characteristics itself (user correction, 2026-11-04) | Realistic input |
| X2 | Extractor = **hybrid: rules for strong signals + LLM for gaps**, under a JSON schema, validated, with per-field provenance; no trained ML/DL classifier | No labelled public dataset of task specs exists (the Alibaba GPU 2020 trace tags the workload on only ~9% of instances); runtime profiling is impossible on mock GPUs |
| X3 | v1 of the live pipeline reads **pod annotations** (`topo.lab/class`, `gpus`, `nic`, `locality`, `runtime`); the extractor stays future work (plan 05 §1) | Keeps Phase 5 achievable |

### 5.4 Scoring and enforcement
| # | Decision | Why |
|---|---|---|
| S1 | The scorer **enumerates placements itself** from the ResourceSlices plus current allocations | DRA exposes no candidate list or dry-run allocation |
| S2 | **Enforce through the claim:** `firstAvailable [pick1..pick3 pinned by uuid, then the generator ladder]` | Works with the stock scheduler. CEL cannot see `device.name`, but can match the published `uuid`; the scheduler adds `8 − position`, so the node holding pick1 is preferred |
| S3 | The external scorer over a Score plugin | A Score plugin ranks **nodes**; inside a node DRA still takes the first fit. Forking DRA's allocator is heavy |
| S4 | **`frag_aware` = quality − λ·fragmentation penalty** (λ = 0.5) | Greedy topology breaks intact groups needed by later jobs (measured: `topology_first` p95 +63) |
| S5 | **Cost table illustrative**; only the order NVLink > same root > cross root matters | No real GPUs |
| S6 | Evaluate in a **seeded simulator**, check the mechanism **live**; statistics are **paired** per seed with a 95% CI | Fast, reproducible, fair comparisons |

### 5.5 Strictness (H4) and Phase 5
| # | Decision | Why |
|---|---|---|
| P1 | One claim with tiers, never several claims | Separate claims hold devices and race |
| P2 | Decide on **live state**, never "ask DRA" | No dry-run allocation API; server dry-run checks only the schema |
| P3 | Hold pods with **schedulingGates**; create the claim only after the decision | Kubernetes has no "wait for a better spot"; a claim's spec is immutable; a pod may reference a claim that does not exist yet |
| P4 | A **performance model** in the simulator: actual = base × ((1 − c) + c/q) | Without it, waiting can never pay off |
| P5 | Policies A, B, C, D, F (later D+, F_r); E (RL) not implemented | Cover baselines, the weighted sum, full information and online break-even; RL has no training data |
| P6 | **D is the headline policy**, D+ its improved version; F/F_r are the low-information variants | Results after Holm correction (section 16) |
| P7 | Guards: required jobs only ever tier 1; W_max starvation cap | Hard requirements and liveness |
| P8 | Legacy reproducibility guard after every simulator change; "rule 4": existing arms never change | Earlier evidence stays valid |
| P9 | Phase 5: D+ only live (A as control), out-of-cluster controller, MutatingAdmissionPolicy preferred over a webhook | Scope fits a laptop; the other policies are compared offline already |

---

## 6. Architecture

### 6.1 The full pipeline (target design; parts marked *planned* are not built)

```
 Plain Pod/Job YAML (+ annotations: class, gpus, nic, locality, runtime)
    │
    ▼ [planned, Phase 5] admission mutation: schedulingGate "topo.lab/placement" + resourceClaims ref "<pod>-topo"
 task spec ──► claimgen.py ──────────────► tier ladder, e.g. [root, node] or [partition, share, whole]
    │                                          (capability discovery from live DeviceClasses + ResourceSlices)
    ▼
 live state: ResourceSlices + status.allocation of every ResourceClaim
    │
    ├──► explain.py ─────────────────────► per tier, per node: feasible now? if not: request, stage, reason   (H2)
    ├──► strictness/<policy>.py ─────────► Place(tier k)  or  Wait(until t)                                  (H4)
    ├──► scoring/frag_aware.py ──────────► best placement inside tier k                                      (H3)
    ▼
 scoring/enforce.py ─► ResourceClaim: firstAvailable [pick1, pick2, pick3 (uuid-pinned), generator ladder]
    │  [planned] create claim <pod>-topo (ownerReference → pod), remove the gate
    ▼
 ┌─────────────── stock Kubernetes v1.37, UNMODIFIED ───────────────┐
 │ kube-scheduler, DynamicResources plugin: CEL filter → first-fit     │
 │   backtracking allocator → prefers nodes satisfying an earlier      │
 │   alternative (score 8 − i) → writes claim.status.allocation        │
 │ kubelet → NodePrepareResources (gRPC) → dra-example-driver plugin   │
 │   → CDI spec → containerd injects GPU_DEVICE_* / NET_DEVICE_* env   │
 └──────────────────────────────────────────────────────────────────┘
```

**What exists today:**
- The generator, scorer, enforcement and explain run as CLI commands (`topo.py gen | score | explain`) against the live cluster or offline.
- The strictness policies run in the simulator.
- Phase 5 would wire them into a live controller.

### 6.2 Component map

| Component | File(s) | Role | Gap / hypothesis |
|---|---|---|---|
| Lab driver | `topo.py` | Cluster lifecycle, Helm values, DeviceClasses, 52 live scenarios, CLI | Infrastructure |
| Topology input | `topology.yaml` | Nodes, GPUs, PCIe roots, NICs, partitions, sharing | — |
| Scenario input | `scenarios.yaml` | 52 scenario definitions (kinds + parameters) | — |
| Claim generator | `claimgen.py` | Task spec → claim | Gap 1, H1 |
| Feasibility check | `explain.py` | Claim + state → per-node, per-stage reasons | H2 |
| Scoring model | `scoring/inventory.py`, `cost_table.yaml` | Inventory, candidate placements, quality, fragmentation | Gap 2 |
| Scorers | `scoring/{plain_first_fit,dra_default,random_fit,topology_first,best_fit,frag_aware}.py` | Rank placements | H3 |
| Enforcement | `scoring/enforce.py` | Pinned `firstAvailable` claim | Gap 2 |
| Strictness | `strictness/*.py` | Wait-or-fall-back policies, runtime estimation | H4 |
| Simulator | `simulate.py` | Discrete-event comparison (scorers, policies, experiments E1–E5, statistics) | H1, H3, H4 |
| Tests | `tests/*.py` | 134 unit/regression tests | — |
| Manual material | `manual/*.yaml`, `manual/mkpod.sh`, `docs/01` | Hand-run claims for screenshots | — |

### 6.3 The upstream driver: what it does and where topology comes from

`kubernetes-sigs/dra-example-driver` at commit `ffdb2a3` (2026-11-02), **unmodified** (`git status` clean). It is built locally by `bootstrap.sh` into `local/dra-example-driver:lab`.

| Binary | Deployed as | Role |
|---|---|---|
| `dra-example-kubeletplugin` | DaemonSet (privileged) | Publishes ResourceSlices; on `NodePrepareResources`, applies the claim's config, writes a CDI spec, keeps a checkpoint; health reporting (disabled in the lab) |
| `dra-example-controller` | Deployment (optional) | Binding-conditions plugin (not used) |
| `dra-example-webhook` | Deployment (optional) | Validates opaque configs (not used) |

**Profiles:**
- `gpu`: `gpu-N`, 80Gi, compute 100, model `LATEST-GPU-MODEL`; optional partitions and multiple allocations.
- `net`: `nic-N`, 100G ingress/egress, `vfs`, shareable.
- `cpu`: NUMA nodes; not used.

**Topology path:** Helm `pcieRoots: "pci0000:00,pci0000:80"` → env `PCIE_ROOTS` → flag `--pcie-roots` → `helpers.TopologyAttributesForDeviceIndex(index, roots)` assigns `roots[index % len(roots)]` round-robin as `resource.kubernetes.io/pcieRoot`. Partitions and `-full` devices inherit their parent GPU's root.

**Env injection** (`gpu.go`, `applyGpuConfig`): `GPU_DEVICE_<id>=gpu-<id>`, plus `_SHARING_STRATEGY`, `_TIMESLICE_INTERVAL`, `_PARTITION_COUNT`, `_MEMORY`, `_COMPUTE` when relevant. The CDI handler (`cdi.go`) adds `<CLASS>_DEVICE_<NAME>_RESOURCE_CLAIM=<uid>` and `DRA_ADMIN_ACCESS=true|false`. NICs add `NET_DEVICE_<n>_INGRESS_RATE/EGRESS_RATE` when bandwidth is consumed.

The relevant upstream code (pcieRoot assignment, env injection, chart options) is reproduced in `knowledge/setup.md` §5.

---

## 7. The virtual lab (technical)

### 7.1 Environment
- Windows 11 laptop, 16 GB RAM.
- WSL2 Ubuntu (user `sridhar`), `.wslconfig` 10 GB / 8 CPUs / 4 GB swap.
- Docker Desktop with WSL integration.

**Tools** (pinned by `bootstrap.sh`):

| Tool | Version |
|---|---|
| kind | v0.33.0 |
| kubectl | v1.37.0 |
| helm | v3.18.6 |
| Node image | `kindest/node:v1.37.0` (pinned digest in `topo.py`) |
| Python | 3, with `pyyaml`; pytest in a git-ignored `.venv` (Ubuntu 24.04 blocks system pip, PEP 668) |

**Cluster:** kind `dra-lab`, 1 control plane + 5 workers. DRA is GA, so **no feature gates are set**.

**Feature gates read live from apiserver metrics:**
- **ON:** AdminAccess, PrioritizedList, DeviceTaints/TaintRules, ExtendedResource, ResourceClaimDeviceStatus, PartitionableDevices, ConsumableCapacity, DeviceBindingConditions, ResourceHealthStatus.
- **OFF:** DRAWorkloadResourceClaims, GenericWorkload, DRANodeAllocatableResources, DRAListTypeAttributes, DRAFractionalCapacityRange, DRADerivedAttributes.

### 7.2 `topology.yaml`: the one file to edit

```yaml
nodes:
  n1:   # training box: 8 GPUs over 2 roots (even GPUs on :00, odd on :80), NIC on :00
    gpus: {count: 8, pcieRoots: ["pci0000:00", "pci0000:80"]}
    nics: {count: 1, pcieRoots: ["pci0000:00"]}
  n2:   # dense box: 4 GPUs and a NIC all under one root
    gpus: {count: 4, pcieRoots: ["pci0000:00"]}
    nics: {count: 1, pcieRoots: ["pci0000:00"]}
  n3:   # spread box: 4 GPUs on 4 roots; 2 NICs on roots :80 and :90
    gpus: {count: 4, pcieRoots: ["pci0000:00", "pci0000:10", "pci0000:80", "pci0000:90"]}
    nics: {count: 2, pcieRoots: ["pci0000:80", "pci0000:90"]}
  n4:   # inference box: 2 GPUs, each split into 4 x 20Gi partitions
    gpus: {count: 2, pcieRoots: ["pci0000:00"], partitions: 4}
  n5:   # shared box: ONE 80Gi GPU that many small claims can share
    gpus: {count: 1, pcieRoots: ["pci0000:00"], shareable: true}
```

| Node | Mode | Devices | Why it exists |
|---|---|---|---|
| n1 | plain | 8 GPUs: even on :00, odd on :80; NIC on :00 | Two roots: first-fit splits jobs across them |
| n2 | plain | 4 GPUs + NIC, all on :00 | Ideal co-location box |
| n3 | plain | One GPU per root (:00 :10 :80 :90); NICs on :80, :90 | Worst case for multi-GPU locality |
| n4 | partitioned | 2 GPUs × 4 × 20Gi partitions (+ `gpu-i-full`) | Right-sized slices (KEP-4815) |
| n5 | shareable | 1 GPU, 80Gi / compute 100, consumable | GPU sharing (KEP-5075) |

**Totals:** 31 published devices; 8 driver pods (5 GPU releases + 3 NIC releases; n4/n5 have no NIC).

### 7.3 What `topo.py up` does
1. Writes `build/kind.yaml` and creates the cluster (`--wait 5m`).
2. Labels workers `lab-node=n1..n5`.
3. Loads the driver image and `busybox:1.36` into kind.
4. Checks that `resource.k8s.io/v1` is served.
5. `cmd_apply`:
   - For each node, writes `build/values-gpu-<n>.yaml` (and `values-nic-<n>.yaml`), then runs `helm upgrade -i` with `--wait` (4 in parallel). Example values:
     ```yaml
     deviceProfile: gpu
     driverName: gpu-n1.example.com
     gpuAllowMultipleAllocations: false
     gpuPublishPCIeRoot: true
     pcieRoots: pci0000:00,pci0000:80
     image: {repository: local/dra-example-driver, tag: lab, pullPolicy: IfNotPresent}
     kubeletPlugin: {deviceHealth: false, gpuPartitions: 0, numDevices: 8, nodeSelector: {lab-node: n1}}
     ```
   - Creates the 4 DeviceClasses, which group drivers by kind:
     ```yaml
     # topo-gpu
     selectors: [{cel: {expression: "device.driver in ['gpu-n1.example.com', 'gpu-n2.example.com', 'gpu-n3.example.com']"}}]
     # topo-nic  -> nic-n1/n2/n3     topo-part -> gpu-n4     topo-share -> gpu-n5
     ```
   - Polls until the live ResourceSlices **match** what `topology.yaml` predicts (`slice_diff`), then prints `OK: 31 devices published and match topology.yaml`.

---

## 8. How the lab works (functional)

### 8.1 Commands (`python3 topo.py <cmd>`)

| Command | Offline? | What it does |
|---|---|---|
| `plan` | ✅ | Prints the virtual topology and the expected result of every scenario |
| `selftest` | ✅ | Checks the expectation model for all scenarios, the generator golden checks, and that the Helm keys exist in the chart → `selftest: all good` |
| `up [--recreate]` | — | Cluster + driver releases + DeviceClasses |
| `apply` | — | Helm upgrade after editing GPUs/NICs (nodes added/removed need `up --recreate`) |
| `status` | — | Nodes, driver pods, ResourceSlices vs topology (MATCH), DeviceClasses |
| `show <ID>` | ✅ | Prints any scenario's YAML (DeviceClasses + claims + pods) |
| `test [IDs] [--keep]` | — | Runs scenarios, compares with expectations, writes `results/results-<time>.md/.json` |
| `gen <task.yaml> [--offline]` | ✅ | Claim generator |
| `score <task.yaml> [--scorer] [--k] [--offline]` | ✅ | Ranks placements, prints the pinned claim |
| `explain <ID or claim.yaml> [--offline] [--json]` | ✅ | Feasibility check |
| `down` | — | Deletes the cluster |

### 8.2 The test engine
- Every scenario has a **kind**, a runner, and an **expectation computed from `topology.yaml`** (`expect()`): number of claims, how many should allocate, on which nodes.
- Runners:
  - `run_scenario`: topology claims S5*, partitions S3*.
  - `run_fragmentation`: holds, then the target.
  - `run_core`: groups A/B/C/G. Has a `pre` stage for holds, cross-namespace support, and accepts an API rejection as an expected outcome (`reject:`).
  - `run_taint`: NoSchedule / NoExecute / tolerationSeconds.
  - `run_score_demo`: hold → scored job → strict probe.
- **Settle rule:** wait until every target pod is Running **or** marked `Unschedulable` (max 150 s).
- **Live snapshot** (`Live` class): pods, claims, slices; resolves template-generated claim names; reads container env from `kubectl logs` (each pod runs `env; sleep 9999`).
- **Checks:** allocation count and nodes; per-kind checks (roots, request names such as `gpus/two`, capacity consumed, `adminAccess`, eviction timing); **CDI env equals the allocation** in every container.
- **Cleanup** before and after every scenario: `delete pod,resourceclaim,resourceclaimtemplate,devicetaintrule -A -l lab=test`. A leftover taint would silently break later n2 scenarios.
- **Output:** `results-<time>.md` (PASS/FAIL table + placements + notes) and `.json`.

### 8.3 Manual mode
`manual/*.yaml` (label `lab=manual`, regenerated from the topology by `manual/make_manual.py`) and `manual/mkpod.sh <claim>` let you run every key claim by hand. `docs/01-manual-testing-guide.md` is a 17-step runbook with real expected outputs and 📸 screenshot points.

---

## 9. DRA capability study and results

**52 live scenarios, 52/52 PASS** (`results/results-20261105-025110.md`; also `results-20261104-153254.md`).

### 9.1 Scenarios of Benefit (proposal slide)
| ID | Claim | Live result |
|---|---|---|
| S5a/b/c | 1/2/4 GPUs + NIC, `matchAttribute pcieRoot` | Allocated on one root (e.g. S5b: n2 gpu-0, gpu-1 + nic-0, all :00) |
| S5d | 5 GPUs + NIC on one root | Pending (no root has 5) |
| S5x | 2 GPUs + NIC, **no constraint** (baseline) | Split roots in **4 of 6** early runs (n1: gpu-0@:00 + gpu-1@:80; n3: 3 roots) |
| S3a/b/c | Partitions 8–24Gi: 1 / 4 / 9 claims | 1 / 4 / 8 allocated on n4; the 9th Pending |
| S3d | 2 × 16Gi sharing n5's GPU (compute 20 each) | Both on gpu-0 |
| S3e | 2 × 48Gi | 1 allocated (48 + 48 > 80), 1 Pending |
| F1 | 2 GPUs held on n1 :00; 2 GPUs + NIC pinned to n1 | gpu-4, gpu-6 + nic-0 (remaining :00) |
| F1u | Same, not pinned (info) | Default DRA chose intact n2 in 6/6 runs |
| F2 | 3 GPUs held on n1 :00 and n2 :00 | Pending |
| — | Slide scenario 1 (NVLink), 4 (mixed generation) | Parked: need the driver patch |

### 9.2 Group A: core claim shapes (10/10)
| ID | Shape | Result |
|---|---|---|
| A1/A2 | `allocationMode: All` (on n2 / any node) | All 4 GPUs of n2 / of n3 (4 roots) |
| A3 | Two requests (1 + 2) in one claim | 3 distinct GPUs, one node |
| A4/A5 | CEL `index == 3` / `pcieRoot == pci0000:90` | Only the matching devices (A5: n3 gpu-3) |
| A6 | ResourceClaimTemplate, 2 pods | 2 generated claims, disjoint GPUs |
| A7/A8/A9 | Claim shared by 2 containers / 2 pods / init + main | Same GPU everywhere; A8 `reservedFor` = 2 pods |
| A10 | Opaque `GpuConfig`: TimeSlicing(Long) + SpacePartitioning(10) | Driver injected the matching `*_SHARING_STRATEGY` env per GPU |

### 9.3 Group C: impossible claims (5/5 correctly refused)
| ID | Case | Scheduler message |
|---|---|---|
| C1 | 9 GPUs (max per node 8) | generic "cannot allocate all claims" |
| C2 | CEL `model == "H100"` | generic |
| C3 | DeviceClass `topo-missing` | **specific:** "device class topo-missing does not exist" |
| C4 | GPU on :10 + NIC, `matchAttribute` | generic |
| C5 | `All` on n2 while 1 GPU is held | generic |

**Finding (motivates H2):** apart from a missing DeviceClass, the scheduler never says which part of a claim failed.

### 9.4 Group B, batch 1: advanced features (10/10)
| ID | Feature | Result |
|---|---|---|
| B1a/b | `firstAvailable` [H100, any] / [LATEST, any] | `gpus/any` / `gpus/latest` |
| B1c | [5 GPUs, else 2] + NIC on one root | Fell back to `gpus/two` on one root |
| B2a | Admin access, labelled namespace | Allocated the **same in-use** GPUs; `DRA_ADMIN_ACCESS=true` |
| B2b | Admin access, unlabelled namespace | API rejected: needs `resource.kubernetes.io/admin-access: true` |
| B3a | DeviceTaintRule NoSchedule | Tolerating claim runs; the other is Unschedulable |
| B3b | NoExecute | Non-tolerating pod evicted in ~1 s; tolerating pod keeps running |
| B3c | `tolerationSeconds: 20` | Alive at 10 s; evicted 21.6 s after the server's `timeAdded` |
| B8a/b | NIC bandwidth sharing | 10G + 5G share nic-0 (env rates match) / 2 × 60G: second Pending |

### 9.5 Upstream example coverage
Covered:
- ResourceClaimTemplate; multiple requests; sharing across containers, pods and init containers.
- Opaque config; CEL; admin access; taints; prioritized alternatives.
- Partitions; GPU consumable capacity; NIC consumable capacity.

The lab adds scenarios upstream lacks: cross-driver `matchAttribute`, fragmentation, and negative cases.

Not run:
- Partitions combined with sharing.
- Binding conditions, extended resource, health reporting (batch 2).
- Native resource requests (gate OFF), PodGroup claims (gate OFF), the PodResources API.

---

## 10. Claim generator (Gap 1)

### 10.1 Input: task spec (`tasks/*.yaml`)
```yaml
task:
  name: train-4gpu
  class: training          # training | io_heavy | inference | generic
  gpus: 4                  # never changed by the generator
  gpu_memory_gi: 16        # inference: memory needed
  needs_nic: true          # GPUs and NIC must be close
  nic_bandwidth_g: {in: 10, out: 5}
  min_memory_gi: 40        # memory floor (mixed clusters)
  locality: preferred      # required = only the best step; preferred = fallback ladder
```

### 10.2 Three steps
**Step 1: profile table (the knowledge base).**
```python
PROFILE = {
  "training":  {"sensitive_to": "GPU-to-GPU bandwidth",    "ladder": ["nvlink", "root", "node"]},
  "io_heavy":  {"sensitive_to": "GPU-to-NIC/storage path", "ladder": ["root", "node"]},
  "inference": {"sensitive_to": "wasted GPU memory",       "forms":  ["partition", "share", "whole"]},
  "generic":   {"sensitive_to": "nothing",                 "ladder": ["node"]},
}
STEP_ATTR = {"nvlink": "topology.lab.example.com/nvlinkDomain", "root": "resource.kubernetes.io/pcieRoot"}
```

**Step 2: capability discovery (`Caps`).**
- **DeviceClasses** give the device kinds (parsing `device.driver in [...]`).
- **ResourceSlices** give each driver's attributes (qualified with the driver domain), memory sizes and compute.
- A ladder step whose attribute no driver publishes is **dropped, with a reason**. Today: "nvlink dropped: no GPU driver publishes topology.lab.example.com/nvlinkDomain".

**Step 3: emit.**
- `required`: one alternative (`exactly`).
- `preferred`: a `firstAvailable` ladder; each non-`node` step gets a `matchAttribute` constraint on `gpus/<step>` (+ `nic` for the root step).
- CEL is built **per driver**, guarded by `device.driver == D &&`, because attribute and capacity domains are driver-specific.

**Inference rules:**
1. Smallest published partition ≥ need. Each driver's largest size is its `-full` device, not a slice.
2. Otherwise a shared GPU with compute in proportion to memory: `ceil(m × 100 / 80)`, so 16Gi → 20, 50Gi → 63. Without this, a memory-only request takes the whole GPU's compute.
3. Otherwise a whole GPU.

### 10.3 Example output (`python3 topo.py gen tasks/train-4gpu.yaml`)
```yaml
spec:
  devices:
    requests:
    - name: gpus
      firstAvailable:
      - {name: root, deviceClassName: topo-gpu, count: 4}
      - {name: node, deviceClassName: topo-gpu, count: 4}
    constraints:
    - requests: [gpus/root]
      matchAttribute: resource.kubernetes.io/pcieRoot
```
The report gives class, sensitivity, alternatives `[root, node]`, and `dropped: nvlink (reason)`.

### 10.4 Golden tests G1–G11 (11/11 live)
| ID | Task | Alternatives (dropped) | Live result |
|---|---|---|---|
| G1 | io_heavy 2 + NIC, required | `[root]` | **Structurally identical** to hand-written S5b; n1 gpu-0, gpu-2 + nic-0 |
| G2 | io_heavy 5 + NIC, required | `[root]` | Identical to S5d; Pending |
| G3 | io_heavy 5 + NIC, preferred | `[root, node]` | Falls back to `gpus/node` on n1 |
| G4 | io_heavy 2 + NIC, preferred | `[root, node]` | `gpus/root` |
| G5 | training 4, preferred | `[root, node]` (nvlink) | `gpus/root`: 4 GPUs on one root |
| G6 | training 8, preferred | `[root, node]` (nvlink) | `gpus/node` on n1; count kept at 8 |
| G7 | inference 16Gi | `[partition, share, whole]` | 20Gi partition on n4 |
| G8 | inference 50Gi | `[share, whole]` (partition) | Shared GPU on n5, compute 63 |
| G9 | inference 16Gi, required | `[partition]` | n4 partition |
| G10 | generic 1 | `[node]` | Plain claim |
| G11 | training 2, min 100Gi, required | `[root]` (nvlink) | Pending (all GPUs are 80Gi) |

**Verified live (G3, G6):** a constraint that names an alternative which was **not** chosen is ignored by the scheduler.

---

## 11. Feasibility check, `explain.py` (H2)

**Why:** the scheduler's message is almost always "0/6 nodes are available: … 5 cannot allocate all claims".

**How:**
- `explain.py` builds a device model from ResourceSlice-shaped data: offline from `topology.yaml` (`offline_slices`) or live from the cluster (`live_inventory`), through one parser.
- It narrows each request's candidates **per node, stage by stage**, in the allocator's order, and reports the **first stage that empties the set**:

```
admission → deviceclass → class_cel → selector → count → allocated → capacity → taint → constraint (joint search)
```

| Stage | Meaning |
|---|---|
| admission | `adminAccess` without the namespace label |
| deviceclass | Class does not exist |
| class_cel | Class selects nothing on this node |
| selector | Request CEL selects nothing |
| count | Fewer matching devices exist than requested |
| allocated | Enough exist, but too many are already used (incl. partition counters; `All` needs every one free) |
| capacity | Consumable capacity left < requested |
| taint | Free devices carry an untolerated taint |
| constraint | Every request has candidates, but no combination satisfies `matchAttribute` |

**Details:**
- `firstAvailable` is evaluated per alternative in priority order.
- A **CEL subset evaluator** covers only the patterns the lab emits. Anything else returns "unsupported expression" rather than a guess.
- The joint search is first fit in device order, so a feasible node's answer equals what DRA would pick (G1: gpu-0, gpu-2, nic-0, matching the live run).

**Example reasons** (`python3 topo.py explain <ID> --offline`):

| Case | Reason produced |
|---|---|
| C1 | n1 `count`: only 8 matching device(s), request needs 9 |
| C4 | n3 `constraint`: matchAttribute pcieRoot over [gpus, nic]: best pci0000:10: gpus 1/1, nic 0/1 |
| C5 | n2 `allocated`: allocationMode All: 1 of 4 matching devices already allocated |
| S5d | n1 `constraint`: best pci0000:00: gpus 4/5, nic 1/1; n2/n3 `count`: only 4 |
| F2 | n1/n3 `constraint` (1/2 on the best root); n2 `allocated` (1 free, needs 2) |
| S3e | n5 `capacity`: 32Gi memory left on gpu-0, less than 48Gi requested |
| B8b | n2 `capacity`: 40G ingressBandwidth left on nic-0, less than 60G |
| B2b | `admission`: adminAccess requires the label … on namespace lab-noadmin |

**Controls against the live results file:**
- **Positive:** 63/63 live-allocated claims feasible on their live node.
- **Negative:** 15/15 live-Pending claims infeasible.
- **FU4:** `explain.py` and `scoring/inventory.py` agree on **4,500 per-node verdicts** (500 random states × 3 claims × 3 nodes), 0 disagreements.

---

## 12. Placement scoring and enforcement (Gap 2, H3)

### 12.1 Shared model (`scoring/inventory.py`)
| Concept | Definition |
|---|---|
| Inventory | GPUs (node, name, root, index, driver, uuid) and NICs of the whole-GPU nodes n1–n3, plus the set of GPUs in use. Offline from `topology.yaml`, or live from the ResourceSlices + every allocated claim (`inventory_live` in `topo.py`; admin-access allocations don't consume) |
| Placement | One node + a set of free GPUs (+ a NIC if needed). GPUs on one root are interchangeable, so only distinct shapes are enumerated (`distributions()`) |
| Feasible | `required`: all GPUs (and the NIC) on one root. `preferred`: any free GPUs on one node. NICs are shareable (100G), so only GPUs are consumed |
| Quality q ∈ [0,1] | Bottleneck bandwidth over all GPU–GPU and GPU–NIC pairs from `cost_table.yaml` (same root 25, cross root 10, NVLink 300 reserved) ÷ 25. 1.0 = all on one root; 0.4 = a path crosses roots |
| Free capacity | Weighted count of useful shapes still placeable: 2 GPUs on a root (×1), 4 on a root (×2), 8 on a node (×4) |
| Fragmentation penalty ∈ [0,1] | (capacity before − after) / capacity before |
| Leftover | Free GPUs left on the touched roots (bin packing wants this small) |

### 12.2 The six scorers (same interface: `rank(inv, task, rng)`, best first)
| Module | Algorithm | Ranking |
|---|---|---|
| `plain_first_fit` | Plain claim, no generator (H1 baseline) | Random node with enough GPUs; first GPUs in index order; locality ignored |
| `dra_default` | Stock DRA + the generator's claim | Nodes satisfying the best available alternative, random among them; first fitting root in device order (emulates verified behaviour) |
| `random_fit` | Sanity baseline | Random feasible placement |
| `topology_first` | Greedy topology | Max quality |
| `best_fit` | Topology + bin packing | Max quality, then least leftover |
| **`frag_aware`** | **Fragmentation-aware** | Max **quality − 0.5 × frag_penalty**, then least leftover (related to Fragmentation Gradient Descent, USENIX ATC'23) |

**Worked example** (empty cluster, task: 2 GPUs + NIC, preferred; free capacity 16):

| Candidate | Quality | frag_penalty | frag_aware score | topology_first rank | frag_aware rank |
|---|---|---|---|---|---|
| n2 gpu-0, gpu-1 + nic-0 (all :00) | 1.00 | 3/16 = 0.188 | 0.906 | 2 | **1** |
| n1 gpu-0, gpu-2 + nic-0 (all :00) | 1.00 | 7/16 = 0.438 | 0.781 | **1** | 2 |
| n3 gpu-0@:00, gpu-1@:10 + nic-0@:80 | 0.40 | 0 | 0.400 | 5 | 3 |

### 12.3 Enforcement on the stock scheduler (`scoring/enforce.py`)
**Verified facts this relies on:**
- CEL **cannot** read `device.name` or `device.pool`, but **can** match the published `uuid` attribute.
- At most 8 `firstAvailable` alternatives are allowed.
- The scheduler adds `8 − position` for the alternative a node can satisfy.

The generated claim (SC2 shape):
```yaml
requests:
- name: gpus
  firstAvailable:
  - name: pick1          # scorer's best placement, pinned
    deviceClassName: topo-gpu
    count: 2
    selectors: [{cel: {expression: 'device.driver == "gpu-n2.example.com" && device.attributes["gpu-n2.example.com"].uuid in ["<uuid gpu-1>", "<uuid gpu-2>"]'}}]
  - {name: pick2, ...}   # 2nd best
  - {name: pick3, ...}   # 3rd best
  - {name: root, deviceClassName: topo-gpu, count: 2}   # generator ladder (fallback)
  - {name: node, deviceClassName: topo-gpu, count: 2}
- {name: nic, exactly: {deviceClassName: topo-nic, count: 1}}
constraints:
- {requests: [gpus/root, nic],  matchAttribute: resource.kubernetes.io/pcieRoot}
- {requests: [gpus/pick1, nic], matchAttribute: resource.kubernetes.io/pcieRoot}   # ties the NIC to the pinned root
```
If the picked GPUs are taken before scheduling, the claim falls through to the next pick and then to the ladder. Hard requirements never change.

### 12.4 Simulation (`simulate.py`, legacy mode; `results/scoring-20261104-151349.md`)
**Setup:**
- n1–n3: 16 GPUs, 4 NICs.
- 60 jobs per run, sizes 1/2/4/8 GPUs at 35/35/20/10%; 50% of jobs with ≤ 4 GPUs need a NIC; 30% are strict.
- Duration U(20, 60); Poisson arrivals with mean gap 7 (medium load) or 4 (high).
- FIFO queue with backfill; **50 seeds**; every arm sees the **same** job stream per seed.

**Statistic:** paired Δ vs `dra_default`, mean ± 95% CI (`1.96·sd/√n`). Seeded and reproducible: re-runs on 2026-11-04 and 2026-11-22 were identical.

**Medium load, absolute values:**

| Arm | Mean wait | p95 wait | Strict wait | Multi-GPU on 1 root % | GPU+NIC same root % | Free capacity | Strict violated / run |
|---|---|---|---|---|---|---|---|
| plain_first_fit | 22.8 | 156.6 | 6.3 | **26.6** | 42.9 | 2.29 | **8.44** |
| dra_default | 26.1 | 165.6 | 13.6 | 64.3 | 78.1 | 2.26 | 0 |
| random_fit | 23.8 | 138.2 | 13.1 | 52.4 | 57.1 | 2.39 | 0 |
| topology_first | 31.0 | 228.3 | 10.2 | 62.8 | 78.2 | 2.30 | 0 |
| best_fit | 23.7 | 149.6 | 10.8 | 69.2 | 78.9 | 2.75 | 0 |
| **frag_aware** | **22.7** | 147.9 | 10.4 | **69.2** | 78.8 | **2.92** | 0 |

**Medium load, paired Δ vs dra_default** (* = CI excludes 0):

| Arm | Δ mean wait | Δ p95 wait | Δ strict wait | Δ on 1 root (pts) | Δ free capacity |
|---|---|---|---|---|---|
| plain_first_fit | −3.30 ± 1.90 * | −8.95 ± 28.21 | −7.23 ± 2.75 * | **−37.75 ± 3.10 *** | +0.02 ± 0.15 |
| topology_first | **+4.91 ± 2.53 *** | **+62.71 ± 31.28 *** | −3.35 ± 2.79 * | −1.48 ± 2.29 | +0.04 ± 0.18 |
| best_fit | −2.48 ± 1.96 * | −15.98 ± 20.52 | −2.73 ± 2.54 * | +4.82 ± 1.98 * | +0.48 ± 0.17 * |
| **frag_aware** | **−3.45 ± 2.21 *** | −17.62 ± 22.21 | **−3.19 ± 2.47 *** | **+4.91 ± 1.51 *** | **+0.65 ± 0.20 *** |

**High load:** frag_aware Δ mean wait −2.25 ± 1.46 *, Δ p95 −10.50 ± 8.02 *, Δ on 1 root +5.41 ± 2.85 *, Δ capacity +0.25 ± 0.13 *. Plain claim −35.46 points on one root and 9.0 strict violations per run.

**λ sweep:** raising λ from 0 to 2 lifts free capacity from 1.25 to 1.43 and lowers on-1-root from 65.8% to 62.3%: a tunable trade-off.

**Reading:**
1. **H1:** the generator's claim is the biggest single gain (+35 to +38 points on one root, no broken strict jobs). The cost is about 3 time units of waiting.
2. **H3:** `frag_aware` beats default DRA on wait, strict wait, co-location and free capacity.
3. **Greedy topology alone hurts:** it breaks intact roots that later jobs need.

### 12.5 Live demo SC1–SC3 (real scheduler)
**Setup:** hold 1 GPU on n2 → **job1** (2 GPUs + NIC, preferred) → **probe** (4 GPUs + NIC, **required**; only n1 :00 can host it).

| Arm | job1 placed | Probe | Pick honoured |
|---|---|---|---|
| SC1 default DRA (generator ladder) | n1 :00 gpu-0, gpu-2 | ❌ Pending (7/7 runs) | — |
| **SC2 frag_aware (pinned)** | **n2 gpu-1, gpu-2 = `gpus/pick1`** | ✅ Running on n1 :00 | **YES** |
| SC3 topology_first (pinned) | n1 :00 = `gpus/pick1` | ❌ Pending | YES |

**What the demo proves:** the unmodified kube-scheduler honours an external scorer's exact choice, and that choice decides whether the next strict job can run.

**Observed, not explained:** in a given state the real scheduler's node choice was **consistent** (SC1 7/7 on n1; F1u 6/6 on n2), while S5x on an empty cluster varied between n1, n2 and n3.

---

## 13. Strictness policies: wait or fall back (H4)

### 13.1 The question
A job's best tier (e.g. "all GPUs + NIC on one root") is busy, but a worse tier ("anywhere on the node") is free. Should it **wait** for the better tier or **fall back** now? Kubernetes today falls back at once (`firstAvailable`, Kueue "preferred"), or waits forever (required).

**Prior art:**
- Delay scheduling (Zaharia et al., EuroSys 2010).
- Slurm `--switches=N@max-time`.
- Tiresias and Dally (consolidation driven by sensitivity at cluster level).
- Moldable-job scheduling (Cirne & Berman).
- Ski-rental online algorithms.

This project brings the question to **device-level tiers inside DRA**.

### 13.2 Performance model (simulator, `--perf-model on`)
```
actual_runtime = base × ((1 − c) + c / q)        q = placement quality, c = communication fraction
c: training 0.4, io_heavy 0.3, inference 0.1, generic 0.0
factor_k = (1 − c) + c / q_k                      (slowdown of tier k vs the ideal)
```
- **Cost-table override:** GPU–NIC across roots = 0.65 × same root (16.25), from Red Hat Developer (2026-10-28), measured on A100 + ConnectX-6: 194.6 vs 127.1 Gbit/s.
- GPU–GPU values stay illustrative.
- `--perf-model off` reproduces the legacy report exactly.

**Simulator class mapping:**
- NIC → io_heavy.
- Multi-GPU without NIC → training.
- 1 GPU without NIC → generic.

**Tier ladders:**
- required → `[root]`.
- Multi-GPU or NIC → `[root, node]`.
- Otherwise `[node]`.
- A tier impossible even on the empty cluster is dropped, so 8-GPU jobs get `[node]`.

### 13.3 The policies (`strictness/`, one interface: `decide(job, now, inv, running, cfg) → Place(k) | Wait(until)`)
| Arm | Module | Rule | Information needed |
|---|---|---|---|
| A immediate | `immediate.py` | Best tier feasible now (baseline = today) | None |
| B(D) delay | `delay.py` | Tier 1 if feasible; else wait until waited ≥ D (5/10/20), then best feasible | None |
| C(α) expected-wait score | `expected_wait.py` | Max frag_aware score_k − α·E[wait_k] (α 0.005/0.01/0.02) | Other jobs' estimates; arbitrary weight |
| **D completion** | `completion.py` | Min **E[wait_k] + est × factor_k** | Other jobs' estimates (running) |
| **D+ completion_q** | `completion_q.py` | D with a **queue-aware** E[wait]: replays running releases **and** the queued jobs ahead, FIFO | Running + queued estimates |
| F ski-rental | `skirental.py` | Tier 1 if feasible; else fall back once waited ≥ **est × (factor₂ − factor₁)** (deterministic break-even, 2-competitive) | Own estimate only |
| F_r randomized ski-rental | `skirental_rand.py` | Threshold **B·ln(1 + (e−1)u)**, u ~ U(0,1) per job (e/(e−1) ≈ 1.58-competitive in expectation) | Own estimate only |
| E learned/RL | — | Not implemented | No training data |

**Shared guards** (`common.guarded`):
- Required jobs only have tier 1: they wait, never fall back.
- **W_max** starvation cap (default 120): once waited ≥ W_max, take the best feasible tier.
- A policy that waits while a tier is feasible gets a timer at arrived + W_max.

**E[wait_k]:** 0 if tier k is feasible now; otherwise release the running jobs in estimated-end order on a copy of the inventory until tier k fits (capped at W_max). D+ also replays the queued jobs ahead of this one.

**Worked check (a unit test):** est 50, c 0.4, q₁ 1.0, q₂ 0.4 → factor₁ 1.0, factor₂ 1.6 → F threshold 30.

### 13.4 Runtime estimation (`strictness/estimate.py`)
- **New job:** annotation `lab.example.com/expected-runtime` → median of the last 5 runs with the same (namespace, name or image, GPUs) → class default (training 45, io_heavy 40, inference 25, generic 30).
- **Running job:** progress p → `elapsed·(1−p)/p`; else `est − elapsed`; else, if past its estimate, `elapsed` (heavy tail).
- **Simulated noise:** est = base × lognormal(0, σ) × bias, seeded per seed so every arm sees the same noise.

### 13.5 Simulator engine changes
- Timer events wake waiting jobs.
- On each event (arrival, completion, timer), scan the FIFO queue with backfill and call `decide()`. On Place(k), frag_aware picks inside tier k.
- New flags: `--policy`, `--perf-model`, `--delay`, `--alpha`, `--wmax`, `--sigma`, `--bias`, `--c-scale`, `--experiment E1..E5|all`, `--outdir`, `--procs`.
- **Experiments:**
  - E1: all policies.
  - E2: noise σ ∈ {0, 0.5, 1} × bias ∈ {1, 2, 5}.
  - E3: c scaled by {0, 0.5, 1, 1.5}.
  - E4: W_max ∈ {60, 120, 240}.
  - E5: regression.

### 13.6 Results: E1, all jobs (σ 0, bias 1; `strictness-20261122-144220.md`; † = Holm-significant)
| Load | Arm | Mean JCT | Tier-1 % | Fallbacks | Timer wake-ups | Δ mean JCT vs A | p |
|---|---|---|---|---|---|---|---|
| medium | A | 78.57 | 71.7 | 8.30 | 0 | — | — |
| medium | D | 77.86 | 84.8 | 4.40 | 66.6 | −0.71 ± 1.33 | 0.30 |
| medium | D+ | 77.87 | 83.3 | 4.86 | 24.8 | −0.70 ± 1.26 | 0.28 |
| medium | F | 78.91 | 82.8 | 5.06 | 9.8 | +0.34 ± 1.72 | 0.70 |
| medium | F_r | 78.10 | 79.2 | 6.16 | 11.8 | −0.48 ± 1.43 | 0.51 |
| high | A | 106.86 | 61.2 | 11.42 | 0 | — | — |
| high | **D** | 103.71 | 77.6 | 6.60 | 144.6 | **−3.15 ± 1.66 †** | **0.0002** |
| high | **D+** | 103.99 | 74.4 | 7.64 | 42.1 | **−2.87 ± 1.64 †** | **0.0006** |
| high | F | 106.03 | 70.5 | 8.68 | 18.1 | −0.83 ± 1.55 | 0.30 |
| high | F_r | 106.41 | 67.5 | 9.52 | 19.9 | −0.46 ± 1.64 | 0.59 |

Other arms at high load: C(0.01) −3.00 †, C(0.02) −2.32 †. B and C(0.005) are not significant. No arm is Holm-significant on mean JCT at medium load. **Every** wait-aware arm significantly raises tier-1 placement (+3 to +25 points).

### 13.7 Results: E2, E3, E4 (highlights)
**E2 noise (high load):** Holm-significant cells per arm out of 9:

| Arm | Holm-significant |
|---|---|
| D | 6 of 9 |
| D+ | 4 of 9 |
| F | 2 of 9 |
| F_r | 2 of 9 |

- At medium load, no cell is Holm-significant.
- Overestimation (bias 5) pushes F to wait more (tier-1 % 86–93) and D to fall back more (63–75); F_r waits less than F, as designed.

**E3 communication scale (all jobs, Δ mean JCT vs A):**

| c × | Medium | High |
|---|---|---|
| 0 | D, D+, F, F_r: exactly 0 (sanity); B +1.78 †, C(0.01) +3.71 † (worse) | B +1.13 †, C +4.63 † (worse) |
| 0.5 | F +1.67 (uncorrected only) | n.s. |
| 1.5 | D+ −1.76, F_r −1.68 (uncorrected only) | **D −6.68 †, D+ −6.59 †, F −5.30 †, F_r −4.41 †** |

The benefit of waiting **grows with c**. Policies blind to the benefit (B, C) are significantly worse when c = 0.

**E4 W_max:** barely matters. D and D+ stay Holm-significant at high load for 60/120/240. F's threshold never reaches 60, so the cap never binds.

**E5 regression:** the legacy report is identical, and the new timer engine equals the legacy engine per seed (100/100).

### 13.8 Subgroups: the jobs a policy can affect (FU2, post hoc)
Two-tier jobs are 49.1% of all jobs (training 18.6%, io_heavy 30.5%).

**E1, medium load, Δ JCT vs A:**

| Arm | two_tier | training | io_heavy | one_tier |
|---|---|---|---|---|
| D | −2.65 ± 3.10 | −3.84 | −2.16 | +0.47 |
| F | −2.58 ± 2.72 | −4.16 * | −2.02 | +2.44 |
| **D+** | **−4.55 ± 2.44 †** (−7.9%, p = 0.0003) | **−6.67 †** | **−3.51 †** | +2.49 |
| F_r | −2.26 ± 2.58 | −3.54 | −1.91 | +0.61 |

**At high load:**
- Part of D's and C's all-job gain comes from **one-tier jobs**, through backfill.
- C slows io_heavy jobs (Holm-significant).
- At c × 0.5, F (+1.60 †) and F_r (+1.28 †) make two-tier jobs significantly **slower**.
- At c × 1.5, D −5.07 †, D+ −6.61 †, F_r −4.01 †.

---

## 14. Statistics and follow-ups (FU1–FU7)

| Item | What | Outcome |
|---|---|---|
| FU1 | Text fixes in `docs/06` | No numbers changed |
| FU2 | Subgroup JCT analysis (two_tier, training, io_heavy, one_tier) for E1, E3 | Section 13.8; sanity: shares add up, all-job Δ = share-weighted Δ (max diff 4.2e-14) |
| FU3 | Holm–Bonferroni correction and p-values | Removes the "significantly worse F" cells of `docs/06`; † marks |
| FU4 | Consistency test `explain.py` vs `scoring/inventory.py` | 4,500 verdicts, 0 disagreements |
| FU5 | New policy D+ (queue-aware E[wait]) | Same all-job gain as D with about a third of the wake-ups; the only Holm-significant two-tier gain at default c |
| FU6 | New policy F_r (randomized ski-rental) | Less waiting under overestimates; verdict unchanged vs F |
| FU7 | Full re-run with D+ and F_r, Holm marks, rule-4 check → `results/strictness-20261122-144220.*`, `docs/08` | All sanity checks PASS; 148 old arm tables unchanged |

**Statistical method throughout:**
- **Paired** per seed (same job stream in every arm).
- 95% CI = `1.96·sd/√n` (n = 50 seeds).
- Holm correction within each metric/table family.
- **JCT** = wait + actual runtime; **slowdown** = JCT / base.

---

## 15. Testing and verification

| Layer | What | Status (2026-11-24) |
|---|---|---|
| Offline model | `python3 topo.py selftest`: scenario expectations, generator golden checks (G1/G2 identical to S5b/S5d), Helm keys | `selftest: all good` |
| Unit/regression tests | `.venv/bin/python -m pytest -q`, **134 tests**: explain 33, strictness 41, estimate 24, regression 3, subgroups 4, rule-4 1, Holm 4, consistency 3, new policies 21 | **134 passed** (37 s) |
| Reproducibility guard | `simulate.py --perf-model off --policy immediate` must reproduce `scoring-20261104-151349.md` exactly | Identical on every check |
| Rule 4 | Adding arms never changes existing arms | 148 tables unchanged |
| Live scenarios | `topo.py test`: 52 scenarios; allocation + pod Running + CDI env | 52/52 (2026-11-04, 2026-11-05) |
| Live controls for H2 | Positive 63/63, negative 15/15 | PASS |
| Sanity checks (strictness) | No required job on a fallback; voluntary wait ≤ W_max; A vs A = 0; c = 0 → D, F ≡ A; σ = 0 → D ≤ A (medium) | All PASS |
| Manual dry-run | Every command in `docs/01` executed with real outputs | Done 2026-11-04 |

**Honesty rules followed throughout:**
- Never claim a pass without running it.
- Never loosen a test.
- Record every deviation from the plan.
- Never overwrite results.

---

## 16. Hypotheses: final verdicts

| Hypothesis | Verdict | Key numbers |
|---|---|---|
| **H1:** generated topology-aware claims beat plain claims on topology | **Supported** | Multi-GPU on one root 64.3% vs 26.6% (+37.75 ± 3.10 points, medium); strict violations 0 vs 8.44/run; cost about +3.3 mean wait |
| **H2:** a feasibility check gives specific rejection reasons where the scheduler does not | **Supported** | 15/15 Pending claims explained (scheduler specific 1/15); controls 63/63 and 15/15; 4,500-verdict consistency |
| **H3:** a scorer beats first-fit on a fragmented cluster | **Supported (simulation + live mechanism)** | frag_aware vs default DRA, medium: wait −3.45 ± 2.21, strict wait −3.19 ± 2.47, on-1-root +4.91 ± 1.51, capacity +0.65 ± 0.20; live: pick honoured exactly; demo probe runs (SC2) vs blocked 7/7 (SC1) |
| **H4:** a wait-aware policy lowers mean JCT vs immediate fallback | **Partly supported** | All jobs: only at high load, D −3.15 ± 1.66 (p = 0.0002), D+ −2.87 (p = 0.0006). Two-tier jobs: D+ −4.55 ± 2.44 (medium). With c × 1.5, all wait-aware arms significant at high load |
| **H4b:** F stays robust to noisy estimates | **Supported in the weak sense** | After Holm, no F/F_r all-job cell is significantly worse; but at c × 0.5 they hurt two-tier jobs |

**Thesis framing:**
- **D/D+ is the headline policy.** Its information (running pods' start times + runtime annotations) is available to a live controller, and its wake-ups are cheap.
- **F/F_r are the low-information variants** with worst-case bounds.
- **Every JCT claim depends on the assumed c and cost table.** A measured c decides whether a real workload is in the regime where waiting pays.

---

## 17. Verified technical facts

1. Per node, the DRA allocator returns the **first fit** in published device order. Unconstrained 2 GPUs on n1 gave gpu-0 (:00) + gpu-1 (:80).
2. `computeScore` (v1.37.0, `pkg/scheduler/framework/plugins/dynamicresources/dynamicresources.go`) adds `FirstAvailableDeviceRequestMaxSize − i` = `8 − position` per allocated alternative, then `DefaultNormalizeScore`. The API field doc saying "DRA does not yet implement scoring" is **stale**: cite the code.
3. A constraint naming an unchosen `firstAvailable` alternative is ignored (G3, G6).
4. CEL cannot use `device.name` / `device.pool` (compile error); pinning by the `uuid` attribute works (server dry-run).
5. `firstAvailable` allows at most **8** alternatives (the API rejects 9).
6. `DeviceTaintRule` is served as `resource.k8s.io/v1` on 1.37; the upstream examples still say `v1beta2`.
7. Taint eviction timing must be measured from the server's `timeAdded`, which has whole-second precision; timing from the client clock produced a false FAIL.
8. Consumable-capacity claims must request compute in proportion to memory, otherwise compute defaults to the whole GPU.
9. `matchAttribute` across drivers needs one shared qualified name (`resource.kubernetes.io/pcieRoot` works; per-driver names never match).
10. Admin access needs the namespace label `resource.kubernetes.io/admin-access: "true"`; without it the API rejects the claim.
11. The scheduler's message names the failing part only for a missing DeviceClass.
12. Upstream device scoring is an open enhancement: KEP issue #4970; kubernetes#143350 (October 2026) says it is still missing.

---

## 18. Limitations and threats to validity

| Limitation | Effect | Mitigation / next step |
|---|---|---|
| **Mock GPUs** do no work | No runtime or speedup can be measured; metrics are placement, waiting, fragmentation, modelled JCT | Real-hardware evaluation (proposal step 5) |
| Cost table illustrative (GPU–GPU) | Only the ordering is trustworthy; JCT effects depend on it | Measure with `nvbandwidth` / `p2pBandwidthLatencyTest` |
| Performance model and c **assumed** | H4 conclusions are conditional on c | Measure c per workload class |
| Only `pcieRoot` topology | No NVLink/NUMA tiers; slide scenarios 1 and 4 untested | Driver patch |
| Simulator's default-DRA node choice is random | The real scheduler was consistent in a given state | Affects only the `dra_default` baseline; investigate the scheduler's tie-breaking |
| One workload model, 16 GPUs | Effects (3–8%) need confirming on other mixes and bigger clusters | Vary mixes; scale up |
| E[wait] uses estimates; D's ignores the queue (fixed in D+) | Optimistic waits | D+ |
| `explain.py` CEL subset only | Unsupported expressions are reported, not guessed | Extend as needed |
| Pinning can race | The pick may be taken before scheduling | Built-in fallback to the next pick and the ladder |
| Phase 5 not done | The pipeline is not yet live end to end | Plan `docs/09` |
| Extractor not built | Task specs are hand-written or annotations | Hybrid rules + LLM design |

---

## 19. Open work and the road ahead

1. **Phase 5: live controller** (plan `docs/09`, steps P1–P6):
   - **P1:** rebuild the cluster; 52/52 and SC1–SC3 again. Needs working WSL DNS, or the image already present.
   - **P2:** admission mutation. Preferred: MutatingAdmissionPolicy (CEL), if served on 1.37; fallback: a Python webhook. It adds the gate `topo.lab/placement`, the claim reference `<pod>-topo`, and the container claim; pure logic in `controller/mutate.py` with unit tests.
   - **P3:** an out-of-cluster `controller/run.py`. FIFO over gated pods: claimgen → explain → D+ → frag_aware + enforce → create the claim (ownerReference) → remove the gate → wait for the allocation (serialised). Annotations: `topo.lab/decision`, `reason`, `ewait`, plus Events.
   - **P4:** live scenarios L1–L7: gate mechanics; place at once; D+ waits for a 60 s blocker; A falls back; short job falls back; required waits; W_max fallback with H2 reasons live.
   - **P5:** offline guards + 52/52 with the controller running.
   - **P6:** report `docs/10-phase5-results.md`.
2. **Workload extractor:** Job/Pod YAML → task spec (rules + LLM, schema-validated, provenance per field). Evaluate rules vs LLM vs hybrid on ~100–200 labelled public manifests (labels reviewed by the author).
3. **Driver patch:** a topology file giving per-GPU NVLink domain (shared attribute name), NUMA node, model and memory tiers. This unlocks slide scenarios 1 and 4 and the generator's `nvlink` step automatically.
4. **Real-GPU measurements:** cost table and communication fractions c.
5. Optional: group B batch 2; alpha features (PodGroup claims) for gang jobs.

---

## 20. How to run and reproduce everything

Inside WSL: `cd ~/dra-lab` (the full repository; the `knowledge/` folder holds the consolidated reference copies, see section 22.1).

```bash
# offline (no cluster)
python3 topo.py selftest                                    # -> selftest: all good
python3 topo.py plan                                        # topology + expected results
.venv/bin/python -m pytest -q                               # -> 134 passed
python3 topo.py show S5b                                    # any scenario's YAML
python3 topo.py gen tasks/train-4gpu.yaml --offline         # generator
python3 topo.py score tasks/demo-job1.yaml --offline        # scorer ranking + claim
python3 topo.py explain S5d --offline                       # feasibility reasons (any scenario ID or claim YAML)

# simulations
python3 simulate.py                                         # scorer comparison -> results/scoring-<t>.md (~10 s)
python3 simulate.py --perf-model off --policy immediate --outdir /tmp/guard
diff <(sed 3d /tmp/guard/scoring-*.md) <(sed 3d results/scoring-20261104-151349.md) && echo IDENTICAL
python3 simulate.py --experiment all                        # E1-E5 + subgroups + Holm -> results/strictness-<t>.md (~7 min, 8 CPUs)
python3 simulate.py --perf-model on --policy completion_q   # D+ vs A

# live (cluster)
./bootstrap.sh                                              # one-time: tools + driver image (needs network)
python3 topo.py up && python3 topo.py status                # 31 devices, MATCH, 8 driver pods
python3 topo.py test                                        # 52 scenarios (~8 min) -> results/results-<t>.md
python3 topo.py test SC1 SC2 SC3                            # live scorer demo
kubectl apply -f manual/01-s5b-gpu-nic-same-root.yaml       # hand-run claims (docs/01)
python3 topo.py down
```

---

## 21. Lessons learned and gotchas

| Lesson | Detail |
|---|---|
| Audit inherited claims against evidence | Copilot's summary was accurate but omitted a failed first run, a re-scoped scenario, and code changed after the last run |
| Measure from the server's clock | B3c falsely failed by 0.4 s until eviction was timed from the taint's `timeAdded` (whole-second precision) |
| Pipe exit codes | FU3: a test script piped pytest into `tail` and lost the failure; scripts now use `set -o pipefail` |
| Windows vs WSL | Git over `\\wsl.localhost` reports false mode changes and "dubious ownership"; PowerShell mangles bash quoting and `/dev/null` (use script files); run git and tools inside WSL |
| WSL DNS | On 2026-11-22, `proxy.golang.org` timed out via 1.1.1.1, blocking `bootstrap.sh`; fix `/etc/resolv.conf` before rebuilding |
| Feasibility has no dry-run | DRA allocates only when a pod uses a claim; server dry-run checks only the schema, hence `explain.py` |
| Read the source, not the field doc | The DRA API doc says scoring isn't implemented; `computeScore` shows it is (priority only) |
| Statistics | Seed-to-seed variance dwarfs effects: use paired differences, CIs and Holm; report subgroups as post hoc |
| Novelty framing | Strictness by sensitivity exists at cluster level (Tiresias, Dally); the novelty is device-level tiers inside DRA with no scheduler change |

---

## 22. Repository map, knowledge folder and evidence index

### 22.1 This `knowledge/` folder (consolidated, 2026-11-24)
Twelve files. The Python files are merged from the lab's modules with the logic unchanged: on 2026-11-24, 16 task specs, 2,400 rankings and 3,500 policy decisions gave identical outputs to the originals.

| File | Contents | Merged from (in `~/dra-lab`) |
|---|---|---|
| `DRA-LAB-A-TO-Z.md` | This document | — |
| `setup.md` | Environment, `bootstrap.sh`, `topology.yaml`, generated kind config and Helm values, DeviceClasses, upstream driver details (pcieRoot assignment, env injection, chart options), commands, troubleshooting | `bootstrap.sh`, `topology.yaml`, `build/*`, `.gitignore`, `dra-example-driver/…` |
| `testing-and-results.md` | How testing works, all 52 scenario definitions, the test suite (134), feasibility cases, and the full result reports (52/52 live run, scorer simulation, strictness experiments) | `scenarios.yaml`, `tests/`, `results/results-20261105-025110.md`, `results/scoring-20261104-151349.md`, `results/strictness-20261122-144220.md`, `repeats.log` |
| `claim_generator.py` | The claim generator (Gap 1) | `claimgen.py` (identical) |
| `scorer.py` | Placement model (inventory, candidates, quality, capacity, fragmentation), cost table (embedded), enforcement (uuid-pinned claim), `all_scorers()` | `scoring/inventory.py`, `scoring/cost_table.yaml`, `scoring/enforce.py` |
| `scoring_plain_first_fit.py`, `scoring_dra_default.py`, `scoring_random_fit.py`, `scoring_topology_first.py`, `scoring_best_fit.py`, `scoring_frag_aware.py` | The six scoring policies, one file each | `scoring/<name>.py` |
| `strictness_policies.py` | All seven strictness policies (A, B, C, D, D+, F, F_r), shared logic (guards, E[wait], performance model), runtime estimation; `POLICIES` registry | `strictness/*.py` |

Import order: `claim_generator` ← `scorer` ← `scoring_*` ← `strictness_policies`. Put the folder on `PYTHONPATH`; `Inventory.from_topology` needs the lab's `topo.py` (not copied). The lab CLI (`topo.py`), the feasibility check (`explain.py`), the simulator (`simulate.py`), the docs and the raw results remain in the repository.

### 22.2 The live repository (`~/dra-lab`, git; branches `main`, `strategies`)
- Code: `topo.py`, `claimgen.py`, `explain.py`, `simulate.py`, `scoring/`, `strictness/`, `tests/`.
- Inputs: `topology.yaml`, `scenarios.yaml`, `tasks/`, `manual/`.
- Docs: `docs/01–09`.
- Evidence: all `results/` files and run logs (`*.log`).
- Git-ignored: `dra-example-driver/` (upstream clone used to build the image), `.venv/` (pytest).

### 22.3 Evidence index
| Claim | Evidence |
|---|---|
| 52/52 live | `results/results-20261105-025110.md`, `results-20261104-153254.md` |
| Group results A / C / B / G | `results-20261103-160115`, `results-20261104-052147`, `053331` (+`053514`), `105918` |
| Scorer simulation (H1, H3) | `results/scoring-20261104-151349.md` (reproduced identically 2026-11-04, 11-22) |
| Live scorer demo + repeatability | `results-20261104-152219.md`, `repeats.log`, `results-20261105-024253.md` |
| H2 golden cases + controls | `docs/06` §4, `tests/test_explain.py`, `tests/test_consistency.py` |
| H4 (current, Holm) | `results/strictness-20261122-144220.md/.json`, `docs/08` |
| H4 (first run) | `results/strictness-20261122-134924.md`, `docs/06` |
| Verified facts | `docs/04` §12, `CLAUDE.md` |

---

## 23. References
- Kubernetes documentation, "Dynamic Resource Allocation"; KEP-4381 (structured parameters), KEP-4815 (partitionable devices), KEP-4816 (prioritized list), KEP-5075 (consumable capacity), KEP issue #4970 (DRA scoring); kubernetes#143350.
- kubernetes-sigs/dra-example-driver (commit `ffdb2a3`).
- Zaharia et al., "Delay Scheduling", EuroSys 2010 (policy B); Slurm `--switches=N@max-time`.
- Cirne & Berman, moldable job scheduling (policy D).
- Ski-rental / online break-even (policies F, F_r: 2-competitive deterministic, e/(e−1) randomized).
- Tsafrir, Etsion, Feitelson, system-generated runtime predictions for backfilling, IEEE TPDS 2007 (estimation).
- Weng et al., "Beware of Fragmentation: … Fragmentation Gradient Descent", USENIX ATC 2023 (frag_aware).
- Gu et al., "Tiresias", NSDI 2019; "Dally: a network-placement sensitive cluster scheduler", 2024 (related: sensitivity-driven consolidation).
- Red Hat Developer, "How DRA can improve performance of distributed LLM inference workloads with RDMA and SR-IOV", 2026-10-28 (GPU–NIC cost ratio 0.65).
- Kueue Topology-Aware Scheduling (required vs preferred topology).
- Proposal literature: EdgeOptimizer (Qiao 2024), RDMA load-balanced scheduler (Xiao 2025), HTAS (Zhong & Buyya 2020), DACS (Lai 2023), Kubernetes edge scheduler (Toka 2021), KCSS (Menouer 2021), KDDQN (Cao 2025).

---

## 24. Glossary
| Term | Meaning |
|---|---|
| DRA | Dynamic Resource Allocation: Kubernetes' API for structured device requests |
| ResourceSlice | A driver's published list of devices on a node, with attributes and capacity |
| DeviceClass | A named kind of device (a CEL selector over drivers/attributes) |
| ResourceClaim | A request for devices: requests, selectors, constraints, config |
| CEL | Common Expression Language, used for device selectors |
| `matchAttribute` | A constraint: all devices of the named requests share one attribute value |
| `firstAvailable` | Up to 8 ordered alternatives for one request; the first that fits wins |
| PCIe root | The root complex a device hangs off; same root = short, fast path |
| NVLink | NVIDIA's direct GPU–GPU interconnect (not modelled yet) |
| CDI | Container Device Interface: how the driver injects devices into containers |
| Tier | One alternative in a placement ladder (root → node; partition → share → whole) |
| Placement | A concrete choice of GPUs (+ NIC) on one node |
| Quality q | Bottleneck bandwidth of a placement, normalised (1 = one root) |
| Fragmentation penalty | Share of useful free capacity a placement destroys |
| Pinning | Selecting exact GPUs in a claim via their `uuid` attribute |
| JCT | Job completion time = wait + runtime |
| c | Communication fraction: how much of a job's runtime depends on placement |
| W_max | Starvation cap: the longest a job will wait voluntarily |
| Holm correction | Multiple-comparison correction controlling the family-wise error rate |
| Paired difference | Per-seed difference between two arms on the same job stream |
| Scheduling gate | `spec.schedulingGates`: holds a pod out of scheduling until removed |
| kind | Kubernetes IN Docker: each node is a container |

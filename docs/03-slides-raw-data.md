# Raw data for the "Work done" slides (input for Claude Design)

*Written for: Claude Design, as input to build a progress-review deck for the professor (CS754 Major Project, NIT Karnataka). Everything below is factual lab output dated 2026-11-03/04. Suggested slide order and chart specs are in section 12. Keep numbers exactly as given; do not invent results.*

---

## 1. Title and identity
- Title: **Topology-Aware Pod Scheduling in Kubernetes via DRA ResourceClaim Generation and Scoring**
- Student: Ganji Sridhar Babu (252CS012), M.Tech CSE, 3rd semester, NIT Karnataka, Surathkal
- Guide: Prof. Annappa B
- Deck subtitle: "Work done: virtual DRA topology lab, DRA capability study, claim generator, placement scoring"

## 2. Problem recap (from the proposal)
- Kubernetes DRA lets devices publish attributes (type, memory, PCIe root). The scheduler can use them, but:
  - **Gap 1:** nothing turns a task's needs into the right ResourceClaim (CEL selectors + constraints).
  - **Gap 2:** DRA does not rank feasible placements by topology quality. It takes the first fit.
- Proposed pipeline: Task → **Claim Generator** → DRA → candidate placements → **Scoring module** → placement.

## 3. Correction found during the work (important slide)
- DRA does **not** return a list of candidate placements. Per node, the allocator stops at the first device set that fits, in device order.
- Live evidence: with no constraint, a 2-GPU job on n1 always got `gpu-0` (root :00) and `gpu-1` (root :80), split across roots.
- Upstream status: device scoring is an open enhancement ([KEP #4970](https://github.com/kubernetes/enhancements/issues/4970)). Only *priority* scoring exists: `computeScore` in `dynamicresources.go` (v1.37.0) adds `8 − position` for the `firstAvailable` alternative a node can satisfy.
- Therefore the revised design is: **the scorer enumerates placements itself from the ResourceSlices, ranks them, and enforces its pick by pinning the chosen GPUs (by uuid) as the first `firstAvailable` alternative.** No scheduler changes are needed.

## 4. Virtual lab setup (replaces the NVIDIA Mokka plan)
- Windows laptop, 16 GB RAM, WSL2 Ubuntu, Docker Desktop. **kind** cluster `dra-lab`: 1 control plane + 5 workers, **Kubernetes v1.37.0** (DRA is GA).
- Real upstream driver **kubernetes-sigs/dra-example-driver** (mock devices, real DRA flow: ResourceSlice → scheduler allocation → kubelet → driver prepare → CDI env injection into the container).
- Two driver instances per node (GPU profile + NIC profile), each with its own driver name, so every node can have a different topology. Everything is configured by one file, `topology.yaml`.
- Totals: **31 published devices**, 8 driver pods, 4 DeviceClasses (`topo-gpu`, `topo-nic`, `topo-part`, `topo-share`).

| Node | Mode | Devices (PCIe root) |
|---|---|---|
| n1 | plain | 8 GPUs: even on pci0000:00, odd on pci0000:80; 1 NIC on :00 |
| n2 | plain | 4 GPUs on :00; 1 NIC on :00 |
| n3 | plain | 4 GPUs on :00 / :10 / :80 / :90 (one each); NICs on :80 and :90 |
| n4 | partitioned | 2 GPUs × 4 partitions of 20Gi (+ a "full" device per GPU) |
| n5 | shareable | 1 GPU (80Gi, compute 100) shared by consumable capacity |

- Fixed by the mock driver: every GPU is 80Gi / compute 100, model `LATEST-GPU-MODEL`; the only topology attribute is `resource.kubernetes.io/pcieRoot`.
- Live feature gates on v1.37 (read from apiserver metrics): ON = DynamicResourceAllocation, AdminAccess, PrioritizedList, DeviceTaints + TaintRules, ExtendedResource, ResourceClaimDeviceStatus, PartitionableDevices, ConsumableCapacity, DeviceBindingConditions, ResourceHealthStatus. OFF = DRAWorkloadResourceClaims, GenericWorkload, DRANodeAllocatableResources, DRAListTypeAttributes.

## 5. Test method
- Each scenario is created by `topo.py`. Expectations are computed from `topology.yaml` (or stated as golden values).
- A pass requires all of:
  1. The claim is allocated as expected (or stays Pending, with the scheduler having marked the pod `Unschedulable`).
  2. The pod is Running.
  3. **The container's environment shows exactly the allocated devices** (proves the driver really prepared them).
- Results go to `results/results-<time>.md/.json`; everything is in git.

## 6. Results by group (all live on the cluster)

### 6.1 Scenarios from the proposal's "Scenarios of Benefit" slide
| ID | Claim | Result | Placement |
|---|---|---|---|
| S5a | 1 GPU + NIC, same PCIe root (`matchAttribute`) | PASS | n1: gpu-0 + nic-0, all on :00 |
| S5b | 2 GPUs + NIC, same root | PASS | n2: gpu-0, gpu-1 + nic-0 on :00 |
| S5c | 4 GPUs + NIC, same root | PASS | n2: gpu-0..3 + nic-0 on :00 |
| S5d | 5 GPUs + NIC, same root (impossible) | PASS (stays Pending) | — |
| S5x | 2 GPUs + NIC, NO constraint (baseline) | info | split roots in **4 of 6 runs** (n1: gpu-0@:00 + gpu-1@:80; n3: 3 roots) |
| S3a/b/c | GPU partition 8–24Gi; 1 / 4 / 9 claims | PASS | n4: 1 / 4 / 8 allocated, 9th Pending (only 8 slices) |
| S3d | 2 × 16Gi sharing one GPU | PASS | both on n5 gpu-0, each consumed memory 16Gi / compute 20 |
| S3e | 2 × 48Gi | PASS | 1 allocated (48+48 > 80Gi), 1 Pending |
| F1 | fragmentation: 2 GPUs held on n1 :00, 2 GPUs + NIC pinned to n1 | PASS | the remaining gpu-4, gpu-6 + nic-0 on :00 |
| F2 | 3 GPUs held on n1 :00 and n2 :00 | PASS (Pending) | no root has 2 free GPUs + a NIC |
| F1u | as F1, not pinned (info) | info | default DRA chose the intact n2 in 6/6 runs |
| Parked | NVLink domain (slide scenario 1), mixed generation (slide scenario 4) | — | need a driver patch (planned) |

### 6.2 DRA capability matrix (Phase 1)
**Group A, core claim shapes: 10/10 PASS**
| ID | Shape | Result |
|---|---|---|
| A1/A2 | `allocationMode: All` (on n2 / any node) | all 4 GPUs of n2 / all 4 GPUs of n3, which sit on 4 different roots |
| A3 | 2 requests (1 + 2 GPUs) in one claim | 3 distinct GPUs, n1, split across roots |
| A4/A5 | CEL on attribute `index==3` / on `pcieRoot==pci0000:90` | n1 gpu-3 / only n3 gpu-3 |
| A6 | ResourceClaimTemplate, 2 pods | 2 generated claims, different GPUs |
| A7/A8/A9 | 1 claim shared by 2 containers / 2 pods / init + main | same GPU everywhere; claim's reservedFor = 2 pods |
| A10 | opaque driver config (TimeSlicing / SpacePartitioning) | driver injected `SHARING_STRATEGY` per GPU |

**Group C, impossible claims: 5/5 correctly refused**
| ID | Claim | Scheduler message |
|---|---|---|
| C1 | 9 GPUs (max 8) | generic: "cannot allocate all claims" |
| C2 | CEL model == H100 | generic |
| C3 | missing DeviceClass | specific: "device class topo-missing does not exist" |
| C4 | GPU on :10 + NIC with matchAttribute | generic |
| C5 | `All` on n2 while 1 GPU is held | generic |
- Finding: apart from a missing DeviceClass, **the scheduler never says which constraint failed**, so the generator must check feasibility itself.

**Group B, advanced features (on by default): 10/10 PASS**
| ID | Feature | Result |
|---|---|---|
| B1a/b | `firstAvailable` fallback / preference | `gpus/any` / `gpus/latest` |
| B1c | `firstAvailable` [5 GPUs, else 2] + NIC same root | fell back to 2 GPUs + NIC on n1 :00 |
| B2a | admin access | allocated the **same 4 in-use GPUs**; `DRA_ADMIN_ACCESS=true` |
| B2b | admin access in an unlabelled namespace | the API rejected it (needs the `resource.kubernetes.io/admin-access` label) |
| B3a | device taint NoSchedule | tolerating claim Running, other Unschedulable |
| B3b | device taint NoExecute | non-tolerating pod evicted in about 1 s |
| B3c | `tolerationSeconds: 20` | alive at 10 s, evicted 21.6 s after the taint |
| B8a/b | NIC bandwidth sharing | 10G + 5G claims share nic-0 / 2 × 60G: second Pending |

## 7. Claim generator (Gap 1), `claimgen.py`
- **Input:** task spec (class `training | io_heavy | inference | generic`, gpus, gpu_memory_gi, needs_nic, locality `required | preferred`).
- **Three steps:**
  1. A profile table (what each class is sensitive to, plus a ladder of placements).
  2. Capability discovery from the live DeviceClasses and ResourceSlices: unpublished attributes are dropped, with the reason.
  3. Emit the claim: `required` gives one strict alternative; `preferred` gives a `firstAvailable` ladder.
- **Ladders:** training: NVLink → same root → node. io_heavy: GPUs + NIC on the same root → node. inference: smallest fitting partition → shared GPU (compute in proportion to memory) → whole GPU.
- **Rule:** the GPU count is never changed, only how close the devices are.
- **Golden tests G1–G11: 11/11 PASS live.**
  - G1 and G2 are byte-identical to the hand-written S5b and S5d claims.
  - G3: 5 GPUs + NIC preferred falls back to `gpus/node` on n1.
  - G5: training 4 GPUs gives NVLink "dropped: not published", then same root on n2.
  - G7: inference 16Gi gets a 20Gi partition on n4.
  - G8: 50Gi gets a shared GPU on n5 (compute 63).
  - G11: memory floor 100Gi stays Pending.
- **Verified:** a constraint on a `firstAvailable` alternative that is not chosen is ignored by the scheduler.

## 8. Scoring algorithms (Gap 2), `scoring/*.py`
- plain_first_fit (no generator), dra_default (stock DRA + generator), random_fit, topology_first, best_fit, **frag_aware** (`quality − 0.5·fragmentation_penalty`).
- Quality is the bottleneck bandwidth from a cost table (same root 25 vs crossing roots 10, illustrative). Fragmentation is the loss of free capacity for 2/4-GPU same-root and 8-GPU same-node job shapes.
- Enforcement: claim = `firstAvailable [pick1, pick2, pick3 (pinned by uuid), root, node]`.

## 9. Simulation results (50 seeds × 60 jobs; paired difference vs dra_default, mean ± 95% CI)
Medium load:
| arm | Δ mean wait | Δ strict-job wait | Δ multi-GPU on 1 root (pts) | Δ free capacity |
|---|---|---|---|---|
| plain_first_fit | −3.30 ± 1.90 | −7.23 ± 2.75 | **−37.75 ± 3.10** | +0.02 ± 0.15 |
| topology_first | **+4.91 ± 2.53** | −3.35 ± 2.79 | −1.48 ± 2.29 | +0.04 ± 0.18 |
| best_fit | −2.48 ± 1.96 | −2.73 ± 2.54 | +4.82 ± 1.98 | +0.48 ± 0.17 |
| **frag_aware** | **−3.45 ± 2.21** | **−3.19 ± 2.47** | **+4.91 ± 1.51** | **+0.65 ± 0.20** |

Absolute values at medium load:
| arm | mean wait | p95 wait | multi-GPU on 1 root % | GPU+NIC same root % | free capacity | strict violated / run |
|---|---|---|---|---|---|---|
| plain_first_fit | 22.8 | 156.6 | 26.6 | 42.9 | 2.29 | 8.44 |
| dra_default | 26.1 | 165.6 | 64.3 | 78.1 | 2.26 | 0 |
| random_fit | 23.8 | 138.2 | 52.4 | 57.1 | 2.39 | 0 |
| topology_first | 31.0 | 228.3 | 62.8 | 78.2 | 2.30 | 0 |
| best_fit | 23.7 | 149.6 | 69.2 | 78.9 | 2.75 | 0 |
| frag_aware | 22.7 | 147.9 | 69.2 | 78.8 | 2.92 | 0 |

High load (paired vs dra_default): frag_aware Δ mean wait −2.25 ± 1.46, Δ p95 −10.50 ± 8.02, Δ on 1 root +5.41 ± 2.85 pts, Δ capacity +0.25 ± 0.13. plain_first_fit Δ on 1 root −35.46 ± 2.96 pts, strict violated 9.0 per run.

λ sweep (high load): λ 0 → 2 raises free capacity 1.25 → 1.43 and lowers on-1-root 65.8 → 62.3%.

Headline:
1. The generator's claims raise same-root placement from about 27% to about 64% (+35–38 points) and prevent about 9 strict-job violations per run, at the cost of about 3 time units more average wait.
2. frag_aware reduces wait 13% and strict-job wait 23%, and keeps 29% more capacity free, compared with default DRA (medium load).
3. Greedy topology-only scoring hurts (p95 wait +63).

## 10. Live scoring demo (real scheduler)
Setup: 1 GPU held on n2 → job1 (2 GPUs + NIC, preferred) → probe (4 GPUs + NIC, strict: only n1 :00 fits).
| Arm | job1 placement | probe | pick honoured |
|---|---|---|---|
| default DRA (SC1) | n1 :00 gpu-0, gpu-2 | Pending | — |
| frag_aware (SC2) | n2 gpu-1, gpu-2 = `gpus/pick1` | **Running** (n1 :00 gpu-0,2,4,6) | **YES** |
| topology_first (SC3) | n1 :00 = `gpus/pick1` | Pending | YES |
- Default DRA repeated 5 more times: job1 on n1 and probe Pending in **6/6 runs**, i.e. the stock scheduler consistently made the harmful choice in this state.
- Proof: **the stock kube-scheduler allocated exactly the external scorer's pinned GPUs**. Ranking was enforced with zero scheduler changes.

## 11. Verified technical facts (useful as a backup slide)
- CEL cannot read `device.name` / `device.pool`, but can pin devices by a published attribute (`uuid`). Checked with server dry-run.
- `firstAvailable` holds at most 8 alternatives (API error at 9).
- `computeScore` (v1.37.0) gives `8 − position` per chosen alternative. The API field documentation still says "DRA does not yet implement scoring" and is out of date.
- The DeviceTaintRule API is `resource.k8s.io/v1` on 1.37 (the upstream examples say v1beta2).
- Device-taint eviction timing is measured from the taint's `timeAdded`, which has whole-second precision.
- Totals: **52 live scenarios, full regression 52/52 PASS** (`results/results-20261104-153254.md`).

## 12. Suggested slides and charts
1. Title.
2. Problem and gaps (section 2).
3. Architecture, revised (section 3): Job/Pod YAML → extractor (next) → claim generator → scorer → `firstAvailable` [pinned picks + ladder] → stock scheduler + DRA.
4. Virtual lab: diagram of n1–n5 with GPUs coloured by PCIe root (table in section 4).
5. Test method (section 5), plus one screenshot of a `results-*.md` table.
6. Slide-scenario results (6.1): table plus a screenshot of a Running pod's `GPU_DEVICE_*` env.
7. DRA capability matrix: three small tables or one summary (A 10/10, B 10/10, C 5/5), with the "scheduler gives no reason" finding.
8. Claim generator: input → three steps → output; G1–G11 results; screenshot of `topo.py gen`.
9. Scoring algorithms: the 6-row table from section 8.
10. **Chart:** grouped bar chart, medium load, metric "multi-GPU on 1 root %" for the 6 arms: 26.6, 64.3, 52.4, 62.8, 69.2, 69.2.
11. **Chart:** paired Δ vs dra_default with error bars (medium): mean wait (plain −3.30±1.90, topology_first +4.91±2.53, best_fit −2.48±1.96, frag_aware −3.45±2.21) and free capacity (frag_aware +0.65±0.20, best_fit +0.48±0.17).
12. Live demo SC1 vs SC2: two-column before/after with screenshots (probe Pending vs Running; `gpus/pick1`).
13. Limitations (no speedup claims, illustrative cost table, mock devices, NVLink parked).
14. Next steps: workload-characteristic extractor (Job/Pod YAML → task spec, hybrid rules + LLM); sensitivity-aware strictness policy (ski-rental wait-or-relax); driver patch for NVLink/NUMA/model; real-GPU cost table.

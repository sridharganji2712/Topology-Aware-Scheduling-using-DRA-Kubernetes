# DRA Virtual Topology Lab: Claude Code brief

Put this file in `~/dra-lab/` next to `topo.py`, `topology.yaml`, `scenarios.yaml` and `bootstrap.sh`. Claude Code loads `CLAUDE.md` automatically when started in that folder (`cd ~/dra-lab && claude`).

## 1. Who and why
- Owner: Ganji Sridhar Babu, M.Tech CSE, NIT Karnataka (advisor Prof. Annappa B.). CS754 Major Project.
- Thesis: **Topology-aware pod scheduling in Kubernetes via DRA ResourceClaim generation and scoring.**
  - Contribution: a *Claim Generator* (task -> topology-aware ResourceClaim) plus a *Scoring/Ranking* module on top of upstream DRA.
- This lab tests **upstream Kubernetes DRA with the real `kubernetes-sigs/dra-example-driver`** (not NVIDIA, not KWOK) on a virtual, laptop-run topology.
- Working rules for the assistant:
  - Research on the internet and check pros and cons before answering. Do not answer from instinct.
  - Confirm a design with the user before broad coding. Deliver in small chunks, step by step, bottom-line first.
  - Never claim a test passed unless you ran it and saw the output.

## 2. Environment (already true on the user's laptop)
- Windows laptop, 16 GB RAM, WSL2 Ubuntu (user `sridhar`), Docker Desktop with WSL integration. `.wslconfig`: 10 GB RAM, 8 CPUs, 4 GB swap.
- Tools are installed by `./bootstrap.sh`: kind v0.33.0, kubectl v1.37.0, helm v3.18.6, and the driver image `local/dra-example-driver:lab` built from the upstream repo clone.
- Cluster: kind `dra-lab`, 1 control plane plus 5 workers, node image `kindest/node:v1.37.0`.
  - DRA is GA. Partitionable devices and consumable capacity are default-on in this version, so no feature gates are set.
- Six kind containers is heavy. Close other heavy apps. If the machine thrashes, remove nodes from `topology.yaml` and run `python3 topo.py up --recreate`.

## 3. What the lab does (no driver patch)
- `topology.yaml` is the only file the user edits. Each node gets two Helm releases of the real driver:
  - `gpu-<node>` (`deviceProfile: gpu`, driver `gpu-<node>.example.com`)
  - `nic-<node>` (`deviceProfile: net`, driver `nic-<node>.example.com`)
  - Each release is pinned to its node with the label `lab-node=<node>`.
- Default topology:

| Node | Mode | Devices |
|---|---|---|
| n1 | plain | 8 GPUs on roots :00 and :80 (even on :00, odd on :80), 1 NIC on :00 |
| n2 | plain | 4 GPUs on :00, 1 NIC on :00 |
| n3 | plain | 4 GPUs on :00 :10 :80 :90, NICs on :80 and :90 |
| n4 | partitioned | 2 GPUs x 4 partitions of 20Gi (plus `gpu-i-full`) |
| n5 | shareable | 1 GPU, consumable capacity |

- Fixed by the unpatched driver: GPU = 80Gi memory / compute 100, model `LATEST-GPU-MODEL`, no NUMA or NVLink attribute. The only topology attribute is `resource.kubernetes.io/pcieRoot`.
- DeviceClasses created by `topo.py`: `topo-gpu` (plain nodes), `topo-nic`, `topo-part` (partitioned), `topo-share` (shareable).

## 4. Scenarios (from the "Scenarios of Benefit" slide)

| ID | What | Expected |
|---|---|---|
| S5a/b/c | 1, 2, 4 GPUs + 1 NIC with `matchAttribute: pcieRoot` | Allocated. n1 or n2 for 2 and 4 GPUs; n3 also works for 1 GPU. |
| S5d | 5 GPUs + NIC on one root | Pending. No root has 5 GPUs. |
| S5x | BASELINE: 2 GPUs + NIC with no constraint | Allocated, but may span roots. Informational only. |
| S3a/b/c | Partition claims (CEL 8-24Gi); 1 / 4 / 9 claims | S3c: 8 allocated, 1 Pending. |
| S3d | 2 x 16Gi share one GPU (consumable capacity) | Both allocated on the same device. |
| S3e | 2 x 48Gi | Only one fits on an 80Gi GPU. |
| F1 | Fragmentation: hold 2 GPUs on n1 :00, then 2 GPUs + NIC pinned to n1 | Allocated on the 2 remaining :00 GPUs. Pinned by `target_node`, so it tests the allocator only, not node choice. |
| F2 | Fragmentation: hold 3 GPUs on n1 :00 and n2 :00, then 2 GPUs + NIC | Pending. No root has 2 free GPUs and a NIC. |

Phase 1 capability matrix, group A (core claim shapes; `run_core` in `topo.py`, one Python kind per feature). All 10 passed live on 2026-11-03 (`results-20261103-160115`):

| ID | Kind | What | Expected |
|---|---|---|---|
| A1/A2 | `alloc_all` | `allocationMode: All`, pinned to n2 / any node | Every GPU of that node |
| A3 | `multi_request` | Two requests (1 + 2 GPUs) in one claim | 3 distinct GPUs, one node |
| A4/A5 | `cel_attr` | CEL on `index == 3` / on `pcieRoot == pci0000:90` | Only matching devices (A5: n3 gpu-3 only) |
| A6 | `claim_template` | ResourceClaimTemplate, 2 pods | 2 generated claims, disjoint GPUs |
| A7/A8/A9 | `shared_claim` | One claim shared by 2 containers / 2 pods / init + main container | Same GPU visible everywhere; A8 pods on one node, `reservedFor` = 2 |
| A10 | `opaque_config` | GpuConfig: TimeSlicing(Long) + SpacePartitioning(10) | The driver injects the matching `GPU_DEVICE_*_SHARING_STRATEGY` env |

Every group A check also confirms that each container's `GPU_DEVICE_*` env equals the claim's allocated devices.

Group C (negative cases, kind `negative`). Each must stay Pending with `PodScheduled=False/Unschedulable`. All 5 passed live on 2026-11-04 (`results-20261104-052147`):

| ID | Case | Scheduler message |
|---|---|---|
| C1 | 9 GPUs in one claim (max node has 8) | generic "cannot allocate all claims" |
| C2 | CEL `model == "H100"` | generic |
| C3 | DeviceClass `topo-missing` | specific: "device class topo-missing does not exist" |
| C4 | GPU on `pci0000:10` + NIC with `matchAttribute` (no NIC on :10) | generic |
| C5 | `allocationMode: All` on n2 while 1 GPU is held (stage `pre` in `run_core`) | generic |

Finding: apart from a missing DeviceClass, the scheduler never says WHICH request, selector or constraint failed. The claim generator must check feasibility itself from the ResourceSlices to explain a rejection.

Group B batch 1 (advanced on-by-default features, no driver change). All 10 passed live on 2026-11-04 (`results-20261104-053331`, B3c re-run `results-20261104-053514`):

| ID | Kind | What | Result |
|---|---|---|---|
| B1a/b | `first_available` | [H100, any] / [LATEST-GPU-MODEL, any] | Fallback picks `gpus/any`; preference picks `gpus/latest` |
| B1c | `first_available` | [5 GPUs, else 2] + NIC, `matchAttribute` pcieRoot | `gpus/two`: 2 GPUs + NIC on one root (n1 :00) |
| B2a | `admin_access` | All of n2's GPUs held, then an `adminAccess` All claim in namespace `lab-admin` (labelled) | Allocated on the SAME in-use GPUs; `DRA_ADMIN_ACCESS=true` |
| B2b | `admin_access` | Same claim, unlabelled namespace (`reject:`) | The API forbids it: needs the `resource.kubernetes.io/admin-access: true` label |
| B3a | `taint` noschedule | DeviceTaintRule NoSchedule on n2 | Tolerating claim Running; the other Unschedulable |
| B3b | `taint` noexecute | Taint after 2 pods run | Non-tolerating pod evicted within about 1s; tolerating pod keeps running |
| B3c | `taint` toleration_seconds | `tolerationSeconds: 20` | Alive at 10s; evicted 21.6s after the taint (2s poll). Measured from the server's `timeAdded`, which has whole-second precision: timing from the client clock gave a false FAIL |
| B8a/b | `nic_share` | 10G/5G + 5G/5G on n2's NIC / 2 x 60G ingress | Both share nic-0, and the injected `NET_DEVICE_0_*_RATE` matches / second claim Unschedulable |

Notes:
- `DeviceTaintRule` is served as `resource.k8s.io/v1` on 1.37; the upstream examples still say `v1beta2`.
- Cleanup now uses `-A` and deletes `devicetaintrule` too: a leftover taint would silently break later n2 scenarios.
- B2 uses namespaces `lab-admin` / `lab-noadmin`, which are left in place.

Next, group B batch 2 needs per-node driver switches: extended resource, device status, health, binding conditions, partitions plus multiple allocations. Group D (alpha gates) is deferred.

- **Parked until a driver patch** (the driver cannot express them): scenario 1 (NVLink domain) and scenario 4 (mixed generation / model / memory tiers). A patch would add NVLink, model, memory and NUMA attributes through a topology file.
- Capacity claims must request compute in proportion to memory (16Gi -> "20", 48Gi -> "60"). Otherwise a memory-only request defaults to full compute and consumes the whole GPU.

## 5. Files
- `topo.py`: all commands (plan, selftest, up, apply, status, show, test, down). The expected results are computed from `topology.yaml` in code.
- `topology.yaml`, `scenarios.yaml`: inputs.
- `bootstrap.sh`: one-time tool and image setup.
- Generated: `build/` (values files, kind config) and `results/` (`.md` and `.json` per test run).

## 6. Run order (give Claude Code these steps)
Run each step, show the output, and stop at the first failure. Diagnose before retrying.

1. **Offline sanity**
   - `python3 topo.py selftest` must end with `selftest: all good`.
   - `python3 topo.py plan` prints the devices and the expected results.
2. **Bootstrap**: `./bootstrap.sh`. Expect it to end with `bootstrap complete`. Slow part: building the driver image.
3. **Cluster up**: `python3 topo.py up`. It ends with `OK: N devices published and match topology.yaml`.
4. **Check**: `python3 topo.py status`.
   - ResourceSlices must say MATCH.
   - Driver pods must be Running (8 expected with the default topology: 5 GPU releases + 3 NIC releases, since n4 and n5 have no NIC).
5. **Manual claim**
   - `python3 topo.py show S5b > /tmp/s5b.yaml`, then `kubectl --context kind-dra-lab apply -f /tmp/s5b.yaml`.
   - Create a pod that uses it (`pod_obj` in `topo.py` is the template). Inspect the allocation:
     `kubectl --context kind-dra-lab get resourceclaim -o yaml`
6. **Full test**: `python3 topo.py test` (or `test S5b S3c` for a subset; add `--keep` to leave the last objects in place).
   - Results are in `results/results-<timestamp>.md`.
   - Report a table of PASS/FAIL per scenario with the chosen node, devices and roots.
7. **Edit the topology and re-test**: change `topology.yaml`, run `python3 topo.py apply` (Helm upgrade, no cluster rebuild), then `python3 topo.py test`. Adding or removing nodes needs `python3 topo.py up --recreate`.
8. **Teardown**: `python3 topo.py down`.

## 7. Verification status
Verified live on 2026-11-03 (run `results-20261103-141702`: 10/10 PASS; F1/F2 in `results-20261103-150710`):
- The CEL memory-range expression for S3a-c works.
- `helm upgrade --wait` works with two releases per node (GPU + NIC) in the shared `dra-example-driver` namespace.
- The pinned kind node image digest for `v1.37.0` works.
- The env-injection regex (`GPU_DEVICE_*=gpu-...`) matches the driver's output.

Still limited:
- On NICs, only allocation and pod Running are checked (the NIC rate env vars appear only when bandwidth is requested).
- `run_fragmentation` does not run the env-injection check.
- S5x placement varies run to run: 3 of 5 repeats split roots on n1, 2 landed on one root on n2, and 1 earlier run spread across 3 roots on n3.
- Live feature gates (read from apiserver metrics): DRA admin access, prioritized list, device taints and taint rules, extended resource, device status, partitionable devices, consumable capacity, binding conditions and health status are ON. `DRAWorkloadResourceClaims`, `GenericWorkload`, `DRANodeAllocatableResources`, `DRAListTypeAttributes` and `DRAFractionalCapacityRange` are OFF.

## 8. Troubleshooting
- `Docker is not running`: start Docker Desktop and enable WSL integration.
- Driver pod `ImagePullBackOff`: the image was not loaded into kind. Run `kind load docker-image local/dra-example-driver:lab --name dra-lab`.
- Slices do not match: `kubectl --context kind-dra-lab -n dra-example-driver logs ds/gpu-n1-dra-example-driver --all-containers` (or list pods with `get pods` first).
- Claim stays Pending when it should allocate: `kubectl --context kind-dra-lab describe pod p-<claim>`, and check the scheduler's message and the DeviceClass CEL.
- Windows line endings in copied files: `sed -i 's/\r$//' *`.
- Out of memory: reduce nodes, or raise `.wslconfig` memory.

## 9. Next phase (design first, do NOT code until the user confirms)
The immediate next step is a **claim-generator black box**: a task description goes in, a suitable ResourceClaim comes out.
- Input: a task spec (number of GPUs, memory per GPU, needs fast network or NIC, tolerates sharing or slicing, and so on).
- Output: a ResourceClaim (and DeviceClass or CEL) in the shapes used by the scenarios above:
  - multi-GPU + NIC -> two requests plus a `matchAttribute: pcieRoot` constraint
  - small inference -> a partition-range CEL claim
  - tiny jobs -> a consumable-capacity claim with proportional compute
- It reads the live ResourceSlices to know which attributes and drivers exist, and builds per-driver CEL (OR chains guarded by `device.driver == D &&`, since capacity and attribute domains are driver-specific).
- Then a scorer that ranks feasible allocations (for example fewer roots, least fragmentation, tightest slice). KEP-5732 covers node-level topology and defers its DRA part, so this thesis work is complementary.
- Propose the design as short bullets and wait for approval before building.

### Status (2026-11-04): chunk 2 built — `claimgen.py` (approved design)
- Input: `tasks/*.yaml` task spec (`class: training|io_heavy|inference|generic`, `gpus`, `gpu_memory_gi`, `needs_nic`, `nic_bandwidth_g`, `min_memory_gi`, `locality: required|preferred`). Run: `python3 topo.py gen tasks/train-4gpu.yaml` (live discovery; `--offline` reads topology.yaml).
- `Caps`: device kinds come from the DeviceClasses (`topo-gpu/nic/part/share`); attributes and memory come from the ResourceSlices. The partition "full" device (each driver's largest size) is not treated as a slice.
- Ladders: training nvlink → root → node; io_heavy root (GPUs + NIC) → node; inference partition → share (compute proportional) → whole. `preferred` = a `firstAvailable` ladder with constraints on `gpus/<step>`; `required` = only the best enforceable step. The GPU count never changes.
- NVLink attribute name reserved for the driver patch: `topology.lab.example.com/nvlinkDomain`. It must be ONE shared domain, because matchAttribute needs an identical qualified name on all devices.
- Golden tests G1–G11 (`kind: generated`): selftest checks alternatives/dropped steps, and G1/G2 are structurally identical to the hand-written S5b/S5d. Live 11/11 PASS (`results-20261104-105918`).
- Verified live: a constraint on a subrequest that is NOT chosen is ignored (G3, G6 fall back to `gpus/node`).
- Next chunks: 3 feasibility check with specific reasons (H2) → 4 scorer with enforcement (pinned first alternative) → 5 offline-sim harness, checked live → 6 driver patch.

### Verified facts for the scorer (2026-11-04, live dry-runs + v1.37.0 source)
- CEL selectors CANNOT use `device.name` / `device.pool` (compile error). They CAN pin exact devices through published attributes: `device.driver == "gpu-n2.example.com" && device.attributes["gpu-n2.example.com"].uuid in [...]` (accepted). The example driver publishes `uuid` and `index`, so pinning needs no driver patch.
- `firstAvailable` allows at most 8 alternatives (API: "must have at most 8 items"), so the scorer emits up to 7 pinned placements plus a generic fallback.
- Scheduler scoring: `pkg/scheduler/framework/plugins/dynamicresources/dynamicresources.go` (v1.37.0) `computeScore` adds `FirstAvailableDeviceRequestMaxSize - i` per allocated subrequest (i = position), summed over claims, then `DefaultNormalizeScore`. This is a preference combined with the other plugins' scores, not a guarantee. NOTE: the API field doc still says "DRA does not yet implement scoring": it is stale, so cite the code.
- Design rule (agreed): inferred needs produce only soft preferences (a ladder); `locality: required` comes only from explicit evidence (e.g. a Job annotation). Fallbacks relax topology only, never count or memory.

### Status (2026-11-04): scoring built and evaluated
- `scoring/*.py`: plain_first_fit, dra_default, random_fit, topology_first, best_fit, frag_aware (`quality − 0.5·frag_penalty`); `scoring/enforce.py` gives `firstAvailable [pick1..3 pinned by uuid, generator ladder]`; `topo.py score <task>`.
- `simulate.py` (50 seeds × 60 jobs, paired 95% CI, seeded and reproducible) → `results/scoring-20261104-151349.md`. Medium load, frag_aware vs dra_default: wait −3.45 ± 2.21, on-1-root +4.9 pts, capacity +0.65 ± 0.20; plain claim −38 pts on-1-root; topology_first p95 +63 (greedy hurts).
- Live SC1–SC3: the stock scheduler allocates the scorer's `gpus/pick1` exactly. Default DRA put job1 on n1 and left the probe Pending in 7/7 runs; frag_aware → n2, probe Running. F1u: default chose the intact n2 in 6/6 runs. Full regression 52/52 (`results-20261104-153254`).
- Docs: `docs/01-manual-testing-guide.md` (hand-run steps with screenshots, dry-run verified), `docs/02-scoring-comparison.md`, `docs/03-slides-raw-data.md`. Manual YAMLs: `manual/` (label `lab=manual`, regenerate with `manual/make_manual.py`).

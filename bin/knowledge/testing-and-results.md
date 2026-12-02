# Testing scenarios and results

*One file with every test the lab runs and every result: the 52 live scenario definitions, how they are run and
judged, the offline test suite, the feasibility-check cases, and the full result reports (live cluster, scorer
simulation, strictness experiments). Result reports are embedded verbatim (headings shifted down two levels).*

## 1. How testing works

### 1.1 Live scenarios (`python3 topo.py test [IDs] [--keep]`)
- Each scenario in `scenarios.yaml` has a **kind** (what is tested) and parameters. The expected outcome is
  **computed from `topology.yaml`** (or stated as a golden value for the generator tests), so editing the topology
  keeps every test meaningful.
- Runners: `run_scenario` (topology claims S5, partitions/sharing S3), `run_fragmentation` (holds then target: F),
  `run_core` (groups A, B, C, G; supports a `pre` stage for holds, other namespaces, and an expected API rejection),
  `run_taint` (device taints B3), `run_score_demo` (hold -> scored job -> strict probe: SC).
- Every pod runs `busybox:1.36` with `env; sleep 9999`, so the container's environment shows which devices the driver
  injected.
- **A PASS requires all of:** (1) the allocation is as expected, or the claim stays Pending with the pod marked
  `PodScheduled=False, reason=Unschedulable` (proof that the scheduler decided); (2) the pod is Running; (3) every
  container's `GPU_DEVICE_*` / NIC environment equals exactly the allocated devices; plus per-kind checks (roots,
  chosen alternative such as `gpus/two`, consumed capacity, `adminAccess`, eviction timing).
- Settle rule: wait until every target pod is Running or Unschedulable (max 150 s). Cleanup before and after each
  scenario deletes `pod,resourceclaim,resourceclaimtemplate,devicetaintrule -A -l lab=test`.
- Output: `results/results-<time>.md` and `.json` (section 4.1 is the latest full run).

### 1.2 Scenario groups

| Group | IDs | What it tests |
|---|---|---|
| Scenarios of Benefit (proposal slide) | S5a–d, S5x, S3a–e | GPU + NIC on one PCIe root; baseline without constraint; partitions; capacity sharing |
| Fragmentation | F1, F1u, F2 | Holds that fragment roots, then a topology-constrained job |
| A: core claim shapes | A1–A10 | allocationMode All, multiple requests, CEL, templates, shared claims, opaque config |
| C: impossible claims | C1–C5 | Must stay Pending with Unschedulable |
| B: advanced features | B1a–c, B2a–b, B3a–c, B8a–b | firstAvailable, admin access, device taints, NIC bandwidth |
| G: claim generator golden tests | G1–G11 | Generated claims (G1/G2 structurally identical to hand-written S5b/S5d) |
| SC: scorer demo | SC1–SC3 | Default DRA vs pinned frag_aware vs pinned topology_first, followed by a strict probe |

### 1.3 Offline checks
- `python3 topo.py selftest`: recomputes every scenario's expectation from `topology.yaml`, checks the generator's
  golden alternatives/dropped steps (and G1/G2 == S5b/S5d), and that every Helm key exists in the chart ->
  `selftest: all good`.
- `.venv/bin/python -m pytest -q`: **134 passed** (2026-11-24, 37 s):

| Test file | Test functions | What it covers |
|---|---|---|
| `tests/test_consistency.py` | 3 | FU4: explain.py and scoring/inventory.py must agree on the plain nodes (n1-n3). |
| `tests/test_estimate.py` | 12 | Phase 3: runtime estimation chain and simulator noise (plan §2.3, §7.1). |
| `tests/test_existing_arms.py` | 1 | Rule 4 of plan 07: existing arms must not change. Re-running E1 for A, B, C, D, F (50 seeds x 60 tasks, both loads) must give exactly the numbers of `strictness-20261122-134924.json` |
| `tests/test_explain.py` | 20 | Phase 1: feasibility check (explain.py). Golden reasons (plan §5) + positive control against the live run. |
| `tests/test_holm.py` | 4 | FU3: p-values and Holm-Bonferroni. |
| `tests/test_new_policies.py` | 10 | FU5 (D+, queue-aware E[wait]) and FU6 (F_r, randomized ski-rental) unit tests. |
| `tests/test_regression.py` | 3 | Reproducibility guard (plan rule 4 / E5): with --perf-model off --policy immediate, simulate.py must reproduce `scoring-20261104-151349.md` exactly |
| `tests/test_strictness.py` | 19 | Phase 2: performance model, policies, guards, expected wait, determinism (plan §7.1). |
| `tests/test_subgroups.py` | 4 | FU2: subgroup analysis (post-hoc): definitions, shares, per-seed decomposition, c = 0 neutrality. |

(134 counts parametrized cases.) Guards that must stay green after every change: the legacy simulation reproduces
`scoring-20261104-151349.md` exactly; adding policies never changes existing results ("rule 4").

### 1.4 Feasibility-check cases (`python3 topo.py explain <ID> --offline`)

| Case | Reason produced |
|---|---|
| C1 | n1 `count`: only 8 matching device(s), request needs 9 (n2, n3: only 4); n4/n5 `class_cel` |
| C2 | n1–n3 `selector`: selector matches 0 of 8 / 4 / 4 topo-gpu devices |
| C3 | all nodes `deviceclass`: DeviceClass topo-missing does not exist |
| C4 | n3 `constraint`: matchAttribute pcieRoot over [gpus, nic]: best pci0000:10: gpus 1/1, nic 0/1 |
| C5 | n2 `allocated`: allocationMode All: 1 of 4 matching devices already allocated |
| S5d / G2 | n1 `constraint`: best pci0000:00: gpus 4/5, nic 1/1; n2, n3 `count`: only 4 matching, needs 5 |
| F2 | n1/n3 `constraint` (gpus 1/2 on the best root); n2 `allocated`: 1 free, needs 2 |
| G11 | n1–n3 `selector`: matches 0 (memory >= 100Gi; all GPUs are 80Gi) |
| S3c | 9th claim: n4 `allocated`: 8 of 8 matching devices already allocated |
| S3e | n5 `capacity`: 32Gi memory left on gpu-0, less than 48Gi requested |
| B8b | n2 `capacity`: 40G ingressBandwidth left on nic-0, less than 60G requested |
| B2b | all nodes `admission`: adminAccess requires the label resource.kubernetes.io/admin-access=true on namespace lab-noadmin |
| B3a | n2 `taint`: 4 of 4 free devices carry the untolerated taint lab.example.com/unhealthy=true:NoSchedule |

Controls against the live results: **positive 63/63** (allocated claims feasible on their live node), **negative
15/15** (Pending claims infeasible); the scheduler itself gave a specific reason for 1 of the 15 (C3). Consistency:
`explain.py` and the scorer model agree on 4,500 per-node verdicts.

## 2. Summary of results

| What | Result | Report |
|---|---|---|
| Live scenarios (all groups) | **52/52 PASS** (2026-11-04 and 2026-11-05) | section 4.1 |
| S5x baseline without constraint | Split roots in 4 of 6 early runs | `results-20261103-14*` (history) |
| Scorer demo repeatability | Default DRA blocked the strict probe in 7/7 runs; frag_aware's pinned pick honoured exactly | section 4.2 |
| H1 (generator vs plain claim) | Multi-GPU on one root 64.3% vs 26.6%; strict violations 0 vs 8.44/run | section 4.3 |
| H3 (frag_aware vs default DRA, medium) | wait -3.45 ± 2.21, strict wait -3.19 ± 2.47, on-1-root +4.91 ± 1.51, capacity +0.65 ± 0.20 | section 4.3 |
| H2 (feasibility reasons) | 15/15 Pending claims explained; controls 63/63 and 15/15 | section 1.4 |
| H4 (wait vs fall back) | All jobs, high load: D -3.15 ± 1.66 (Holm p = 0.0002), D+ -2.87 ± 1.64; two-tier jobs, medium: D+ -4.55 ± 2.44 (-7.9%) | section 4.4 |

## 3. All scenario definitions (`scenarios.yaml`, verbatim)

`scenarios.yaml`

````yaml
# Scenarios from the "Scenarios of Benefit" slide that the unpatched driver can express.
# Expected results are COMPUTED from topology.yaml, so edit the topology freely.
#
#   kind: gpu_nic          slide scenarios 5 and 2 (NIC stands in for "the memory/IO device")
#         gpus: G          GPUs and 1 NIC must share one pcieRoot; GPUs only from plain nodes
#         constrain: false   baseline without the matchAttribute (shows what plain DRA does)
#   kind: partition_slice  slide scenario 3 via partitions (KEP-4815)
#         slices, min_gi, max_gi, claims   each claim wants `slices` partitions of min..max Gi
#   kind: capacity_share   slide scenario 3 via consumable capacity (KEP-5075)
#         claims_gi: [..]  one claim per entry, all the same size (memory Gi; compute scaled)
#
# Parked until the driver patch: scenario 1 (NVLink domain), scenario 4 (model / memory tiers).
scenarios:
  - {id: S5a, kind: gpu_nic, title: "1 GPU + NIC on the same PCIe root", gpus: 1}
  - {id: S5b, kind: gpu_nic, title: "2 GPUs + NIC on the same PCIe root", gpus: 2}
  - {id: S5c, kind: gpu_nic, title: "4 GPUs + NIC on the same PCIe root", gpus: 4}
  - {id: S5d, kind: gpu_nic, title: "5 GPUs + NIC on one root (no such root: must stay Pending)", gpus: 5}
  - {id: S5x, kind: gpu_nic, constrain: false, gpus: 2, title: "BASELINE: 2 GPUs + NIC, NO constraint (plain first-fit DRA)", info_only: true}
  - id: F1
    kind: fragmentation
    title: "Fragmentation: 2 GPUs occupied on n1 :00; target fits on the same root"
    gpus: 2
    target_node: n1
    occupy: [{node: n1, root: pci0000:00, gpus: 2}]
  - id: F1u
    kind: fragmentation
    title: "Fragmentation, NOT pinned: 2 GPUs held on n1 :00; where does default DRA put 2 GPUs + NIC? (info)"
    gpus: 2
    info_only: true
    occupy: [{node: n1, root: pci0000:00, gpus: 2}]
  - id: F2
    kind: fragmentation
    title: "Fragmentation: 3 GPUs occupied on each eligible :00 root; target stays Pending"
    gpus: 2
    occupy:
      - {node: n1, root: pci0000:00, gpus: 3}
      - {node: n2, root: pci0000:00, gpus: 3}
  # ---- Phase 1, group A: core DRA claim shapes (plain GPU nodes). Exact count + matchAttribute are covered by S5.
  - {id: A1, kind: alloc_all, title: "allocationMode All: every GPU of node n2", node: n2}
  - {id: A2, kind: alloc_all, title: "allocationMode All, no node given: all GPUs of whichever node is picked"}
  - {id: A3, kind: multi_request, title: "one claim, two requests (1 + 2 GPUs): 3 distinct GPUs on one node", counts: [1, 2]}
  - {id: A4, kind: cel_attr, title: "CEL on a driver attribute: index == 3", index: 3}
  - {id: A5, kind: cel_attr, title: "CEL on topology: pcieRoot == pci0000:90 (only n3 gpu-3)", root: "pci0000:90"}
  - {id: A6, kind: claim_template, title: "ResourceClaimTemplate: 2 pods get 2 separate claims and different GPUs", pods: 2}
  - {id: A7, kind: shared_claim, title: "one claim shared by 2 containers of one pod", mode: containers}
  - {id: A8, kind: shared_claim, title: "one claim shared by 2 pods", mode: pods}
  - {id: A9, kind: shared_claim, title: "one claim shared by an init container and the main container", mode: init}
  - {id: A10, kind: opaque_config, title: "opaque driver config: TimeSlicing on one GPU, SpacePartitioning(10) on another", node: n2}
  # ---- Phase 1, group C: negative cases. Must stay Pending with PodScheduled=Unschedulable (scheduler reason recorded).
  - {id: C1, kind: negative, case: count, title: "9 GPUs in one claim (largest node has 8)", gpus: 9}
  - {id: C2, kind: negative, case: cel_model, title: "CEL model == H100 (every mock GPU is LATEST-GPU-MODEL)", model: H100}
  - {id: C3, kind: negative, case: class, title: "DeviceClass that does not exist", device_class: topo-missing}
  - {id: C4, kind: negative, case: constraint, title: "GPU on pci0000:10 + NIC with matchAttribute (no NIC on :10)", root: "pci0000:10"}
  - {id: C5, kind: negative, case: all_busy, title: "allocationMode All on n2 while 1 of its GPUs is held", node: n2}
  # ---- Phase 1, group B (batch 1): advanced features, on by default, no driver change
  - id: B1a
    kind: first_available
    title: "firstAvailable fallback: [H100, any GPU] -> 2nd choice"
    alternatives: [{name: h100, model: H100}, {name: any}]
  - id: B1b
    kind: first_available
    title: "firstAvailable preference: [LATEST-GPU-MODEL, any GPU] -> 1st choice"
    alternatives: [{name: latest, model: LATEST-GPU-MODEL}, {name: any}]
  - id: B1c
    kind: first_available
    title: "firstAvailable + topology: [5 GPUs, else 2 GPUs] + NIC on one root -> 'two'"
    nic: true
    alternatives: [{name: five, count: 5}, {name: two, count: 2}]
  - {id: B2a, kind: admin_access, labeled: true, node: n2, title: "admin access: All on n2 while its GPUs are held (labelled namespace)"}
  - {id: B2b, kind: admin_access, labeled: false, node: n2, reject: "admin-access", title: "admin access in an unlabelled namespace: API must reject"}
  - {id: B3a, kind: taint, mode: noschedule, node: n2, title: "DeviceTaintRule NoSchedule on n2: tolerating claim runs, other Unschedulable"}
  - {id: B3b, kind: taint, mode: noexecute, node: n2, title: "DeviceTaintRule NoExecute on n2: running pod without toleration evicted"}
  - {id: B3c, kind: taint, mode: toleration_seconds, seconds: 20, node: n2, title: "NoExecute with tolerationSeconds 20: evicted after ~20s, not before"}
  - {id: B8a, kind: nic_share, node: n2, claims: [[10, 5], [5, 5]], title: "NIC bandwidth: 10G/5G + 5G/5G share n2's one NIC"}
  - {id: B8b, kind: nic_share, node: n2, claims: [[60, 10], [60, 10]], title: "NIC bandwidth: 2 x 60G ingress on a 100G NIC -> 1 Pending"}
  # ---- Claim generator golden tests (claimgen.py). task = what the user states; expect = golden outcome.
  #   alternatives/dropped are checked offline (selftest); alloc/pick/nodes/one_root live (test).
  #   golden: the generated claim must be structurally IDENTICAL to that hand-written scenario's claim.
  - id: G1
    kind: generated
    title: "gen io_heavy 2 GPUs + NIC, locality required == hand-written S5b"
    task: {class: io_heavy, gpus: 2, needs_nic: true, locality: required}
    golden: S5b
    expect: {alternatives: [root], alloc: 1, nodes: [n1, n2], one_root: true}
  - id: G2
    kind: generated
    title: "gen io_heavy 5 GPUs + NIC, required == hand-written S5d (no root has 5: Pending)"
    task: {class: io_heavy, gpus: 5, needs_nic: true, locality: required}
    golden: S5d
    expect: {alternatives: [root], alloc: 0}
  - id: G3
    kind: generated
    title: "gen io_heavy 5 GPUs + NIC, preferred: root impossible -> falls back to node (n1)"
    task: {class: io_heavy, gpus: 5, needs_nic: true, locality: preferred}
    expect: {alternatives: [root, node], alloc: 1, pick: node, nodes: [n1]}
  - id: G4
    kind: generated
    title: "gen io_heavy 2 GPUs + NIC, preferred: same root achievable -> root"
    task: {class: io_heavy, gpus: 2, needs_nic: true, locality: preferred}
    expect: {alternatives: [root, node], alloc: 1, pick: root, nodes: [n1, n2], one_root: true}
  - id: G5
    kind: generated
    title: "gen training 4 GPUs, preferred: NVLink not published (dropped) -> one root"
    task: {class: training, gpus: 4, locality: preferred}
    expect: {alternatives: [root, node], dropped: [nvlink], alloc: 1, pick: root, nodes: [n1, n2], one_root: true}
  - id: G6
    kind: generated
    title: "gen training 8 GPUs, preferred: no root has 8 -> node (n1), count kept at 8"
    task: {class: training, gpus: 8, locality: preferred}
    expect: {alternatives: [root, node], dropped: [nvlink], alloc: 1, pick: node, nodes: [n1]}
  - id: G7
    kind: generated
    title: "gen inference 16Gi, preferred: smallest fitting partition (20Gi) on n4"
    task: {class: inference, gpu_memory_gi: 16, locality: preferred}
    expect: {alternatives: [partition, share, whole], alloc: 1, pick: partition, nodes: [n4]}
  - id: G8
    kind: generated
    title: "gen inference 50Gi, preferred: no 50Gi slice -> shared GPU on n5 (compute 63)"
    task: {class: inference, gpu_memory_gi: 50, locality: preferred}
    expect: {alternatives: [share, whole], dropped: [partition], alloc: 1, pick: share, nodes: [n5]}
  - id: G9
    kind: generated
    title: "gen inference 16Gi, required: partition only"
    task: {class: inference, gpu_memory_gi: 16, locality: required}
    expect: {alternatives: [partition], alloc: 1, nodes: [n4]}
  - id: G10
    kind: generated
    title: "gen generic 1 GPU: plain claim"
    task: {class: generic, gpus: 1}
    expect: {alternatives: [node], alloc: 1, nodes: [n1, n2, n3]}
  - id: G11
    kind: generated
    title: "gen training 2 GPUs, min_memory 100Gi, required: memory floor unmet (all 80Gi) -> Pending"
    task: {class: training, gpus: 2, min_memory_gi: 100, locality: required}
    expect: {alternatives: [root], dropped: [nvlink], alloc: 0}
  # ---- Scorer live demo (scoring/*.py + scoring/enforce.py). hold 1 GPU on n2 -> job1 (2 GPUs + NIC, preferred)
  #      -> probe (4 GPUs + NIC, strict: only n1 :00 can host it). Scorer arms pin their top pick by uuid.
  - id: SC1
    kind: score_demo
    arm: dra_default
    title: "scorer demo, DEFAULT DRA: where does job1 land, and can the strict probe still run? (info)"
    hold: {node: n2, gpus: 1}
    task: {class: io_heavy, gpus: 2, needs_nic: true, locality: preferred}
    probe: {class: io_heavy, gpus: 4, needs_nic: true, locality: required}
  - id: SC2
    kind: score_demo
    arm: frag_aware
    title: "scorer demo, FRAG_AWARE pinned: job1 on n2 keeps n1 :00 intact -> probe runs"
    hold: {node: n2, gpus: 1}
    task: {class: io_heavy, gpus: 2, needs_nic: true, locality: preferred}
    probe: {class: io_heavy, gpus: 4, needs_nic: true, locality: required}
  - id: SC3
    kind: score_demo
    arm: topology_first
    title: "scorer demo, TOPOLOGY_FIRST pinned: job1 breaks n1 :00 -> probe Pending"
    hold: {node: n2, gpus: 1}
    task: {class: io_heavy, gpus: 2, needs_nic: true, locality: preferred}
    probe: {class: io_heavy, gpus: 4, needs_nic: true, locality: required}
  - {id: S3a, kind: partition_slice, title: "right-sized slice: 1 partition of 8-24Gi", slices: 1, min_gi: 8, max_gi: 24, claims: 1}
  - {id: S3b, kind: partition_slice, title: "4 small jobs, 1 slice each", slices: 1, min_gi: 8, max_gi: 24, claims: 4}
  - {id: S3c, kind: partition_slice, title: "9 slice claims, only 8 slices exist (1 stays Pending)", slices: 1, min_gi: 8, max_gi: 24, claims: 9}
  - {id: S3d, kind: capacity_share, title: "2 jobs of 16Gi share one GPU", claims_gi: [16, 16]}
  - {id: S3e, kind: capacity_share, title: "2 jobs of 48Gi: second cannot fit on the 80Gi GPU", claims_gi: [48, 48]}
````

## 4. Full result reports

### 4.1 Live run: all 52 scenarios (`results/results-20261105-025110.md`)

| ID | Scenario | Expected | Got | Result |
|---|---|---|---|---|
| S5a | 1 GPU + NIC on the same PCIe root | 1/1 allocated | 1/1 allocated, 1 running | PASS |
| S5b | 2 GPUs + NIC on the same PCIe root | 1/1 allocated | 1/1 allocated, 1 running | PASS |
| S5c | 4 GPUs + NIC on the same PCIe root | 1/1 allocated | 1/1 allocated, 1 running | PASS |
| S5d | 5 GPUs + NIC on one root (no such root: must stay Pending) | 0/1 allocated | 0/1 allocated, 0 running | PASS |
| S5x | BASELINE: 2 GPUs + NIC, NO constraint (plain first-fit DRA) | 1/1 allocated | 1/1 allocated, 1 running | PASS |
| F1 | Fragmentation: 2 GPUs occupied on n1 :00; target fits on the same root | target allocated | target allocated | PASS |
| F1u | Fragmentation, NOT pinned: 2 GPUs held on n1 :00; where does default DRA put 2 GPUs + NIC? (info) | target allocated | target allocated | PASS |
| F2 | Fragmentation: 3 GPUs occupied on each eligible :00 root; target stays Pending | target Pending | target Pending | PASS |
| A1 | allocationMode All: every GPU of node n2 | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| A2 | allocationMode All, no node given: all GPUs of whichever node is picked | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| A3 | one claim, two requests (1 + 2 GPUs): 3 distinct GPUs on one node | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| A4 | CEL on a driver attribute: index == 3 | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| A5 | CEL on topology: pcieRoot == pci0000:90 (only n3 gpu-3) | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| A6 | ResourceClaimTemplate: 2 pods get 2 separate claims and different GPUs | 2/2 allocated, 2 running | 2/2 allocated, 2 running | PASS |
| A7 | one claim shared by 2 containers of one pod | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| A8 | one claim shared by 2 pods | 1/1 allocated, 2 running | 1/1 allocated, 2 running | PASS |
| A9 | one claim shared by an init container and the main container | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| A10 | opaque driver config: TimeSlicing on one GPU, SpacePartitioning(10) on another | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| C1 | 9 GPUs in one claim (largest node has 8) | 0/1 allocated, 0 running | 0/1 allocated, 0 running | PASS |
| C2 | CEL model == H100 (every mock GPU is LATEST-GPU-MODEL) | 0/1 allocated, 0 running | 0/1 allocated, 0 running | PASS |
| C3 | DeviceClass that does not exist | 0/1 allocated, 0 running | 0/1 allocated, 0 running | PASS |
| C4 | GPU on pci0000:10 + NIC with matchAttribute (no NIC on :10) | 0/1 allocated, 0 running | 0/1 allocated, 0 running | PASS |
| C5 | allocationMode All on n2 while 1 of its GPUs is held | 1/2 allocated, 1 running | 1/2 allocated, 1 running | PASS |
| B1a | firstAvailable fallback: [H100, any GPU] -> 2nd choice | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| B1b | firstAvailable preference: [LATEST-GPU-MODEL, any GPU] -> 1st choice | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| B1c | firstAvailable + topology: [5 GPUs, else 2 GPUs] + NIC on one root -> 'two' | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| B2a | admin access: All on n2 while its GPUs are held (labelled namespace) | 2/2 allocated, 2 running | 2/2 allocated, 2 running | PASS |
| B2b | admin access in an unlabelled namespace: API must reject | API rejects (message has 'admin-access') | rejected | PASS |
| B3a | DeviceTaintRule NoSchedule on n2: tolerating claim runs, other Unschedulable | untolerated Unschedulable, tolerated Running | untolerated Pending, tolerated Running | PASS |
| B3b | DeviceTaintRule NoExecute on n2: running pod without toleration evicted | untolerated evicted, tolerated Running | untolerated evicted, tolerated Running | PASS |
| B3c | NoExecute with tolerationSeconds 20: evicted after ~20s, not before | alive at 10s, evicted >= 20s after taint | alive at 10s: True, evicted 21.7s after taint | PASS |
| B8a | NIC bandwidth: 10G/5G + 5G/5G share n2's one NIC | 2/2 allocated, 2 running | 2/2 allocated, 2 running | PASS |
| B8b | NIC bandwidth: 2 x 60G ingress on a 100G NIC -> 1 Pending | 1/2 allocated, 1 running | 1/2 allocated, 1 running | PASS |
| G1 | gen io_heavy 2 GPUs + NIC, locality required == hand-written S5b | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| G2 | gen io_heavy 5 GPUs + NIC, required == hand-written S5d (no root has 5: Pending) | 0/1 allocated, 0 running | 0/1 allocated, 0 running | PASS |
| G3 | gen io_heavy 5 GPUs + NIC, preferred: root impossible -> falls back to node (n1) | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| G4 | gen io_heavy 2 GPUs + NIC, preferred: same root achievable -> root | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| G5 | gen training 4 GPUs, preferred: NVLink not published (dropped) -> one root | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| G6 | gen training 8 GPUs, preferred: no root has 8 -> node (n1), count kept at 8 | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| G7 | gen inference 16Gi, preferred: smallest fitting partition (20Gi) on n4 | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| G8 | gen inference 50Gi, preferred: no 50Gi slice -> shared GPU on n5 (compute 63) | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| G9 | gen inference 16Gi, required: partition only | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| G10 | gen generic 1 GPU: plain claim | 1/1 allocated, 1 running | 1/1 allocated, 1 running | PASS |
| G11 | gen training 2 GPUs, min_memory 100Gi, required: memory floor unmet (all 80Gi) -> Pending | 0/1 allocated, 0 running | 0/1 allocated, 0 running | PASS |
| SC1 | scorer demo, DEFAULT DRA: where does job1 land, and can the strict probe still run? (info) | job1 Running | job1 on n1; probe Pending | PASS |
| SC2 | scorer demo, FRAG_AWARE pinned: job1 on n2 keeps n1 :00 intact -> probe runs | job1 = pinned pick on n2; probe Running | job1 on n2; probe Running | PASS |
| SC3 | scorer demo, TOPOLOGY_FIRST pinned: job1 breaks n1 :00 -> probe Pending | job1 = pinned pick on n1; probe Pending | job1 on n1; probe Pending | PASS |
| S3a | right-sized slice: 1 partition of 8-24Gi | 1/1 allocated | 1/1 allocated, 1 running | PASS |
| S3b | 4 small jobs, 1 slice each | 4/4 allocated | 4/4 allocated, 4 running | PASS |
| S3c | 9 slice claims, only 8 slices exist (1 stays Pending) | 8/9 allocated | 8/9 allocated, 8 running | PASS |
| S3d | 2 jobs of 16Gi share one GPU | 2/2 allocated | 2/2 allocated, 2 running | PASS |
| S3e | 2 jobs of 48Gi: second cannot fit on the 80Gi GPU | 1/2 allocated | 1/2 allocated, 1 running | PASS |

Placements:

**S5a**
- s5a-0: Running on n3: gpu-2@pci0000:80, nic-0@pci0000:80

**S5b**
- s5b-0: Running on n2: gpu-0@pci0000:00, gpu-1@pci0000:00, nic-0@pci0000:00

**S5c**
- s5c-0: Running on n2: gpu-0@pci0000:00, gpu-1@pci0000:00, gpu-2@pci0000:00, gpu-3@pci0000:00, nic-0@pci0000:00

**S5d**
- s5d-0: Pending  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nod

**S5x**
- s5x-0: Running on n3: gpu-0@pci0000:00, gpu-1@pci0000:10, nic-0@pci0000:80
- INFO co-located on one root: NO (plain first-fit ignores topology)

**F1**
- f1-hold-0: Running on n1: gpu-0, gpu-2@pci0000:00
- f1-0: Running on n1: gpu-4@pci0000:00, gpu-6@pci0000:00, nic-0@pci0000:00

**F1u**
- f1u-hold-0: Running on n1: gpu-0, gpu-2@pci0000:00
- f1u-0: Running on n2: gpu-0@pci0000:00, gpu-1@pci0000:00, nic-0@pci0000:00
- INFO default DRA chose n2 (an intact root)

**F2**
- f2-hold-0: Running on n1: gpu-0, gpu-2, gpu-4@pci0000:00
- f2-hold-1: Running on n2: gpu-0, gpu-1, gpu-2@pci0000:00
- f2-0: Pending  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nod

**A1**
- p-a1-0: Running on n2 (claim a1-0): gpus=gpu-0@pci0000:00, gpus=gpu-1@pci0000:00, gpus=gpu-2@pci0000:00, gpus=gpu-3@pci0000:00

**A2**
- p-a2-0: Running on n3 (claim a2-0): gpus=gpu-0@pci0000:00, gpus=gpu-1@pci0000:10, gpus=gpu-2@pci0000:80, gpus=gpu-3@pci0000:90

**A3**
- p-a3-0: Running on n3 (claim a3-0): r0=gpu-0@pci0000:00, r1=gpu-1@pci0000:10, r1=gpu-2@pci0000:80

**A4**
- p-a4-0: Running on n2 (claim a4-0): gpu=gpu-3@pci0000:00

**A5**
- p-a5-0: Running on n3 (claim a5-0): gpu=gpu-3@pci0000:90

**A6**
- p-a6-0: Running on n3 (claim p-a6-0-g-jm677): gpu=gpu-0@pci0000:00
- p-a6-1: Running on n1 (claim p-a6-1-g-gpcm8): gpu=gpu-0@pci0000:00

**A7**
- p-a7-0: Running on n3 (claim a7-0): gpu=gpu-0@pci0000:00

**A8**
- p-a8-0: Running on n3 (claim a8-0): gpu=gpu-0@pci0000:00
- p-a8-1: Running on n3 (claim a8-0): gpu=gpu-0@pci0000:00

**A9**
- p-a9-0: Running on n3 (claim a9-0): gpu=gpu-0@pci0000:00

**A10**
- p-a10-0: Running on n2 (claim a10-0): ts=gpu-0@pci0000:00, sp=gpu-1@pci0000:00

**C1**
- p-c1-0: Pending  claim c1-0 not allocated  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nodes are available: 6 Preemption is not helpful for scheduling.

**C2**
- p-c2-0: Pending  claim c2-0 not allocated  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nodes are available: 6 Preemption is not helpful for scheduling.

**C3**
- p-c3-0: Pending  claim c3-0 not allocated  0/6 nodes are available: request gpu: device class topo-missing does not exist. preemption: 0/6 nodes are available: 6 Preemption is not helpful for scheduling.

**C4**
- p-c4-0: Pending  claim c4-0 not allocated  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nodes are available: 6 Preemption is not helpful for scheduling.

**C5**
- p-c5-hold: Running on n2 (claim c5-hold): gpu=gpu-0@pci0000:00
- p-c5-0: Pending  claim c5-0 not allocated  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nodes are available: 6 Preemption is not helpful for scheduling.

**B1a**
- p-b1a-0: Running on n3 (claim b1a-0): gpus/any=gpu-0@pci0000:00

**B1b**
- p-b1b-0: Running on n3 (claim b1b-0): gpus/latest=gpu-0@pci0000:00

**B1c**
- p-b1c-0: Running on n2 (claim b1c-0): gpus/two=gpu-0@pci0000:00, gpus/two=gpu-1@pci0000:00, nic=nic-0@pci0000:00

**B2a**
- p-b2a-hold: Running on n2 (claim b2a-hold): gpus=gpu-0@pci0000:00, gpus=gpu-1@pci0000:00, gpus=gpu-2@pci0000:00, gpus=gpu-3@pci0000:00
- p-b2a-0: Running on n2 (claim b2a-0): gpus=gpu-0@pci0000:00, gpus=gpu-1@pci0000:00, gpus=gpu-2@pci0000:00, gpus=gpu-3@pci0000:00

**B2b**
- API: The ResourceClaim "b2b-0" is invalid: spec.devices.requests[0].adminAccess: Forbidden: admin access to devices requires the `resource.kubernetes.io/admin-access: true` label on the containing namespace

**B3a**
- p-b3a-0 (no toleration): Pending  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nodes are available: 6 Preemption is not helpful for scheduling.
- p-b3a-1 (tolerates NoSchedule): Running on n2: gpu-0

**B3b**
- p-b3b-0 (no toleration): evicted after 1s
- p-b3b-1 (tolerates NoExecute): Running

**B3c**
- taint timeAdded=2026-11-05T02:47:52Z (client sent it -0.47s from its own clock start)
- p-b3c-0 (tolerates NoExecute for 20s): at 10s Running; evicted 21.7s after timeAdded (21.3s on client clock; 2s poll)

**B8a**
- p-b8a-0: Running on n2 (claim b8a-0): nic=nic-0@pci0000:00
- p-b8a-1: Running on n2 (claim b8a-1): nic=nic-0@pci0000:00

**B8b**
- p-b8b-0: Running on n2 (claim b8b-0): nic=nic-0@pci0000:00
- p-b8b-1: Pending  claim b8b-1 not allocated  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nod

**G1**
- generator: alternatives=['root'] dropped=[] warnings=[]
- p-g1-0: Running on n1 (claim g1-0): gpus=gpu-0@pci0000:00, gpus=gpu-2@pci0000:00, nic=nic-0@pci0000:00

**G2**
- generator: alternatives=['root'] dropped=[] warnings=[]
- p-g2-0: Pending  claim g2-0 not allocated  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nod

**G3**
- generator: alternatives=['root', 'node'] dropped=[] warnings=[]
- p-g3-0: Running on n1 (claim g3-0): gpus/node=gpu-0@pci0000:00, gpus/node=gpu-1@pci0000:80, gpus/node=gpu-2@pci0000:00, gpus/node=gpu-3@pci0000:80, gpus/node=gpu-4@pci0000:00, nic=nic-0@pci0000:00

**G4**
- generator: alternatives=['root', 'node'] dropped=[] warnings=[]
- p-g4-0: Running on n2 (claim g4-0): gpus/root=gpu-0@pci0000:00, gpus/root=gpu-1@pci0000:00, nic=nic-0@pci0000:00

**G5**
- generator: alternatives=['root', 'node'] dropped=['nvlink: no GPU driver publishes topology.lab.example.com/nvlinkDomain'] warnings=[]
- p-g5-0: Running on n1 (claim g5-0): gpus/root=gpu-0@pci0000:00, gpus/root=gpu-2@pci0000:00, gpus/root=gpu-4@pci0000:00, gpus/root=gpu-6@pci0000:00

**G6**
- generator: alternatives=['root', 'node'] dropped=['nvlink: no GPU driver publishes topology.lab.example.com/nvlinkDomain'] warnings=[]
- p-g6-0: Running on n1 (claim g6-0): gpus/node=gpu-0@pci0000:00, gpus/node=gpu-1@pci0000:80, gpus/node=gpu-2@pci0000:00, gpus/node=gpu-3@pci0000:80, gpus/node=gpu-4@pci0000:00, gpus/node=gpu-5@pci0000:80, gpus/node=gpu-6@pci0000:00, gpus/node=gpu-7@pci0000:80

**G7**
- generator: alternatives=['partition', 'share', 'whole'] dropped=[] warnings=[]
- p-g7-0: Running on n4 (claim g7-0): gpu/partition=gpu-0-partition-0@pci0000:00

**G8**
- generator: alternatives=['share', 'whole'] dropped=['partition: no partition >= 50Gi is published'] warnings=[]
- p-g8-0: Running on n5 (claim g8-0): gpu/share=gpu-0@pci0000:00

**G9**
- generator: alternatives=['partition'] dropped=[] warnings=[]
- p-g9-0: Running on n4 (claim g9-0): gpu=gpu-0-partition-0@pci0000:00

**G10**
- generator: alternatives=['node'] dropped=[] warnings=[]
- p-g10-0: Running on n3 (claim g10-0): gpus=gpu-0@pci0000:00

**G11**
- generator: alternatives=['root'] dropped=['nvlink: no GPU driver publishes topology.lab.example.com/nvlinkDomain'] warnings=[]
- p-g11-0: Pending  claim g11-0 not allocated  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nod

**SC1**
- hold: Running on n2: gpus=gpu-0@pci0000:00
- job1 claim alternatives: ['root', 'node']
- job1: Running on n1: gpus/root=gpu-0@pci0000:00, gpus/root=gpu-2@pci0000:00, nic=nic-0@pci0000:00
- probe (strict 4 GPU + NIC): Pending  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nodes are available: 6 Preemption is not helpful for 
- INFO default DRA put job1 on n1; probe Pending

**SC2**
- hold: Running on n2: gpus=gpu-0@pci0000:00
- job1 claim alternatives: ['pick1', 'pick2', 'pick3', 'root', 'node']; scorer top pick: n2: gpu-1@pci0000:00, gpu-2@pci0000:00 + nic-0@pci0000:00
- job1: Running on n2: gpus/pick1=gpu-1@pci0000:00, gpus/pick1=gpu-2@pci0000:00, nic=nic-0@pci0000:00
- probe (strict 4 GPU + NIC): Running on n1: gpus=gpu-0@pci0000:00, gpus=gpu-2@pci0000:00, gpus=gpu-4@pci0000:00, gpus=gpu-6@pci0000:00, nic=nic-0@pci0000:00
- pinned pick honoured by the stock scheduler: YES

**SC3**
- hold: Running on n2: gpus=gpu-0@pci0000:00
- job1 claim alternatives: ['pick1', 'pick2', 'pick3', 'root', 'node']; scorer top pick: n1: gpu-0@pci0000:00, gpu-2@pci0000:00 + nic-0@pci0000:00
- job1: Running on n1: gpus/pick1=gpu-0@pci0000:00, gpus/pick1=gpu-2@pci0000:00, nic=nic-0@pci0000:00
- probe (strict 4 GPU + NIC): Pending  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nodes are available: 6 Preemption is not helpful for 
- pinned pick honoured by the stock scheduler: YES

**S3a**
- s3a-0: Running on n4: gpu-0-partition-0@pci0000:00

**S3b**
- s3b-0: Running on n4: gpu-0-partition-0@pci0000:00
- s3b-1: Running on n4: gpu-0-partition-1@pci0000:00
- s3b-2: Running on n4: gpu-0-partition-2@pci0000:00
- s3b-3: Running on n4: gpu-0-partition-3@pci0000:00

**S3c**
- s3c-0: Running on n4: gpu-0-partition-0@pci0000:00
- s3c-1: Running on n4: gpu-0-partition-1@pci0000:00
- s3c-2: Running on n4: gpu-0-partition-2@pci0000:00
- s3c-3: Running on n4: gpu-0-partition-3@pci0000:00
- s3c-4: Running on n4: gpu-1-partition-0@pci0000:00
- s3c-5: Running on n4: gpu-1-partition-1@pci0000:00
- s3c-6: Running on n4: gpu-1-partition-2@pci0000:00
- s3c-7: Running on n4: gpu-1-partition-3@pci0000:00
- s3c-8: Pending  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nod

**S3d**
- s3d-0: Running on n5: gpu-0@pci0000:00 consumed compute=20/memory=16Gi
- s3d-1: Running on n5: gpu-0@pci0000:00 consumed compute=20/memory=16Gi
- INFO 2 claims share gpu-0 on n5

**S3e**
- s3e-0: Running on n5: gpu-0@pci0000:00 consumed compute=60/memory=48Gi
- s3e-1: Pending  0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims. preemption: 0/6 nod

### 4.2 Scorer demo repeatability (`repeats.log`)

````
== repeat 1
[PASS] F1u  Fragmentation, NOT pinned: 2 GPUs held on n1 :00; where does default DRA put 2 GPUs + NIC? (info)
        * INFO default DRA chose n2 (an intact root)
[PASS] SC1  scorer demo, DEFAULT DRA: where does job1 land, and can the strict probe still run? (info)
        * INFO default DRA put job1 on n1; probe Pending
saved results/results-20261104-152352.md and .json
== repeat 2
[PASS] F1u  Fragmentation, NOT pinned: 2 GPUs held on n1 :00; where does default DRA put 2 GPUs + NIC? (info)
        * INFO default DRA chose n2 (an intact root)
[PASS] SC1  scorer demo, DEFAULT DRA: where does job1 land, and can the strict probe still run? (info)
        * INFO default DRA put job1 on n1; probe Pending
saved results/results-20261104-152415.md and .json
== repeat 3
[PASS] F1u  Fragmentation, NOT pinned: 2 GPUs held on n1 :00; where does default DRA put 2 GPUs + NIC? (info)
        * INFO default DRA chose n2 (an intact root)
[PASS] SC1  scorer demo, DEFAULT DRA: where does job1 land, and can the strict probe still run? (info)
        * INFO default DRA put job1 on n1; probe Pending
saved results/results-20261104-152441.md and .json
== repeat 4
[PASS] F1u  Fragmentation, NOT pinned: 2 GPUs held on n1 :00; where does default DRA put 2 GPUs + NIC? (info)
        * INFO default DRA chose n2 (an intact root)
[PASS] SC1  scorer demo, DEFAULT DRA: where does job1 land, and can the strict probe still run? (info)
        * INFO default DRA put job1 on n1; probe Pending
saved results/results-20261104-152505.md and .json
== repeat 5
[PASS] F1u  Fragmentation, NOT pinned: 2 GPUs held on n1 :00; where does default DRA put 2 GPUs + NIC? (info)
        * INFO default DRA chose n2 (an intact root)
[PASS] SC1  scorer demo, DEFAULT DRA: where does job1 land, and can the strict probe still run? (info)
        * INFO default DRA put job1 on n1; probe Pending
saved results/results-20261104-152531.md and .json
````

### 4.3 Scorer simulation (`results/scoring-20261104-151349.md`)

#### Scorer comparison (simulation)

2026-11-04 15:13, topology.yaml plain nodes ['n1', 'n2', 'n3'], 16 GPUs, 60 tasks x 50 seeds per load. Mean ± std over seeds.

##### Load: medium (mean inter-arrival 7.0)

| arm | placed % | mean wait | p95 wait | strict-job wait | multi-GPU on 1 root % | GPU+NIC same root % | mean quality | free capacity (frag) | strict violated | makespan |
|---|---|---|---|---|---|---|---|---|---|---|
| plain_first_fit | 100.0 ± 0.0 | 22.8 ± 13.8 | 156.6 ± 109.8 | 6.3 ± 5.1 | 26.6 ± 6.1 | 42.9 ± 8.1 | 0.672 ± 0.031 | 2.29 ± 0.67 | 8.44 ± 2.79 | 590 ± 66 |
| dra_default | 100.0 ± 0.0 | 26.1 ± 13.8 | 165.6 ± 94.2 | 13.6 ± 11.4 | 64.3 ± 8.2 | 78.1 ± 7.8 | 0.845 ± 0.037 | 2.26 ± 0.76 | 0.00 ± 0.00 | 601 ± 77 |
| random_fit | 100.0 ± 0.0 | 23.8 ± 12.8 | 138.2 ± 90.6 | 13.1 ± 9.5 | 52.4 ± 8.7 | 57.1 ± 8.2 | 0.763 ± 0.037 | 2.39 ± 0.84 | 0.00 ± 0.00 | 582 ± 70 |
| topology_first | 100.0 ± 0.0 | 31.0 ± 14.9 | 228.3 ± 116.3 | 10.2 ± 6.4 | 62.8 ± 8.5 | 78.2 ± 8.5 | 0.841 ± 0.041 | 2.30 ± 0.62 | 0.00 ± 0.00 | 647 ± 84 |
| best_fit | 100.0 ± 0.0 | 23.7 ± 12.6 | 149.6 ± 86.8 | 10.8 ± 8.9 | 69.2 ± 7.4 | 78.9 ± 7.7 | 0.854 ± 0.035 | 2.75 ± 0.92 | 0.00 ± 0.00 | 589 ± 64 |
| frag_aware | 100.0 ± 0.0 | 22.7 ± 12.1 | 147.9 ± 93.0 | 10.4 ± 8.9 | 69.2 ± 7.2 | 78.8 ± 8.1 | 0.856 ± 0.035 | 2.92 ± 1.02 | 0.00 ± 0.00 | 587 ± 68 |

Paired difference vs dra_default (same seeds), mean ± 95% CI; * = CI excludes 0:

| arm (vs dra_default) | Δ mean wait | Δ p95 wait | Δ strict-job wait | Δ on 1 root % | Δ free capacity |
|---|---|---|---|---|---|
| plain_first_fit | -3.30 ± 1.90 * | -8.95 ± 28.21 | -7.23 ± 2.75 * | -37.75 ± 3.10 * | +0.02 ± 0.15 |
| random_fit | -2.35 ± 1.94 * | -27.34 ± 22.34 * | -0.49 ± 2.24 | -11.92 ± 2.49 * | +0.13 ± 0.16 |
| topology_first | +4.91 ± 2.53 * | +62.71 ± 31.28 * | -3.35 ± 2.79 * | -1.48 ± 2.29 | +0.04 ± 0.18 |
| best_fit | -2.48 ± 1.96 * | -15.98 ± 20.52 | -2.73 ± 2.54 * | +4.82 ± 1.98 * | +0.48 ± 0.17 * |
| frag_aware | -3.45 ± 2.21 * | -17.62 ± 22.21 | -3.19 ± 2.47 * | +4.91 ± 1.51 * | +0.65 ± 0.20 * |

##### Load: high (mean inter-arrival 4.0)

| arm | placed % | mean wait | p95 wait | strict-job wait | multi-GPU on 1 root % | GPU+NIC same root % | mean quality | free capacity (frag) | strict violated | makespan |
|---|---|---|---|---|---|---|---|---|---|---|
| plain_first_fit | 100.0 ± 0.0 | 45.5 ± 15.6 | 263.1 ± 87.6 | 18.8 ± 12.0 | 23.7 ± 5.9 | 38.4 ± 8.1 | 0.657 ± 0.034 | 1.00 ± 0.35 | 9.00 ± 2.98 | 552 ± 74 |
| dra_default | 100.0 ± 0.0 | 48.5 ± 16.5 | 273.7 ± 81.3 | 31.3 ± 20.8 | 59.1 ± 8.6 | 71.3 ± 8.6 | 0.816 ± 0.034 | 1.08 ± 0.36 | 0.00 ± 0.00 | 559 ± 77 |
| random_fit | 100.0 ± 0.0 | 47.7 ± 15.8 | 266.6 ± 82.2 | 28.5 ± 17.3 | 54.3 ± 12.4 | 58.7 ± 10.0 | 0.770 ± 0.045 | 1.19 ± 0.43 | 0.00 ± 0.00 | 555 ± 74 |
| topology_first | 100.0 ± 0.0 | 47.3 ± 17.0 | 269.6 ± 87.3 | 26.5 ± 13.3 | 58.2 ± 7.5 | 70.6 ± 9.1 | 0.811 ± 0.035 | 0.92 ± 0.30 | 0.00 ± 0.00 | 554 ± 83 |
| best_fit | 100.0 ± 0.0 | 46.6 ± 16.3 | 267.1 ± 84.5 | 24.2 ± 13.7 | 65.8 ± 7.5 | 71.5 ± 9.3 | 0.828 ± 0.038 | 1.25 ± 0.51 | 0.00 ± 0.00 | 552 ± 78 |
| frag_aware | 100.0 ± 0.0 | 46.3 ± 16.4 | 263.2 ± 82.6 | 25.8 ± 13.5 | 64.5 ± 6.9 | 69.6 ± 7.5 | 0.821 ± 0.030 | 1.33 ± 0.57 | 0.00 ± 0.00 | 551 ± 75 |

Paired difference vs dra_default (same seeds), mean ± 95% CI; * = CI excludes 0:

| arm (vs dra_default) | Δ mean wait | Δ p95 wait | Δ strict-job wait | Δ on 1 root % | Δ free capacity |
|---|---|---|---|---|---|
| plain_first_fit | -3.00 ± 1.71 * | -10.60 ± 9.25 * | -12.55 ± 3.81 * | -35.46 ± 2.96 * | -0.08 ± 0.08 * |
| random_fit | -0.84 ± 1.77 | -7.12 ± 12.66 | -2.81 ± 4.35 | -4.83 ± 3.79 * | +0.11 ± 0.10 * |
| topology_first | -1.24 ± 1.16 * | -4.14 ± 6.81 | -4.81 ± 3.65 * | -0.91 ± 2.41 | -0.16 ± 0.06 * |
| best_fit | -1.87 ± 1.26 * | -6.56 ± 7.47 | -7.13 ± 3.60 * | +6.71 ± 2.69 * | +0.17 ± 0.10 * |
| frag_aware | -2.25 ± 1.46 * | -10.50 ± 8.02 * | -5.46 ± 3.75 * | +5.41 ± 2.85 * | +0.25 ± 0.13 * |

##### frag_aware λ sweep (high load)

| arm | placed % | mean wait | p95 wait | strict-job wait | multi-GPU on 1 root % | GPU+NIC same root % | mean quality | free capacity (frag) | strict violated | makespan |
|---|---|---|---|---|---|---|---|---|---|---|
| frag_aware λ=0.0 | 100.0 ± 0.0 | 46.6 ± 16.3 | 267.1 ± 84.5 | 24.2 ± 13.7 | 65.8 ± 7.5 | 71.5 ± 9.3 | 0.828 ± 0.038 | 1.25 ± 0.51 | 0.00 ± 0.00 | 552 ± 78 |
| frag_aware λ=0.25 | 100.0 ± 0.0 | 46.3 ± 16.4 | 263.2 ± 82.6 | 25.8 ± 13.5 | 64.5 ± 6.9 | 69.6 ± 7.5 | 0.821 ± 0.030 | 1.33 ± 0.57 | 0.00 ± 0.00 | 551 ± 75 |
| frag_aware λ=0.5 | 100.0 ± 0.0 | 46.3 ± 16.4 | 263.2 ± 82.6 | 25.8 ± 13.5 | 64.5 ± 6.9 | 69.6 ± 7.5 | 0.821 ± 0.030 | 1.33 ± 0.57 | 0.00 ± 0.00 | 551 ± 75 |
| frag_aware λ=1.0 | 100.0 ± 0.0 | 45.6 ± 16.2 | 258.6 ± 80.3 | 25.4 ± 14.3 | 61.9 ± 7.8 | 67.8 ± 9.4 | 0.811 ± 0.034 | 1.39 ± 0.60 | 0.00 ± 0.00 | 546 ± 71 |
| frag_aware λ=2.0 | 100.0 ± 0.0 | 45.8 ± 16.3 | 256.5 ± 84.5 | 25.2 ± 14.5 | 62.3 ± 7.5 | 68.2 ± 9.2 | 0.811 ± 0.032 | 1.43 ± 0.64 | 0.00 ± 0.00 | 545 ± 75 |

### 4.4 Strictness experiments E1–E5 with D+, F_r, subgroups and Holm marks (`results/strictness-20261122-144220.md`, current)

#### Strictness policies (simulation)

2026-11-22 14:35, topology.yaml plain nodes ['n1', 'n2', 'n3'], 16 GPUs, 60 tasks x 50 seeds per load. Mean ± std over seeds. JCT = wait + actual runtime; slowdown = JCT / base runtime; tier-1 % and fallbacks over jobs with a 2-tier ladder; voluntary wait = time spent waiting while some tier was feasible.

##### E1: all policies (perf model on, σ = 0, bias = 1)

####### load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(5) | 78.8 ± 19.4 | 267.9 ± 120.8 | 2.089 ± 0.547 | 74.5 ± 9.0 | 7.48 ± 2.77 | 21.2 ± 13.9 | 4.2 ± 2.0 | 34.7 ± 18.1 | 209.0 ± 119.7 | 16.5 ± 12.5 | 70.5 ± 8.1 | 82.1 ± 7.4 | 0.874 ± 0.033 | 2.50 ± 1.06 | 0.00 ± 0.00 | 4.9 ± 0.7 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| B(20) | 79.9 ± 20.1 | 286.8 ± 127.9 | 2.130 ± 0.581 | 84.4 ± 8.7 | 4.46 ± 2.26 | 34.7 ± 15.1 | 3.7 ± 1.9 | 36.6 ± 18.7 | 226.3 ± 126.2 | 15.5 ± 11.6 | 75.5 ± 7.3 | 88.6 ± 6.1 | 0.900 ± 0.030 | 2.57 ± 1.09 | 0.00 ± 0.00 | 19.1 ± 2.0 |
| C(0.005) | 80.4 ± 19.2 | 271.3 ± 107.7 | 2.137 ± 0.546 | 92.7 ± 5.6 | 2.12 ± 1.60 | 32.1 ± 33.6 | 74.6 ± 38.9 | 37.7 ± 18.0 | 213.7 ± 102.5 | 19.2 ± 15.0 | 80.2 ± 6.6 | 95.1 ± 4.9 | 0.921 ± 0.027 | 2.46 ± 1.15 | 0.00 ± 0.00 | 41.4 ± 17.8 |
| C(0.01) | 79.1 ± 18.7 | 266.8 ± 109.5 | 2.105 ± 0.532 | 86.9 ± 7.0 | 3.84 ± 2.08 | 25.9 ± 25.1 | 70.9 ± 38.2 | 35.9 ± 17.5 | 207.7 ± 106.1 | 18.6 ± 14.6 | 76.4 ± 7.4 | 91.4 ± 6.0 | 0.905 ± 0.032 | 2.50 ± 1.11 | 0.00 ± 0.00 | 31.5 ± 15.2 |
| C(0.02) | 78.8 ± 19.2 | 261.4 ± 117.4 | 2.096 ± 0.549 | 81.1 ± 7.6 | 5.46 ± 1.98 | 20.7 ± 17.3 | 72.9 ± 42.0 | 35.1 ± 18.1 | 202.2 ± 113.8 | 18.7 ± 13.7 | 73.0 ± 6.7 | 88.3 ± 5.6 | 0.890 ± 0.029 | 2.46 ± 1.11 | 0.00 ± 0.00 | 16.8 ± 10.2 |
| D | 77.9 ± 18.7 | 284.5 ± 119.7 | 2.069 ± 0.542 | 84.8 ± 6.4 | 4.40 ± 1.81 | 17.9 ± 15.0 | 66.6 ± 36.2 | 34.8 ± 17.6 | 223.8 ± 114.8 | 16.7 ± 13.5 | 77.4 ± 6.5 | 87.2 ± 5.9 | 0.903 ± 0.027 | 2.47 ± 1.14 | 0.00 ± 0.00 | 21.0 ± 10.9 |
| F | 78.9 ± 20.0 | 288.5 ± 128.8 | 2.097 ± 0.573 | 82.8 ± 7.8 | 5.06 ± 2.39 | 27.5 ± 13.6 | 9.8 ± 5.3 | 35.7 ± 18.7 | 227.9 ± 125.2 | 15.8 ± 12.3 | 76.1 ± 7.2 | 86.4 ± 6.9 | 0.897 ± 0.030 | 2.55 ± 1.09 | 0.00 ± 0.00 | 18.8 ± 5.5 |
| D+ | 77.9 ± 18.6 | 297.6 ± 128.2 | 2.070 ± 0.540 | 83.3 ± 7.4 | 4.86 ± 2.17 | 15.8 ± 13.5 | 24.8 ± 8.5 | 34.7 ± 17.5 | 237.2 ± 122.8 | 14.9 ± 11.9 | 76.8 ± 6.7 | 85.9 ± 7.0 | 0.900 ± 0.028 | 2.56 ± 1.08 | 0.00 ± 0.00 | 15.8 ± 8.3 |
| F_r | 78.1 ± 18.6 | 282.5 ± 121.6 | 2.074 ± 0.531 | 79.2 ± 7.1 | 6.16 ± 2.35 | 21.3 ± 14.1 | 11.8 ± 5.4 | 34.5 ± 17.5 | 221.0 ± 119.8 | 15.9 ± 11.8 | 74.3 ± 7.4 | 83.6 ± 7.1 | 0.888 ± 0.032 | 2.48 ± 1.04 | 0.00 ± 0.00 | 13.6 ± 4.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(5) | +0.25 ± 1.27 | -4.69 ± 15.39 | +0.01 ± 0.04 | +2.77 ± 2.31 * † | +0.42 ± 1.19 | -0.82 ± 0.69 * |
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| B(20) | +1.30 ± 1.62 | +14.20 ± 24.50 | +0.05 ± 0.05 | +12.69 ± 2.39 * † | +2.30 ± 1.57 * | -3.84 ± 0.77 * |
| C(0.005) | +1.81 ± 1.85 | -1.32 ± 25.00 | +0.06 ± 0.06 | +20.93 ± 2.27 * † | +3.47 ± 1.84 * | -6.18 ± 0.74 * |
| C(0.01) | +0.49 ± 1.86 | -5.86 ± 25.37 | +0.02 ± 0.06 | +15.14 ± 2.58 * † | +1.61 ± 1.84 | -4.46 ± 0.81 * |
| C(0.02) | +0.22 ± 1.70 | -11.24 ± 26.16 | +0.01 ± 0.05 | +9.38 ± 2.32 * † | +0.81 ± 1.66 | -2.84 ± 0.71 * |
| D | -0.71 ± 1.33 | +11.90 ± 26.43 | -0.01 ± 0.04 | +13.07 ± 2.20 * † | +0.58 ± 1.30 | -3.90 ± 0.70 * |
| F | +0.34 ± 1.72 | +15.81 ± 26.54 | +0.02 ± 0.05 | +11.02 ± 2.58 * † | +1.40 ± 1.69 | -3.24 ± 0.79 * |
| D+ | -0.70 ± 1.26 | +24.93 ± 21.51 * | -0.01 ± 0.04 | +11.56 ± 2.42 * † | +0.46 ± 1.22 | -3.44 ± 0.75 * |
| F_r | -0.48 ± 1.43 | +9.85 ± 27.17 | -0.01 ± 0.04 | +7.44 ± 2.81 * † | +0.28 ± 1.46 | -2.14 ± 0.84 * |

######## Subgroups (post-hoc secondary analysis): load medium

| subgroup | share of all jobs % (mean over seeds) |
|---|---|
| two_tier | 49.1 |
| two_tier.training | 18.6 |
| two_tier.io_heavy | 30.5 |
| one_tier | 50.9 |

Absolute means:

| arm | two_tier JCT | two_tier slowdown | two_tier wait | two_tier.training JCT | two_tier.training slowdown | two_tier.training wait | two_tier.io_heavy JCT | two_tier.io_heavy slowdown | two_tier.io_heavy wait | one_tier JCT | one_tier slowdown | one_tier wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 57.5 | 1.473 | 13.1 | 61.9 | 1.601 | 16.4 | 55.3 | 1.405 | 11.4 | 99.8 | 2.686 | 55.4 |
| B(5) | 58.9 | 1.518 | 14.9 | 63.6 | 1.654 | 18.2 | 56.5 | 1.440 | 13.0 | 98.8 | 2.654 | 54.4 |
| B(10) | 57.2 | 1.474 | 13.8 | 60.3 | 1.573 | 16.3 | 55.7 | 1.417 | 12.5 | 99.7 | 2.689 | 55.3 |
| B(20) | 56.8 | 1.471 | 14.4 | 59.2 | 1.554 | 16.5 | 55.9 | 1.429 | 13.4 | 102.9 | 2.784 | 58.5 |
| C(0.005) | 60.9 | 1.581 | 19.9 | 62.4 | 1.633 | 21.1 | 60.5 | 1.561 | 19.5 | 99.7 | 2.681 | 55.3 |
| C(0.01) | 59.4 | 1.541 | 17.3 | 61.0 | 1.592 | 18.0 | 59.0 | 1.521 | 17.2 | 98.6 | 2.660 | 54.2 |
| C(0.02) | 58.8 | 1.519 | 15.6 | 62.3 | 1.620 | 17.5 | 57.1 | 1.465 | 14.6 | 98.6 | 2.660 | 54.1 |
| D | 54.8 | 1.411 | 13.0 | 58.1 | 1.515 | 16.8 | 53.1 | 1.351 | 10.9 | 100.3 | 2.702 | 55.9 |
| F | 54.9 | 1.412 | 12.6 | 57.7 | 1.513 | 15.6 | 53.3 | 1.348 | 10.9 | 102.3 | 2.755 | 57.9 |
| D+ | 52.9 | 1.362 | 10.9 | 55.2 | 1.439 | 13.7 | 51.8 | 1.318 | 9.3 | 102.3 | 2.756 | 57.9 |
| F_r | 55.2 | 1.416 | 12.4 | 58.4 | 1.517 | 15.3 | 53.4 | 1.352 | 10.6 | 100.4 | 2.710 | 56.0 |

Paired Δ JCT vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(5) | +1.46 ± 2.38 | +1.65 ± 3.66 | +1.17 ± 1.73 | -1.05 ± 2.48 |
| B(10) | -0.22 ± 2.33 | -1.59 ± 3.37 | +0.41 ± 2.16 | -0.09 ± 3.66 |
| B(20) | -0.62 ± 2.73 | -2.70 ± 3.52 | +0.60 ± 2.63 | +3.08 ± 4.98 |
| C(0.005) | +3.43 ± 3.16 * | +0.50 ± 3.80 | +5.16 ± 3.21 * † | -0.13 ± 4.65 |
| C(0.01) | +1.95 ± 2.91 | -0.92 ± 3.97 | +3.68 ± 2.81 * | -1.24 ± 4.85 |
| C(0.02) | +1.36 ± 2.96 | +0.37 ± 3.60 | +1.83 ± 2.99 | -1.27 ± 4.98 |
| D | -2.65 ± 3.10 | -3.84 ± 4.08 | -2.16 ± 2.86 | +0.47 ± 4.04 |
| F | -2.58 ± 2.72 | -4.16 ± 3.52 * | -2.02 ± 2.84 | +2.44 ± 4.59 |
| D+ | -4.55 ± 2.44 * † | -6.67 ± 3.45 * † | -3.51 ± 2.42 * † | +2.49 ± 3.69 |
| F_r | -2.26 ± 2.58 | -3.54 ± 3.59 | -1.91 ± 2.59 | +0.61 ± 4.03 |

Paired Δ slowdown vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(5) | +0.04 ± 0.06 | +0.05 ± 0.10 | +0.04 ± 0.05 | -0.03 ± 0.07 |
| B(10) | +0.00 ± 0.06 | -0.03 ± 0.08 | +0.01 ± 0.06 | +0.00 ± 0.12 |
| B(20) | -0.00 ± 0.07 | -0.05 ± 0.08 | +0.02 ± 0.07 | +0.10 ± 0.15 |
| C(0.005) | +0.11 ± 0.08 * | +0.03 ± 0.10 | +0.16 ± 0.08 * † | -0.01 ± 0.14 |
| C(0.01) | +0.07 ± 0.07 | -0.01 ± 0.10 | +0.12 ± 0.07 * † | -0.03 ± 0.14 |
| C(0.02) | +0.05 ± 0.07 | +0.02 ± 0.09 | +0.06 ± 0.08 | -0.03 ± 0.15 |
| D | -0.06 ± 0.08 | -0.09 ± 0.10 | -0.05 ± 0.07 | +0.02 ± 0.12 |
| F | -0.06 ± 0.07 | -0.09 ± 0.08 * | -0.06 ± 0.08 | +0.07 ± 0.14 |
| D+ | -0.11 ± 0.06 * † | -0.16 ± 0.08 * † | -0.09 ± 0.06 * † | +0.07 ± 0.11 |
| F_r | -0.06 ± 0.07 | -0.08 ± 0.09 | -0.05 ± 0.07 | +0.02 ± 0.12 |

Paired Δ wait vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(5) | +1.80 ± 2.09 | +1.85 ± 2.99 | +1.57 ± 1.59 | -1.05 ± 2.48 |
| B(10) | +0.79 ± 2.19 | -0.10 ± 3.15 | +1.05 ± 2.04 | -0.09 ± 3.66 |
| B(20) | +1.36 ± 2.55 | +0.10 ± 3.15 | +1.99 ± 2.54 | +3.08 ± 4.98 |
| C(0.005) | +6.82 ± 3.01 * † | +4.71 ± 3.45 * | +8.08 ± 3.21 * † | -0.13 ± 4.65 |
| C(0.01) | +4.23 ± 2.75 * † | +1.64 ± 3.54 | +5.76 ± 2.77 * † | -1.24 ± 4.85 |
| C(0.02) | +2.51 ± 2.78 | +1.14 ± 3.06 | +3.20 ± 2.94 * | -1.27 ± 4.98 |
| D | -0.04 ± 2.96 | +0.37 ± 3.81 | -0.49 ± 2.76 | +0.47 ± 4.04 |
| F | -0.41 ± 2.49 | -0.81 ± 3.19 | -0.54 ± 2.65 | +2.44 ± 4.59 |
| D+ | -2.19 ± 2.26 | -2.72 ± 3.15 | -2.09 ± 2.27 | +2.49 ± 3.69 |
| F_r | -0.68 ± 2.38 | -1.07 ± 3.23 | -0.86 ± 2.46 | +0.61 ± 4.03 |

####### load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(5) | 106.9 ± 23.0 | 401.9 ± 123.4 | 2.879 ± 0.651 | 65.5 ± 9.1 | 10.18 ± 3.30 | 42.0 ± 23.3 | 3.2 ± 2.3 | 62.1 ± 21.9 | 339.2 ± 121.3 | 33.5 ± 16.6 | 66.8 ± 8.0 | 74.6 ± 8.7 | 0.853 ± 0.034 | 1.26 ± 0.59 | 0.00 ± 0.00 | 4.6 ± 1.4 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| B(20) | 106.8 ± 24.8 | 399.3 ± 120.4 | 2.870 ± 0.711 | 73.8 ± 8.5 | 7.70 ± 2.71 | 54.2 ± 23.3 | 4.4 ± 2.2 | 62.7 ± 23.6 | 336.8 ± 118.5 | 32.4 ± 19.1 | 71.4 ± 5.9 | 80.3 ± 7.6 | 0.875 ± 0.026 | 1.28 ± 0.58 | 0.00 ± 0.00 | 17.1 ± 4.3 |
| C(0.005) | 106.1 ± 24.0 | 394.7 ± 121.6 | 2.855 ± 0.695 | 86.5 ± 8.1 | 3.94 ± 2.34 | 70.2 ± 45.1 | 145.2 ± 59.9 | 63.1 ± 22.8 | 333.0 ± 118.4 | 31.2 ± 18.8 | 78.1 ± 6.8 | 89.2 ± 6.3 | 0.907 ± 0.028 | 1.42 ± 0.61 | 0.00 ± 0.00 | 41.3 ± 17.0 |
| C(0.01) | 103.9 ± 22.7 | 395.3 ± 115.3 | 2.788 ± 0.657 | 83.2 ± 6.9 | 4.96 ± 2.10 | 56.1 ± 37.6 | 136.2 ± 52.7 | 60.5 ± 21.4 | 333.0 ± 112.1 | 30.5 ± 18.0 | 75.6 ± 7.1 | 86.5 ± 6.1 | 0.897 ± 0.031 | 1.44 ± 0.60 | 0.00 ± 0.00 | 32.6 ± 15.7 |
| C(0.02) | 104.5 ± 22.9 | 395.2 ± 115.8 | 2.808 ± 0.651 | 76.5 ± 7.0 | 6.92 ± 2.28 | 43.7 ± 30.3 | 143.6 ± 58.6 | 60.5 ± 21.6 | 332.5 ± 113.0 | 31.2 ± 17.3 | 71.3 ± 7.9 | 82.6 ± 6.7 | 0.879 ± 0.032 | 1.38 ± 0.59 | 0.00 ± 0.00 | 18.8 ± 9.6 |
| D | 103.7 ± 22.3 | 401.2 ± 113.4 | 2.786 ± 0.646 | 77.6 ± 7.7 | 6.60 ± 2.49 | 40.7 ± 26.9 | 144.6 ± 54.9 | 60.3 ± 21.3 | 338.5 ± 111.3 | 31.2 ± 17.7 | 75.4 ± 6.1 | 80.3 ± 7.3 | 0.887 ± 0.026 | 1.25 ± 0.55 | 0.00 ± 0.00 | 22.3 ± 9.6 |
| F | 106.0 ± 23.2 | 400.2 ± 122.6 | 2.851 ± 0.658 | 70.5 ± 9.0 | 8.68 ± 2.85 | 46.5 ± 20.3 | 18.1 ± 6.3 | 62.0 ± 22.1 | 338.4 ± 118.9 | 33.1 ± 18.1 | 71.7 ± 7.1 | 75.9 ± 7.9 | 0.869 ± 0.029 | 1.27 ± 0.57 | 0.00 ± 0.00 | 14.4 ± 6.7 |
| D+ | 104.0 ± 23.4 | 399.4 ± 117.2 | 2.793 ± 0.670 | 74.4 ± 8.1 | 7.64 ± 2.89 | 39.4 ± 24.4 | 42.1 ± 10.4 | 60.3 ± 22.2 | 335.8 ± 116.5 | 31.9 ± 18.5 | 73.4 ± 7.1 | 77.3 ± 8.8 | 0.878 ± 0.030 | 1.24 ± 0.54 | 0.00 ± 0.00 | 17.3 ± 8.7 |
| F_r | 106.4 ± 24.2 | 399.5 ± 126.5 | 2.863 ± 0.691 | 67.5 ± 8.7 | 9.52 ± 2.58 | 41.9 ± 22.7 | 19.9 ± 5.9 | 62.0 ± 23.0 | 337.0 ± 124.8 | 32.8 ± 17.1 | 69.6 ± 7.5 | 74.4 ± 7.4 | 0.861 ± 0.031 | 1.25 ± 0.58 | 0.00 ± 0.00 | 10.5 ± 5.1 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(5) | +0.02 ± 1.45 | -0.24 ± 6.69 | +0.00 ± 0.04 | +4.32 ± 2.69 * † | +0.32 ± 1.25 | -1.24 ± 0.78 * |
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| B(20) | -0.10 ± 1.71 | -2.83 ± 7.05 | -0.00 ± 0.05 | +12.61 ± 2.80 * † | +0.88 ± 1.59 | -3.72 ± 0.86 * |
| C(0.005) | -0.74 ± 1.86 | -7.45 ± 11.52 | -0.02 ± 0.05 | +25.29 ± 3.41 * † | +1.31 ± 1.72 | -7.48 ± 1.10 * |
| C(0.01) | -3.00 ± 1.64 * † | -6.84 ± 13.75 | -0.09 ± 0.05 * | +21.98 ± 3.40 * † | -1.30 ± 1.53 | -6.46 ± 1.04 * |
| C(0.02) | -2.32 ± 1.55 * † | -6.91 ± 14.07 | -0.07 ± 0.05 * | +15.26 ± 3.01 * † | -1.29 ± 1.41 | -4.50 ± 0.94 * |
| D | -3.15 ± 1.66 * † | -0.93 ± 14.13 | -0.09 ± 0.05 * | +16.43 ± 3.17 * † | -1.52 ± 1.53 | -4.82 ± 0.95 * |
| F | -0.83 ± 1.55 | -1.88 ± 7.25 | -0.02 ± 0.04 | +9.28 ± 2.63 * † | +0.15 ± 1.36 | -2.74 ± 0.75 * |
| D+ | -2.87 ± 1.64 * † | -2.75 ± 13.75 | -0.08 ± 0.05 * | +13.17 ± 3.05 * † | -1.55 ± 1.44 * | -3.78 ± 0.89 * |
| F_r | -0.46 ± 1.64 | -2.58 ± 7.36 | -0.01 ± 0.05 | +6.32 ± 2.40 * † | +0.19 ± 1.45 | -1.90 ± 0.71 * |

######## Subgroups (post-hoc secondary analysis): load high

| subgroup | share of all jobs % (mean over seeds) |
|---|---|
| two_tier | 49.1 |
| two_tier.training | 18.6 |
| two_tier.io_heavy | 30.5 |
| one_tier | 50.9 |

Absolute means:

| arm | two_tier JCT | two_tier slowdown | two_tier wait | two_tier.training JCT | two_tier.training slowdown | two_tier.training wait | two_tier.io_heavy JCT | two_tier.io_heavy slowdown | two_tier.io_heavy wait | one_tier JCT | one_tier slowdown | one_tier wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 76.4 | 2.006 | 30.6 | 84.4 | 2.231 | 36.9 | 71.9 | 1.869 | 26.8 | 137.0 | 3.728 | 92.6 |
| B(5) | 76.3 | 2.009 | 31.1 | 83.5 | 2.212 | 36.8 | 72.4 | 1.889 | 27.8 | 137.0 | 3.732 | 92.6 |
| B(10) | 76.3 | 2.006 | 31.6 | 83.2 | 2.198 | 37.2 | 72.6 | 1.894 | 28.4 | 136.1 | 3.706 | 91.7 |
| B(20) | 77.7 | 2.040 | 33.8 | 83.8 | 2.208 | 39.0 | 74.5 | 1.944 | 31.0 | 135.5 | 3.685 | 91.1 |
| C(0.005) | 79.2 | 2.092 | 37.5 | 80.5 | 2.136 | 38.8 | 79.2 | 2.078 | 37.4 | 133.1 | 3.616 | 88.6 |
| C(0.01) | 75.3 | 1.969 | 32.9 | 76.1 | 2.008 | 33.6 | 75.4 | 1.957 | 32.9 | 132.4 | 3.600 | 88.0 |
| C(0.02) | 75.8 | 1.986 | 32.0 | 78.6 | 2.073 | 34.2 | 74.4 | 1.939 | 30.9 | 133.3 | 3.625 | 88.9 |
| D | 73.1 | 1.913 | 30.6 | 80.7 | 2.136 | 38.7 | 69.1 | 1.784 | 26.1 | 134.4 | 3.656 | 90.0 |
| F | 75.9 | 1.994 | 32.1 | 82.8 | 2.190 | 38.7 | 72.2 | 1.878 | 28.3 | 135.9 | 3.694 | 91.4 |
| D+ | 73.1 | 1.914 | 30.0 | 80.5 | 2.132 | 38.1 | 69.0 | 1.785 | 25.3 | 134.9 | 3.667 | 90.5 |
| F_r | 76.2 | 2.001 | 31.7 | 83.6 | 2.214 | 38.6 | 72.0 | 1.871 | 27.6 | 136.2 | 3.707 | 91.8 |

Paired Δ JCT vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(5) | -0.11 ± 1.36 | -0.93 ± 2.10 | +0.47 ± 1.21 | +0.06 ± 2.00 |
| B(10) | -0.10 ± 1.26 | -1.18 ± 2.18 | +0.71 ± 1.09 | -0.84 ± 1.90 |
| B(20) | +1.24 ± 1.98 | -0.59 ± 3.43 | +2.56 ± 1.69 * † | -1.47 ± 2.10 |
| C(0.005) | +2.79 ± 2.77 * | -3.90 ± 4.69 | +7.27 ± 2.34 * † | -3.92 ± 2.29 * † |
| C(0.01) | -1.15 ± 2.92 | -8.28 ± 3.80 * † | +3.50 ± 3.08 * | -4.54 ± 2.22 * † |
| C(0.02) | -0.69 ± 2.80 | -5.80 ± 3.69 * † | +2.46 ± 2.78 | -3.65 ± 2.28 * † |
| D | -3.32 ± 3.33 | -3.74 ± 4.63 | -2.84 ± 2.82 * | -2.58 ± 2.19 * |
| F | -0.51 ± 1.51 | -1.56 ± 2.66 | +0.26 ± 1.25 | -1.13 ± 2.05 |
| D+ | -3.33 ± 3.10 * | -3.90 ± 4.21 | -2.92 ± 2.69 * | -2.09 ± 2.24 |
| F_r | -0.19 ± 1.35 | -0.75 ± 2.18 | +0.10 ± 1.17 | -0.81 ± 2.41 |

Paired Δ slowdown vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(5) | +0.00 ± 0.04 | -0.02 ± 0.06 | +0.02 ± 0.03 | +0.00 ± 0.06 |
| B(10) | -0.00 ± 0.03 | -0.03 ± 0.06 | +0.03 ± 0.03 | -0.02 ± 0.06 |
| B(20) | +0.03 ± 0.06 | -0.02 ± 0.09 | +0.07 ± 0.06 * | -0.04 ± 0.06 |
| C(0.005) | +0.09 ± 0.08 * | -0.09 ± 0.14 | +0.21 ± 0.07 * † | -0.11 ± 0.07 * † |
| C(0.01) | -0.04 ± 0.08 | -0.22 ± 0.10 * † | +0.09 ± 0.09 | -0.13 ± 0.06 * † |
| C(0.02) | -0.02 ± 0.08 | -0.16 ± 0.10 * † | +0.07 ± 0.08 | -0.10 ± 0.06 * † |
| D | -0.09 ± 0.10 | -0.09 ± 0.13 | -0.09 ± 0.09 | -0.07 ± 0.06 * |
| F | -0.01 ± 0.04 | -0.04 ± 0.07 | +0.01 ± 0.04 | -0.03 ± 0.06 |
| D+ | -0.09 ± 0.09 * | -0.10 ± 0.12 | -0.08 ± 0.08 * | -0.06 ± 0.07 |
| F_r | -0.00 ± 0.03 | -0.02 ± 0.06 | +0.00 ± 0.03 | -0.02 ± 0.07 |

Paired Δ wait vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(5) | +0.54 ± 1.02 | -0.06 ± 1.47 | +0.97 ± 1.01 | +0.06 ± 2.00 |
| B(10) | +1.07 ± 0.98 * | +0.31 ± 1.46 | +1.59 ± 1.02 * † | -0.84 ± 1.90 |
| B(20) | +3.25 ± 1.80 * † | +2.12 ± 2.88 | +4.19 ± 1.63 * † | -1.47 ± 2.10 |
| C(0.005) | +6.95 ± 2.54 * † | +1.90 ± 4.40 | +10.54 ± 2.36 * † | -3.92 ± 2.29 * † |
| C(0.01) | +2.32 ± 2.82 | -3.33 ± 3.49 | +6.06 ± 3.01 * † | -4.54 ± 2.22 * † |
| C(0.02) | +1.40 ± 2.63 | -2.68 ± 3.26 | +4.07 ± 2.65 * † | -3.65 ± 2.28 * † |
| D | +0.01 ± 3.15 | +1.77 ± 4.29 | -0.75 ± 2.79 | -2.58 ± 2.19 * |
| F | +1.48 ± 1.24 * | +1.85 ± 2.11 | +1.50 ± 1.23 * | -1.13 ± 2.05 |
| D+ | -0.59 ± 2.93 | +1.23 ± 3.98 | -1.57 ± 2.58 | -2.09 ± 2.24 |
| F_r | +1.11 ± 1.04 * | +1.72 ± 1.62 * | +0.79 ± 1.03 | -0.81 ± 2.41 |

##### E2: estimation noise (perf model on), D and F with A and B(10) as reference

####### σ = 0.0, bias = 1.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| D | 77.9 ± 18.7 | 284.5 ± 119.7 | 2.069 ± 0.542 | 84.8 ± 6.4 | 4.40 ± 1.81 | 17.9 ± 15.0 | 66.6 ± 36.2 | 34.8 ± 17.6 | 223.8 ± 114.8 | 16.7 ± 13.5 | 77.4 ± 6.5 | 87.2 ± 5.9 | 0.903 ± 0.027 | 2.47 ± 1.14 | 0.00 ± 0.00 | 21.0 ± 10.9 |
| F | 78.9 ± 20.0 | 288.5 ± 128.8 | 2.097 ± 0.573 | 82.8 ± 7.8 | 5.06 ± 2.39 | 27.5 ± 13.6 | 9.8 ± 5.3 | 35.7 ± 18.7 | 227.9 ± 125.2 | 15.8 ± 12.3 | 76.1 ± 7.2 | 86.4 ± 6.9 | 0.897 ± 0.030 | 2.55 ± 1.09 | 0.00 ± 0.00 | 18.8 ± 5.5 |
| D+ | 77.9 ± 18.6 | 297.6 ± 128.2 | 2.070 ± 0.540 | 83.3 ± 7.4 | 4.86 ± 2.17 | 15.8 ± 13.5 | 24.8 ± 8.5 | 34.7 ± 17.5 | 237.2 ± 122.8 | 14.9 ± 11.9 | 76.8 ± 6.7 | 85.9 ± 7.0 | 0.900 ± 0.028 | 2.56 ± 1.08 | 0.00 ± 0.00 | 15.8 ± 8.3 |
| F_r | 78.1 ± 18.6 | 282.5 ± 121.6 | 2.074 ± 0.531 | 79.2 ± 7.1 | 6.16 ± 2.35 | 21.3 ± 14.1 | 11.8 ± 5.4 | 34.5 ± 17.5 | 221.0 ± 119.8 | 15.9 ± 11.8 | 74.3 ± 7.4 | 83.6 ± 7.1 | 0.888 ± 0.032 | 2.48 ± 1.04 | 0.00 ± 0.00 | 13.6 ± 4.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| D | -0.71 ± 1.33 | +11.90 ± 26.43 | -0.01 ± 0.04 | +13.07 ± 2.20 * † | +0.58 ± 1.30 | -3.90 ± 0.70 * |
| F | +0.34 ± 1.72 | +15.81 ± 26.54 | +0.02 ± 0.05 | +11.02 ± 2.58 * † | +1.40 ± 1.69 | -3.24 ± 0.79 * |
| D+ | -0.70 ± 1.26 | +24.93 ± 21.51 * | -0.01 ± 0.04 | +11.56 ± 2.42 * † | +0.46 ± 1.22 | -3.44 ± 0.75 * |
| F_r | -0.48 ± 1.43 | +9.85 ± 27.17 | -0.01 ± 0.04 | +7.44 ± 2.81 * † | +0.28 ± 1.46 | -2.14 ± 0.84 * |

####### σ = 0.0, bias = 1.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| D | 103.7 ± 22.3 | 401.2 ± 113.4 | 2.786 ± 0.646 | 77.6 ± 7.7 | 6.60 ± 2.49 | 40.7 ± 26.9 | 144.6 ± 54.9 | 60.3 ± 21.3 | 338.5 ± 111.3 | 31.2 ± 17.7 | 75.4 ± 6.1 | 80.3 ± 7.3 | 0.887 ± 0.026 | 1.25 ± 0.55 | 0.00 ± 0.00 | 22.3 ± 9.6 |
| F | 106.0 ± 23.2 | 400.2 ± 122.6 | 2.851 ± 0.658 | 70.5 ± 9.0 | 8.68 ± 2.85 | 46.5 ± 20.3 | 18.1 ± 6.3 | 62.0 ± 22.1 | 338.4 ± 118.9 | 33.1 ± 18.1 | 71.7 ± 7.1 | 75.9 ± 7.9 | 0.869 ± 0.029 | 1.27 ± 0.57 | 0.00 ± 0.00 | 14.4 ± 6.7 |
| D+ | 104.0 ± 23.4 | 399.4 ± 117.2 | 2.793 ± 0.670 | 74.4 ± 8.1 | 7.64 ± 2.89 | 39.4 ± 24.4 | 42.1 ± 10.4 | 60.3 ± 22.2 | 335.8 ± 116.5 | 31.9 ± 18.5 | 73.4 ± 7.1 | 77.3 ± 8.8 | 0.878 ± 0.030 | 1.24 ± 0.54 | 0.00 ± 0.00 | 17.3 ± 8.7 |
| F_r | 106.4 ± 24.2 | 399.5 ± 126.5 | 2.863 ± 0.691 | 67.5 ± 8.7 | 9.52 ± 2.58 | 41.9 ± 22.7 | 19.9 ± 5.9 | 62.0 ± 23.0 | 337.0 ± 124.8 | 32.8 ± 17.1 | 69.6 ± 7.5 | 74.4 ± 7.4 | 0.861 ± 0.031 | 1.25 ± 0.58 | 0.00 ± 0.00 | 10.5 ± 5.1 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| D | -3.15 ± 1.66 * † | -0.93 ± 14.13 | -0.09 ± 0.05 * | +16.43 ± 3.17 * † | -1.52 ± 1.53 | -4.82 ± 0.95 * |
| F | -0.83 ± 1.55 | -1.88 ± 7.25 | -0.02 ± 0.04 | +9.28 ± 2.63 * † | +0.15 ± 1.36 | -2.74 ± 0.75 * |
| D+ | -2.87 ± 1.64 * † | -2.75 ± 13.75 | -0.08 ± 0.05 * | +13.17 ± 3.05 * † | -1.55 ± 1.44 * | -3.78 ± 0.89 * |
| F_r | -0.46 ± 1.64 | -2.58 ± 7.36 | -0.01 ± 0.05 | +6.32 ± 2.40 * † | +0.19 ± 1.45 | -1.90 ± 0.71 * |

####### σ = 0.0, bias = 2.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| D | 78.4 ± 19.0 | 286.9 ± 124.3 | 2.082 ± 0.543 | 75.4 ± 8.7 | 7.24 ± 2.88 | 16.3 ± 15.5 | 24.5 ± 15.8 | 34.6 ± 17.8 | 225.3 ± 121.4 | 15.4 ± 12.7 | 72.1 ± 6.9 | 79.5 ± 8.6 | 0.878 ± 0.030 | 2.57 ± 1.02 | 0.00 ± 0.00 | 13.2 ± 8.7 |
| F | 79.9 ± 19.7 | 279.3 ± 117.5 | 2.119 ± 0.563 | 87.3 ± 6.8 | 3.68 ± 1.94 | 42.6 ± 21.6 | 7.9 ± 4.8 | 37.1 ± 18.4 | 218.3 ± 115.6 | 17.8 ± 13.2 | 78.6 ± 7.5 | 89.7 ± 5.7 | 0.909 ± 0.030 | 2.44 ± 1.14 | 0.00 ± 0.00 | 29.1 ± 9.6 |
| D+ | 78.5 ± 19.1 | 290.3 ± 126.7 | 2.086 ± 0.545 | 75.8 ± 8.3 | 7.12 ± 2.75 | 14.6 ± 11.7 | 3.4 ± 1.5 | 34.7 ± 17.9 | 228.5 ± 123.9 | 14.9 ± 12.2 | 72.5 ± 6.7 | 79.4 ± 8.4 | 0.879 ± 0.029 | 2.59 ± 1.01 | 0.00 ± 0.00 | 9.6 ± 7.8 |
| F_r | 78.9 ± 18.8 | 287.5 ± 121.4 | 2.094 ± 0.527 | 82.4 ± 6.9 | 5.14 ± 1.97 | 27.5 ± 16.1 | 9.8 ± 4.8 | 35.6 ± 17.5 | 225.4 ± 120.5 | 16.0 ± 11.8 | 75.3 ± 7.3 | 86.1 ± 5.7 | 0.896 ± 0.030 | 2.54 ± 1.08 | 0.00 ± 0.00 | 21.0 ± 9.4 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| D | -0.22 ± 1.20 | +14.26 ± 20.00 | +0.00 ± 0.04 | +3.67 ± 2.25 * † | +0.32 ± 1.18 | -1.06 ± 0.68 * |
| F | +1.35 ± 1.71 | +6.70 ± 24.89 | +0.04 ± 0.05 | +15.54 ± 2.48 * † | +2.78 ± 1.67 * | -4.62 ± 0.79 * |
| D+ | -0.10 ± 1.18 | +17.65 ± 20.18 | +0.00 ± 0.04 | +4.08 ± 2.23 * † | +0.43 ± 1.19 | -1.18 ± 0.67 * |
| F_r | +0.36 ± 1.81 | +14.85 ± 27.28 | +0.01 ± 0.05 | +10.69 ± 2.27 * † | +1.37 ± 1.82 | -3.16 ± 0.69 * |

####### σ = 0.0, bias = 2.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| D | 105.1 ± 23.3 | 399.9 ± 123.6 | 2.827 ± 0.666 | 66.3 ± 8.5 | 9.92 ± 2.86 | 34.9 ± 20.1 | 43.5 ± 19.0 | 60.9 ± 22.0 | 338.0 ± 121.1 | 32.8 ± 17.6 | 69.7 ± 7.8 | 70.7 ± 8.0 | 0.859 ± 0.031 | 1.22 ± 0.57 | 0.00 ± 0.00 | 11.4 ± 8.5 |
| F | 105.5 ± 24.8 | 397.9 ± 120.7 | 2.837 ± 0.719 | 76.5 ± 8.2 | 6.90 ± 2.55 | 55.8 ± 24.7 | 14.8 ± 6.2 | 62.0 ± 23.7 | 335.4 ± 118.4 | 32.4 ± 20.2 | 74.9 ± 6.4 | 80.0 ± 7.2 | 0.885 ± 0.026 | 1.30 ± 0.56 | 0.00 ± 0.00 | 23.0 ± 8.2 |
| D+ | 105.3 ± 23.5 | 399.7 ± 121.7 | 2.834 ± 0.671 | 66.8 ± 8.8 | 9.76 ± 2.94 | 36.8 ± 23.1 | 6.1 ± 2.3 | 61.1 ± 22.3 | 337.1 ± 119.9 | 31.9 ± 17.6 | 69.5 ± 7.8 | 71.8 ± 8.4 | 0.860 ± 0.030 | 1.22 ± 0.56 | 0.00 ± 0.00 | 8.8 ± 7.4 |
| F_r | 104.4 ± 22.5 | 402.5 ± 117.9 | 2.804 ± 0.640 | 74.3 ± 7.3 | 7.58 ± 2.48 | 43.2 ± 19.1 | 17.0 ± 6.0 | 60.7 ± 21.3 | 340.6 ± 113.0 | 31.5 ± 18.1 | 74.2 ± 5.9 | 78.3 ± 7.7 | 0.880 ± 0.025 | 1.30 ± 0.58 | 0.00 ± 0.00 | 15.2 ± 7.0 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| D | -1.76 ± 1.29 * † | -2.20 ± 5.95 | -0.05 ± 0.03 * | +5.12 ± 2.01 * † | -0.94 ± 1.13 | -1.50 ± 0.61 * |
| F | -1.33 ± 2.26 | -4.23 ± 15.15 | -0.04 ± 0.06 | +15.28 ± 3.11 * † | +0.17 ± 2.10 | -4.52 ± 0.95 * |
| D+ | -1.52 ± 1.30 * | -2.39 ± 6.44 | -0.04 ± 0.04 * | +5.62 ± 2.57 * † | -0.74 ± 1.10 | -1.66 ± 0.81 * |
| F_r | -2.50 ± 1.80 * † | +0.41 ± 12.01 | -0.07 ± 0.05 * | +13.13 ± 2.93 * † | -1.16 ± 1.60 | -3.84 ± 0.90 * |

####### σ = 0.0, bias = 5.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| D | 78.5 ± 18.4 | 275.3 ± 124.5 | 2.075 ± 0.515 | 73.1 ± 9.3 | 7.88 ± 2.85 | 15.6 ± 13.9 | 2.5 ± 3.3 | 34.3 ± 17.3 | 215.2 ± 121.1 | 16.4 ± 13.4 | 70.2 ± 7.4 | 80.0 ± 8.1 | 0.871 ± 0.031 | 2.52 ± 1.06 | 0.00 ± 0.00 | 5.8 ± 7.7 |
| F | 80.2 ± 19.1 | 273.7 ± 109.4 | 2.128 ± 0.542 | 92.7 ± 5.4 | 2.10 ± 1.47 | 59.2 ± 33.9 | 4.7 ± 3.4 | 37.8 ± 17.9 | 214.0 ± 107.1 | 18.4 ± 14.1 | 81.8 ± 6.2 | 93.6 ± 5.0 | 0.924 ± 0.026 | 2.32 ± 1.09 | 0.00 ± 0.00 | 45.9 ± 18.9 |
| D+ | 78.4 ± 18.7 | 274.2 ± 124.9 | 2.075 ± 0.522 | 72.9 ± 9.1 | 7.94 ± 2.83 | 15.2 ± 14.0 | 0.2 ± 0.4 | 34.3 ± 17.5 | 214.1 ± 121.8 | 16.4 ± 13.2 | 70.2 ± 7.5 | 80.1 ± 8.4 | 0.871 ± 0.032 | 2.51 ± 1.07 | 0.00 ± 0.00 | 5.3 ± 8.0 |
| F_r | 79.9 ± 19.5 | 282.6 ± 118.0 | 2.119 ± 0.556 | 88.5 ± 6.5 | 3.40 ± 2.06 | 40.2 ± 27.2 | 7.2 ± 4.6 | 37.1 ± 18.3 | 223.1 ± 115.6 | 16.9 ± 12.9 | 79.1 ± 7.2 | 90.6 ± 6.3 | 0.912 ± 0.031 | 2.48 ± 1.16 | 0.00 ± 0.00 | 33.2 ± 15.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| D | -0.11 ± 0.67 | +2.65 ± 9.42 | -0.01 ± 0.02 | +1.32 ± 1.28 * | +0.06 ± 0.69 | -0.42 ± 0.39 * |
| F | +1.64 ± 1.75 | +1.02 ± 24.44 | +0.05 ± 0.05 | +20.96 ± 2.19 * † | +3.51 ± 1.75 * | -6.20 ± 0.73 * |
| D+ | -0.14 ± 0.62 | +1.59 ± 8.18 | -0.01 ± 0.02 | +1.17 ± 1.04 * | -0.00 ± 0.62 | -0.36 ± 0.33 * |
| F_r | +1.33 ± 1.61 | +9.97 ± 25.02 | +0.04 ± 0.05 | +16.79 ± 2.54 * † | +2.84 ± 1.58 * | -4.90 ± 0.78 * |

####### σ = 0.0, bias = 5.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| D | 106.3 ± 23.6 | 399.6 ± 121.9 | 2.859 ± 0.672 | 63.4 ± 9.8 | 10.80 ± 3.31 | 37.0 ± 22.2 | 3.0 ± 2.9 | 61.6 ± 22.5 | 336.6 ± 121.1 | 34.0 ± 17.6 | 66.5 ± 8.1 | 72.2 ± 7.8 | 0.849 ± 0.033 | 1.22 ± 0.56 | 0.00 ± 0.00 | 5.0 ± 6.7 |
| F | 105.9 ± 24.5 | 399.8 ± 123.7 | 2.844 ± 0.709 | 86.1 ± 7.2 | 4.14 ± 2.32 | 80.0 ± 31.1 | 8.7 ± 4.7 | 63.1 ± 23.4 | 337.2 ± 121.2 | 31.4 ± 18.7 | 79.1 ± 5.5 | 87.5 ± 6.3 | 0.907 ± 0.025 | 1.34 ± 0.60 | 0.00 ± 0.00 | 42.0 ± 17.5 |
| D+ | 106.5 ± 23.5 | 401.9 ± 122.1 | 2.867 ± 0.673 | 64.0 ± 11.1 | 10.60 ± 3.52 | 38.1 ± 22.9 | 0.2 ± 0.4 | 61.8 ± 22.4 | 339.4 ± 120.1 | 33.7 ± 17.7 | 66.9 ± 8.3 | 72.7 ± 7.9 | 0.851 ± 0.034 | 1.23 ± 0.58 | 0.00 ± 0.00 | 4.7 ± 6.2 |
| F_r | 105.7 ± 23.1 | 405.7 ± 118.6 | 2.837 ± 0.665 | 78.6 ± 8.1 | 6.28 ± 2.42 | 57.5 ± 27.0 | 12.8 ± 5.4 | 62.2 ± 22.0 | 344.1 ± 114.1 | 33.1 ± 19.1 | 74.6 ± 6.7 | 82.5 ± 7.2 | 0.888 ± 0.027 | 1.31 ± 0.57 | 0.00 ± 0.00 | 27.3 ± 11.0 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| D | -0.57 ± 0.78 | -2.53 ± 5.52 | -0.02 ± 0.02 | +2.17 ± 1.89 * † | -0.25 ± 0.70 | -0.62 ± 0.52 * |
| F | -0.94 ± 2.13 | -2.34 ± 14.83 | -0.03 ± 0.06 | +24.85 ± 3.45 * † | +1.24 ± 1.99 | -7.28 ± 1.02 * |
| D+ | -0.38 ± 0.57 | -0.19 ± 4.31 | -0.01 ± 0.02 | +2.76 ± 1.46 * † | -0.05 ± 0.53 | -0.82 ± 0.43 * |
| F_r | -1.15 ± 1.95 | +3.55 ± 14.59 | -0.04 ± 0.05 | +17.41 ± 3.15 * † | +0.40 ± 1.79 | -5.14 ± 0.95 * |

####### σ = 0.5, bias = 1.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| D | 78.7 ± 19.1 | 294.9 ± 129.2 | 2.094 ± 0.550 | 78.8 ± 7.8 | 6.24 ± 2.45 | 17.9 ± 13.6 | 66.8 ± 36.9 | 35.1 ± 18.0 | 232.3 ± 128.5 | 14.9 ± 11.3 | 74.0 ± 6.4 | 82.4 ± 7.0 | 0.887 ± 0.028 | 2.56 ± 1.05 | 0.00 ± 0.00 | 20.0 ± 11.7 |
| F | 78.9 ± 19.0 | 292.4 ± 124.6 | 2.099 ± 0.547 | 82.8 ± 7.9 | 5.08 ± 2.48 | 27.6 ± 14.1 | 10.0 ± 5.4 | 35.7 ± 17.7 | 229.9 ± 122.4 | 14.8 ± 11.7 | 75.7 ± 7.1 | 86.4 ± 7.0 | 0.897 ± 0.030 | 2.57 ± 1.09 | 0.00 ± 0.00 | 20.6 ± 8.7 |
| D+ | 78.9 ± 19.1 | 288.6 ± 124.2 | 2.100 ± 0.542 | 77.4 ± 8.5 | 6.68 ± 2.75 | 18.7 ± 15.8 | 32.5 ± 12.1 | 35.2 ± 17.9 | 227.4 ± 122.7 | 15.6 ± 12.0 | 73.2 ± 7.1 | 82.2 ± 7.7 | 0.884 ± 0.030 | 2.55 ± 1.04 | 0.00 ± 0.00 | 18.6 ± 10.9 |
| F_r | 77.8 ± 18.9 | 273.8 ± 117.6 | 2.064 ± 0.535 | 77.7 ± 7.2 | 6.54 ± 2.27 | 23.5 ± 15.4 | 12.0 ± 4.9 | 34.1 ± 17.6 | 212.6 ± 116.6 | 16.3 ± 12.0 | 73.5 ± 7.1 | 83.0 ± 6.5 | 0.885 ± 0.030 | 2.44 ± 1.02 | 0.00 ± 0.00 | 16.2 ± 8.4 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| D | +0.11 ± 1.62 | +22.28 ± 24.15 | +0.01 ± 0.05 | +7.09 ± 2.16 * † | +0.88 ± 1.61 | -2.06 ± 0.63 * |
| F | +0.37 ± 1.32 | +19.73 ± 22.57 | +0.02 ± 0.04 | +11.02 ± 2.37 * † | +1.39 ± 1.30 * | -3.22 ± 0.71 * |
| D+ | +0.31 ± 1.69 | +15.98 ± 26.22 | +0.02 ± 0.05 | +5.70 ± 2.10 * † | +0.93 ± 1.64 | -1.62 ± 0.61 * |
| F_r | -0.80 ± 1.52 | +1.20 ± 24.59 | -0.02 ± 0.05 | +6.01 ± 2.71 * † | -0.15 ± 1.51 | -1.76 ± 0.81 * |

####### σ = 0.5, bias = 1.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| D | 105.0 ± 23.5 | 399.8 ± 120.8 | 2.820 ± 0.669 | 71.2 ± 7.2 | 8.56 ± 2.62 | 39.7 ± 20.8 | 136.6 ± 59.4 | 61.1 ± 22.4 | 338.1 ± 117.5 | 31.9 ± 18.4 | 72.4 ± 6.8 | 74.6 ± 7.5 | 0.871 ± 0.029 | 1.23 ± 0.58 | 0.00 ± 0.00 | 18.0 ± 11.9 |
| F | 104.8 ± 22.6 | 396.4 ± 119.8 | 2.818 ± 0.645 | 72.1 ± 7.9 | 8.24 ± 2.78 | 43.8 ± 18.0 | 18.1 ± 6.0 | 60.9 ± 21.5 | 334.4 ± 116.4 | 31.3 ± 17.7 | 72.4 ± 6.6 | 76.7 ± 8.0 | 0.873 ± 0.027 | 1.28 ± 0.59 | 0.00 ± 0.00 | 17.1 ± 9.8 |
| D+ | 105.3 ± 22.9 | 397.2 ± 121.2 | 2.834 ± 0.655 | 68.4 ± 8.0 | 9.38 ± 3.00 | 36.3 ± 21.4 | 53.7 ± 14.3 | 61.1 ± 21.7 | 335.4 ± 118.6 | 32.8 ± 18.1 | 70.7 ± 7.3 | 72.8 ± 8.1 | 0.864 ± 0.030 | 1.22 ± 0.57 | 0.00 ± 0.00 | 14.1 ± 9.5 |
| F_r | 106.4 ± 24.2 | 405.5 ± 123.2 | 2.859 ± 0.688 | 68.8 ± 7.4 | 9.18 ± 2.53 | 41.8 ± 20.1 | 19.4 ± 5.8 | 62.1 ± 22.9 | 343.1 ± 120.9 | 32.8 ± 16.4 | 70.1 ± 7.7 | 75.1 ± 7.3 | 0.864 ± 0.031 | 1.26 ± 0.57 | 0.00 ± 0.00 | 11.7 ± 6.7 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| D | -1.90 ± 1.37 * † | -2.35 ± 6.72 | -0.05 ± 0.04 * | +9.95 ± 2.32 * † | -0.75 ± 1.26 | -2.86 ± 0.66 * |
| F | -2.05 ± 1.54 * † | -5.67 ± 6.65 | -0.06 ± 0.04 * | +10.93 ± 2.92 * † | -0.92 ± 1.35 | -3.18 ± 0.86 * |
| D+ | -1.57 ± 1.25 * † | -4.88 ± 5.39 | -0.04 ± 0.04 * | +7.22 ± 2.37 * † | -0.68 ± 1.08 | -2.04 ± 0.69 * |
| F_r | -0.46 ± 1.70 | +3.38 ± 7.94 | -0.02 ± 0.05 | +7.55 ± 2.87 * † | +0.26 ± 1.48 | -2.24 ± 0.85 * |

####### σ = 0.5, bias = 2.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| D | 78.3 ± 20.4 | 289.6 ± 132.0 | 2.080 ± 0.583 | 80.7 ± 7.7 | 5.68 ± 2.40 | 17.0 ± 14.9 | 30.6 ± 20.1 | 35.0 ± 19.2 | 227.3 ± 130.4 | 15.6 ± 12.6 | 75.7 ± 6.5 | 84.2 ± 7.9 | 0.893 ± 0.029 | 2.57 ± 1.03 | 0.00 ± 0.00 | 22.8 ± 15.7 |
| F | 79.0 ± 19.1 | 274.2 ± 114.6 | 2.095 ± 0.541 | 86.5 ± 7.5 | 3.94 ± 2.21 | 37.4 ± 20.6 | 8.0 ± 5.0 | 36.1 ± 17.9 | 213.2 ± 113.4 | 16.8 ± 12.8 | 78.5 ± 6.9 | 89.3 ± 6.1 | 0.908 ± 0.030 | 2.46 ± 1.17 | 0.00 ± 0.00 | 28.9 ± 12.1 |
| D+ | 78.2 ± 19.6 | 280.6 ± 121.7 | 2.078 ± 0.548 | 79.2 ± 8.3 | 6.12 ± 2.53 | 17.1 ± 15.3 | 9.2 ± 5.1 | 34.7 ± 18.3 | 219.9 ± 119.5 | 16.1 ± 12.6 | 74.5 ± 6.8 | 83.2 ± 7.3 | 0.889 ± 0.029 | 2.56 ± 1.05 | 0.00 ± 0.00 | 18.0 ± 12.3 |
| F_r | 78.9 ± 19.2 | 275.4 ± 114.3 | 2.093 ± 0.542 | 81.3 ± 7.7 | 5.52 ± 2.42 | 28.5 ± 18.9 | 10.7 ± 5.3 | 35.5 ± 17.9 | 213.7 ± 114.3 | 17.9 ± 13.1 | 74.8 ± 7.5 | 85.3 ± 7.1 | 0.893 ± 0.033 | 2.39 ± 1.08 | 0.00 ± 0.00 | 23.0 ± 13.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| D | -0.30 ± 2.02 | +17.00 ± 25.00 | -0.00 ± 0.06 | +8.98 ± 2.25 * † | +0.70 ± 2.02 | -2.62 ± 0.69 * |
| F | +0.43 ± 1.53 | +1.61 ± 23.86 | +0.01 ± 0.05 | +14.76 ± 2.45 * † | +1.83 ± 1.47 * | -4.36 ± 0.77 * |
| D+ | -0.37 ± 1.68 | +8.00 ± 25.34 | -0.00 ± 0.05 | +7.43 ± 2.48 * † | +0.43 ± 1.67 | -2.18 ± 0.75 * |
| F_r | +0.32 ± 1.80 | +2.73 ± 26.52 | +0.01 ± 0.06 | +9.55 ± 2.58 * † | +1.23 ± 1.81 | -2.78 ± 0.80 * |

####### σ = 0.5, bias = 2.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| D | 104.2 ± 23.3 | 394.6 ± 123.0 | 2.798 ± 0.667 | 71.6 ± 8.8 | 8.36 ± 2.82 | 37.8 ± 21.1 | 58.9 ± 28.9 | 60.3 ± 22.3 | 333.6 ± 118.8 | 31.6 ± 19.2 | 72.2 ± 6.7 | 76.1 ± 7.8 | 0.872 ± 0.027 | 1.25 ± 0.59 | 0.00 ± 0.00 | 17.3 ± 9.2 |
| F | 105.5 ± 23.7 | 399.0 ± 123.5 | 2.832 ± 0.683 | 76.0 ± 7.2 | 7.08 ± 2.31 | 55.0 ± 22.3 | 14.2 ± 5.4 | 61.9 ± 22.6 | 337.4 ± 120.3 | 32.2 ± 18.6 | 74.6 ± 6.2 | 79.9 ± 7.7 | 0.883 ± 0.027 | 1.29 ± 0.55 | 0.00 ± 0.00 | 22.8 ± 11.1 |
| D+ | 105.1 ± 22.5 | 396.3 ± 121.5 | 2.827 ± 0.646 | 69.2 ± 9.8 | 9.10 ± 3.29 | 37.0 ± 20.1 | 14.1 ± 4.8 | 60.9 ± 21.5 | 334.8 ± 118.0 | 32.0 ± 18.7 | 70.7 ± 7.2 | 73.7 ± 8.4 | 0.866 ± 0.031 | 1.24 ± 0.59 | 0.00 ± 0.00 | 14.0 ± 8.9 |
| F_r | 104.5 ± 22.9 | 396.0 ± 112.2 | 2.804 ± 0.651 | 72.0 ± 8.2 | 8.28 ± 2.79 | 46.1 ± 23.3 | 16.7 ± 5.7 | 60.6 ± 21.9 | 333.5 ± 109.7 | 32.9 ± 18.2 | 72.8 ± 6.1 | 77.2 ± 7.9 | 0.873 ± 0.028 | 1.27 ± 0.55 | 0.00 ± 0.00 | 16.1 ± 8.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| D | -2.68 ± 1.35 * † | -7.47 ± 6.65 * | -0.08 ± 0.04 * | +10.37 ± 2.46 * † | -1.51 ± 1.25 * | -3.06 ± 0.74 * |
| F | -1.39 ± 2.04 | -3.09 ± 15.03 | -0.04 ± 0.06 | +14.75 ± 2.96 * † | +0.06 ± 1.85 | -4.34 ± 0.92 * |
| D+ | -1.78 ± 1.16 * † | -5.80 ± 5.65 * | -0.05 ± 0.04 * | +7.98 ± 2.54 * † | -0.88 ± 1.05 | -2.32 ± 0.75 * |
| F_r | -2.32 ± 1.92 * | -6.07 ± 14.25 | -0.07 ± 0.05 * | +10.78 ± 3.02 * † | -1.23 ± 1.77 | -3.14 ± 0.92 * |

####### σ = 0.5, bias = 5.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| D | 78.5 ± 19.5 | 278.1 ± 125.0 | 2.084 ± 0.549 | 76.4 ± 7.8 | 6.96 ± 2.51 | 18.0 ± 15.4 | 7.1 ± 6.1 | 34.8 ± 18.2 | 218.3 ± 122.3 | 16.1 ± 12.8 | 72.7 ± 7.3 | 82.0 ± 7.9 | 0.881 ± 0.031 | 2.55 ± 1.12 | 0.00 ± 0.00 | 14.8 ± 10.3 |
| F | 80.3 ± 19.4 | 281.2 ± 115.4 | 2.133 ± 0.555 | 91.9 ± 5.6 | 2.32 ± 1.50 | 55.2 ± 26.3 | 4.7 ± 3.2 | 37.8 ± 18.2 | 221.9 ± 112.1 | 18.2 ± 14.5 | 81.5 ± 6.5 | 92.9 ± 5.1 | 0.922 ± 0.027 | 2.36 ± 1.12 | 0.00 ± 0.00 | 43.0 ± 17.0 |
| D+ | 78.6 ± 19.5 | 281.3 ± 127.3 | 2.090 ± 0.551 | 75.8 ± 8.1 | 7.14 ± 2.64 | 16.2 ± 14.4 | 0.9 ± 0.9 | 34.8 ± 18.2 | 221.8 ± 123.8 | 15.5 ± 12.3 | 72.3 ± 7.2 | 81.3 ± 7.9 | 0.879 ± 0.031 | 2.58 ± 1.09 | 0.00 ± 0.00 | 11.7 ± 9.5 |
| F_r | 79.6 ± 19.3 | 283.2 ± 116.6 | 2.116 ± 0.550 | 88.0 ± 7.0 | 3.48 ± 1.99 | 38.0 ± 26.7 | 7.0 ± 4.7 | 36.8 ± 18.0 | 223.6 ± 114.2 | 16.5 ± 12.9 | 79.0 ± 6.9 | 90.4 ± 6.3 | 0.911 ± 0.031 | 2.52 ± 1.19 | 0.00 ± 0.00 | 32.1 ± 13.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| D | -0.02 ± 1.32 | +5.49 ± 19.71 | +0.00 ± 0.04 | +4.62 ± 2.19 * † | +0.53 ± 1.29 | -1.34 ± 0.69 * |
| F | +1.73 ± 1.70 * | +8.55 ± 24.87 | +0.05 ± 0.05 | +20.19 ± 2.28 * † | +3.54 ± 1.69 * | -5.98 ± 0.75 * |
| D+ | +0.02 ± 1.27 | +8.66 ± 18.68 | +0.01 ± 0.04 | +4.06 ± 2.11 * † | +0.49 ± 1.23 | -1.16 ± 0.66 * |
| F_r | +1.05 ± 1.68 | +10.55 ± 26.48 | +0.04 ± 0.05 | +16.26 ± 2.62 * † | +2.52 ± 1.64 * | -4.82 ± 0.84 * |

####### σ = 0.5, bias = 5.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| D | 105.6 ± 23.9 | 398.1 ± 122.6 | 2.838 ± 0.688 | 67.5 ± 8.8 | 9.56 ± 2.86 | 36.7 ± 21.3 | 11.3 ± 8.0 | 61.4 ± 22.9 | 336.1 ± 119.3 | 33.3 ± 18.8 | 70.4 ± 7.7 | 72.7 ± 8.3 | 0.862 ± 0.028 | 1.25 ± 0.58 | 0.00 ± 0.00 | 12.7 ± 10.8 |
| F | 105.1 ± 23.6 | 399.2 ± 122.7 | 2.820 ± 0.671 | 85.6 ± 7.6 | 4.26 ± 2.40 | 74.6 ± 31.2 | 8.9 ± 4.6 | 62.2 ± 22.4 | 337.5 ± 118.5 | 30.7 ± 18.3 | 79.0 ± 5.9 | 87.3 ± 6.4 | 0.907 ± 0.025 | 1.34 ± 0.59 | 0.00 ± 0.00 | 36.3 ± 17.3 |
| D+ | 106.4 ± 24.5 | 402.0 ± 123.8 | 2.863 ± 0.712 | 67.0 ± 9.0 | 9.72 ± 2.93 | 39.0 ± 21.0 | 1.1 ± 1.1 | 62.0 ± 23.6 | 339.8 ± 121.3 | 33.6 ± 19.0 | 69.5 ± 7.1 | 72.8 ± 8.1 | 0.860 ± 0.028 | 1.25 ± 0.59 | 0.00 ± 0.00 | 9.1 ± 7.3 |
| F_r | 105.4 ± 22.5 | 404.7 ± 117.2 | 2.830 ± 0.642 | 77.8 ± 8.7 | 6.50 ± 2.59 | 55.4 ± 25.9 | 13.2 ± 5.5 | 61.9 ± 21.4 | 342.5 ± 114.1 | 32.2 ± 18.5 | 74.6 ± 6.3 | 81.8 ± 6.9 | 0.887 ± 0.026 | 1.31 ± 0.56 | 0.00 ± 0.00 | 24.3 ± 8.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| D | -1.26 ± 1.04 * | -4.02 ± 5.40 | -0.04 ± 0.03 * | +6.31 ± 2.20 * † | -0.46 ± 0.96 | -1.86 ± 0.63 * |
| F | -1.78 ± 1.92 | -2.90 ± 14.15 | -0.06 ± 0.05 * | +24.37 ± 3.32 * † | +0.33 ± 1.79 | -7.16 ± 1.00 * |
| D+ | -0.46 ± 1.09 | -0.13 ± 6.06 | -0.01 ± 0.03 | +5.77 ± 2.06 * † | +0.19 ± 0.99 | -1.70 ± 0.63 * |
| F_r | -1.44 ± 1.91 | +2.55 ± 14.67 | -0.04 ± 0.05 | +16.61 ± 2.93 * † | +0.08 ± 1.73 | -4.92 ± 0.91 * |

####### σ = 1.0, bias = 1.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| D | 78.4 ± 19.1 | 287.8 ± 127.8 | 2.081 ± 0.543 | 80.0 ± 6.9 | 5.94 ± 2.31 | 18.6 ± 14.0 | 64.5 ± 40.1 | 34.9 ± 18.0 | 227.0 ± 124.4 | 15.3 ± 11.4 | 74.3 ± 6.6 | 84.8 ± 6.6 | 0.889 ± 0.028 | 2.47 ± 1.06 | 0.00 ± 0.00 | 18.9 ± 12.0 |
| F | 79.1 ± 19.2 | 290.5 ± 120.2 | 2.100 ± 0.554 | 82.1 ± 7.4 | 5.30 ± 2.40 | 27.8 ± 18.9 | 10.2 ± 5.2 | 35.8 ± 18.1 | 228.0 ± 119.0 | 15.3 ± 12.0 | 75.6 ± 6.4 | 85.6 ± 6.6 | 0.895 ± 0.028 | 2.46 ± 1.14 | 0.00 ± 0.00 | 21.6 ± 10.6 |
| D+ | 78.2 ± 19.1 | 289.9 ± 130.4 | 2.074 ± 0.547 | 78.7 ± 7.7 | 6.34 ± 2.61 | 18.7 ± 14.3 | 32.0 ± 13.4 | 34.6 ± 18.0 | 228.6 ± 127.8 | 14.7 ± 11.6 | 73.9 ± 6.7 | 83.6 ± 7.9 | 0.887 ± 0.028 | 2.50 ± 1.04 | 0.00 ± 0.00 | 20.6 ± 14.9 |
| F_r | 78.4 ± 18.7 | 278.8 ± 117.3 | 2.079 ± 0.530 | 77.5 ± 7.5 | 6.68 ± 2.53 | 23.2 ± 15.9 | 12.0 ± 5.4 | 34.7 ± 17.5 | 216.8 ± 115.2 | 17.4 ± 13.3 | 73.5 ± 7.4 | 82.7 ± 7.0 | 0.884 ± 0.032 | 2.40 ± 1.06 | 0.00 ± 0.00 | 18.2 ± 13.2 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| D | -0.17 ± 1.56 | +15.12 ± 23.57 | +0.00 ± 0.05 | +8.24 ± 2.46 * † | +0.60 ± 1.54 | -2.36 ± 0.72 * |
| F | +0.53 ± 1.54 | +17.88 ± 20.54 | +0.02 ± 0.05 | +10.38 ± 2.43 * † | +1.50 ± 1.55 | -3.00 ± 0.73 * |
| D+ | -0.37 ± 1.62 | +17.23 ± 26.15 | -0.01 ± 0.05 | +6.94 ± 2.48 * † | +0.32 ± 1.60 | -1.96 ± 0.74 * |
| F_r | -0.18 ± 1.59 | +6.16 ± 24.07 | -0.00 ± 0.05 | +5.73 ± 2.88 * † | +0.42 ± 1.62 | -1.62 ± 0.87 * |

####### σ = 1.0, bias = 1.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| D | 104.8 ± 23.0 | 403.6 ± 122.5 | 2.817 ± 0.661 | 72.5 ± 8.1 | 8.14 ± 2.69 | 38.6 ± 20.5 | 126.3 ± 51.7 | 60.9 ± 21.9 | 341.8 ± 118.1 | 31.8 ± 18.2 | 72.1 ± 6.5 | 76.7 ± 8.0 | 0.873 ± 0.027 | 1.26 ± 0.53 | 0.00 ± 0.00 | 17.8 ± 10.5 |
| F | 104.3 ± 23.1 | 401.1 ± 113.9 | 2.802 ± 0.663 | 72.1 ± 8.0 | 8.30 ± 3.03 | 42.3 ± 18.7 | 17.1 ± 5.8 | 60.3 ± 22.2 | 337.7 ± 112.3 | 30.7 ± 18.0 | 72.2 ± 6.1 | 77.0 ± 8.9 | 0.872 ± 0.028 | 1.28 ± 0.58 | 0.00 ± 0.00 | 17.8 ± 10.1 |
| D+ | 104.4 ± 23.4 | 402.7 ± 119.5 | 2.806 ± 0.680 | 70.9 ± 8.9 | 8.64 ± 3.08 | 36.6 ± 21.9 | 54.4 ± 16.5 | 60.4 ± 22.4 | 339.7 ± 117.3 | 31.1 ± 17.2 | 72.5 ± 6.6 | 75.3 ± 8.3 | 0.871 ± 0.029 | 1.26 ± 0.56 | 0.00 ± 0.00 | 18.8 ± 11.4 |
| F_r | 105.2 ± 22.7 | 406.0 ± 117.9 | 2.825 ± 0.655 | 68.1 ± 8.1 | 9.44 ± 2.87 | 41.0 ± 18.5 | 18.6 ± 5.5 | 60.8 ± 21.7 | 343.3 ± 114.7 | 31.2 ± 17.2 | 69.9 ± 6.7 | 75.3 ± 8.1 | 0.862 ± 0.029 | 1.27 ± 0.57 | 0.00 ± 0.00 | 12.9 ± 8.8 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| D | -2.06 ± 1.53 * † | +1.51 ± 12.14 | -0.06 ± 0.04 * | +11.25 ± 2.68 * † | -0.94 ± 1.39 | -3.28 ± 0.79 * |
| F | -2.61 ± 1.86 * † | -1.01 ± 12.25 | -0.07 ± 0.05 * | +10.88 ± 2.80 * † | -1.54 ± 1.69 | -3.12 ± 0.80 * |
| D+ | -2.50 ± 1.42 * † | +0.54 ± 11.41 | -0.07 ± 0.04 * | +9.68 ± 2.71 * † | -1.42 ± 1.29 * | -2.78 ± 0.78 * |
| F_r | -1.68 ± 1.54 * | +3.90 ± 12.11 | -0.05 ± 0.04 * | +6.85 ± 2.49 * † | -0.97 ± 1.41 | -1.98 ± 0.74 * |

####### σ = 1.0, bias = 2.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| D | 78.3 ± 19.1 | 279.0 ± 122.3 | 2.079 ± 0.542 | 81.1 ± 6.5 | 5.58 ± 2.13 | 21.2 ± 16.7 | 40.9 ± 25.4 | 34.9 ± 18.0 | 217.0 ± 121.3 | 16.4 ± 12.1 | 74.7 ± 6.7 | 85.2 ± 7.1 | 0.892 ± 0.027 | 2.43 ± 1.02 | 0.00 ± 0.00 | 25.4 ± 15.8 |
| F | 79.3 ± 19.0 | 273.0 ± 109.6 | 2.106 ± 0.535 | 86.2 ± 6.8 | 4.06 ± 2.08 | 35.9 ± 23.0 | 8.3 ± 4.6 | 36.3 ± 17.9 | 212.1 ± 108.8 | 17.4 ± 13.1 | 77.7 ± 6.9 | 89.7 ± 5.9 | 0.906 ± 0.028 | 2.44 ± 1.15 | 0.00 ± 0.00 | 28.9 ± 13.2 |
| D+ | 78.2 ± 19.2 | 283.1 ± 127.1 | 2.081 ± 0.548 | 79.9 ± 7.2 | 5.96 ± 2.40 | 18.0 ± 13.0 | 15.3 ± 6.8 | 34.7 ± 18.1 | 222.0 ± 124.9 | 15.7 ± 12.3 | 74.5 ± 6.9 | 84.2 ± 7.3 | 0.890 ± 0.028 | 2.48 ± 1.04 | 0.00 ± 0.00 | 21.8 ± 15.0 |
| F_r | 79.4 ± 19.4 | 286.0 ± 122.0 | 2.108 ± 0.551 | 81.8 ± 7.8 | 5.38 ± 2.46 | 27.2 ± 20.3 | 10.4 ± 5.3 | 36.0 ± 18.2 | 224.7 ± 120.1 | 16.8 ± 13.1 | 75.4 ± 7.1 | 85.7 ± 6.9 | 0.894 ± 0.032 | 2.47 ± 1.10 | 0.00 ± 0.00 | 23.1 ± 13.7 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| D | -0.26 ± 1.56 | +6.40 ± 24.03 | -0.00 ± 0.05 | +9.35 ± 2.54 * † | +0.63 ± 1.54 | -2.72 ± 0.77 * |
| F | +0.76 ± 1.67 | +0.36 ± 24.62 | +0.02 ± 0.05 | +14.42 ± 2.28 * † | +2.07 ± 1.63 * | -4.24 ± 0.70 * |
| D+ | -0.39 ± 1.65 | +10.48 ± 26.24 | -0.00 ± 0.05 | +8.13 ± 2.51 * † | +0.40 ± 1.62 | -2.34 ± 0.75 * |
| F_r | +0.84 ± 1.60 | +13.35 ± 20.93 | +0.03 ± 0.05 | +10.04 ± 2.62 * † | +1.77 ± 1.59 * | -2.92 ± 0.79 * |

####### σ = 1.0, bias = 2.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| D | 103.9 ± 23.1 | 401.6 ± 118.0 | 2.789 ± 0.664 | 73.3 ± 8.1 | 7.94 ± 2.92 | 36.6 ± 20.7 | 76.6 ± 32.3 | 60.1 ± 22.0 | 339.3 ± 114.5 | 30.7 ± 17.6 | 73.2 ± 6.8 | 77.0 ± 8.2 | 0.876 ± 0.028 | 1.26 ± 0.55 | 0.00 ± 0.00 | 19.9 ± 11.5 |
| F | 104.9 ± 23.2 | 398.3 ± 119.2 | 2.816 ± 0.665 | 75.6 ± 7.8 | 7.28 ± 2.92 | 50.2 ± 23.3 | 14.0 ± 5.1 | 61.2 ± 22.1 | 336.4 ± 116.3 | 31.7 ± 18.1 | 73.9 ± 7.2 | 79.2 ± 8.2 | 0.881 ± 0.030 | 1.28 ± 0.56 | 0.00 ± 0.00 | 20.6 ± 9.8 |
| D+ | 105.2 ± 23.2 | 404.7 ± 115.8 | 2.826 ± 0.669 | 70.5 ± 9.3 | 8.78 ± 3.35 | 37.4 ± 23.1 | 25.6 ± 8.3 | 61.1 ± 22.2 | 342.4 ± 112.9 | 32.2 ± 18.4 | 71.9 ± 7.4 | 75.1 ± 8.6 | 0.870 ± 0.031 | 1.27 ± 0.56 | 0.00 ± 0.00 | 17.3 ± 9.6 |
| F_r | 104.6 ± 23.4 | 398.1 ± 120.5 | 2.807 ± 0.667 | 72.5 ± 8.3 | 8.08 ± 2.68 | 42.8 ± 21.7 | 16.3 ± 5.5 | 60.7 ± 22.4 | 335.6 ± 117.7 | 32.0 ± 18.1 | 72.6 ± 6.1 | 77.6 ± 8.2 | 0.874 ± 0.027 | 1.28 ± 0.56 | 0.00 ± 0.00 | 17.8 ± 9.9 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| D | -2.93 ± 1.49 * † | -0.55 ± 11.50 | -0.09 ± 0.04 * | +12.11 ± 2.72 * † | -1.67 ± 1.41 * | -3.48 ± 0.78 * |
| F | -1.96 ± 1.87 * | -3.78 ± 13.41 | -0.06 ± 0.05 * | +14.41 ± 3.11 * † | -0.60 ± 1.71 | -4.14 ± 0.87 * |
| D+ | -1.71 ± 1.46 * | +2.60 ± 12.07 | -0.05 ± 0.04 * | +9.30 ± 2.68 * † | -0.69 ± 1.31 | -2.64 ± 0.78 * |
| F_r | -2.31 ± 1.76 * † | -4.05 ± 14.41 | -0.07 ± 0.05 * | +11.30 ± 3.06 * † | -1.16 ± 1.58 | -3.34 ± 0.94 * |

####### σ = 1.0, bias = 5.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| D | 78.0 ± 19.2 | 278.1 ± 121.6 | 2.069 ± 0.544 | 80.6 ± 7.3 | 5.72 ± 2.39 | 20.0 ± 16.7 | 15.5 ± 12.0 | 34.6 ± 18.0 | 217.6 ± 119.5 | 16.0 ± 12.4 | 74.7 ± 7.4 | 84.8 ± 7.3 | 0.891 ± 0.032 | 2.52 ± 1.06 | 0.00 ± 0.00 | 21.8 ± 12.6 |
| F | 79.8 ± 18.6 | 277.1 ± 112.7 | 2.126 ± 0.531 | 90.0 ± 7.4 | 2.86 ± 2.05 | 43.1 ± 26.1 | 5.1 ± 3.6 | 37.2 ± 17.4 | 215.9 ± 109.7 | 18.3 ± 14.3 | 80.1 ± 6.8 | 92.2 ± 5.8 | 0.916 ± 0.029 | 2.39 ± 1.10 | 0.00 ± 0.00 | 38.7 ± 15.6 |
| D+ | 77.9 ± 19.2 | 280.4 ± 124.4 | 2.071 ± 0.548 | 79.2 ± 7.8 | 6.14 ± 2.55 | 17.3 ± 14.1 | 4.1 ± 2.3 | 34.4 ± 18.0 | 219.7 ± 121.6 | 15.9 ± 12.6 | 74.1 ± 7.6 | 83.6 ± 7.8 | 0.888 ± 0.033 | 2.53 ± 1.05 | 0.00 ± 0.00 | 18.6 ± 11.9 |
| F_r | 79.2 ± 18.9 | 280.4 ± 115.8 | 2.108 ± 0.541 | 87.1 ± 7.0 | 3.76 ± 2.04 | 34.0 ± 21.6 | 7.3 ± 4.5 | 36.3 ± 17.8 | 220.2 ± 114.0 | 16.5 ± 13.1 | 78.3 ± 6.6 | 89.3 ± 6.2 | 0.908 ± 0.029 | 2.49 ± 1.17 | 0.00 ± 0.00 | 29.8 ± 13.4 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| D | -0.55 ± 1.66 | +5.42 ± 22.50 | -0.01 ± 0.05 | +8.90 ± 2.40 * † | +0.30 ± 1.64 | -2.58 ± 0.73 * |
| F | +1.27 ± 1.57 | +4.43 ± 26.80 | +0.05 ± 0.05 | +18.32 ± 2.49 * † | +2.90 ± 1.54 * | -5.44 ± 0.81 * |
| D+ | -0.64 ± 1.51 | +7.77 ± 21.60 | -0.01 ± 0.05 | +7.51 ± 2.46 * † | +0.09 ± 1.49 | -2.16 ± 0.74 * |
| F_r | +0.68 ± 1.71 | +7.72 ± 27.17 | +0.03 ± 0.05 | +15.32 ± 2.50 * † | +2.08 ± 1.68 * | -4.54 ± 0.80 * |

####### σ = 1.0, bias = 5.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| D | 104.9 ± 23.8 | 402.0 ± 119.2 | 2.818 ± 0.685 | 72.3 ± 9.5 | 8.18 ± 3.08 | 39.7 ± 22.3 | 29.1 ± 16.1 | 60.9 ± 22.8 | 339.8 ± 115.7 | 32.0 ± 18.1 | 71.3 ± 7.0 | 77.0 ± 8.8 | 0.871 ± 0.029 | 1.28 ± 0.59 | 0.00 ± 0.00 | 20.5 ± 11.5 |
| F | 105.8 ± 24.0 | 396.5 ± 123.9 | 2.838 ± 0.687 | 81.8 ± 8.8 | 5.36 ± 2.70 | 68.5 ± 27.6 | 9.7 ± 4.8 | 62.5 ± 22.8 | 334.7 ± 120.6 | 31.9 ± 18.3 | 76.8 ± 6.5 | 85.3 ± 7.2 | 0.897 ± 0.027 | 1.33 ± 0.57 | 0.00 ± 0.00 | 34.2 ± 17.4 |
| D+ | 105.2 ± 24.7 | 402.1 ± 121.4 | 2.828 ± 0.706 | 70.4 ± 9.1 | 8.74 ± 3.07 | 38.7 ± 21.8 | 5.9 ± 3.0 | 61.1 ± 23.7 | 339.9 ± 117.9 | 32.9 ± 20.3 | 70.6 ± 7.0 | 76.1 ± 9.1 | 0.868 ± 0.029 | 1.27 ± 0.60 | 0.00 ± 0.00 | 15.2 ± 12.2 |
| F_r | 105.0 ± 22.7 | 397.5 ± 114.1 | 2.820 ± 0.650 | 77.9 ± 7.8 | 6.50 ± 2.48 | 53.7 ± 28.5 | 12.6 ± 5.3 | 61.4 ± 21.6 | 335.6 ± 112.1 | 32.3 ± 18.6 | 74.2 ± 6.3 | 82.1 ± 6.8 | 0.886 ± 0.026 | 1.29 ± 0.57 | 0.00 ± 0.00 | 25.0 ± 10.4 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| D | -1.98 ± 1.54 * | -0.09 ± 11.45 | -0.06 ± 0.05 * | +11.12 ± 2.53 * † | -0.95 ± 1.45 | -3.24 ± 0.74 * |
| F | -1.10 ± 1.92 | -5.61 ± 12.75 | -0.04 ± 0.05 | +20.61 ± 2.97 * † | +0.68 ± 1.75 | -6.06 ± 0.92 * |
| D+ | -1.61 ± 1.42 * | -0.04 ± 11.18 | -0.05 ± 0.04 * | +9.20 ± 2.31 * † | -0.76 ± 1.32 | -2.68 ± 0.67 * |
| F_r | -1.88 ± 1.92 | -4.60 ± 11.60 | -0.06 ± 0.05 * | +16.73 ± 2.90 * † | -0.41 ± 1.70 | -4.92 ± 0.88 * |

##### E3: sensitivity to the communication fraction c (all c scaled; σ = 0)

####### c × 0.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 62.4 ± 12.4 | 190.2 ± 91.7 | 1.642 ± 0.354 | 71.5 ± 9.5 | 8.38 ± 2.94 | 9.4 ± 8.3 | 0.0 ± 0.0 | 22.7 ± 12.1 | 147.9 ± 93.0 | 10.4 ± 8.9 | 69.2 ± 7.2 | 78.8 ± 8.1 | 0.867 ± 0.032 | 2.92 ± 1.02 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 64.2 ± 12.6 | 197.1 ± 95.1 | 1.688 ± 0.360 | 80.7 ± 8.6 | 5.64 ± 2.51 | 18.4 ± 8.2 | 4.1 ± 2.0 | 24.5 ± 12.3 | 155.2 ± 96.3 | 10.5 ± 7.9 | 73.7 ± 8.0 | 85.9 ± 6.6 | 0.890 ± 0.034 | 2.86 ± 1.11 | 0.00 ± 0.00 | 9.9 ± 0.7 |
| C(0.01) | 66.1 ± 12.9 | 198.5 ± 83.2 | 1.746 ± 0.372 | 90.0 ± 6.4 | 2.86 ± 1.71 | 15.6 ± 15.6 | 46.2 ± 24.4 | 26.4 ± 12.6 | 155.6 ± 84.2 | 13.1 ± 10.6 | 78.1 ± 6.9 | 93.0 ± 4.5 | 0.913 ± 0.028 | 2.79 ± 0.95 | 0.00 ± 0.00 | 34.2 ± 15.7 |
| D | 62.4 ± 12.4 | 190.2 ± 91.7 | 1.642 ± 0.354 | 71.5 ± 9.5 | 8.38 ± 2.94 | 9.4 ± 8.3 | 40.3 ± 24.0 | 22.7 ± 12.1 | 147.9 ± 93.0 | 10.4 ± 8.9 | 69.2 ± 7.2 | 78.8 ± 8.1 | 0.867 ± 0.032 | 2.92 ± 1.02 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| F | 62.4 ± 12.4 | 190.2 ± 91.7 | 1.642 ± 0.354 | 71.5 ± 9.5 | 8.38 ± 2.94 | 9.4 ± 8.3 | 0.0 ± 0.0 | 22.7 ± 12.1 | 147.9 ± 93.0 | 10.4 ± 8.9 | 69.2 ± 7.2 | 78.8 ± 8.1 | 0.867 ± 0.032 | 2.92 ± 1.02 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| D+ | 62.4 ± 12.4 | 190.2 ± 91.7 | 1.642 ± 0.354 | 71.5 ± 9.5 | 8.38 ± 2.94 | 9.4 ± 8.3 | 12.5 ± 4.8 | 22.7 ± 12.1 | 147.9 ± 93.0 | 10.4 ± 8.9 | 69.2 ± 7.2 | 78.8 ± 8.1 | 0.867 ± 0.032 | 2.92 ± 1.02 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| F_r | 62.4 ± 12.4 | 190.2 ± 91.7 | 1.642 ± 0.354 | 71.5 ± 9.5 | 8.38 ± 2.94 | 9.4 ± 8.3 | 0.0 ± 0.0 | 22.7 ± 12.1 | 147.9 ± 93.0 | 10.4 ± 8.9 | 69.2 ± 7.2 | 78.8 ± 8.1 | 0.867 ± 0.032 | 2.92 ± 1.02 | 0.00 ± 0.00 | 0.0 ± 0.0 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | +1.78 ± 1.30 * † | +6.83 ± 15.21 | +0.05 ± 0.04 * | +9.18 ± 2.18 * † | +1.78 ± 1.30 * | -2.74 ± 0.66 * |
| C(0.01) | +3.71 ± 1.47 * † | +8.24 ± 14.39 | +0.10 ± 0.04 * | +18.49 ± 2.22 * † | +3.71 ± 1.47 * | -5.52 ± 0.73 * |
| D | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| D+ | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F_r | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |

######## Subgroups (post-hoc secondary analysis): c × 0.0, load medium

| subgroup | share of all jobs % (mean over seeds) |
|---|---|
| two_tier | 49.1 |
| two_tier.training | 18.6 |
| two_tier.io_heavy | 30.5 |
| one_tier | 50.9 |

Absolute means:

| arm | two_tier JCT | two_tier slowdown | two_tier wait | two_tier.training JCT | two_tier.training slowdown | two_tier.training wait | two_tier.io_heavy JCT | two_tier.io_heavy slowdown | two_tier.io_heavy wait | one_tier JCT | one_tier slowdown | one_tier wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 46.5 | 1.191 | 6.7 | 47.7 | 1.226 | 7.9 | 45.9 | 1.171 | 6.1 | 78.3 | 2.088 | 38.6 |
| B(10) | 48.1 | 1.238 | 8.4 | 49.3 | 1.274 | 9.5 | 47.7 | 1.218 | 7.8 | 80.5 | 2.143 | 40.8 |
| C(0.01) | 51.5 | 1.328 | 11.7 | 50.8 | 1.309 | 10.9 | 52.4 | 1.349 | 12.5 | 80.6 | 2.156 | 40.8 |
| D | 46.5 | 1.191 | 6.7 | 47.7 | 1.226 | 7.9 | 45.9 | 1.171 | 6.1 | 78.3 | 2.088 | 38.6 |
| F | 46.5 | 1.191 | 6.7 | 47.7 | 1.226 | 7.9 | 45.9 | 1.171 | 6.1 | 78.3 | 2.088 | 38.6 |
| D+ | 46.5 | 1.191 | 6.7 | 47.7 | 1.226 | 7.9 | 45.9 | 1.171 | 6.1 | 78.3 | 2.088 | 38.6 |
| F_r | 46.5 | 1.191 | 6.7 | 47.7 | 1.226 | 7.9 | 45.9 | 1.171 | 6.1 | 78.3 | 2.088 | 38.6 |

Paired Δ JCT vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +1.69 ± 1.27 * † | +1.62 ± 1.78 | +1.77 ± 1.08 * † | +2.24 ± 2.80 |
| C(0.01) | +5.05 ± 1.62 * † | +3.04 ± 2.21 * † | +6.44 ± 1.67 * † | +2.27 ± 2.75 |
| D | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| D+ | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F_r | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |

Paired Δ slowdown vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +0.05 ± 0.04 * | +0.05 ± 0.05 | +0.05 ± 0.03 * † | +0.05 ± 0.08 |
| C(0.01) | +0.14 ± 0.05 * † | +0.08 ± 0.06 * † | +0.18 ± 0.05 * † | +0.07 ± 0.08 |
| D | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| D+ | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F_r | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |

Paired Δ wait vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +1.69 ± 1.27 * † | +1.62 ± 1.78 | +1.77 ± 1.08 * † | +2.24 ± 2.80 |
| C(0.01) | +5.05 ± 1.62 * † | +3.04 ± 2.21 * † | +6.44 ± 1.67 * † | +2.27 ± 2.75 |
| D | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| D+ | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F_r | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |

####### c × 0.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 86.0 ± 16.8 | 302.1 ± 82.6 | 2.301 ± 0.485 | 59.6 ± 7.5 | 11.86 ± 2.48 | 27.8 ± 15.3 | 0.0 ± 0.0 | 46.3 ± 16.4 | 263.2 ± 82.6 | 25.8 ± 13.5 | 64.5 ± 6.9 | 69.6 ± 7.5 | 0.839 ± 0.029 | 1.33 ± 0.57 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 87.1 ± 16.4 | 301.3 ± 84.1 | 2.330 ± 0.464 | 68.4 ± 9.4 | 9.32 ± 3.13 | 37.6 ± 18.1 | 4.2 ± 2.3 | 47.4 ± 16.0 | 261.3 ± 85.0 | 26.4 ± 12.7 | 67.9 ± 7.8 | 75.5 ± 7.4 | 0.859 ± 0.033 | 1.36 ± 0.59 | 0.00 ± 0.00 | 8.9 ± 2.5 |
| C(0.01) | 90.6 ± 16.1 | 313.3 ± 79.4 | 2.420 ± 0.458 | 84.6 ± 6.7 | 4.52 ± 2.05 | 52.3 ± 35.1 | 114.8 ± 40.8 | 50.9 ± 15.7 | 274.6 ± 79.0 | 26.9 ± 13.4 | 75.9 ± 6.6 | 87.8 ± 5.4 | 0.900 ± 0.028 | 1.50 ± 0.59 | 0.00 ± 0.00 | 32.4 ± 15.3 |
| D | 86.0 ± 16.8 | 302.1 ± 82.6 | 2.301 ± 0.485 | 59.6 ± 7.5 | 11.86 ± 2.48 | 27.8 ± 15.3 | 115.5 ± 52.1 | 46.3 ± 16.4 | 263.2 ± 82.6 | 25.8 ± 13.5 | 64.5 ± 6.9 | 69.6 ± 7.5 | 0.839 ± 0.029 | 1.33 ± 0.57 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| F | 86.0 ± 16.8 | 302.1 ± 82.6 | 2.301 ± 0.485 | 59.6 ± 7.5 | 11.86 ± 2.48 | 27.8 ± 15.3 | 0.0 ± 0.0 | 46.3 ± 16.4 | 263.2 ± 82.6 | 25.8 ± 13.5 | 64.5 ± 6.9 | 69.6 ± 7.5 | 0.839 ± 0.029 | 1.33 ± 0.57 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| D+ | 86.0 ± 16.8 | 302.1 ± 82.6 | 2.301 ± 0.485 | 59.6 ± 7.5 | 11.86 ± 2.48 | 27.8 ± 15.3 | 25.2 ± 6.6 | 46.3 ± 16.4 | 263.2 ± 82.6 | 25.8 ± 13.5 | 64.5 ± 6.9 | 69.6 ± 7.5 | 0.839 ± 0.029 | 1.33 ± 0.57 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| F_r | 86.0 ± 16.8 | 302.1 ± 82.6 | 2.301 ± 0.485 | 59.6 ± 7.5 | 11.86 ± 2.48 | 27.8 ± 15.3 | 0.0 ± 0.0 | 46.3 ± 16.4 | 263.2 ± 82.6 | 25.8 ± 13.5 | 64.5 ± 6.9 | 69.6 ± 7.5 | 0.839 ± 0.029 | 1.33 ± 0.57 | 0.00 ± 0.00 | 0.0 ± 0.0 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | +1.13 ± 0.76 * † | -0.87 ± 6.00 | +0.03 ± 0.02 * | +8.86 ± 2.51 * † | +1.13 ± 0.76 * | -2.54 ± 0.73 * |
| C(0.01) | +4.63 ± 1.13 * † | +11.14 ± 7.61 * | +0.12 ± 0.04 * | +25.06 ± 2.68 * † | +4.63 ± 1.13 * | -7.34 ± 0.81 * |
| D | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| D+ | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F_r | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |

######## Subgroups (post-hoc secondary analysis): c × 0.0, load high

| subgroup | share of all jobs % (mean over seeds) |
|---|---|
| two_tier | 49.1 |
| two_tier.training | 18.6 |
| two_tier.io_heavy | 30.5 |
| one_tier | 50.9 |

Absolute means:

| arm | two_tier JCT | two_tier slowdown | two_tier wait | two_tier.training JCT | two_tier.training slowdown | two_tier.training wait | two_tier.io_heavy JCT | two_tier.io_heavy slowdown | two_tier.io_heavy wait | one_tier JCT | one_tier slowdown | one_tier wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 61.5 | 1.607 | 21.7 | 65.8 | 1.735 | 26.0 | 59.2 | 1.532 | 19.4 | 110.1 | 2.982 | 70.4 |
| B(10) | 63.6 | 1.660 | 23.8 | 67.6 | 1.780 | 27.8 | 61.5 | 1.592 | 21.6 | 110.3 | 2.983 | 70.5 |
| C(0.01) | 69.2 | 1.814 | 29.4 | 67.8 | 1.788 | 28.0 | 70.5 | 1.838 | 30.6 | 112.1 | 3.023 | 72.3 |
| D | 61.5 | 1.607 | 21.7 | 65.8 | 1.735 | 26.0 | 59.2 | 1.532 | 19.4 | 110.1 | 2.982 | 70.4 |
| F | 61.5 | 1.607 | 21.7 | 65.8 | 1.735 | 26.0 | 59.2 | 1.532 | 19.4 | 110.1 | 2.982 | 70.4 |
| D+ | 61.5 | 1.607 | 21.7 | 65.8 | 1.735 | 26.0 | 59.2 | 1.532 | 19.4 | 110.1 | 2.982 | 70.4 |
| F_r | 61.5 | 1.607 | 21.7 | 65.8 | 1.735 | 26.0 | 59.2 | 1.532 | 19.4 | 110.1 | 2.982 | 70.4 |

Paired Δ JCT vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +2.08 ± 0.94 * † | +1.83 ± 1.17 * † | +2.25 ± 1.12 * † | +0.12 ± 1.32 |
| C(0.01) | +7.69 ± 1.42 * † | +2.04 ± 1.94 * | +11.27 ± 2.05 * † | +1.95 ± 1.63 * |
| D | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| D+ | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F_r | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |

Paired Δ slowdown vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +0.05 ± 0.03 * † | +0.04 ± 0.03 * † | +0.06 ± 0.03 * † | +0.00 ± 0.04 |
| C(0.01) | +0.21 ± 0.05 * † | +0.05 ± 0.05 | +0.31 ± 0.07 * † | +0.04 ± 0.05 |
| D | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| D+ | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F_r | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |

Paired Δ wait vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +2.08 ± 0.94 * † | +1.83 ± 1.17 * † | +2.25 ± 1.12 * † | +0.12 ± 1.32 |
| C(0.01) | +7.69 ± 1.42 * † | +2.04 ± 1.94 * | +11.27 ± 2.05 * † | +1.95 ± 1.63 * |
| D | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| D+ | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |
| F_r | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 | +0.00 ± 0.00 |

####### c × 0.5, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 70.1 ± 14.4 | 220.1 ± 92.9 | 1.844 ± 0.397 | 71.3 ± 8.5 | 8.40 ± 2.56 | 14.5 ± 11.5 | 0.0 ± 0.0 | 28.0 ± 13.6 | 169.0 ± 90.7 | 15.4 ± 13.2 | 68.8 ± 7.7 | 78.7 ± 6.8 | 0.866 ± 0.032 | 2.64 ± 1.07 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 71.4 ± 15.0 | 232.2 ± 104.5 | 1.883 ± 0.424 | 79.3 ± 9.6 | 6.04 ± 2.78 | 21.4 ± 10.5 | 4.2 ± 2.0 | 29.6 ± 14.2 | 181.3 ± 102.8 | 13.1 ± 9.6 | 72.9 ± 8.4 | 84.9 ± 7.0 | 0.886 ± 0.036 | 2.67 ± 1.11 | 0.00 ± 0.00 | 9.9 ± 0.7 |
| C(0.01) | 72.3 ± 15.3 | 235.5 ± 97.3 | 1.915 ± 0.433 | 88.0 ± 6.4 | 3.46 ± 1.81 | 24.5 ± 21.1 | 62.8 ± 30.3 | 30.9 ± 14.6 | 185.0 ± 96.4 | 15.4 ± 11.7 | 77.0 ± 7.4 | 91.8 ± 5.5 | 0.908 ± 0.031 | 2.67 ± 1.01 | 0.00 ± 0.00 | 30.9 ± 16.9 |
| D | 70.7 ± 15.3 | 238.3 ± 105.1 | 1.869 ± 0.435 | 78.3 ± 9.1 | 6.34 ± 2.64 | 14.9 ± 14.5 | 60.3 ± 32.2 | 29.0 ± 14.5 | 185.8 ± 104.5 | 13.5 ± 13.6 | 74.0 ± 7.9 | 82.5 ± 7.4 | 0.886 ± 0.033 | 2.64 ± 1.14 | 0.00 ± 0.00 | 8.2 ± 4.7 |
| F | 71.7 ± 16.0 | 234.4 ± 107.3 | 1.900 ± 0.451 | 77.4 ± 9.9 | 6.62 ± 2.89 | 19.8 ± 11.3 | 11.5 ± 5.4 | 30.0 ± 15.2 | 184.6 ± 106.1 | 12.8 ± 10.4 | 73.5 ± 8.1 | 82.7 ± 7.5 | 0.884 ± 0.036 | 2.68 ± 1.13 | 0.00 ± 0.00 | 10.7 ± 3.3 |
| D+ | 70.8 ± 15.6 | 236.3 ± 104.0 | 1.873 ± 0.437 | 77.2 ± 8.9 | 6.74 ± 2.77 | 12.4 ± 10.2 | 24.8 ± 8.9 | 29.1 ± 14.7 | 184.4 ± 103.4 | 14.1 ± 14.2 | 73.5 ± 7.9 | 81.7 ± 7.6 | 0.883 ± 0.033 | 2.67 ± 1.13 | 0.00 ± 0.00 | 7.3 ± 5.0 |
| F_r | 70.8 ± 15.0 | 228.7 ± 97.6 | 1.866 ± 0.416 | 74.7 ± 9.9 | 7.42 ± 2.94 | 17.9 ± 11.6 | 12.8 ± 5.2 | 28.9 ± 14.1 | 177.7 ± 96.6 | 14.1 ± 13.3 | 71.4 ± 8.6 | 81.1 ± 7.7 | 0.876 ± 0.036 | 2.64 ± 1.12 | 0.00 ± 0.00 | 7.8 ± 3.3 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | +1.30 ± 1.19 * | +12.04 ± 13.46 | +0.04 ± 0.04 * | +8.05 ± 2.14 * † | +1.61 ± 1.21 * | -2.36 ± 0.64 * |
| C(0.01) | +2.27 ± 1.68 * † | +15.43 ± 19.88 | +0.07 ± 0.05 * | +16.75 ± 2.49 * † | +2.90 ± 1.70 * | -4.94 ± 0.79 * |
| D | +0.63 ± 1.16 | +18.15 ± 18.91 | +0.02 ± 0.04 | +7.08 ± 1.92 * † | +1.01 ± 1.18 | -2.06 ± 0.57 * |
| F | +1.67 ± 1.29 * | +14.29 ± 16.76 | +0.06 ± 0.04 * | +6.13 ± 2.07 * † | +1.98 ± 1.31 * | -1.78 ± 0.62 * |
| D+ | +0.75 ± 1.11 | +16.22 ± 17.82 | +0.03 ± 0.04 | +5.90 ± 2.01 * † | +1.07 ± 1.13 | -1.66 ± 0.59 * |
| F_r | +0.73 ± 0.84 | +8.61 ± 14.58 | +0.02 ± 0.02 | +3.44 ± 1.90 * † | +0.92 ± 0.87 * | -0.98 ± 0.58 * |

######## Subgroups (post-hoc secondary analysis): c × 0.5, load medium

| subgroup | share of all jobs % (mean over seeds) |
|---|---|
| two_tier | 49.1 |
| two_tier.training | 18.6 |
| two_tier.io_heavy | 30.5 |
| one_tier | 50.9 |

Absolute means:

| arm | two_tier JCT | two_tier slowdown | two_tier wait | two_tier.training JCT | two_tier.training slowdown | two_tier.training wait | two_tier.io_heavy JCT | two_tier.io_heavy slowdown | two_tier.io_heavy wait | one_tier JCT | one_tier slowdown | one_tier wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 53.3 | 1.368 | 11.1 | 56.8 | 1.464 | 14.2 | 51.5 | 1.314 | 9.4 | 87.2 | 2.324 | 45.1 |
| B(10) | 53.5 | 1.374 | 12.0 | 56.0 | 1.446 | 14.1 | 52.4 | 1.335 | 10.9 | 89.5 | 2.394 | 47.4 |
| C(0.01) | 55.0 | 1.420 | 14.2 | 55.1 | 1.424 | 13.9 | 55.5 | 1.428 | 14.7 | 89.5 | 2.404 | 47.4 |
| D | 51.8 | 1.335 | 10.5 | 55.1 | 1.432 | 13.8 | 49.9 | 1.273 | 8.4 | 89.7 | 2.400 | 47.6 |
| F | 53.8 | 1.389 | 12.3 | 57.6 | 1.495 | 15.8 | 51.8 | 1.325 | 10.3 | 89.9 | 2.412 | 47.8 |
| D+ | 51.8 | 1.335 | 10.3 | 55.0 | 1.425 | 13.5 | 50.1 | 1.280 | 8.5 | 89.9 | 2.408 | 47.8 |
| F_r | 53.9 | 1.386 | 12.1 | 57.4 | 1.488 | 15.2 | 52.0 | 1.324 | 10.3 | 88.0 | 2.349 | 45.9 |

Paired Δ JCT vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +0.24 ± 1.39 | -0.76 ± 2.25 | +0.88 ± 1.05 | +2.31 ± 2.35 |
| C(0.01) | +1.77 ± 2.33 | -1.67 ± 3.38 | +4.04 ± 2.17 * † | +2.31 ± 4.23 |
| D | -1.48 ± 1.53 | -1.66 ± 1.99 | -1.54 ± 1.43 * | +2.51 ± 3.76 |
| F | +0.52 ± 1.59 | +0.84 ± 1.97 | +0.32 ± 1.52 | +2.69 ± 4.05 |
| D+ | -1.49 ± 1.46 * | -1.74 ± 1.69 * | -1.39 ± 1.43 | +2.72 ± 3.68 |
| F_r | +0.58 ± 1.03 | +0.62 ± 1.79 | +0.48 ± 0.82 | +0.80 ± 2.63 |

Paired Δ slowdown vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +0.01 ± 0.04 | -0.02 ± 0.06 | +0.02 ± 0.03 | +0.07 ± 0.07 |
| C(0.01) | +0.05 ± 0.06 | -0.04 ± 0.09 | +0.11 ± 0.06 * † | +0.08 ± 0.12 |
| D | -0.03 ± 0.04 | -0.03 ± 0.05 | -0.04 ± 0.04 * | +0.08 ± 0.11 |
| F | +0.02 ± 0.04 | +0.03 ± 0.06 | +0.01 ± 0.04 | +0.09 ± 0.12 |
| D+ | -0.03 ± 0.04 | -0.04 ± 0.04 | -0.03 ± 0.04 | +0.08 ± 0.11 |
| F_r | +0.02 ± 0.03 | +0.02 ± 0.05 | +0.01 ± 0.02 | +0.02 ± 0.07 |

Paired Δ wait vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +0.86 ± 1.30 | -0.07 ± 2.10 | +1.45 ± 1.03 * † | +2.31 ± 2.35 |
| C(0.01) | +3.05 ± 2.26 * † | -0.30 ± 3.20 | +5.24 ± 2.18 * † | +2.31 ± 4.23 |
| D | -0.69 ± 1.47 | -0.42 ± 1.89 | -0.99 ± 1.41 | +2.51 ± 3.76 |
| F | +1.15 ± 1.52 | +1.57 ± 1.83 | +0.89 ± 1.50 | +2.69 ± 4.05 |
| D+ | -0.81 ± 1.40 | -0.72 ± 1.67 | -0.90 ± 1.42 | +2.72 ± 3.68 |
| F_r | +0.95 ± 0.95 * | +1.00 ± 1.64 | +0.85 ± 0.80 * | +0.80 ± 2.63 |

####### c × 0.5, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 96.1 ± 20.1 | 348.7 ± 99.1 | 2.579 ± 0.576 | 61.0 ± 9.5 | 11.48 ± 3.25 | 32.8 ± 21.3 | 0.0 ± 0.0 | 53.7 ± 19.4 | 297.5 ± 98.4 | 31.6 ± 15.9 | 64.6 ± 7.9 | 70.3 ± 8.8 | 0.841 ± 0.035 | 1.26 ± 0.55 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 96.9 ± 20.1 | 350.6 ± 101.9 | 2.599 ± 0.568 | 69.3 ± 9.1 | 9.04 ± 3.05 | 45.0 ± 22.2 | 3.9 ± 2.4 | 54.8 ± 19.2 | 299.4 ± 101.5 | 30.0 ± 14.8 | 67.9 ± 7.8 | 77.4 ± 7.0 | 0.861 ± 0.034 | 1.31 ± 0.56 | 0.00 ± 0.00 | 8.9 ± 2.3 |
| C(0.01) | 97.7 ± 19.5 | 351.3 ± 96.2 | 2.618 ± 0.558 | 83.4 ± 7.7 | 4.90 ± 2.40 | 60.0 ± 38.8 | 131.4 ± 49.4 | 56.1 ± 18.7 | 300.6 ± 95.3 | 28.6 ± 15.3 | 75.3 ± 6.9 | 87.6 ± 5.8 | 0.897 ± 0.031 | 1.48 ± 0.56 | 0.00 ± 0.00 | 31.7 ± 15.6 |
| D | 95.4 ± 19.7 | 349.5 ± 98.4 | 2.558 ± 0.565 | 69.0 ± 7.7 | 9.16 ± 2.80 | 35.5 ± 21.8 | 136.7 ± 55.6 | 53.4 ± 19.0 | 298.8 ± 97.6 | 29.8 ± 15.7 | 69.7 ± 6.8 | 75.1 ± 6.7 | 0.863 ± 0.031 | 1.25 ± 0.55 | 0.00 ± 0.00 | 9.1 ± 4.5 |
| F | 96.5 ± 19.6 | 349.6 ± 99.9 | 2.591 ± 0.560 | 66.7 ± 9.7 | 9.80 ± 3.19 | 39.8 ± 21.7 | 19.5 ± 5.7 | 54.4 ± 18.9 | 299.1 ± 98.2 | 30.8 ± 16.3 | 68.0 ± 7.2 | 74.3 ± 7.6 | 0.857 ± 0.032 | 1.28 ± 0.55 | 0.00 ± 0.00 | 9.0 ± 3.9 |
| D+ | 96.0 ± 20.5 | 351.3 ± 100.9 | 2.577 ± 0.585 | 68.2 ± 8.4 | 9.38 ± 2.97 | 33.0 ± 21.1 | 42.2 ± 10.4 | 54.0 ± 19.7 | 301.2 ± 98.8 | 30.4 ± 16.9 | 69.5 ± 7.8 | 74.5 ± 8.2 | 0.862 ± 0.033 | 1.24 ± 0.56 | 0.00 ± 0.00 | 6.5 ± 5.4 |
| F_r | 96.4 ± 19.4 | 347.9 ± 100.0 | 2.588 ± 0.558 | 64.5 ± 9.2 | 10.44 ± 3.09 | 39.3 ± 23.5 | 20.2 ± 5.7 | 54.1 ± 18.7 | 297.9 ± 98.2 | 30.8 ± 15.7 | 66.5 ± 7.3 | 73.0 ± 7.9 | 0.850 ± 0.032 | 1.29 ± 0.56 | 0.00 ± 0.00 | 6.2 ± 3.1 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | +0.74 ± 1.02 | +1.88 ± 6.55 | +0.02 ± 0.03 | +8.29 ± 2.72 * † | +1.03 ± 0.96 * | -2.44 ± 0.78 * |
| C(0.01) | +1.57 ± 1.17 * | +2.59 ± 9.15 | +0.04 ± 0.04 * | +22.39 ± 3.11 * † | +2.42 ± 1.17 * | -6.58 ± 0.97 * |
| D | -0.73 ± 0.93 | +0.76 ± 6.62 | -0.02 ± 0.03 | +7.96 ± 2.54 * † | -0.32 ± 0.90 | -2.32 ± 0.73 * |
| F | +0.41 ± 0.90 | +0.94 ± 5.76 | +0.01 ± 0.03 | +5.68 ± 2.61 * † | +0.67 ± 0.86 | -1.68 ± 0.76 * |
| D+ | -0.11 ± 0.73 | +2.56 ± 5.82 | -0.00 ± 0.02 | +7.20 ± 2.10 * † | +0.27 ± 0.68 | -2.10 ± 0.58 * |
| F_r | +0.27 ± 1.02 | -0.81 ± 7.12 | +0.01 ± 0.03 | +3.46 ± 2.71 * † | +0.41 ± 0.97 | -1.04 ± 0.80 * |

######## Subgroups (post-hoc secondary analysis): c × 0.5, load high

| subgroup | share of all jobs % (mean over seeds) |
|---|---|
| two_tier | 49.1 |
| two_tier.training | 18.6 |
| two_tier.io_heavy | 30.5 |
| one_tier | 50.9 |

Absolute means:

| arm | two_tier JCT | two_tier slowdown | two_tier wait | two_tier.training JCT | two_tier.training slowdown | two_tier.training wait | two_tier.io_heavy JCT | two_tier.io_heavy slowdown | two_tier.io_heavy wait | one_tier JCT | one_tier slowdown | one_tier wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 68.2 | 1.786 | 25.4 | 74.1 | 1.960 | 30.8 | 64.9 | 1.679 | 22.1 | 123.6 | 3.357 | 81.6 |
| B(10) | 70.1 | 1.837 | 27.9 | 75.3 | 1.987 | 32.4 | 67.3 | 1.749 | 25.2 | 123.3 | 3.347 | 81.3 |
| C(0.01) | 73.4 | 1.923 | 32.3 | 73.5 | 1.930 | 32.1 | 74.1 | 1.934 | 33.0 | 122.0 | 3.308 | 79.9 |
| D | 68.3 | 1.787 | 26.3 | 74.5 | 1.963 | 32.3 | 64.8 | 1.680 | 22.7 | 122.3 | 3.318 | 80.2 |
| F | 69.8 | 1.833 | 27.5 | 76.1 | 2.010 | 33.5 | 66.3 | 1.725 | 24.1 | 123.1 | 3.342 | 81.1 |
| D+ | 68.0 | 1.781 | 26.0 | 73.8 | 1.948 | 31.7 | 64.9 | 1.685 | 22.8 | 123.7 | 3.360 | 81.7 |
| F_r | 69.5 | 1.822 | 27.0 | 75.6 | 1.998 | 32.5 | 66.1 | 1.717 | 23.7 | 123.2 | 3.346 | 81.1 |

Paired Δ JCT vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +1.89 ± 0.86 * † | +1.20 ± 1.38 | +2.46 ± 0.87 * † | -0.31 ± 1.76 |
| C(0.01) | +5.17 ± 1.62 * † | -0.54 ± 2.24 | +9.20 ± 2.24 * † | -1.67 ± 1.62 * |
| D | +0.05 ± 0.98 | +0.39 ± 1.73 | -0.07 ± 0.97 | -1.36 ± 1.97 |
| F | +1.60 ± 0.96 * † | +2.03 ± 1.50 * † | +1.44 ± 0.85 * † | -0.51 ± 1.71 |
| D+ | -0.20 ± 0.89 | -0.25 ± 1.73 | +0.08 ± 0.72 | +0.10 ± 1.61 |
| F_r | +1.28 ± 0.98 * † | +1.54 ± 1.53 * | +1.25 ± 0.87 * † | -0.48 ± 1.96 |

Paired Δ slowdown vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +0.05 ± 0.03 * † | +0.03 ± 0.04 | +0.07 ± 0.03 * † | -0.01 ± 0.05 |
| C(0.01) | +0.14 ± 0.05 * † | -0.03 ± 0.06 | +0.26 ± 0.07 * † | -0.05 ± 0.05 |
| D | +0.00 ± 0.03 | +0.00 ± 0.04 | +0.00 ± 0.03 | -0.04 ± 0.06 |
| F | +0.05 ± 0.03 * † | +0.05 ± 0.04 * | +0.05 ± 0.03 * † | -0.02 ± 0.05 |
| D+ | -0.01 ± 0.03 | -0.01 ± 0.05 | +0.01 ± 0.02 | +0.00 ± 0.05 |
| F_r | +0.04 ± 0.03 * † | +0.04 ± 0.04 * | +0.04 ± 0.03 * † | -0.01 ± 0.06 |

Paired Δ wait vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +2.49 ± 0.74 * † | +1.66 ± 1.07 * † | +3.10 ± 0.81 * † | -0.31 ± 1.76 |
| C(0.01) | +6.90 ± 1.62 * † | +1.33 ± 2.03 | +10.83 ± 2.30 * † | -1.67 ± 1.62 * |
| D | +0.91 ± 0.99 | +1.56 ± 1.68 | +0.57 ± 1.00 | -1.36 ± 1.97 |
| F | +2.15 ± 0.92 * † | +2.70 ± 1.40 * † | +1.95 ± 0.87 * † | -0.51 ± 1.71 |
| D+ | +0.60 ± 0.89 | +0.90 ± 1.63 | +0.67 ± 0.79 | +0.10 ± 1.61 |
| F_r | +1.57 ± 0.94 * † | +1.72 ± 1.37 * | +1.59 ± 0.87 * † | -0.48 ± 1.96 |

####### c × 1.0, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 78.5 ± 19.0 | 275.3 ± 121.9 | 2.084 ± 0.550 | 78.4 ± 8.5 | 6.32 ± 2.49 | 24.2 ± 12.5 | 4.2 ± 2.2 | 34.7 ± 17.9 | 214.1 ± 121.7 | 15.7 ± 11.1 | 72.4 ± 7.3 | 84.2 ± 6.3 | 0.884 ± 0.031 | 2.49 ± 1.06 | 0.00 ± 0.00 | 9.7 ± 1.4 |
| C(0.01) | 79.1 ± 18.7 | 266.8 ± 109.5 | 2.105 ± 0.532 | 86.9 ± 7.0 | 3.84 ± 2.08 | 25.9 ± 25.1 | 70.9 ± 38.2 | 35.9 ± 17.5 | 207.7 ± 106.1 | 18.6 ± 14.6 | 76.4 ± 7.4 | 91.4 ± 6.0 | 0.905 ± 0.032 | 2.50 ± 1.11 | 0.00 ± 0.00 | 31.5 ± 15.2 |
| D | 77.9 ± 18.7 | 284.5 ± 119.7 | 2.069 ± 0.542 | 84.8 ± 6.4 | 4.40 ± 1.81 | 17.9 ± 15.0 | 66.6 ± 36.2 | 34.8 ± 17.6 | 223.8 ± 114.8 | 16.7 ± 13.5 | 77.4 ± 6.5 | 87.2 ± 5.9 | 0.903 ± 0.027 | 2.47 ± 1.14 | 0.00 ± 0.00 | 21.0 ± 10.9 |
| F | 78.9 ± 20.0 | 288.5 ± 128.8 | 2.097 ± 0.573 | 82.8 ± 7.8 | 5.06 ± 2.39 | 27.5 ± 13.6 | 9.8 ± 5.3 | 35.7 ± 18.7 | 227.9 ± 125.2 | 15.8 ± 12.3 | 76.1 ± 7.2 | 86.4 ± 6.9 | 0.897 ± 0.030 | 2.55 ± 1.09 | 0.00 ± 0.00 | 18.8 ± 5.5 |
| D+ | 77.9 ± 18.6 | 297.6 ± 128.2 | 2.070 ± 0.540 | 83.3 ± 7.4 | 4.86 ± 2.17 | 15.8 ± 13.5 | 24.8 ± 8.5 | 34.7 ± 17.5 | 237.2 ± 122.8 | 14.9 ± 11.9 | 76.8 ± 6.7 | 85.9 ± 7.0 | 0.900 ± 0.028 | 2.56 ± 1.08 | 0.00 ± 0.00 | 15.8 ± 8.3 |
| F_r | 78.1 ± 18.6 | 282.5 ± 121.6 | 2.074 ± 0.531 | 79.2 ± 7.1 | 6.16 ± 2.35 | 21.3 ± 14.1 | 11.8 ± 5.4 | 34.5 ± 17.5 | 221.0 ± 119.8 | 15.9 ± 11.8 | 74.3 ± 7.4 | 83.6 ± 7.1 | 0.888 ± 0.032 | 2.48 ± 1.04 | 0.00 ± 0.00 | 13.6 ± 4.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * † | +0.38 ± 1.27 | -1.98 ± 0.63 * |
| C(0.01) | +0.49 ± 1.86 | -5.86 ± 25.37 | +0.02 ± 0.06 | +15.14 ± 2.58 * † | +1.61 ± 1.84 | -4.46 ± 0.81 * |
| D | -0.71 ± 1.33 | +11.90 ± 26.43 | -0.01 ± 0.04 | +13.07 ± 2.20 * † | +0.58 ± 1.30 | -3.90 ± 0.70 * |
| F | +0.34 ± 1.72 | +15.81 ± 26.54 | +0.02 ± 0.05 | +11.02 ± 2.58 * † | +1.40 ± 1.69 | -3.24 ± 0.79 * |
| D+ | -0.70 ± 1.26 | +24.93 ± 21.51 * | -0.01 ± 0.04 | +11.56 ± 2.42 * † | +0.46 ± 1.22 | -3.44 ± 0.75 * |
| F_r | -0.48 ± 1.43 | +9.85 ± 27.17 | -0.01 ± 0.04 | +7.44 ± 2.81 * † | +0.28 ± 1.46 | -2.14 ± 0.84 * |

######## Subgroups (post-hoc secondary analysis): c × 1.0, load medium

| subgroup | share of all jobs % (mean over seeds) |
|---|---|
| two_tier | 49.1 |
| two_tier.training | 18.6 |
| two_tier.io_heavy | 30.5 |
| one_tier | 50.9 |

Absolute means:

| arm | two_tier JCT | two_tier slowdown | two_tier wait | two_tier.training JCT | two_tier.training slowdown | two_tier.training wait | two_tier.io_heavy JCT | two_tier.io_heavy slowdown | two_tier.io_heavy wait | one_tier JCT | one_tier slowdown | one_tier wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 57.5 | 1.473 | 13.1 | 61.9 | 1.601 | 16.4 | 55.3 | 1.405 | 11.4 | 99.8 | 2.686 | 55.4 |
| B(10) | 57.2 | 1.474 | 13.8 | 60.3 | 1.573 | 16.3 | 55.7 | 1.417 | 12.5 | 99.7 | 2.689 | 55.3 |
| C(0.01) | 59.4 | 1.541 | 17.3 | 61.0 | 1.592 | 18.0 | 59.0 | 1.521 | 17.2 | 98.6 | 2.660 | 54.2 |
| D | 54.8 | 1.411 | 13.0 | 58.1 | 1.515 | 16.8 | 53.1 | 1.351 | 10.9 | 100.3 | 2.702 | 55.9 |
| F | 54.9 | 1.412 | 12.6 | 57.7 | 1.513 | 15.6 | 53.3 | 1.348 | 10.9 | 102.3 | 2.755 | 57.9 |
| D+ | 52.9 | 1.362 | 10.9 | 55.2 | 1.439 | 13.7 | 51.8 | 1.318 | 9.3 | 102.3 | 2.756 | 57.9 |
| F_r | 55.2 | 1.416 | 12.4 | 58.4 | 1.517 | 15.3 | 53.4 | 1.352 | 10.6 | 100.4 | 2.710 | 56.0 |

Paired Δ JCT vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | -0.22 ± 2.33 | -1.59 ± 3.37 | +0.41 ± 2.16 | -0.09 ± 3.66 |
| C(0.01) | +1.95 ± 2.91 | -0.92 ± 3.97 | +3.68 ± 2.81 * | -1.24 ± 4.85 |
| D | -2.65 ± 3.10 | -3.84 ± 4.08 | -2.16 ± 2.86 | +0.47 ± 4.04 |
| F | -2.58 ± 2.72 | -4.16 ± 3.52 * | -2.02 ± 2.84 | +2.44 ± 4.59 |
| D+ | -4.55 ± 2.44 * † | -6.67 ± 3.45 * † | -3.51 ± 2.42 * † | +2.49 ± 3.69 |
| F_r | -2.26 ± 2.58 | -3.54 ± 3.59 | -1.91 ± 2.59 | +0.61 ± 4.03 |

Paired Δ slowdown vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +0.00 ± 0.06 | -0.03 ± 0.08 | +0.01 ± 0.06 | +0.00 ± 0.12 |
| C(0.01) | +0.07 ± 0.07 | -0.01 ± 0.10 | +0.12 ± 0.07 * † | -0.03 ± 0.14 |
| D | -0.06 ± 0.08 | -0.09 ± 0.10 | -0.05 ± 0.07 | +0.02 ± 0.12 |
| F | -0.06 ± 0.07 | -0.09 ± 0.08 * | -0.06 ± 0.08 | +0.07 ± 0.14 |
| D+ | -0.11 ± 0.06 * † | -0.16 ± 0.08 * † | -0.09 ± 0.06 * † | +0.07 ± 0.11 |
| F_r | -0.06 ± 0.07 | -0.08 ± 0.09 | -0.05 ± 0.07 | +0.02 ± 0.12 |

Paired Δ wait vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +0.79 ± 2.19 | -0.10 ± 3.15 | +1.05 ± 2.04 | -0.09 ± 3.66 |
| C(0.01) | +4.23 ± 2.75 * † | +1.64 ± 3.54 | +5.76 ± 2.77 * † | -1.24 ± 4.85 |
| D | -0.04 ± 2.96 | +0.37 ± 3.81 | -0.49 ± 2.76 | +0.47 ± 4.04 |
| F | -0.41 ± 2.49 | -0.81 ± 3.19 | -0.54 ± 2.65 | +2.44 ± 4.59 |
| D+ | -2.19 ± 2.26 | -2.72 ± 3.15 | -2.09 ± 2.27 | +2.49 ± 3.69 |
| F_r | -0.68 ± 2.38 | -1.07 ± 3.23 | -0.86 ± 2.46 | +0.61 ± 4.03 |

####### c × 1.0, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 106.4 ± 23.9 | 400.1 ± 123.9 | 2.865 ± 0.684 | 69.2 ± 8.8 | 9.12 ± 3.13 | 47.2 ± 22.6 | 3.5 ± 2.2 | 61.9 ± 22.6 | 337.9 ± 121.1 | 33.3 ± 17.0 | 68.4 ± 8.6 | 77.1 ± 7.6 | 0.861 ± 0.034 | 1.28 ± 0.58 | 0.00 ± 0.00 | 8.6 ± 2.5 |
| C(0.01) | 103.9 ± 22.7 | 395.3 ± 115.3 | 2.788 ± 0.657 | 83.2 ± 6.9 | 4.96 ± 2.10 | 56.1 ± 37.6 | 136.2 ± 52.7 | 60.5 ± 21.4 | 333.0 ± 112.1 | 30.5 ± 18.0 | 75.6 ± 7.1 | 86.5 ± 6.1 | 0.897 ± 0.031 | 1.44 ± 0.60 | 0.00 ± 0.00 | 32.6 ± 15.7 |
| D | 103.7 ± 22.3 | 401.2 ± 113.4 | 2.786 ± 0.646 | 77.6 ± 7.7 | 6.60 ± 2.49 | 40.7 ± 26.9 | 144.6 ± 54.9 | 60.3 ± 21.3 | 338.5 ± 111.3 | 31.2 ± 17.7 | 75.4 ± 6.1 | 80.3 ± 7.3 | 0.887 ± 0.026 | 1.25 ± 0.55 | 0.00 ± 0.00 | 22.3 ± 9.6 |
| F | 106.0 ± 23.2 | 400.2 ± 122.6 | 2.851 ± 0.658 | 70.5 ± 9.0 | 8.68 ± 2.85 | 46.5 ± 20.3 | 18.1 ± 6.3 | 62.0 ± 22.1 | 338.4 ± 118.9 | 33.1 ± 18.1 | 71.7 ± 7.1 | 75.9 ± 7.9 | 0.869 ± 0.029 | 1.27 ± 0.57 | 0.00 ± 0.00 | 14.4 ± 6.7 |
| D+ | 104.0 ± 23.4 | 399.4 ± 117.2 | 2.793 ± 0.670 | 74.4 ± 8.1 | 7.64 ± 2.89 | 39.4 ± 24.4 | 42.1 ± 10.4 | 60.3 ± 22.2 | 335.8 ± 116.5 | 31.9 ± 18.5 | 73.4 ± 7.1 | 77.3 ± 8.8 | 0.878 ± 0.030 | 1.24 ± 0.54 | 0.00 ± 0.00 | 17.3 ± 8.7 |
| F_r | 106.4 ± 24.2 | 399.5 ± 126.5 | 2.863 ± 0.691 | 67.5 ± 8.7 | 9.52 ± 2.58 | 41.9 ± 22.7 | 19.9 ± 5.9 | 62.0 ± 23.0 | 337.0 ± 124.8 | 32.8 ± 17.1 | 69.6 ± 7.5 | 74.4 ± 7.4 | 0.861 ± 0.031 | 1.25 ± 0.58 | 0.00 ± 0.00 | 10.5 ± 5.1 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.42 ± 1.41 | -2.01 ± 6.85 | -0.01 ± 0.04 | +8.00 ± 2.33 * † | +0.13 ± 1.24 | -2.30 ± 0.65 * |
| C(0.01) | -3.00 ± 1.64 * † | -6.84 ± 13.75 | -0.09 ± 0.05 * | +21.98 ± 3.40 * † | -1.30 ± 1.53 | -6.46 ± 1.04 * |
| D | -3.15 ± 1.66 * † | -0.93 ± 14.13 | -0.09 ± 0.05 * | +16.43 ± 3.17 * † | -1.52 ± 1.53 | -4.82 ± 0.95 * |
| F | -0.83 ± 1.55 | -1.88 ± 7.25 | -0.02 ± 0.04 | +9.28 ± 2.63 * † | +0.15 ± 1.36 | -2.74 ± 0.75 * |
| D+ | -2.87 ± 1.64 * † | -2.75 ± 13.75 | -0.08 ± 0.05 * | +13.17 ± 3.05 * † | -1.55 ± 1.44 * | -3.78 ± 0.89 * |
| F_r | -0.46 ± 1.64 | -2.58 ± 7.36 | -0.01 ± 0.05 | +6.32 ± 2.40 * † | +0.19 ± 1.45 | -1.90 ± 0.71 * |

######## Subgroups (post-hoc secondary analysis): c × 1.0, load high

| subgroup | share of all jobs % (mean over seeds) |
|---|---|
| two_tier | 49.1 |
| two_tier.training | 18.6 |
| two_tier.io_heavy | 30.5 |
| one_tier | 50.9 |

Absolute means:

| arm | two_tier JCT | two_tier slowdown | two_tier wait | two_tier.training JCT | two_tier.training slowdown | two_tier.training wait | two_tier.io_heavy JCT | two_tier.io_heavy slowdown | two_tier.io_heavy wait | one_tier JCT | one_tier slowdown | one_tier wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 76.4 | 2.006 | 30.6 | 84.4 | 2.231 | 36.9 | 71.9 | 1.869 | 26.8 | 137.0 | 3.728 | 92.6 |
| B(10) | 76.3 | 2.006 | 31.6 | 83.2 | 2.198 | 37.2 | 72.6 | 1.894 | 28.4 | 136.1 | 3.706 | 91.7 |
| C(0.01) | 75.3 | 1.969 | 32.9 | 76.1 | 2.008 | 33.6 | 75.4 | 1.957 | 32.9 | 132.4 | 3.600 | 88.0 |
| D | 73.1 | 1.913 | 30.6 | 80.7 | 2.136 | 38.7 | 69.1 | 1.784 | 26.1 | 134.4 | 3.656 | 90.0 |
| F | 75.9 | 1.994 | 32.1 | 82.8 | 2.190 | 38.7 | 72.2 | 1.878 | 28.3 | 135.9 | 3.694 | 91.4 |
| D+ | 73.1 | 1.914 | 30.0 | 80.5 | 2.132 | 38.1 | 69.0 | 1.785 | 25.3 | 134.9 | 3.667 | 90.5 |
| F_r | 76.2 | 2.001 | 31.7 | 83.6 | 2.214 | 38.6 | 72.0 | 1.871 | 27.6 | 136.2 | 3.707 | 91.8 |

Paired Δ JCT vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | -0.10 ± 1.26 | -1.18 ± 2.18 | +0.71 ± 1.09 | -0.84 ± 1.90 |
| C(0.01) | -1.15 ± 2.92 | -8.28 ± 3.80 * † | +3.50 ± 3.08 * | -4.54 ± 2.22 * † |
| D | -3.32 ± 3.33 | -3.74 ± 4.63 | -2.84 ± 2.82 * | -2.58 ± 2.19 * |
| F | -0.51 ± 1.51 | -1.56 ± 2.66 | +0.26 ± 1.25 | -1.13 ± 2.05 |
| D+ | -3.33 ± 3.10 * | -3.90 ± 4.21 | -2.92 ± 2.69 * | -2.09 ± 2.24 |
| F_r | -0.19 ± 1.35 | -0.75 ± 2.18 | +0.10 ± 1.17 | -0.81 ± 2.41 |

Paired Δ slowdown vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | -0.00 ± 0.03 | -0.03 ± 0.06 | +0.03 ± 0.03 | -0.02 ± 0.06 |
| C(0.01) | -0.04 ± 0.08 | -0.22 ± 0.10 * † | +0.09 ± 0.09 | -0.13 ± 0.06 * † |
| D | -0.09 ± 0.10 | -0.09 ± 0.13 | -0.09 ± 0.09 | -0.07 ± 0.06 * |
| F | -0.01 ± 0.04 | -0.04 ± 0.07 | +0.01 ± 0.04 | -0.03 ± 0.06 |
| D+ | -0.09 ± 0.09 * | -0.10 ± 0.12 | -0.08 ± 0.08 * | -0.06 ± 0.07 |
| F_r | -0.00 ± 0.03 | -0.02 ± 0.06 | +0.00 ± 0.03 | -0.02 ± 0.07 |

Paired Δ wait vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +1.07 ± 0.98 * | +0.31 ± 1.46 | +1.59 ± 1.02 * † | -0.84 ± 1.90 |
| C(0.01) | +2.32 ± 2.82 | -3.33 ± 3.49 | +6.06 ± 3.01 * † | -4.54 ± 2.22 * † |
| D | +0.01 ± 3.15 | +1.77 ± 4.29 | -0.75 ± 2.79 | -2.58 ± 2.19 * |
| F | +1.48 ± 1.24 * | +1.85 ± 2.11 | +1.50 ± 1.23 * | -1.13 ± 2.05 |
| D+ | -0.59 ± 2.93 | +1.23 ± 3.98 | -1.57 ± 2.58 | -2.09 ± 2.24 |
| F_r | +1.11 ± 1.04 * | +1.72 ± 1.62 * | +0.79 ± 1.03 | -0.81 ± 2.41 |

####### c × 1.5, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 86.9 ± 23.3 | 319.8 ± 142.9 | 2.312 ± 0.674 | 70.9 ± 7.9 | 8.60 ± 2.73 | 18.0 ± 14.1 | 0.0 ± 0.0 | 40.2 ± 21.8 | 251.6 ± 137.3 | 18.8 ± 15.4 | 69.0 ± 6.4 | 78.8 ± 7.5 | 0.865 ± 0.031 | 2.34 ± 1.14 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 86.4 ± 22.8 | 318.9 ± 138.0 | 2.298 ± 0.646 | 77.8 ± 7.4 | 6.54 ± 2.39 | 28.6 ± 17.5 | 4.0 ± 2.2 | 40.4 ± 21.1 | 249.4 ± 134.3 | 19.1 ± 13.7 | 72.1 ± 7.1 | 83.5 ± 6.1 | 0.882 ± 0.031 | 2.35 ± 1.10 | 0.00 ± 0.00 | 9.7 ± 1.5 |
| C(0.01) | 86.1 ± 23.0 | 306.1 ± 133.5 | 2.299 ± 0.655 | 87.0 ± 7.0 | 3.80 ± 2.10 | 23.4 ± 22.0 | 77.7 ± 47.7 | 41.1 ± 21.2 | 238.4 ± 127.0 | 21.3 ± 17.4 | 76.3 ± 7.6 | 91.3 ± 5.8 | 0.905 ± 0.033 | 2.40 ± 1.08 | 0.00 ± 0.00 | 30.2 ± 12.2 |
| D | 85.8 ± 23.2 | 325.7 ± 134.7 | 2.285 ± 0.666 | 87.6 ± 6.7 | 3.60 ± 1.96 | 29.9 ± 32.1 | 76.1 ± 45.0 | 41.5 ± 21.6 | 257.0 ± 128.1 | 20.1 ± 16.3 | 79.1 ± 7.3 | 89.4 ± 5.5 | 0.911 ± 0.029 | 2.37 ± 1.17 | 0.00 ± 0.00 | 30.3 ± 15.6 |
| F | 86.7 ± 23.9 | 314.8 ± 138.8 | 2.311 ± 0.685 | 84.1 ± 7.9 | 4.60 ± 2.22 | 40.9 ± 24.2 | 9.7 ± 5.7 | 41.8 ± 22.1 | 245.1 ± 135.3 | 19.6 ± 15.7 | 76.6 ± 7.3 | 87.3 ± 6.5 | 0.901 ± 0.030 | 2.35 ± 1.15 | 0.00 ± 0.00 | 25.6 ± 8.0 |
| D+ | 85.1 ± 23.2 | 330.6 ± 142.6 | 2.272 ± 0.672 | 85.5 ± 7.5 | 4.16 ± 2.06 | 23.9 ± 31.1 | 25.6 ± 10.2 | 40.5 ± 21.5 | 261.3 ± 135.7 | 18.2 ± 14.6 | 78.2 ± 6.9 | 87.9 ± 6.4 | 0.906 ± 0.029 | 2.39 ± 1.17 | 0.00 ± 0.00 | 22.3 ± 8.9 |
| F_r | 85.2 ± 23.0 | 316.9 ± 141.4 | 2.269 ± 0.652 | 79.3 ± 7.6 | 6.06 ± 2.25 | 28.0 ± 18.9 | 11.6 ± 5.7 | 39.8 ± 21.2 | 246.3 ± 136.9 | 18.8 ± 13.6 | 74.5 ± 7.2 | 83.1 ± 7.2 | 0.889 ± 0.032 | 2.30 ± 1.07 | 0.00 ± 0.00 | 17.0 ± 6.7 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -0.51 ± 1.37 | -0.91 ± 21.85 | -0.01 ± 0.05 | +6.92 ± 2.31 * † | +0.25 ± 1.36 | -2.06 ± 0.72 * |
| C(0.01) | -0.78 ± 1.81 | -13.67 ± 18.24 | -0.01 ± 0.05 | +16.18 ± 2.94 * † | +0.94 ± 1.68 | -4.80 ± 0.92 * |
| D | -1.07 ± 1.68 | +5.93 ± 18.48 | -0.03 ± 0.05 | +16.73 ± 2.55 * † | +1.30 ± 1.54 | -5.00 ± 0.82 * |
| F | -0.19 ± 1.49 | -4.99 ± 22.15 | -0.00 ± 0.05 | +13.25 ± 2.72 * † | +1.64 ± 1.36 * | -4.00 ± 0.85 * |
| D+ | -1.76 ± 1.42 * | +10.80 ± 20.84 | -0.04 ± 0.04 | +14.69 ± 2.52 * † | +0.36 ± 1.27 | -4.44 ± 0.81 * |
| F_r | -1.68 ± 1.51 * | -2.93 ± 22.58 | -0.04 ± 0.05 | +8.40 ± 2.38 * † | -0.37 ± 1.42 | -2.54 ± 0.74 * |

######## Subgroups (post-hoc secondary analysis): c × 1.5, load medium

| subgroup | share of all jobs % (mean over seeds) |
|---|---|
| two_tier | 49.1 |
| two_tier.training | 18.6 |
| two_tier.io_heavy | 30.5 |
| one_tier | 50.9 |

Absolute means:

| arm | two_tier JCT | two_tier slowdown | two_tier wait | two_tier.training JCT | two_tier.training slowdown | two_tier.training wait | two_tier.io_heavy JCT | two_tier.io_heavy slowdown | two_tier.io_heavy wait | one_tier JCT | one_tier slowdown | one_tier wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 61.9 | 1.598 | 15.1 | 67.4 | 1.760 | 19.1 | 58.9 | 1.498 | 12.9 | 111.9 | 3.020 | 65.1 |
| B(10) | 61.8 | 1.593 | 16.6 | 66.2 | 1.734 | 20.0 | 59.4 | 1.507 | 14.5 | 110.7 | 2.989 | 63.9 |
| C(0.01) | 62.9 | 1.633 | 19.5 | 65.2 | 1.709 | 20.9 | 62.2 | 1.604 | 19.2 | 109.1 | 2.954 | 62.4 |
| D | 59.5 | 1.534 | 17.5 | 64.2 | 1.687 | 22.6 | 57.1 | 1.444 | 14.6 | 111.6 | 3.015 | 64.8 |
| F | 61.8 | 1.597 | 18.6 | 65.8 | 1.729 | 22.7 | 59.9 | 1.524 | 16.4 | 110.9 | 3.000 | 64.1 |
| D+ | 57.7 | 1.489 | 15.1 | 62.1 | 1.626 | 20.3 | 55.1 | 1.403 | 12.0 | 112.1 | 3.034 | 65.3 |
| F_r | 59.9 | 1.542 | 15.7 | 63.3 | 1.654 | 19.5 | 58.1 | 1.474 | 13.5 | 110.0 | 2.975 | 63.2 |

Paired Δ JCT vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | -0.11 ± 3.21 | -1.16 ± 4.87 | +0.50 ± 2.75 | -1.19 ± 4.20 |
| C(0.01) | +0.92 ± 2.78 | -2.14 ± 4.60 | +3.25 ± 2.95 * | -2.72 ± 3.53 |
| D | -2.40 ± 2.99 | -3.20 ± 5.01 | -1.81 ± 2.39 | -0.30 ± 3.77 |
| F | -0.16 ± 3.67 | -1.56 ± 5.14 | +0.95 ± 3.31 | -0.97 ± 4.22 |
| D+ | -4.26 ± 3.12 * † | -5.23 ± 4.52 * | -3.80 ± 2.75 * † | +0.19 ± 3.34 |
| F_r | -2.05 ± 3.46 | -4.09 ± 4.79 | -0.82 ± 3.08 | -1.86 ± 4.23 |

Paired Δ slowdown vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | -0.00 ± 0.08 | -0.03 ± 0.12 | +0.01 ± 0.07 | -0.03 ± 0.13 |
| C(0.01) | +0.04 ± 0.08 | -0.05 ± 0.13 | +0.11 ± 0.09 * | -0.07 ± 0.10 |
| D | -0.06 ± 0.08 | -0.07 ± 0.14 | -0.05 ± 0.06 | -0.00 ± 0.11 |
| F | -0.00 ± 0.10 | -0.03 ± 0.14 | +0.03 ± 0.09 | -0.02 ± 0.12 |
| D+ | -0.11 ± 0.08 * † | -0.13 ± 0.12 * | -0.10 ± 0.07 * | +0.01 ± 0.10 |
| F_r | -0.06 ± 0.09 | -0.11 ± 0.12 | -0.02 ± 0.08 | -0.05 ± 0.12 |

Paired Δ wait vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +1.43 ± 2.84 | +0.85 ± 4.00 | +1.59 ± 2.63 | -1.19 ± 4.20 |
| C(0.01) | +4.39 ± 2.37 * † | +1.75 ± 3.69 | +6.31 ± 2.81 * † | -2.72 ± 3.53 |
| D | +2.39 ± 2.72 | +3.50 ± 4.59 | +1.72 ± 2.24 | -0.30 ± 3.77 |
| F | +3.51 ± 3.31 * | +3.59 ± 4.45 | +3.52 ± 3.10 * | -0.97 ± 4.22 |
| D+ | -0.02 ± 2.93 | +1.12 ± 3.79 | -0.92 ± 2.79 | +0.19 ± 3.34 |
| F_r | +0.56 ± 3.17 | +0.35 ± 4.27 | +0.57 ± 2.84 | -1.86 ± 4.23 |

####### c × 1.5, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 117.9 ± 28.0 | 454.1 ± 141.6 | 3.177 ± 0.804 | 62.3 ± 9.0 | 11.10 ± 3.04 | 40.9 ± 21.8 | 0.0 ± 0.0 | 70.3 ± 26.3 | 379.6 ± 138.5 | 38.9 ± 20.7 | 66.1 ± 9.2 | 71.8 ± 8.5 | 0.846 ± 0.034 | 1.20 ± 0.57 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| B(10) | 115.5 ± 28.3 | 444.8 ± 145.5 | 3.111 ± 0.798 | 70.7 ± 7.6 | 8.66 ± 2.66 | 49.7 ± 24.4 | 3.3 ± 2.1 | 68.9 ± 26.6 | 371.1 ± 140.5 | 36.4 ± 21.0 | 69.9 ± 8.6 | 77.7 ± 7.8 | 0.867 ± 0.032 | 1.25 ± 0.59 | 0.00 ± 0.00 | 8.7 ± 2.5 |
| C(0.01) | 111.7 ± 26.3 | 440.0 ± 134.1 | 3.006 ± 0.763 | 83.5 ± 7.8 | 4.84 ± 2.31 | 58.3 ± 39.9 | 145.6 ± 58.9 | 66.5 ± 24.6 | 366.2 ± 129.4 | 32.9 ± 20.2 | 75.4 ± 7.3 | 87.2 ± 5.8 | 0.897 ± 0.029 | 1.41 ± 0.62 | 0.00 ± 0.00 | 32.5 ± 15.3 |
| D | 111.2 ± 27.4 | 434.3 ± 137.4 | 2.992 ± 0.799 | 82.9 ± 7.2 | 5.06 ± 2.35 | 54.2 ± 31.3 | 150.7 ± 60.7 | 66.5 ± 25.7 | 361.0 ± 132.9 | 33.5 ± 21.2 | 77.9 ± 7.6 | 84.2 ± 6.3 | 0.900 ± 0.029 | 1.25 ± 0.59 | 0.00 ± 0.00 | 35.0 ± 13.8 |
| F | 112.6 ± 28.3 | 434.3 ± 144.0 | 3.036 ± 0.823 | 76.5 ± 6.6 | 6.92 ± 2.23 | 51.8 ± 26.7 | 16.7 ± 6.1 | 67.3 ± 26.9 | 362.0 ± 137.6 | 34.6 ± 23.7 | 75.7 ± 5.4 | 79.2 ± 6.6 | 0.886 ± 0.024 | 1.26 ± 0.56 | 0.00 ± 0.00 | 19.0 ± 7.8 |
| D+ | 111.3 ± 26.5 | 439.9 ± 139.8 | 2.997 ± 0.764 | 78.0 ± 7.4 | 6.54 ± 2.61 | 46.2 ± 28.1 | 43.0 ± 10.8 | 66.1 ± 24.9 | 365.4 ± 136.7 | 34.1 ± 20.9 | 75.7 ± 7.1 | 79.6 ± 7.9 | 0.888 ± 0.029 | 1.24 ± 0.57 | 0.00 ± 0.00 | 23.0 ± 11.6 |
| F_r | 113.5 ± 27.7 | 443.4 ± 147.3 | 3.058 ± 0.794 | 71.4 ± 8.2 | 8.42 ± 2.69 | 43.5 ± 21.7 | 19.1 ± 6.1 | 67.4 ± 25.8 | 370.1 ± 142.5 | 34.5 ± 20.4 | 72.4 ± 8.0 | 76.8 ± 7.4 | 0.872 ± 0.032 | 1.23 ± 0.59 | 0.00 ± 0.00 | 12.5 ± 6.3 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(10) | -2.43 ± 2.17 * † | -9.29 ± 7.87 * | -0.07 ± 0.06 * | +8.39 ± 2.53 * † | -1.46 ± 1.80 | -2.44 ± 0.72 * |
| C(0.01) | -6.23 ± 2.53 * † | -14.04 ± 14.33 | -0.17 ± 0.07 * | +21.22 ± 3.13 * † | -3.86 ± 2.17 * | -6.26 ± 0.97 * |
| D | -6.68 ± 2.19 * † | -19.79 ± 11.36 * | -0.18 ± 0.06 * | +20.61 ± 3.29 * † | -3.82 ± 1.91 * | -6.04 ± 1.00 * |
| F | -5.30 ± 2.60 * † | -19.81 ± 11.04 * | -0.14 ± 0.07 * | +14.26 ± 2.81 * † | -3.07 ± 2.30 * | -4.18 ± 0.84 * |
| D+ | -6.59 ± 2.27 * † | -14.19 ± 14.86 | -0.18 ± 0.06 * | +15.78 ± 3.11 * † | -4.27 ± 1.99 * | -4.56 ± 0.91 * |
| F_r | -4.41 ± 2.16 * † | -10.72 ± 8.05 * | -0.12 ± 0.06 * | +9.10 ± 2.85 * † | -2.96 ± 1.79 * | -2.68 ± 0.84 * |

######## Subgroups (post-hoc secondary analysis): c × 1.5, load high

| subgroup | share of all jobs % (mean over seeds) |
|---|---|
| two_tier | 49.1 |
| two_tier.training | 18.6 |
| two_tier.io_heavy | 30.5 |
| one_tier | 50.9 |

Absolute means:

| arm | two_tier JCT | two_tier slowdown | two_tier wait | two_tier.training JCT | two_tier.training slowdown | two_tier.training wait | two_tier.io_heavy JCT | two_tier.io_heavy slowdown | two_tier.io_heavy wait | one_tier JCT | one_tier slowdown | one_tier wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 83.9 | 2.196 | 35.2 | 93.2 | 2.449 | 42.1 | 78.7 | 2.048 | 31.2 | 151.6 | 4.138 | 104.8 |
| B(10) | 82.2 | 2.159 | 35.6 | 90.1 | 2.373 | 41.6 | 78.1 | 2.037 | 32.1 | 148.5 | 4.045 | 101.7 |
| C(0.01) | 79.5 | 2.081 | 35.6 | 79.9 | 2.116 | 35.9 | 79.9 | 2.074 | 36.0 | 143.8 | 3.920 | 97.1 |
| D | 78.8 | 2.066 | 36.0 | 87.0 | 2.306 | 44.9 | 74.5 | 1.929 | 30.9 | 143.5 | 3.907 | 96.7 |
| F | 80.3 | 2.117 | 36.2 | 88.0 | 2.336 | 44.6 | 76.3 | 1.992 | 31.6 | 144.8 | 3.945 | 98.0 |
| D+ | 77.3 | 2.026 | 33.4 | 86.3 | 2.296 | 43.6 | 72.2 | 1.868 | 27.3 | 145.4 | 3.959 | 98.6 |
| F_r | 79.9 | 2.095 | 34.1 | 88.5 | 2.340 | 42.1 | 75.1 | 1.951 | 29.6 | 146.8 | 4.002 | 100.1 |

Paired Δ JCT vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | -1.63 ± 1.77 | -3.08 ± 3.47 | -0.67 ± 1.62 | -3.12 ± 2.86 * † |
| C(0.01) | -4.40 ± 3.68 * | -13.22 ± 4.89 * † | +1.21 ± 3.42 | -7.76 ± 2.91 * † |
| D | -5.07 ± 2.99 * † | -6.20 ± 4.69 * † | -4.27 ± 2.45 * † | -8.07 ± 2.84 * † |
| F | -3.52 ± 3.10 * | -5.19 ± 4.52 * † | -2.46 ± 2.58 | -6.81 ± 2.78 * † |
| D+ | -6.61 ± 4.07 * † | -6.82 ± 5.30 * † | -6.51 ± 3.70 * † | -6.21 ± 2.62 * † |
| F_r | -4.01 ± 2.05 * † | -4.63 ± 3.22 * † | -3.66 ± 1.83 * † | -4.73 ± 2.64 * † |

Paired Δ slowdown vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | -0.04 ± 0.04 | -0.08 ± 0.09 | -0.01 ± 0.04 | -0.09 ± 0.09 * † |
| C(0.01) | -0.11 ± 0.10 * | -0.33 ± 0.12 * † | +0.03 ± 0.10 | -0.22 ± 0.09 * † |
| D | -0.13 ± 0.09 * † | -0.14 ± 0.14 * | -0.12 ± 0.07 * † | -0.23 ± 0.09 * † |
| F | -0.08 ± 0.09 | -0.11 ± 0.13 | -0.06 ± 0.08 | -0.19 ± 0.08 * † |
| D+ | -0.17 ± 0.12 * † | -0.15 ± 0.15 * | -0.18 ± 0.11 * † | -0.18 ± 0.08 * † |
| F_r | -0.10 ± 0.05 * † | -0.11 ± 0.08 * † | -0.10 ± 0.05 * † | -0.14 ± 0.08 * † |

Paired Δ wait vs A per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant within the column):

| arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(10) | +0.41 ± 1.20 | -0.49 ± 2.13 | +0.92 ± 1.46 | -3.12 ± 2.86 * † |
| C(0.01) | +0.44 ± 3.18 | -6.21 ± 4.10 * † | +4.74 ± 3.22 * † | -7.76 ± 2.91 * † |
| D | +0.81 ± 2.74 | +2.86 ± 4.35 | -0.29 ± 2.37 | -8.07 ± 2.84 * † |
| F | +1.08 ± 2.74 | +2.52 ± 4.11 | +0.36 ± 2.38 | -6.81 ± 2.78 * † |
| D+ | -1.81 ± 3.71 | +1.57 ± 4.57 | -3.92 ± 3.51 * | -6.21 ± 2.62 * † |
| F_r | -1.03 ± 1.49 | +0.07 ± 2.19 | -1.65 ± 1.51 * | -4.73 ± 2.64 * † |

##### E4: W_max sensitivity (perf model on, σ = 0)

####### W_max = 60, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| D | 77.8 ± 18.6 | 283.2 ± 117.0 | 2.066 ± 0.533 | 84.0 ± 6.8 | 4.64 ± 1.93 | 21.2 ± 15.8 | 66.9 ± 36.8 | 34.7 ± 17.4 | 222.1 ± 112.4 | 16.8 ± 13.4 | 76.8 ± 6.6 | 86.6 ± 6.6 | 0.901 ± 0.028 | 2.49 ± 1.12 | 0.00 ± 0.00 | 20.2 ± 9.9 |
| F | 78.9 ± 20.0 | 288.5 ± 128.8 | 2.097 ± 0.573 | 82.8 ± 7.8 | 5.06 ± 2.39 | 27.5 ± 13.6 | 9.8 ± 5.3 | 35.7 ± 18.7 | 227.9 ± 125.2 | 15.8 ± 12.3 | 76.1 ± 7.2 | 86.4 ± 6.9 | 0.897 ± 0.030 | 2.55 ± 1.09 | 0.00 ± 0.00 | 18.8 ± 5.5 |
| D+ | 78.0 ± 18.9 | 295.3 ± 126.6 | 2.072 ± 0.545 | 82.9 ± 7.8 | 4.96 ± 2.28 | 17.9 ± 14.7 | 22.1 ± 8.0 | 34.8 ± 17.7 | 235.0 ± 121.6 | 15.1 ± 11.7 | 76.5 ± 6.9 | 85.6 ± 7.2 | 0.899 ± 0.029 | 2.56 ± 1.08 | 0.00 ± 0.00 | 15.6 ± 8.4 |
| F_r | 78.1 ± 18.6 | 282.5 ± 121.6 | 2.074 ± 0.531 | 79.2 ± 7.1 | 6.16 ± 2.35 | 21.3 ± 14.1 | 11.8 ± 5.4 | 34.5 ± 17.5 | 221.0 ± 119.8 | 15.9 ± 11.8 | 74.3 ± 7.4 | 83.6 ± 7.1 | 0.888 ± 0.032 | 2.48 ± 1.04 | 0.00 ± 0.00 | 13.6 ± 4.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| D | -0.73 ± 1.39 | +10.53 ± 25.02 | -0.01 ± 0.04 | +12.24 ± 2.29 * † | +0.46 ± 1.35 | -3.66 ± 0.73 * |
| F | +0.34 ± 1.72 | +15.81 ± 26.54 | +0.02 ± 0.05 | +11.02 ± 2.58 * † | +1.40 ± 1.69 | -3.24 ± 0.79 * |
| D+ | -0.62 ± 1.28 | +22.62 ± 19.61 * | -0.01 ± 0.04 | +11.20 ± 2.48 * † | +0.50 ± 1.21 | -3.34 ± 0.78 * |
| F_r | -0.48 ± 1.43 | +9.85 ± 27.17 | -0.01 ± 0.04 | +7.44 ± 2.81 * † | +0.28 ± 1.46 | -2.14 ± 0.84 * |

####### W_max = 60, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| D | 103.6 ± 22.6 | 396.1 ± 116.3 | 2.784 ± 0.652 | 75.5 ± 8.2 | 7.22 ± 2.63 | 44.4 ± 23.9 | 144.4 ± 54.4 | 60.0 ± 21.5 | 333.1 ± 115.3 | 31.6 ± 17.8 | 74.0 ± 6.1 | 79.2 ± 7.4 | 0.881 ± 0.027 | 1.24 ± 0.55 | 0.00 ± 0.00 | 18.1 ± 8.4 |
| F | 106.0 ± 23.2 | 400.2 ± 122.6 | 2.851 ± 0.658 | 70.5 ± 9.0 | 8.68 ± 2.85 | 46.5 ± 20.3 | 18.1 ± 6.3 | 62.0 ± 22.1 | 338.4 ± 118.9 | 33.1 ± 18.1 | 71.7 ± 7.1 | 75.9 ± 7.9 | 0.869 ± 0.029 | 1.27 ± 0.57 | 0.00 ± 0.00 | 14.4 ± 6.7 |
| D+ | 104.3 ± 23.7 | 399.6 ± 118.2 | 2.803 ± 0.683 | 72.4 ± 9.1 | 8.16 ± 2.89 | 41.8 ± 23.5 | 38.5 ± 10.3 | 60.4 ± 22.5 | 335.9 ± 118.2 | 31.5 ± 18.3 | 72.4 ± 7.0 | 76.8 ± 8.5 | 0.874 ± 0.029 | 1.23 ± 0.54 | 0.00 ± 0.00 | 14.1 ± 7.3 |
| F_r | 106.4 ± 24.2 | 399.5 ± 126.5 | 2.863 ± 0.691 | 67.5 ± 8.7 | 9.52 ± 2.58 | 41.9 ± 22.7 | 19.9 ± 5.9 | 62.0 ± 23.0 | 337.0 ± 124.8 | 32.8 ± 17.1 | 69.6 ± 7.5 | 74.4 ± 7.4 | 0.861 ± 0.031 | 1.25 ± 0.58 | 0.00 ± 0.00 | 10.5 ± 5.1 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| D | -3.24 ± 1.59 * † | -6.06 ± 14.09 | -0.09 ± 0.05 * | +14.34 ± 3.14 * † | -1.85 ± 1.45 * | -4.20 ± 0.94 * |
| F | -0.83 ± 1.55 | -1.88 ± 7.25 | -0.02 ± 0.04 | +9.28 ± 2.63 * † | +0.15 ± 1.36 | -2.74 ± 0.75 * |
| D+ | -2.57 ± 1.64 * † | -2.50 ± 13.92 | -0.07 ± 0.05 * | +11.21 ± 2.77 * † | -1.44 ± 1.42 * | -3.26 ± 0.84 * |
| F_r | -0.46 ± 1.64 | -2.58 ± 7.36 | -0.01 ± 0.05 | +6.32 ± 2.40 * † | +0.19 ± 1.45 | -1.90 ± 0.71 * |

####### W_max = 120, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| D | 77.9 ± 18.7 | 284.5 ± 119.7 | 2.069 ± 0.542 | 84.8 ± 6.4 | 4.40 ± 1.81 | 17.9 ± 15.0 | 66.6 ± 36.2 | 34.8 ± 17.6 | 223.8 ± 114.8 | 16.7 ± 13.5 | 77.4 ± 6.5 | 87.2 ± 5.9 | 0.903 ± 0.027 | 2.47 ± 1.14 | 0.00 ± 0.00 | 21.0 ± 10.9 |
| F | 78.9 ± 20.0 | 288.5 ± 128.8 | 2.097 ± 0.573 | 82.8 ± 7.8 | 5.06 ± 2.39 | 27.5 ± 13.6 | 9.8 ± 5.3 | 35.7 ± 18.7 | 227.9 ± 125.2 | 15.8 ± 12.3 | 76.1 ± 7.2 | 86.4 ± 6.9 | 0.897 ± 0.030 | 2.55 ± 1.09 | 0.00 ± 0.00 | 18.8 ± 5.5 |
| D+ | 77.9 ± 18.6 | 297.6 ± 128.2 | 2.070 ± 0.540 | 83.3 ± 7.4 | 4.86 ± 2.17 | 15.8 ± 13.5 | 24.8 ± 8.5 | 34.7 ± 17.5 | 237.2 ± 122.8 | 14.9 ± 11.9 | 76.8 ± 6.7 | 85.9 ± 7.0 | 0.900 ± 0.028 | 2.56 ± 1.08 | 0.00 ± 0.00 | 15.8 ± 8.3 |
| F_r | 78.1 ± 18.6 | 282.5 ± 121.6 | 2.074 ± 0.531 | 79.2 ± 7.1 | 6.16 ± 2.35 | 21.3 ± 14.1 | 11.8 ± 5.4 | 34.5 ± 17.5 | 221.0 ± 119.8 | 15.9 ± 11.8 | 74.3 ± 7.4 | 83.6 ± 7.1 | 0.888 ± 0.032 | 2.48 ± 1.04 | 0.00 ± 0.00 | 13.6 ± 4.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| D | -0.71 ± 1.33 | +11.90 ± 26.43 | -0.01 ± 0.04 | +13.07 ± 2.20 * † | +0.58 ± 1.30 | -3.90 ± 0.70 * |
| F | +0.34 ± 1.72 | +15.81 ± 26.54 | +0.02 ± 0.05 | +11.02 ± 2.58 * † | +1.40 ± 1.69 | -3.24 ± 0.79 * |
| D+ | -0.70 ± 1.26 | +24.93 ± 21.51 * | -0.01 ± 0.04 | +11.56 ± 2.42 * † | +0.46 ± 1.22 | -3.44 ± 0.75 * |
| F_r | -0.48 ± 1.43 | +9.85 ± 27.17 | -0.01 ± 0.04 | +7.44 ± 2.81 * † | +0.28 ± 1.46 | -2.14 ± 0.84 * |

####### W_max = 120, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| D | 103.7 ± 22.3 | 401.2 ± 113.4 | 2.786 ± 0.646 | 77.6 ± 7.7 | 6.60 ± 2.49 | 40.7 ± 26.9 | 144.6 ± 54.9 | 60.3 ± 21.3 | 338.5 ± 111.3 | 31.2 ± 17.7 | 75.4 ± 6.1 | 80.3 ± 7.3 | 0.887 ± 0.026 | 1.25 ± 0.55 | 0.00 ± 0.00 | 22.3 ± 9.6 |
| F | 106.0 ± 23.2 | 400.2 ± 122.6 | 2.851 ± 0.658 | 70.5 ± 9.0 | 8.68 ± 2.85 | 46.5 ± 20.3 | 18.1 ± 6.3 | 62.0 ± 22.1 | 338.4 ± 118.9 | 33.1 ± 18.1 | 71.7 ± 7.1 | 75.9 ± 7.9 | 0.869 ± 0.029 | 1.27 ± 0.57 | 0.00 ± 0.00 | 14.4 ± 6.7 |
| D+ | 104.0 ± 23.4 | 399.4 ± 117.2 | 2.793 ± 0.670 | 74.4 ± 8.1 | 7.64 ± 2.89 | 39.4 ± 24.4 | 42.1 ± 10.4 | 60.3 ± 22.2 | 335.8 ± 116.5 | 31.9 ± 18.5 | 73.4 ± 7.1 | 77.3 ± 8.8 | 0.878 ± 0.030 | 1.24 ± 0.54 | 0.00 ± 0.00 | 17.3 ± 8.7 |
| F_r | 106.4 ± 24.2 | 399.5 ± 126.5 | 2.863 ± 0.691 | 67.5 ± 8.7 | 9.52 ± 2.58 | 41.9 ± 22.7 | 19.9 ± 5.9 | 62.0 ± 23.0 | 337.0 ± 124.8 | 32.8 ± 17.1 | 69.6 ± 7.5 | 74.4 ± 7.4 | 0.861 ± 0.031 | 1.25 ± 0.58 | 0.00 ± 0.00 | 10.5 ± 5.1 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| D | -3.15 ± 1.66 * † | -0.93 ± 14.13 | -0.09 ± 0.05 * | +16.43 ± 3.17 * † | -1.52 ± 1.53 | -4.82 ± 0.95 * |
| F | -0.83 ± 1.55 | -1.88 ± 7.25 | -0.02 ± 0.04 | +9.28 ± 2.63 * † | +0.15 ± 1.36 | -2.74 ± 0.75 * |
| D+ | -2.87 ± 1.64 * † | -2.75 ± 13.75 | -0.08 ± 0.05 * | +13.17 ± 3.05 * † | -1.55 ± 1.44 * | -3.78 ± 0.89 * |
| F_r | -0.46 ± 1.64 | -2.58 ± 7.36 | -0.01 ± 0.05 | +6.32 ± 2.40 * † | +0.19 ± 1.45 | -1.90 ± 0.71 * |

####### W_max = 240, load medium (mean inter-arrival 7.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 ± 18.8 | 272.6 ± 130.2 | 2.081 ± 0.530 | 71.7 ± 8.5 | 8.30 ± 2.74 | 15.4 ± 13.9 | 0.0 ± 0.0 | 34.3 ± 17.7 | 212.9 ± 127.2 | 15.9 ± 13.0 | 69.5 ± 7.2 | 79.7 ± 8.7 | 0.868 ± 0.031 | 2.51 ± 1.08 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| D | 78.0 ± 19.0 | 285.7 ± 121.6 | 2.073 ± 0.553 | 84.9 ± 6.3 | 4.36 ± 1.75 | 17.5 ± 14.9 | 66.8 ± 36.6 | 35.0 ± 18.0 | 225.0 ± 117.0 | 16.7 ± 13.5 | 77.4 ± 6.5 | 87.3 ± 5.6 | 0.903 ± 0.026 | 2.48 ± 1.12 | 0.00 ± 0.00 | 21.0 ± 10.9 |
| F | 78.9 ± 20.0 | 288.5 ± 128.8 | 2.097 ± 0.573 | 82.8 ± 7.8 | 5.06 ± 2.39 | 27.5 ± 13.6 | 9.8 ± 5.3 | 35.7 ± 18.7 | 227.9 ± 125.2 | 15.8 ± 12.3 | 76.1 ± 7.2 | 86.4 ± 6.9 | 0.897 ± 0.030 | 2.55 ± 1.09 | 0.00 ± 0.00 | 18.8 ± 5.5 |
| D+ | 78.1 ± 19.1 | 298.8 ± 131.4 | 2.076 ± 0.557 | 83.6 ± 7.3 | 4.78 ± 2.13 | 15.1 ± 13.6 | 25.9 ± 9.1 | 34.9 ± 18.1 | 238.5 ± 126.3 | 14.8 ± 11.7 | 76.9 ± 6.7 | 86.1 ± 6.7 | 0.900 ± 0.027 | 2.57 ± 1.07 | 0.00 ± 0.00 | 16.4 ± 8.8 |
| F_r | 78.1 ± 18.6 | 282.5 ± 121.6 | 2.074 ± 0.531 | 79.2 ± 7.1 | 6.16 ± 2.35 | 21.3 ± 14.1 | 11.8 ± 5.4 | 34.5 ± 17.5 | 221.0 ± 119.8 | 15.9 ± 11.8 | 74.3 ± 7.4 | 83.6 ± 7.1 | 0.888 ± 0.032 | 2.48 ± 1.04 | 0.00 ± 0.00 | 13.6 ± 4.6 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| D | -0.56 ± 1.36 | +13.10 ± 26.56 | -0.01 ± 0.04 | +13.21 ± 2.19 * † | +0.73 ± 1.34 | -3.94 ± 0.69 * |
| F | +0.34 ± 1.72 | +15.81 ± 26.54 | +0.02 ± 0.05 | +11.02 ± 2.58 * † | +1.40 ± 1.69 | -3.24 ± 0.79 * |
| D+ | -0.52 ± 1.31 | +26.13 ± 21.74 * | -0.01 ± 0.04 | +11.83 ± 2.45 * † | +0.66 ± 1.28 | -3.52 ± 0.76 * |
| F_r | -0.48 ± 1.43 | +9.85 ± 27.17 | -0.01 ± 0.04 | +7.44 ± 2.81 * † | +0.28 ± 1.46 | -2.14 ± 0.84 * |

####### W_max = 240, load high (mean inter-arrival 4.0)

| arm | mean JCT | p95 JCT | slowdown | tier-1 % | fallbacks | fallback wait | timer wake-ups | mean wait | p95 wait | strict wait | multi-GPU on 1 root % | GPU+NIC same root % | quality | free capacity | strict violated | max voluntary wait |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 ± 23.4 | 402.1 ± 120.2 | 2.875 ± 0.666 | 61.2 ± 10.6 | 11.42 ± 3.53 | 37.5 ± 23.5 | 0.0 ± 0.0 | 61.8 ± 22.4 | 339.6 ± 118.0 | 33.9 ± 17.7 | 65.3 ± 8.0 | 71.5 ± 9.1 | 0.843 ± 0.034 | 1.22 ± 0.58 | 0.00 ± 0.00 | 0.0 ± 0.0 |
| D | 103.6 ± 22.7 | 399.9 ± 116.2 | 2.783 ± 0.658 | 78.4 ± 7.5 | 6.38 ± 2.48 | 35.8 ± 23.7 | 143.5 ± 52.9 | 60.3 ± 21.7 | 337.5 ± 113.8 | 31.2 ± 17.8 | 75.8 ± 6.0 | 80.2 ± 7.4 | 0.889 ± 0.027 | 1.25 ± 0.55 | 0.00 ± 0.00 | 23.6 ± 11.6 |
| F | 106.0 ± 23.2 | 400.2 ± 122.6 | 2.851 ± 0.658 | 70.5 ± 9.0 | 8.68 ± 2.85 | 46.5 ± 20.3 | 18.1 ± 6.3 | 62.0 ± 22.1 | 338.4 ± 118.9 | 33.1 ± 18.1 | 71.7 ± 7.1 | 75.9 ± 7.9 | 0.869 ± 0.029 | 1.27 ± 0.57 | 0.00 ± 0.00 | 14.4 ± 6.7 |
| D+ | 104.1 ± 23.7 | 401.3 ± 117.3 | 2.798 ± 0.684 | 74.9 ± 8.1 | 7.48 ± 2.90 | 35.3 ± 21.6 | 44.3 ± 10.9 | 60.5 ± 22.6 | 339.5 ± 114.4 | 32.2 ± 18.4 | 73.9 ± 7.1 | 77.2 ± 8.9 | 0.880 ± 0.030 | 1.24 ± 0.54 | 0.00 ± 0.00 | 19.1 ± 12.6 |
| F_r | 106.4 ± 24.2 | 399.5 ± 126.5 | 2.863 ± 0.691 | 67.5 ± 8.7 | 9.52 ± 2.58 | 41.9 ± 22.7 | 19.9 ± 5.9 | 62.0 ± 23.0 | 337.0 ± 124.8 | 32.8 ± 17.1 | 69.6 ± 7.5 | 74.4 ± 7.4 | 0.861 ± 0.031 | 1.25 ± 0.58 | 0.00 ± 0.00 | 10.5 ± 5.1 |

Paired difference vs A (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); † = significant after Holm-Bonferroni (α = 0.05) within this table, for Δ mean JCT and Δ tier-1 %:

| arm (vs A) | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| D | -3.29 ± 1.59 * † | -2.20 ± 13.97 | -0.09 ± 0.05 * | +17.24 ± 3.12 * † | -1.55 ± 1.47 * | -5.04 ± 0.94 * |
| F | -0.83 ± 1.55 | -1.88 ± 7.25 | -0.02 ± 0.04 | +9.28 ± 2.63 * † | +0.15 ± 1.36 | -2.74 ± 0.75 * |
| D+ | -2.74 ± 1.64 * † | -0.83 ± 13.73 | -0.08 ± 0.05 * | +13.73 ± 2.98 * † | -1.34 ± 1.46 | -3.94 ± 0.87 * |
| F_r | -0.46 ± 1.64 | -2.58 ± 7.36 | -0.01 ± 0.05 | +6.32 ± 2.40 * † | +0.19 ± 1.45 | -1.90 ± 0.71 * |

##### E5: regression

- Legacy report (`--perf-model off --policy immediate`, 50 seeds × 60 tasks) vs `scoring-20261104-151349.md`, ignoring line 3 (timestamp): **IDENTICAL**
- New event engine (policy A, perf model off) vs legacy `run(frag_aware)`, per seed and load, on wait/p95/strict wait/co-location/NIC alignment/quality/capacity/violations/makespan: **100/100 identical**

##### Sanity checks (plan §7.2)

| check | result | detail |
|---|---|---|
| no required job placed on a fallback tier (all arms, all runs) | PASS | 0 found |
| no strict (required) job without its topology guarantee | PASS | 0 found |
| W_max respected: voluntary wait (waiting while a tier was feasible) <= the run's W_max | PASS | max 105.08 (W_max 120; E2 high F) |
| paired difference of A against itself is exactly 0 | PASS | {'mean_jct': 0.0, 'p95_jct': 0.0, 'mean_slowdown': 0.0, 'tier1_pct': 0.0, 'mean_wait': 0.0, 'fallbacks': 0} |
| σ = 0: D mean JCT <= A mean JCT at medium load (E1) | PASS | D 77.86 vs A 78.57 |
| c = 0 (medium): D behaves like A (Δ mean JCT CI includes 0) | PASS | Δ +0.000 ± 0.000 |
| FU2 c = 0 (medium): D Δ is exactly 0 in every subgroup (JCT, slowdown, wait) | PASS | max |Δ| 0.00e+00 |
| c = 0 (medium): F behaves like A (Δ mean JCT CI includes 0) | PASS | Δ +0.000 ± 0.000 |
| FU2 c = 0 (medium): F Δ is exactly 0 in every subgroup (JCT, slowdown, wait) | PASS | max |Δ| 0.00e+00 |
| c = 0 (high): D behaves like A (Δ mean JCT CI includes 0) | PASS | Δ +0.000 ± 0.000 |
| FU2 c = 0 (high): D Δ is exactly 0 in every subgroup (JCT, slowdown, wait) | PASS | max |Δ| 0.00e+00 |
| c = 0 (high): F behaves like A (Δ mean JCT CI includes 0) | PASS | Δ +0.000 ± 0.000 |
| FU2 c = 0 (high): F Δ is exactly 0 in every subgroup (JCT, slowdown, wait) | PASS | max |Δ| 0.00e+00 |
| FU2 E1 medium: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier) | PASS |  |
| FU2 E1 medium: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed | PASS | max |difference| 1.60e-14 |
| FU2 E1 high: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier) | PASS |  |
| FU2 E1 high: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed | PASS | max |difference| 4.17e-14 |
| FU2 E3 c_scale=0.0 medium: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier) | PASS |  |
| FU2 E3 c_scale=0.0 medium: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed | PASS | max |difference| 1.24e-14 |
| FU2 E3 c_scale=0.0 high: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier) | PASS |  |
| FU2 E3 c_scale=0.0 high: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed | PASS | max |difference| 2.18e-14 |
| FU2 E3 c_scale=0.5 medium: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier) | PASS |  |
| FU2 E3 c_scale=0.5 medium: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed | PASS | max |difference| 1.87e-14 |
| FU2 E3 c_scale=0.5 high: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier) | PASS |  |
| FU2 E3 c_scale=0.5 high: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed | PASS | max |difference| 2.26e-14 |
| FU2 E3 c_scale=1.0 medium: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier) | PASS |  |
| FU2 E3 c_scale=1.0 medium: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed | PASS | max |difference| 1.60e-14 |
| FU2 E3 c_scale=1.0 high: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier) | PASS |  |
| FU2 E3 c_scale=1.0 high: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed | PASS | max |difference| 3.20e-14 |
| FU2 E3 c_scale=1.5 medium: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier) | PASS |  |
| FU2 E3 c_scale=1.5 medium: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed | PASS | max |difference| 2.53e-14 |
| FU2 E3 c_scale=1.5 high: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier) | PASS |  |
| FU2 E3 c_scale=1.5 high: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed | PASS | max |difference| 3.55e-14 |
| rule 4: existing arms unchanged vs strictness-20261122-134924.json (148 arm tables) | PASS |  |
| E5 legacy report identical | PASS |  |
| E5 new engine == legacy per seed | PASS | 100 runs |

Command: `python3 simulate.py --experiment all` (412 s)

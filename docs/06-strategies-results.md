# Strategies and pipeline: implementation and results

> **Corrected verdicts (Holm-corrected, subgroup analysis, new arms D+ and F_r) are in [08-followups-results.md](08-followups-results.md).**

*Topology-aware DRA scheduling lab (CS754 Major Project). Builds on `docs/04-handover.md`. Branch `strategies`, 2026-11-22.*

---

## 0. Bottom line

| Item | Result |
|---|---|
| Phases 0–4 (offline) | ✅ Done, one commit per phase |
| Phase 5 (live controller) | ⏸️ Not started: optional, needs the cluster rebuilt (§10) |
| Tests | **101 passed** (`.venv/bin/python -m pytest -q`) |
| Reproducibility guard | ✅ `--perf-model off --policy immediate` reproduces `scoring-20261104-151349.md` exactly (checked after every `simulate.py` change; also a pytest) |
| **H2** (feasibility check gives specific reasons) | ✅ **Supported** (§4) |
| **H4** (a wait-aware policy lowers mean JCT vs immediate fallback) | ◐ **Partly supported** (§6, §7) |

**H2 evidence.** The live scheduler said only "cannot allocate all claims" for 14 of the 15 Pending claims (C3's missing DeviceClass was the exception). `explain.py` names, for every one of them, the node, the request, the failing stage and the numbers. Example: "best pci0000:00: gpus 4/5, nic 1/1".
- Positive control: **63/63** live-allocated claims are feasible on their live node.
- Negative control: **15/15** live-Pending claims are infeasible.

**H4 evidence:**
- **High load:** policy **D** (expected completion time) lowers mean JCT by **3.15 ± 1.66** (−2.9%, significant). It stays significant in 8 of 9 noise settings.
- **Medium load:** no policy changes mean JCT significantly.
- **F (ski-rental):** the main proposed policy is **not** significantly better than A at the default communication fractions. Its gain becomes significant only when communication matters more (c × 1.5: −5.30 ± 2.60 at high load) or in some noisy settings.
- **Tier 1:** every wait-aware policy places significantly more jobs on tier 1 (+3 to +25 points) without a significant JCT cost, except C(0.005) and B(20) at medium load, which wait significantly longer.

---

## 1. What was built

| File | What it does |
|---|---|
| `explain.py` | Feasibility check (H2). A ResourceSlice-shaped device model (offline from `topology.yaml`, live from the cluster, one parser for both), a CEL subset evaluator, a staged per-node and per-request narrowing, firstAvailable evaluated per alternative, a first-fit joint search, scenario replay, and the positive and negative live controls |
| `topo.py explain <ID\|claim.yaml> [--offline] [--json]` | CLI. A scenario ID is replayed offline with its holds. A claim YAML is checked against the live cluster, or the empty topology with `--offline` |
| `strictness/common.py` | `decide()` interface, `Place` / `Wait`, `Cfg`, performance-model `factor`, tier ladders, `expected_wait` (replay), guards (required → tier 1 only; W_max cap with a timer) |
| `strictness/{immediate,delay,expected_wait,completion,skirental}.py` | Policies A, B(D), C(α), D, F |
| `strictness/estimate.py` | Runtime estimation chain: new job annotation → history median (k = 5) → class default; running job progress → est − elapsed → heavy tail; seeded noise |
| `simulate.py` | Perf model, timer events, new CLI flags, experiments E1–E5, strictness reports, sanity checks. The legacy path is unchanged and remains the default |
| `scoring/cost_table.yaml`, `scoring/inventory.py` | `perf_model` override (GPU–NIC across roots 16.25 = 0.65 × 25) applied only with `--perf-model on`, through `cost_overrides()` |
| `tests/` | `test_explain.py` (33), `test_strictness.py` (41), `test_estimate.py` (24), `test_regression.py` (3) |
| `results/strictness-20261122-134924.md` (+ `.json`) | All experiment tables (E1–E5) with the sanity checks |

Commits on `strategies`:

| Commit | Content |
|---|---|
| `278abb8` | 2026-11-05 results |
| `a679435` | Handover doc + `.venv` ignore |
| `74e4b74` | Phase 0 |
| `999ae58` | Phase 1 |
| `25eb474` | Phase 2 |
| `f008f7b` | Phase 3 |
| Phase 4 | Commit after this report |

---

## 2. Deviations from the plan, and why

| # | Plan | What was done | Why |
|---|---|---|---|
| 1 | Fix file modes and line endings first | Nothing needed fixing. Inside WSL every mode is correct (`bootstrap.sh`, `mkpod.sh`, `topology.yaml` are 755) and no file has CRLF | The "mode changes" in handover §14.2 came from Windows git reading over `\\wsl.localhost`, not from the files |
| 2 | `python3 -m pytest` | pytest was not installed. A venv `~/dra-lab/.venv` (system site-packages, pytest 9.2.0) is git-ignored. Run tests with `.venv/bin/python -m pytest -q` | Ubuntu 24.04 blocks system-wide pip installs (PEP 668); no sudo |
| 3 | `explain.py` works "through `scoring/inventory.py`" | Its own device model, parsed from ResourceSlice-shaped data (`offline_slices()` mirrors the driver; `live_inventory()` reads the cluster) | `scoring/inventory.py` only models whole GPUs and NICs on n1–n3. It has no partitions or shared counters, consumable capacity, taints, or attributes for CEL |
| 4 | Stage list "Count / allocationMode: All" | Split into `count` (enough matching devices exist on the node) and `allocated` (enough of them are free, including partition counters). Added `class_cel` (the DeviceClass selects nothing on the node) and `admission` (adminAccess needs the namespace label, B2b) | More specific reasons. The plan's own golden reasons distinguish "fewer than 9 devices" (C1) from "1 of 4 already allocated" (C5) |
| 5 | Golden reasons stated as one reason per case | The narrowing reports the first failing stage per node. **S5d / G2:** n1 `constraint` (best :00 4/5), but n2 and n3 fail earlier at `count` (only 4 GPUs). **F2:** n1 and n3 `constraint`, n2 `allocated` (1 free). Nodes whose DeviceClass selects nothing (n4/n5 for `topo-gpu`) report `class_cel` | Following the real topology, as the plan asks ("check them against the real file") |
| 6 | CEL subset | As specified. A CEL runtime error (missing attribute key) counts as "no match" for that device. Not checked: capacity request-policy `validRange` / step | The lab guards every term with `device.driver ==`, so runtime errors do not occur in lab claims. Real DRA reports a runtime error rather than skipping the device; a claim relying on that difference would be misexplained |
| 7 | Positive control only | Also a **negative control**: every live-Pending claim must be infeasible on every node it may use | A positive control alone could pass if explain called everything feasible |
| 8 | Positive control on the "placed node" | Checked with the scenario's other live allocations in place, and with taint rules up to the claim's stage. B3b and B3c could not be checked: their result rows report eviction only, with no devices. B2b was rejected by the API, so it has no placement | — |
| 9 | Pinned SC2/SC3 claims | Replayed with the generator ladder offline | The pinned uuids exist only on a live cluster |
| 10 | CLI | Added `--experiment {E1..E5,all}`, `--c-scale`, `--outdir`, `--procs`. Legacy mode = `--policy immediate --perf-model off` without `--experiment`. One report file per invocation: `results/strictness-<time>.md` | Experiments need sweeps; `--outdir` lets the guard write to `/tmp`; seeds run in parallel (8 CPUs, 204 s for everything) |
| 11 | Job types → classes | NIC → io_heavy (c 0.3); multi-GPU without NIC → training (0.4); 1 GPU without NIC → generic (0) | The simulator has no partitions, so there is no inference class |
| 12 | Tier ladders | required → `[root]`; multi-GPU or NIC → `[root, node]`; 1 GPU without NIC → `[node]`. A tier no placement can ever satisfy, even on the empty cluster, is dropped (8-GPU jobs → `[node]`) | Like firstAvailable skipping an impossible alternative. Otherwise B/C/D/F would wait for a tier that can never exist |
| 13 | q_k for a tier not feasible now | C and D use the quality of the best placement at the replayed moment the tier becomes feasible. F uses a reference quality (best placement of that tier but not of tier 1, on the empty cluster) | F must set its timer before tier 2 is known |
| 14 | E[wait_k] | Releases only the running jobs (by estimated end time). Queued jobs ahead of this one are ignored | As specified ("replay the running jobs"); a known optimism |
| 15 | Sanity check "max wait of preferred jobs ≤ W_max + one gap" | Checked as **voluntary wait ≤ W_max**, per run with its own W_max. Voluntary wait = time spent waiting while some tier was feasible | Jobs legitimately wait longer than W_max when nothing fits: A's p95 wait is 263 at high load in the old report. W_max bounds the policy's choice to wait, not congestion |
| 16 | Cost-table change | A `perf_model` section in `cost_table.yaml`, applied with `cost_overrides()` only when `--perf-model on` | Keeps `--perf-model off` identical |
| 17 | E2 reference "A and B" | A and B(10) | B with the middle D value |
| 18 | E3 / E4 arms | E3: A, B(10), C(0.01), D, F. E4: A, D, F | Plan names D and F for E4 |
| 19 | E5 | Legacy report diff **plus** a per-seed check that the new timer engine with A and perf off equals the legacy `run(frag_aware)` | Proves the new event loop changed nothing when no timers are used |

---

## 3. Phase 0: baseline

- **Untracked results:** `results/results-20261105-*` committed on `main`, then the branch `strategies` was created.
- **Selftest:** `python3 topo.py selftest` → `selftest: all good`.
- **Simulation:** `python3 simulate.py` → `results/scoring-20261122-113255.md`, **identical** to `scoring-20261104-151349.md` except line 3 (timestamp).
- **Guard after every later `simulate.py` change:** `tests/test_regression.py`, and `simulate.py --perf-model off --policy immediate --outdir /tmp/guard`. Identical every time, including in the full E5 run.

---

## 4. Feasibility check (H2)

### 4.1 Golden cases (offline, real `topology.yaml`; replayed with each scenario's holds)

| Case | Produced reason (`python3 topo.py explain <ID> --offline`) | Plan's essence |
|---|---|---|
| C1 | n1 `count`: only 8 matching device(s), request needs 9 (n2, n3: only 4); n4/n5 `class_cel` | ✅ |
| C2 | n1–n3 `selector`: selector matches 0 of 8 / 4 / 4 topo-gpu devices | ✅ |
| C3 | all nodes `deviceclass`: DeviceClass topo-missing does not exist | ✅ |
| C4 | n3 `constraint`: matchAttribute pcieRoot over [gpus, nic]: best pci0000:10: gpus 1/1, nic 0/1; n1/n2 `selector` matches 0 | ✅ |
| C5 | n2 `allocated`: allocationMode All: 1 of 4 matching devices already allocated | ✅ |
| S5d | n1 `constraint`: best pci0000:00: gpus 4/5, nic 1/1; n2, n3 `count`: only 4 matching, needs 5 | ✅ (deviation 5) |
| F2 | n1 `constraint`: best pci0000:00: gpus 1/2, nic 1/1; n3 `constraint`: best pci0000:80: gpus 1/2, nic 1/1; n2 `allocated`: 3 of 4 allocated, 1 free, needs 2 | ✅ (deviation 5) |
| G2 | Identical to S5d | ✅ |
| G11 | n1–n3 `selector`: matches 0 (memory ≥ 100Gi; all GPUs are 80Gi) | ✅ |
| S3c | 8 claims allocated (gpu-0/1 partitions 0–3), 9th: n4 `allocated`: 8 of 8 matching devices already allocated; 0 free | ✅ |
| S3e | n5 `capacity`: 32Gi memory left on gpu-0, less than 48Gi requested | ✅ |
| B8b | n2 `capacity`: 40G ingressBandwidth left on nic-0, less than 60G requested | ✅ |
| Extra: B2b | all nodes `admission`: adminAccess requires the label resource.kubernetes.io/admin-access=true on namespace lab-noadmin | — |
| Extra: B3a | n2 `taint`: 4 of 4 free devices carry the untolerated taint lab.example.com/unhealthy=true:NoSchedule; the tolerating claim is feasible | — |
| Extra: B1c | Alternative `gpus/five`: n1 `constraint` 4/5; `gpus/two` feasible on n1 and n2 | — |
| Extra: G1 | Feasible placement on n1 = gpu-0, gpu-2, nic-0, the same devices the live run got (first fit) | — |
| Extra: `device.name == …` | `selector`: unsupported expression (not guessed) | — |

### 4.2 Live controls against `results/results-20261105-025110.json`

| Control | Result |
|---|---|
| Positive: claims allocated live are feasible on their live node | **63/63** over 42 scenarios |
| Negative: claims Pending live are infeasible | **15/15**: S5d, F2, C1–C5, B3a (untolerated), B8b (2nd), G2, G11, SC1 and SC3 probes, S3c (9th), S3e (2nd) |
| Not checkable | B3b, B3c (rows report eviction only), B2b (API rejection, no placement) |

**Verdict H2: supported.** For all 15 Pending claims the tool names the failing node, request, stage and numbers. The live scheduler gave a specific message for 1 of them (C3).

---

## 5. Experiments: setup

- **Runs:** 50 seeds × 60 tasks per load; medium load (mean gap 7) and high load (mean gap 4); n1–n3 from `topology.yaml` (16 GPUs).
- **Settings:** perf model **on** unless stated; σ = 0, bias = 1, W_max = 120 unless swept.
- **Statistic:** paired difference vs **A** (same job stream), mean ± 95% CI (1.96·sd/√n); `*` = CI excludes 0.
- **JCT** = wait + actual runtime (time units). **Slowdown** = JCT / base runtime.
- **tier-1 %** and **fallbacks** count only jobs with a 2-tier ladder.
- Full tables, with all 16 metrics and standard deviations: `results/strictness-20261122-134924.md`.

### 5.1 Sanity checks (plan §7.2): all PASS

| Check | Result |
|---|---|
| No required job placed on a fallback tier (every arm, every run) | PASS (0) |
| No strict job without its topology guarantee | PASS (0) |
| W_max respected (voluntary wait ≤ the run's W_max) | PASS (max 105.1 with W_max 120) |
| Paired difference of A against itself is exactly 0 | PASS |
| σ = 0: D mean JCT ≤ A at medium load | PASS (77.86 vs 78.57) |
| c = 0: D and F behave like A (E3), both loads | PASS (Δ = 0.000 exactly) |
| E5 legacy report identical; new engine == legacy per seed (100 runs) | PASS |

---

## 6. Results

### 6.1 E1: all policies (σ = 0, bias = 1)

**Medium load:** absolute means.

| Arm | Mean JCT | p95 JCT | Slowdown | Tier-1 % | Fallbacks | Fallback wait | Timer wake-ups | Mean wait | Strict wait | Multi-GPU on 1 root % | GPU+NIC same root % | Quality | Free capacity |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 78.6 | 272.6 | 2.081 | 71.7 | 8.30 | 15.4 | 0.0 | 34.3 | 15.9 | 69.5 | 79.7 | 0.868 | 2.51 |
| B(5) | 78.8 | 267.9 | 2.089 | 74.5 | 7.48 | 21.2 | 4.2 | 34.7 | 16.5 | 70.5 | 82.1 | 0.874 | 2.50 |
| B(10) | 78.5 | 275.3 | 2.084 | 78.4 | 6.32 | 24.2 | 4.2 | 34.7 | 15.7 | 72.4 | 84.2 | 0.884 | 2.49 |
| B(20) | 79.9 | 286.8 | 2.130 | 84.4 | 4.46 | 34.7 | 3.7 | 36.6 | 15.5 | 75.5 | 88.6 | 0.900 | 2.57 |
| C(0.005) | 80.4 | 271.3 | 2.137 | 92.7 | 2.12 | 32.1 | 74.6 | 37.7 | 19.2 | 80.2 | 95.1 | 0.921 | 2.46 |
| C(0.01) | 79.1 | 266.8 | 2.105 | 86.9 | 3.84 | 25.9 | 70.9 | 35.9 | 18.6 | 76.4 | 91.4 | 0.905 | 2.50 |
| C(0.02) | 78.8 | 261.4 | 2.096 | 81.1 | 5.46 | 20.7 | 72.9 | 35.1 | 18.7 | 73.0 | 88.3 | 0.890 | 2.46 |
| **D** | **77.9** | 284.5 | 2.069 | 84.8 | 4.40 | 17.9 | 66.6 | 34.8 | 16.7 | 77.4 | 87.2 | 0.903 | 2.47 |
| **F** | 78.9 | 288.5 | 2.097 | 82.8 | 5.06 | 27.5 | 9.8 | 35.7 | 15.8 | 76.1 | 86.4 | 0.897 | 2.55 |

**Medium load:** paired difference vs A.

| Arm vs A | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(5) | +0.25 ± 1.27 | −4.69 ± 15.39 | +0.01 ± 0.04 | +2.77 ± 2.31 * | +0.42 ± 1.19 | −0.82 ± 0.69 * |
| B(10) | −0.11 ± 1.29 | +2.64 ± 23.58 | +0.00 ± 0.04 | +6.65 ± 2.09 * | +0.38 ± 1.27 | −1.98 ± 0.63 * |
| B(20) | +1.30 ± 1.62 | +14.20 ± 24.50 | +0.05 ± 0.05 | +12.69 ± 2.39 * | +2.30 ± 1.57 * | −3.84 ± 0.77 * |
| C(0.005) | +1.81 ± 1.85 | −1.32 ± 25.00 | +0.06 ± 0.06 | +20.93 ± 2.27 * | +3.47 ± 1.84 * | −6.18 ± 0.74 * |
| C(0.01) | +0.49 ± 1.86 | −5.86 ± 25.37 | +0.02 ± 0.06 | +15.14 ± 2.58 * | +1.61 ± 1.84 | −4.46 ± 0.81 * |
| C(0.02) | +0.22 ± 1.70 | −11.24 ± 26.16 | +0.01 ± 0.05 | +9.38 ± 2.32 * | +0.81 ± 1.66 | −2.84 ± 0.71 * |
| D | −0.71 ± 1.33 | +11.90 ± 26.43 | −0.01 ± 0.04 | +13.07 ± 2.20 * | +0.58 ± 1.30 | −3.90 ± 0.70 * |
| F | +0.34 ± 1.72 | +15.81 ± 26.54 | +0.02 ± 0.05 | +11.02 ± 2.58 * | +1.40 ± 1.69 | −3.24 ± 0.79 * |

**High load:** absolute means.

| Arm | Mean JCT | p95 JCT | Slowdown | Tier-1 % | Fallbacks | Fallback wait | Timer wake-ups | Mean wait | Strict wait | Multi-GPU on 1 root % | GPU+NIC same root % | Quality | Free capacity |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 106.9 | 402.1 | 2.875 | 61.2 | 11.42 | 37.5 | 0.0 | 61.8 | 33.9 | 65.3 | 71.5 | 0.843 | 1.22 |
| B(5) | 106.9 | 401.9 | 2.879 | 65.5 | 10.18 | 42.0 | 3.2 | 62.1 | 33.5 | 66.8 | 74.6 | 0.853 | 1.26 |
| B(10) | 106.4 | 400.1 | 2.865 | 69.2 | 9.12 | 47.2 | 3.5 | 61.9 | 33.3 | 68.4 | 77.1 | 0.861 | 1.28 |
| B(20) | 106.8 | 399.3 | 2.870 | 73.8 | 7.70 | 54.2 | 4.4 | 62.7 | 32.4 | 71.4 | 80.3 | 0.875 | 1.28 |
| C(0.005) | 106.1 | 394.7 | 2.855 | 86.5 | 3.94 | 70.2 | 145.2 | 63.1 | 31.2 | 78.1 | 89.2 | 0.907 | 1.42 |
| C(0.01) | 103.9 | 395.3 | 2.788 | 83.2 | 4.96 | 56.1 | 136.2 | 60.5 | 30.5 | 75.6 | 86.5 | 0.897 | 1.44 |
| C(0.02) | 104.5 | 395.2 | 2.808 | 76.5 | 6.92 | 43.7 | 143.6 | 60.5 | 31.2 | 71.3 | 82.6 | 0.879 | 1.38 |
| **D** | **103.7** | 401.2 | 2.786 | 77.6 | 6.60 | 40.7 | 144.6 | 60.3 | 31.2 | 75.4 | 80.3 | 0.887 | 1.25 |
| **F** | 106.0 | 400.2 | 2.851 | 70.5 | 8.68 | 46.5 | 18.1 | 62.0 | 33.1 | 71.7 | 75.9 | 0.869 | 1.27 |

**High load:** paired difference vs A.

| Arm vs A | Δ mean JCT | Δ p95 JCT | Δ slowdown | Δ tier-1 % | Δ mean wait | Δ fallbacks |
|---|---|---|---|---|---|---|
| B(5) | +0.02 ± 1.45 | −0.24 ± 6.69 | +0.00 ± 0.04 | +4.32 ± 2.69 * | +0.32 ± 1.25 | −1.24 ± 0.78 * |
| B(10) | −0.42 ± 1.41 | −2.01 ± 6.85 | −0.01 ± 0.04 | +8.00 ± 2.33 * | +0.13 ± 1.24 | −2.30 ± 0.65 * |
| B(20) | −0.10 ± 1.71 | −2.83 ± 7.05 | −0.00 ± 0.05 | +12.61 ± 2.80 * | +0.88 ± 1.59 | −3.72 ± 0.86 * |
| C(0.005) | −0.74 ± 1.86 | −7.45 ± 11.52 | −0.02 ± 0.05 | +25.29 ± 3.41 * | +1.31 ± 1.72 | −7.48 ± 1.10 * |
| C(0.01) | **−3.00 ± 1.64 *** | −6.84 ± 13.75 | −0.09 ± 0.05 * | +21.98 ± 3.40 * | −1.30 ± 1.53 | −6.46 ± 1.04 * |
| C(0.02) | **−2.32 ± 1.55 *** | −6.91 ± 14.07 | −0.07 ± 0.05 * | +15.26 ± 3.01 * | −1.29 ± 1.41 | −4.50 ± 0.94 * |
| D | **−3.15 ± 1.66 *** | −0.93 ± 14.13 | −0.09 ± 0.05 * | +16.43 ± 3.17 * | −1.52 ± 1.53 | −4.82 ± 0.95 * |
| F | −0.83 ± 1.55 | −1.88 ± 7.25 | −0.02 ± 0.04 | +9.28 ± 2.63 * | +0.15 ± 1.36 | −2.74 ± 0.75 * |

**Interpretation (E1):**
- Every wait-aware policy significantly raises the share of jobs on tier 1 (+3 to +25 points) and lowers fallbacks.
- At medium load that does not translate into a significant JCT change for any policy. Waiting costs about as much as the faster run saves.
- At high load, the policies that use the other jobs' estimates (D, and C with α ≥ 0.01) lower mean JCT by about 3% (significant). F, which uses only its own estimate, moves in the same direction but not significantly (−0.83 ± 1.55).
- **Timer wake-ups:**
  - C and D re-decide very often, 67–145 timer wake-ups per run, because their timers follow the replayed release times.
  - F needs 10–18 and B about 4.
- p95 JCT is noisy (CIs ±7 to ±27): no significant tail change for any policy.

### 6.2 E2: estimation noise (Δ mean JCT vs A; tier-1 %, fallbacks)

A and B(10) do not use runtime estimates, so their values are the same in every row.

| Medium: σ, bias | A JCT | B(10) Δ | D Δ | F Δ | D tier-1 % | F tier-1 % | D fallbacks | F fallbacks |
|---|---|---|---|---|---|---|---|---|
| 0, 1 | 78.57 | −0.11 ± 1.29 | −0.71 ± 1.33 | +0.34 ± 1.72 | 84.8 | 82.8 | 4.40 | 5.06 |
| 0, 2 | 78.57 | −0.11 ± 1.29 | −0.22 ± 1.20 | +1.35 ± 1.71 | 75.4 | 87.3 | 7.24 | 3.68 |
| 0, 5 | 78.57 | −0.11 ± 1.29 | −0.11 ± 0.67 | +1.64 ± 1.75 | 73.1 | 92.7 | 7.88 | 2.10 |
| 0.5, 1 | 78.57 | −0.11 ± 1.29 | +0.11 ± 1.62 | +0.37 ± 1.32 | 78.8 | 82.8 | 6.24 | 5.08 |
| 0.5, 2 | 78.57 | −0.11 ± 1.29 | −0.30 ± 2.02 | +0.43 ± 1.53 | 80.7 | 86.5 | 5.68 | 3.94 |
| 0.5, 5 | 78.57 | −0.11 ± 1.29 | −0.02 ± 1.32 | +1.73 ± 1.70 * | 76.4 | 91.9 | 6.96 | 2.32 |
| 1, 1 | 78.57 | −0.11 ± 1.29 | −0.17 ± 1.56 | +0.53 ± 1.54 | 80.0 | 82.1 | 5.94 | 5.30 |
| 1, 2 | 78.57 | −0.11 ± 1.29 | −0.26 ± 1.56 | +0.76 ± 1.67 | 81.1 | 86.2 | 5.58 | 4.06 |
| 1, 5 | 78.57 | −0.11 ± 1.29 | −0.55 ± 1.66 | +1.27 ± 1.57 | 80.6 | 90.0 | 5.72 | 2.86 |

| High: σ, bias | A JCT | B(10) Δ | D Δ | F Δ | D tier-1 % | F tier-1 % | D fallbacks | F fallbacks |
|---|---|---|---|---|---|---|---|---|
| 0, 1 | 106.86 | −0.42 ± 1.41 | −3.15 ± 1.66 * | −0.83 ± 1.55 | 77.6 | 70.5 | 6.60 | 8.68 |
| 0, 2 | 106.86 | −0.42 ± 1.41 | −1.76 ± 1.29 * | −1.33 ± 2.26 | 66.3 | 76.5 | 9.92 | 6.90 |
| 0, 5 | 106.86 | −0.42 ± 1.41 | −0.57 ± 0.78 | −0.94 ± 2.13 | 63.4 | 86.1 | 10.80 | 4.14 |
| 0.5, 1 | 106.86 | −0.42 ± 1.41 | −1.90 ± 1.37 * | −2.05 ± 1.54 * | 71.2 | 72.1 | 8.56 | 8.24 |
| 0.5, 2 | 106.86 | −0.42 ± 1.41 | −2.68 ± 1.35 * | −1.39 ± 2.04 | 71.6 | 76.0 | 8.36 | 7.08 |
| 0.5, 5 | 106.86 | −0.42 ± 1.41 | −1.26 ± 1.04 * | −1.78 ± 1.92 | 67.5 | 85.6 | 9.56 | 4.26 |
| 1, 1 | 106.86 | −0.42 ± 1.41 | −2.06 ± 1.53 * | −2.61 ± 1.86 * | 72.5 | 72.1 | 8.14 | 8.30 |
| 1, 2 | 106.86 | −0.42 ± 1.41 | −2.93 ± 1.49 * | −1.96 ± 1.87 * | 73.3 | 75.6 | 7.94 | 7.28 |
| 1, 5 | 106.86 | −0.42 ± 1.41 | −1.98 ± 1.54 * | −1.10 ± 1.92 | 72.3 | 81.8 | 8.18 | 5.36 |

**Interpretation (E2):**
- **D's high-load gain survives noise:** significant in 8 of 9 settings (not at σ = 0, bias 5).
- **Overestimation (bias > 1) shifts F and D in opposite directions:**
  - F waits longer: tier-1 % rises to 86–93%, fallbacks fall to 2–4.
  - D falls back more: tier-1 % drops to 63–75%, because inflated estimates of the *running* jobs make waiting look slower.
- **F's JCT effect stays within −2.6 to +1.7** in every setting, so F is robust in the sense of never causing a large loss.
  - At medium load it is significantly worse once (σ 0.5, bias 5: +1.73 ± 1.70).
  - At high load it is significantly better in 3 of 9 settings.
- F with noisy estimates sometimes beats F with exact ones (high load, σ = 0.5 or 1). That is within the noise of this experiment and should not be read as noise helping.

### 6.3 E3: communication fraction (all c scaled; Δ mean JCT vs A)

| Medium: c × | A JCT | B(10) Δ | C(0.01) Δ | D Δ | F Δ | A tier-1 % | D tier-1 % | F tier-1 % |
|---|---|---|---|---|---|---|---|---|
| 0 | 62.39 | +1.78 ± 1.30 * | +3.71 ± 1.47 * | 0.00 ± 0.00 | 0.00 ± 0.00 | 71.5 | 71.5 | 71.5 |
| 0.5 | 70.06 | +1.30 ± 1.19 * | +2.27 ± 1.68 * | +0.63 ± 1.16 | +1.67 ± 1.29 * | 71.3 | 78.3 | 77.4 |
| 1 | 78.57 | −0.11 ± 1.29 | +0.49 ± 1.86 | −0.71 ± 1.33 | +0.34 ± 1.72 | 71.7 | 84.8 | 82.8 |
| 1.5 | 86.86 | −0.51 ± 1.37 | −0.78 ± 1.81 | −1.07 ± 1.68 | −0.19 ± 1.49 | 70.9 | 87.6 | 84.1 |

| High: c × | A JCT | B(10) Δ | C(0.01) Δ | D Δ | F Δ | A tier-1 % | D tier-1 % | F tier-1 % |
|---|---|---|---|---|---|---|---|---|
| 0 | 85.97 | +1.13 ± 0.76 * | +4.63 ± 1.13 * | 0.00 ± 0.00 | 0.00 ± 0.00 | 59.6 | 59.6 | 59.6 |
| 0.5 | 96.12 | +0.74 ± 1.02 | +1.57 ± 1.17 * | −0.73 ± 0.93 | +0.41 ± 0.90 | 61.0 | 69.0 | 66.7 |
| 1 | 106.86 | −0.42 ± 1.41 | −3.00 ± 1.64 * | −3.15 ± 1.66 * | −0.83 ± 1.55 | 61.2 | 77.6 | 70.5 |
| 1.5 | 117.93 | −2.43 ± 2.17 * | −6.23 ± 2.53 * | **−6.68 ± 2.19 *** | **−5.30 ± 2.60 *** | 62.3 | 82.9 | 76.5 |

**Interpretation (E3):**
- **At c = 0** (placement does not affect runtime):
  - D and F reduce exactly to A (Δ = 0, sanity check). Their rules see no benefit in waiting.
  - B and C wait anyway and are significantly worse: B +1.1 to +1.8, C +3.7 to +4.6. That is the cost of a policy blind to the benefit of waiting.
- **The gain grows with c.** At c × 1.5 and high load, every wait-aware policy is significantly better: D −6.68, C −6.23, F −5.30, B −2.43.
- At c × 0.5, F is significantly worse at medium load (+1.67 ± 1.29). Its break-even rule is 2-competitive in the worst case, not optimal in expectation.

### 6.4 E4: W_max (σ = 0)

| Medium: W_max | A JCT | D Δ JCT | F Δ JCT | D Δ p95 | F Δ p95 | D tier-1 % | F tier-1 % |
|---|---|---|---|---|---|---|---|
| 60 | 78.57 | −0.73 ± 1.39 | +0.34 ± 1.72 | +10.53 ± 25.02 | +15.81 ± 26.54 | 84.0 | 82.8 |
| 120 | 78.57 | −0.71 ± 1.33 | +0.34 ± 1.72 | +11.90 ± 26.43 | +15.81 ± 26.54 | 84.8 | 82.8 |
| 240 | 78.57 | −0.56 ± 1.36 | +0.34 ± 1.72 | +13.10 ± 26.56 | +15.81 ± 26.54 | 84.9 | 82.8 |

| High: W_max | A JCT | D Δ JCT | F Δ JCT | D Δ p95 | F Δ p95 | D tier-1 % | F tier-1 % |
|---|---|---|---|---|---|---|---|
| 60 | 106.86 | −3.24 ± 1.59 * | −0.83 ± 1.55 | −6.06 ± 14.09 | −1.88 ± 7.25 | 75.5 | 70.5 |
| 120 | 106.86 | −3.15 ± 1.66 * | −0.83 ± 1.55 | −0.93 ± 14.13 | −1.88 ± 7.25 | 77.6 | 70.5 |
| 240 | 106.86 | −3.29 ± 1.59 * | −0.83 ± 1.55 | −2.20 ± 13.97 | −1.88 ± 7.25 | 78.4 | 70.5 |

**Interpretation (E4):**
- **W_max barely matters in this workload.**
- **F is unaffected:** its break-even threshold est × (factor_2 − factor_1) is at most 60 × 0.6 = 36 < 60, so the cap never binds.
- **D** shifts slightly: a larger W_max gives a higher tier-1 %, with no significant JCT change.
- The cap matters as a safety net for long or overestimated jobs (E2), not as a tuning knob here.

### 6.5 E5: regression

| Check | Result |
|---|---|
| `--perf-model off --policy immediate` (50 seeds × 60 tasks) vs `scoring-20261104-151349.md`, ignoring the timestamp line | **IDENTICAL** |
| New timer engine (A, perf off) vs legacy `run(frag_aware)`, per seed and load, on 10 metrics | **100/100 identical** |

---

## 7. Verdicts

| Hypothesis | Verdict | Numbers |
|---|---|---|
| **H2:** a feasibility check gives specific reasons where the scheduler does not | **Supported** | 15/15 Pending claims explained with node, request, stage and numbers (scheduler specific in 1/15). Positive control 63/63, negative 15/15. All 12 plan golden cases match (5 with a per-node refinement, deviation 5) |
| **H4:** a wait-aware policy (F or D) lowers mean JCT vs immediate fallback (A) for communication-heavy jobs | **Partly supported** | **D:** −3.15 ± 1.66 at high load (significant; 8/9 noise settings significant), n.s. at medium. **F:** n.s. at default c in both loads; significant at high load when c × 1.5 (−5.30 ± 2.60) and in 3/9 noise settings. With c × 1.5 every wait-aware policy is significantly better at high load. All wait-aware policies raise tier-1 placement by 3–25 points |
| **H4b:** F stays robust when runtime estimates are noisy | **Supported in the weak sense** | F's Δ mean JCT stays within −2.61 … +1.73 for every σ ∈ {0, 0.5, 1} × bias ∈ {1, 2, 5}. Two settings are significantly worse: E2 medium σ 0.5 bias 5 (+1.73 ± 1.70) and E3 medium c × 0.5 (+1.67 ± 1.29). F never needs the other jobs' estimates; D, which does, shifts towards falling back under overestimates |

**What this means for the thesis:**
- The benefit of waiting for a better tier depends on how much communication dominates the runtime (c). D gains at high load because it knows the other jobs' estimates.
- **D is the headline policy.** A live controller knows the running pods' start times and runtime annotations, so D's information is available in practice, and its timer wake-ups are cheap re-scorings. D's strongest property is the contrast with C: at c = 0, D is exactly neutral while C is significantly worse, and at high load D gains as much as the best C.
- **F is the low-information variant:** only the job's own estimate, with a worst-case bound. In this lab's workload it does not significantly beat immediate fallback unless c is high.
- Every JCT claim above depends on the assumed communication fractions c and the cost table.
- A **measured** c and cost table (real GPUs) decide which side of that line a real workload falls on.

---

## 8. Limitations

- **Mock GPUs:** the runtimes are modelled, not measured. The **performance model is assumed**: actual = base × ((1 − c) + c/q), with c per class chosen, not fitted.
- **Cost table:** GPU–GPU values remain illustrative. Only GPU–NIC across roots (0.65×) comes from a published measurement (Red Hat, A100 + ConnectX-6).
- **Default-DRA node choice:** the simulator draws it at random among equally good nodes; the real scheduler was consistent in given states (handover §14.2). This affects only the `dra_default` arm of the old comparison, not the policies here (they use frag_aware).
- **E[wait]:** ignores queued jobs ahead (optimistic), and is based on estimated, not actual, end times.
- **One workload model:** sizes 1/2/4/8 GPUs, 50% NIC, 30% strict, Poisson arrivals, 16 GPUs. The effects are small (~3% JCT) and need confirming on other mixes and larger clusters.
- **explain.py:** a CEL subset only; no capacity request-policy range or step checks; a CEL runtime error counts as "no match" (deviation 6).
- **Phase 5 not done:** nothing in this report was checked on the live cluster except through the replayed results file.

---

## 9. Reproduce

Run inside WSL, in `~/dra-lab`.

```bash
.venv/bin/python -m pytest -q                                   # 101 tests (~16 s)
python3 topo.py selftest                                        # selftest: all good
python3 simulate.py --perf-model off --policy immediate --outdir /tmp/guard   # guard; diff against the baseline:
diff <(sed 3d /tmp/guard/scoring-*.md) <(sed 3d results/scoring-20261104-151349.md) && echo IDENTICAL

# Feasibility check (H2)
python3 topo.py explain S5d --offline                           # any scenario ID; add --json for machine output
python3 topo.py explain manual/03-s5d-impossible.yaml --offline # a claim YAML (drop --offline on a live cluster)

# Experiments (all tables in §6; ~3.5 min on 8 CPUs)
python3 simulate.py --experiment all                            # -> results/strictness-<time>.md / .json
python3 simulate.py --experiment E1                             # or E2 / E3 / E4 / E5 separately
python3 simulate.py --perf-model on --policy all                # every policy vs A with default settings
python3 simulate.py --perf-model on --policy skirental --sigma 0.5 --bias 2 --wmax 60
```

The tables in §6 come from `results/strictness-20261122-134924.md`. The compact E2–E4 tables were extracted from its `.json`, columns for the arms shown.

---

## 10. Phase 5 (live controller): not done

Phase 5 needs:
- the lab cluster recreated (`./bootstrap.sh`, a driver-image build, a 6-node kind cluster on a 16 GB laptop);
- a new mutating webhook (scheduling gate + claim reference);
- a controller loop that reuses `claimgen.py`, `explain.py`, `strictness/` and `scoring/enforce.py`.

The plan marks it optional. It was not started, so none of the §7.3 live checks have run.

**Suggested order when resuming:**
1. `topo.py up` → `topo.py test` (expect 52/52).
2. Re-run SC1–SC3.
3. Gate-and-release on one pod.
4. One scenario per policy.

The design decisions in plan §1 (one claim with tiers, a schedulingGate, the claim created only after the decision, no scheduler change) remain as agreed.

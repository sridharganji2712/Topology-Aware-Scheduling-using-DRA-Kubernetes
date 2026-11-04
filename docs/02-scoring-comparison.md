# Placement scoring: algorithms, comparison and how to reproduce

*Written for: you (to reproduce and verify), your professor (through the slides), and Claude chat (to walk you through it). Every number here comes from a run in this lab: the simulation in `results/scoring-20261104-151349.md` and the live runs in `results/results-20261104-152219.md` and `repeats.log`.*

---

## 1. Why a scorer is needed (the gap)

- In Kubernetes DRA, the scheduler takes the **first** device set that fits on each node (first-fit, in device order). It never compares the possible placements.
  - Seen live: S5x on n1 always took `gpu-0` (root :00) and `gpu-1` (root :80), splitting the job across PCIe roots.
- Upstream DRA has no device scoring yet. The tracking issue is [KEP #4970](https://github.com/kubernetes/enhancements/issues/4970), and [kubernetes#143350](https://github.com/kubernetes/kubernetes/issues/143350) (October 2026) says it is still missing.
- The only built-in scoring prefers nodes that satisfy a higher `firstAvailable` alternative. In the v1.37.0 source (`pkg/scheduler/framework/plugins/dynamicresources/dynamicresources.go`, function `computeScore`), each allocated alternative adds `8 − position` to the node's score.

**Idea:** an **external scorer** ranks every feasible placement using the topology in the ResourceSlices. It then **enforces** its pick on the stock scheduler by putting those exact GPUs, pinned by uuid, first in the claim's `firstAvailable` list. No scheduler modification is needed.

---

## 2. The shared model (`scoring/inventory.py`)

| Concept | Definition |
|---|---|
| Inventory | Every GPU (node, name, PCIe root, index, uuid) and NIC on the whole-GPU nodes n1–n3, plus which GPUs are in use. Built offline from `topology.yaml`, or live from the ResourceSlices and the allocated ResourceClaims (`inventory_live` in `topo.py`) |
| Candidate placement | One concrete choice: a set of free GPUs on one node, plus a NIC if the job needs one. `locality: required` allows only placements whose GPUs (and NIC) share one PCIe root; `preferred` allows any. GPUs on the same root are interchangeable, so only distinct shapes are listed |
| Quality, 0–1 | Bottleneck bandwidth of the placement from `scoring/cost_table.yaml` (same root 25, crossing roots 10), divided by the best. 1.0 means every GPU–GPU and GPU–NIC path stays inside one root |
| Free capacity | How many useful job shapes the free GPUs can still host: 2 or 4 GPUs on one root, 8 on one node, weighted 1 / 2 / 4. Higher means less fragmented |
| Fragmentation penalty, 0–1 | The share of the remaining free capacity that a placement destroys |

⚠️ The cost-table values are **placeholders**. Only their order matters here: same root beats crossing roots. Replace them with values measured on real GPUs (for example with NVIDIA `nvbandwidth`) before claiming any speedup.

---

## 3. The six algorithms (one file each, same interface: `rank(inventory, task, rng)`)

| File | Algorithm | How it picks |
|---|---|---|
| `scoring/plain_first_fit.py` | **Plain claim** (no generator) | A plain claim, "N GPUs (+ NIC)" with no topology constraint: any node, first devices in index order. This is the H1 baseline, matching S5x live |
| `scoring/dra_default.py` | **Default DRA + generator claim** | The generator's ladder (`root`, then `node`). The scheduler prefers nodes that can satisfy `root`, picks among them at random (S5x landed on n1, n2 or n3), then takes the first fitting root in device order |
| `scoring/random_fit.py` | Random | A uniformly random feasible placement (sanity baseline) |
| `scoring/topology_first.py` | Topology only | Highest quality; ties go to the first node |
| `scoring/best_fit.py` | Topology + best fit | Highest quality, then the fewest free GPUs left on the touched root(s): bin packing |
| `scoring/frag_aware.py` | **Fragmentation-aware** | `score = quality − λ·frag_penalty` (λ = 0.5), ties broken by best fit. Related idea: Fragmentation Gradient Descent (Weng et al., USENIX ATC'23) |

**Enforcement (`scoring/enforce.py`):** the claim becomes `firstAvailable: [pick1, pick2, pick3, root, node]`.
- Each `pickN` is pinned with CEL: `device.driver == "<node driver>" && device.attributes["<driver>"].uuid in [...]`.
- When the pick includes a NIC, a `matchAttribute: pcieRoot` constraint ties the NIC to that pick.
- If the picked GPUs get taken in the meantime, the claim falls through to the next pick, and finally to the generator's own ladder. The GPU count and other hard requirements never change.

---

## 4. Simulation (50 seeds × 60 jobs per load level)

**Setup** (`simulate.py`):
- n1–n3 from `topology.yaml`: 16 GPUs and 4 NICs.
- Jobs: size 1 / 2 / 4 / 8 GPUs with probability 35 / 35 / 20 / 10%; 50% of jobs of 4 GPUs or fewer need a NIC; 30% are strict (`required`).
- Duration 20–60 time units; Poisson arrivals with mean gap 7 (medium load) or 4 (high load).
- FIFO queue with backfill. Every arm sees the **same** job stream per seed.

**Metrics:**
- Wait: queueing time before the job starts.
- "On 1 root %": the share of multi-GPU jobs placed inside a single root.
- "GPU+NIC same root %": the share of NIC jobs whose GPUs and NIC sit on one root.
- Free capacity: the fragmentation measure above, averaged at arrival times.
- Strict violated: strict jobs placed without their topology guarantee.

### 4.1 Medium load: absolute values (mean ± standard deviation over 50 seeds)

| arm | mean wait | p95 wait | strict-job wait | multi-GPU on 1 root % | GPU+NIC same root % | free capacity | strict violated / run |
|---|---|---|---|---|---|---|---|
| plain_first_fit | 22.8 ± 13.8 | 156.6 ± 109.8 | 6.3 ± 5.1 | **26.6** ± 6.1 | 42.9 ± 8.1 | 2.29 ± 0.67 | **8.44** ± 2.79 |
| dra_default | 26.1 ± 13.8 | 165.6 ± 94.2 | 13.6 ± 11.4 | 64.3 ± 8.2 | 78.1 ± 7.8 | 2.26 ± 0.76 | 0 |
| random_fit | 23.8 ± 12.8 | 138.2 ± 90.6 | 13.1 ± 9.5 | 52.4 ± 8.7 | 57.1 ± 8.2 | 2.39 ± 0.84 | 0 |
| topology_first | 31.0 ± 14.9 | 228.3 ± 116.3 | 10.2 ± 6.4 | 62.8 ± 8.5 | 78.2 ± 8.5 | 2.30 ± 0.62 | 0 |
| best_fit | 23.7 ± 12.6 | 149.6 ± 86.8 | 10.8 ± 8.9 | 69.2 ± 7.4 | 78.9 ± 7.7 | 2.75 ± 0.92 | 0 |
| **frag_aware** | **22.7** ± 12.1 | 147.9 ± 93.0 | **10.4** ± 8.9 | **69.2** ± 7.2 | 78.8 ± 8.1 | **2.92** ± 1.02 | 0 |

### 4.2 Paired difference against `dra_default` (same seeds; mean ± 95% CI; * = CI excludes 0)

The standard deviations above are large because the workload differs from seed to seed. The fair comparison is paired: the same job stream under both arms.

| Medium load | Δ mean wait | Δ p95 wait | Δ strict-job wait | Δ on 1 root (pts) | Δ free capacity |
|---|---|---|---|---|---|
| plain_first_fit | −3.30 ± 1.90 * | −8.95 ± 28.21 | −7.23 ± 2.75 * | **−37.75 ± 3.10 *** | +0.02 ± 0.15 |
| random_fit | −2.35 ± 1.94 * | −27.34 ± 22.34 * | −0.49 ± 2.24 | −11.92 ± 2.49 * | +0.13 ± 0.16 |
| topology_first | **+4.91 ± 2.53 *** | **+62.71 ± 31.28 *** | −3.35 ± 2.79 * | −1.48 ± 2.29 | +0.04 ± 0.18 |
| best_fit | −2.48 ± 1.96 * | −15.98 ± 20.52 | −2.73 ± 2.54 * | +4.82 ± 1.98 * | +0.48 ± 0.17 * |
| **frag_aware** | **−3.45 ± 2.21 *** | −17.62 ± 22.21 | **−3.19 ± 2.47 *** | **+4.91 ± 1.51 *** | **+0.65 ± 0.20 *** |

| High load | Δ mean wait | Δ p95 wait | Δ strict-job wait | Δ on 1 root (pts) | Δ free capacity |
|---|---|---|---|---|---|
| plain_first_fit | −3.00 ± 1.71 * | −10.60 ± 9.25 * | −12.55 ± 3.81 * | **−35.46 ± 2.96 *** | −0.08 ± 0.08 * |
| random_fit | −0.84 ± 1.77 | −7.12 ± 12.66 | −2.81 ± 4.35 | −4.83 ± 3.79 * | +0.11 ± 0.10 * |
| topology_first | −1.24 ± 1.16 * | −4.14 ± 6.81 | −4.81 ± 3.65 * | −0.91 ± 2.41 | −0.16 ± 0.06 * |
| best_fit | −1.87 ± 1.26 * | −6.56 ± 7.47 | −7.13 ± 3.60 * | +6.71 ± 2.69 * | +0.17 ± 0.10 * |
| **frag_aware** | **−2.25 ± 1.46 *** | **−10.50 ± 8.02 *** | −5.46 ± 3.75 * | **+5.41 ± 2.85 *** | **+0.25 ± 0.13 *** |

### 4.3 λ sweep for `frag_aware` (high load)

| λ | mean wait | p95 wait | on 1 root % | free capacity |
|---|---|---|---|---|
| 0 (= best_fit) | 46.6 | 267.1 | 65.8 | 1.25 |
| 0.25 / 0.5 | 46.3 | 263.2 | 64.5 | 1.33 |
| 1.0 | 45.6 | 258.6 | 61.9 | 1.39 |
| 2.0 | 45.8 | 256.5 | 62.3 | 1.43 |

A larger λ keeps more capacity free but accepts slightly worse topology: a tunable trade-off.

### 4.4 What the simulation shows

1. **The claim generator matters most (H1).** Default DRA with the generator's claim places **+35 to +38 points** more multi-GPU jobs on one root than a plain claim, and breaks no strict jobs (the plain claim breaks about 9 per run). The price is waiting: about 3 time units on average, and 7–13 for strict jobs. That is the strictness trade-off.
2. **Fragmentation-aware scoring beats default DRA on every metric that matters** (medium load): −13% mean wait, −23% strict-job wait, +4.9 points co-location, +29% free capacity, all significant. The gains shrink at high load, where the queue dominates, but stay significant.
3. **Greedy topology alone is harmful.** `topology_first` *raises* p95 wait by about 63 time units at medium load, because it breaks up intact roots that later large or strict jobs need. That is the reason the fragmentation term exists.

---

## 5. Live demo on the real cluster (scenarios SC1–SC3)

**Setup:**
1. Hold 1 GPU on n2.
2. **job1:** 2 GPUs + NIC, `preferred`.
3. **probe:** 4 GPUs + NIC, `required`. Only n1 :00 can host it.

So job1 must *not* land on n1 :00 if the probe is to run.

| Scenario | job1's claim | Where job1 ran | Probe | Pick honoured? |
|---|---|---|---|---|
| SC1 default DRA | Generator ladder `[root, node]` | n1 :00 (`gpu-0`, `gpu-2`) | ❌ Pending | — |
| SC2 `frag_aware` | `[pick1, pick2, pick3, root, node]` | **n2 `gpu-1`, `gpu-2` = the scorer's pick1** | ✅ Running on n1 :00 | **YES** |
| SC3 `topology_first` | `[pick1, pick2, pick3, root, node]` | n1 :00 = its pick1 | ❌ Pending | YES |

Default DRA's node choice can vary (S5x landed on n1, n2 or n3 on an empty cluster), so SC1 was repeated 5 more times (see `repeats.log`):
- **SC1:** job1 went to n1 :00 and the probe stayed Pending in **6 of 6 runs**. In this state default DRA made the harmful choice every time.
- **F1u** (2 GPUs held on n1 :00, unpinned; repeated with it): default DRA chose the **intact n2 in 6 of 6 runs**.

So in these two states the stock scheduler was consistent, not random. These runs don't show why. The simulator's `dra_default` draws the node at random among equally good nodes, which is a simplification (see section 6).

**What the live demo proves:**
- The **stock scheduler honours an external scorer's pick exactly**: request `gpus/pick1` with the pinned uuids, in both SC2 and SC3.
- The pick decides whether the next strict job can run. frag_aware keeps the intact root free; default DRA and greedy topology may not.

---

## 6. Limitations (say these in the defence)

- **No speedups are claimed.** The mock GPUs do no work, so the metrics are placement quality, waiting and fragmentation. Runtime gains need real GPUs and a measured cost table.
- **The cost table is illustrative.** The results depend only on its order (same root > crossing roots).
- **The simulator models the scheduler's choices from verified lab behaviour** (first-fit in device order, preference by alternative, NICs shareable). It does not reimplement the full kube-scheduler. Its default-DRA node choice is random among equally good nodes, but live runs showed the real scheduler can be consistent in a given state (SC1 6/6 on n1, F1u 6/6 on n2) for reasons not yet determined. The live demo checks the key mechanism on the real scheduler.
- **Pinning can race:** if the picked GPUs are taken between scoring and scheduling, the claim falls back to the next pick or the ladder. Hard requirements still hold.
- **Single-root topology only.** NVLink and NUMA tiers need the driver patch (planned).

---

## 7. Reproduce (each step is also in `docs/01-manual-testing-guide.md`, part 9)

```bash
cd ~/dra-lab
python3 topo.py selftest                              # offline: predicts SC2 -> n2 + probe runs, SC3 -> n1 + probe Pending
python3 simulate.py                                   # ~10 s: 6 arms x 2 loads x 50 seeds + λ sweep -> results/scoring-<time>.md
python3 topo.py score tasks/demo-job1.yaml            # live ranking + the pinned claim it would submit
python3 topo.py test SC1 SC2 SC3                      # live demo (about 3 min) -> results/results-<time>.md
for i in 1 2 3 4 5; do python3 topo.py test SC1 F1u | grep -E 'INFO'; done   # default DRA's variation
```

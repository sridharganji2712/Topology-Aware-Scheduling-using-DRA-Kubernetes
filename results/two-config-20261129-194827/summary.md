# Two-configuration evaluation: stock-dra vs ours

Every number below is computed by `two_config_report.py` from this folder's raw data (`raw/per_seed.csv`, `raw/per_job.csv`) or, where marked *cited*, read from the named reference file.

## Setting

| item | value |
|---|---|
| configurations | **stock-dra** = policy A (fallback-immediately) + scorer dra_default; **ours** = policy C (queue-aware-completion) + scorer frag_aware |
| cluster | the 3 plain nodes of topology.yaml, 16 GPUs (mock: the example DRA driver's devices) |
| jobs per run | 60 |
| seeds | 0–49 (evaluation seeds, run once) |
| loads (mean inter-arrival gap) | medium 7, high 4, very-high 3 |
| performance model | on (runtime = base × factor(c, placement quality); c per class) |
| W_max | 120 |
| estimation noise | σ = 0, bias 1, c-scale 1 |
| reproduction | 198 shared numbers equal to results/evaluation-20261129-060003.json (see reproduction_check.md) |
| time unit | abstract simulation time units (job base runtimes in this run: 20.0–60.0) |

## Headline (primary metric: mean JCT; marks from the original pre-registered family)

- **medium**: mean JCT 83.1 → 77.9 (-6.3%, Δ -5.21 ± 1.77, p <0.001, Holm original: yes; ours better in 39/50 seeds); best tier +18.6 points.
- **high**: mean JCT 111.0 → 104.0 (-6.3%, Δ -7.04 ± 1.78, p <0.001, Holm original: yes; ours better in 42/50 seeds); best tier +16.6 points.
- **very-high**: mean JCT 126.2 → 120.5 (-4.5%, Δ -5.72 ± 2.16, p <0.001, Holm original: yes; ours better in 40/50 seeds); best tier +12.5 points.

## Absolute values per load

Mean over seeds (median; population std, as in the reference tables). JCT, wait, runtime, makespan in simulation time units.

### medium (mean gap 7)

| metric | stock-dra | ours |
|---|---|---|
| mean JCT | 83.1 (76.0; 20.4) | 77.9 (71.5; 18.6) |
| p95 JCT | 301.0 (317.2; 120.9) | 297.6 (297.6; 128.2) |
| mean wait | 38.0 (32.0; 19.3) | 34.7 (29.6; 17.5) |
| mean runtime | 45.1 (45.1; 2.4) | 43.1 (42.7; 2.0) |
| slowdown (JCT / base runtime) | 2.202 (2.065; 0.574) | 2.070 (1.929; 0.540) |
| runtime stretch (runtime / base runtime) | 1.136 (1.131; 0.032) | 1.089 (1.085; 0.026) |
| best tier % | 64.7 (65.2; 10.5) | 83.3 (84.3; 7.4) |
| fallbacks per run | 10.38 (10.00; 3.48) | 4.86 (5.00; 2.17) |
| multi-GPU jobs on one root % | 63.0 (64.3; 8.5) | 76.8 (77.1; 6.7) |
| GPU+NIC on one root % | 74.8 (77.3; 9.3) | 85.9 (86.2; 7.0) |
| stranded GPUs | 3.60 (3.55; 1.16) | 3.69 (3.86; 1.30) |
| GPU utilisation % | 68.1 (68.2; 6.7) | 65.8 (65.6; 6.4) |
| makespan | 733 (766; 111) | 727 (726; 115) |
| throughput (jobs / time unit) | 0.0846 (0.0792; 0.0135) | 0.0854 (0.0831; 0.0139) |

### high (mean gap 4)

| metric | stock-dra | ours |
|---|---|---|
| mean JCT | 111.0 (106.1; 25.1) | 104.0 (98.1; 23.4) |
| p95 JCT | 415.1 (421.1; 126.9) | 399.4 (405.4; 117.2) |
| mean wait | 65.7 (60.4; 24.0) | 60.3 (54.5; 22.2) |
| mean runtime | 45.4 (45.3; 2.2) | 43.7 (43.6; 2.2) |
| slowdown (JCT / base runtime) | 2.996 (2.807; 0.711) | 2.793 (2.651; 0.670) |
| runtime stretch (runtime / base runtime) | 1.144 (1.139; 0.030) | 1.104 (1.101; 0.027) |
| best tier % | 57.8 (57.1; 10.8) | 74.4 (74.1; 8.1) |
| fallbacks per run | 12.30 (12.00; 3.31) | 7.64 (7.00; 2.89) |
| multi-GPU jobs on one root % | 62.1 (62.7; 8.6) | 73.4 (74.7; 7.1) |
| GPU+NIC on one root % | 69.3 (71.2; 8.2) | 77.3 (78.0; 8.8) |
| stranded GPUs | 3.96 (4.01; 0.93) | 3.86 (4.00; 1.04) |
| GPU utilisation % | 68.9 (68.5; 4.8) | 68.5 (68.2; 5.3) |
| makespan | 726 (720; 124) | 706 (696; 122) |
| throughput (jobs / time unit) | 0.0854 (0.0838; 0.0141) | 0.0879 (0.0865; 0.0148) |

### very-high (mean gap 3)

| metric | stock-dra | ours |
|---|---|---|
| mean JCT | 126.2 (122.4; 26.1) | 120.5 (115.0; 24.9) |
| p95 JCT | 433.5 (442.4; 115.7) | 422.6 (428.1; 118.0) |
| mean wait | 80.6 (76.8; 25.0) | 76.3 (70.6; 23.8) |
| mean runtime | 45.6 (45.3; 2.1) | 44.1 (43.9; 2.1) |
| slowdown (JCT / base runtime) | 3.408 (3.297; 0.750) | 3.246 (3.093; 0.715) |
| runtime stretch (runtime / base runtime) | 1.149 (1.143; 0.031) | 1.113 (1.112; 0.027) |
| best tier % | 56.3 (57.4; 11.3) | 68.8 (68.8; 7.5) |
| fallbacks per run | 12.80 (12.00; 3.42) | 9.20 (9.00; 2.62) |
| multi-GPU jobs on one root % | 60.3 (61.5; 9.2) | 71.1 (70.1; 8.1) |
| GPU+NIC on one root % | 69.0 (71.4; 10.4) | 73.2 (72.7; 7.9) |
| stranded GPUs | 3.68 (3.83; 0.93) | 3.77 (3.82; 0.97) |
| GPU utilisation % | 71.1 (69.9; 4.9) | 70.0 (68.5; 5.4) |
| makespan | 708 (692; 121) | 698 (686; 120) |
| throughput (jobs / time unit) | 0.0876 (0.0873; 0.0147) | 0.0889 (0.0875; 0.0152) |

## Paired comparison (ours − stock-dra, same seeds)

Δ = mean of the per-seed differences ± 95% CI (1.96·sd/√n); Δ % = relative change of the means; p = paired two-sided z test (`simulate.p_value`); **Holm (a) original** = the final evaluation's marks, 5 configurations, pre-registered, primary (tested only for mean JCT, p95 JCT, best tier); **Holm (b) 2-config** = Holm across the three loads per metric, post hoc; k/n = seeds where ours is better (ties excluded).

### medium

| metric | better | Δ ± 95% CI | Δ % | p | Holm (a) original | Holm (b) 2-config, post hoc | ours better |
|---|---|---|---|---|---|---|---|
| mean JCT | lower | -5.21 ± 1.77 * | -6.3% | <0.001 | yes | yes | 39/50 |
| p95 JCT | lower | -3.45 ± 20.78 | -1.1% | 0.745 | no | no | 28/50 |
| mean wait | lower | -3.27 ± 1.68 * | -8.6% | <0.001 | not in family | yes | 34/50 |
| mean runtime | lower | -1.94 ± 0.33 * | -4.3% | <0.001 | not in family | yes | 49/50 |
| slowdown (JCT / base runtime) | lower | -0.1323 ± 0.0477 * | -6.0% | <0.001 | not in family | yes | 40/50 |
| runtime stretch (runtime / base runtime) | lower | -0.0463 ± 0.0083 * | -4.1% | <0.001 | not in family | yes | 49/50 |
| best tier % | higher | +18.61 ± 3.14 * | +28.8% | <0.001 | yes | yes | 47/50 |
| fallbacks per run | lower | -5.520 ± 1.011 * | -53.2% | <0.001 | not in family | yes | 47/50 |
| multi-GPU jobs on one root % | higher | +13.72 ± 2.56 * | +21.8% | <0.001 | not in family | yes | 47/50 |
| GPU+NIC on one root % | higher | +11.13 ± 2.53 * | +14.9% | <0.001 | not in family | yes | 41/50 |
| stranded GPUs | lower | +0.086 ± 0.301 | +2.4% | 0.576 | not in family | no | 22/50 |
| GPU utilisation % | higher | -2.29 ± 1.58 * | -3.4% | 0.004 | not in family | yes | 13/50 |
| makespan | lower | -5.9 ± 16.8 | -0.8% | 0.492 | not in family | no | 26/50 |
| throughput (jobs / time unit) | higher | +0.00081 ± 0.00205 | +1.0% | 0.440 | not in family | no | 26/50 |

### high

| metric | better | Δ ± 95% CI | Δ % | p | Holm (a) original | Holm (b) 2-config, post hoc | ours better |
|---|---|---|---|---|---|---|---|
| mean JCT | lower | -7.04 ± 1.78 * | -6.3% | <0.001 | yes | yes | 42/50 |
| p95 JCT | lower | -15.72 ± 14.37 * | -3.8% | 0.032 | no | no | 33/50 |
| mean wait | lower | -5.39 ± 1.69 * | -8.2% | <0.001 | not in family | yes | 38/50 |
| mean runtime | lower | -1.65 ± 0.32 * | -3.6% | <0.001 | not in family | yes | 45/50 |
| slowdown (JCT / base runtime) | lower | -0.2024 ± 0.0501 * | -6.8% | <0.001 | not in family | yes | 43/50 |
| runtime stretch (runtime / base runtime) | lower | -0.0398 ± 0.0082 * | -3.5% | <0.001 | not in family | yes | 45/50 |
| best tier % | higher | +16.60 ± 3.86 * | +28.7% | <0.001 | yes | yes | 43/50 |
| fallbacks per run | lower | -4.660 ± 1.075 * | -37.9% | <0.001 | not in family | yes | 43/50 |
| multi-GPU jobs on one root % | higher | +11.30 ± 2.53 * | +18.2% | <0.001 | not in family | yes | 43/50 |
| GPU+NIC on one root % | higher | +8.01 ± 3.16 * | +11.6% | <0.001 | not in family | yes | 35/50 |
| stranded GPUs | lower | -0.106 ± 0.213 | -2.7% | 0.330 | not in family | no | 27/50 |
| GPU utilisation % | higher | -0.40 ± 1.20 | -0.6% | 0.508 | not in family | no | 20/50 |
| makespan | lower | -19.4 ± 10.6 * | -2.7% | <0.001 | not in family | yes | 35/50 |
| throughput (jobs / time unit) | higher | +0.00245 ± 0.00152 * | +2.9% | 0.002 | not in family | yes | 35/50 |

### very-high

| metric | better | Δ ± 95% CI | Δ % | p | Holm (a) original | Holm (b) 2-config, post hoc | ours better |
|---|---|---|---|---|---|---|---|
| mean JCT | lower | -5.72 ± 2.16 * | -4.5% | <0.001 | yes | yes | 40/50 |
| p95 JCT | lower | -10.84 ± 8.37 * | -2.5% | 0.011 | yes | yes | 30/50 |
| mean wait | lower | -4.24 ± 1.91 * | -5.3% | <0.001 | not in family | yes | 37/50 |
| mean runtime | lower | -1.48 ± 0.33 * | -3.2% | <0.001 | not in family | yes | 46/50 |
| slowdown (JCT / base runtime) | lower | -0.1621 ± 0.0614 * | -4.8% | <0.001 | not in family | yes | 38/50 |
| runtime stretch (runtime / base runtime) | lower | -0.0362 ± 0.0089 * | -3.2% | <0.001 | not in family | yes | 45/50 |
| best tier % | higher | +12.52 ± 3.68 * | +22.2% | <0.001 | yes | yes | 40/50 |
| fallbacks per run | lower | -3.600 ± 1.042 * | -28.1% | <0.001 | not in family | yes | 40/50 |
| multi-GPU jobs on one root % | higher | +10.88 ± 2.92 * | +18.1% | <0.001 | not in family | yes | 40/50 |
| GPU+NIC on one root % | higher | +4.21 ± 2.97 * | +6.1% | 0.005 | not in family | yes | 25/50 |
| stranded GPUs | lower | +0.088 ± 0.137 | +2.4% | 0.209 | not in family | no | 20/50 |
| GPU utilisation % | higher | -1.12 ± 0.79 * | -1.6% | 0.005 | not in family | yes | 16/50 |
| makespan | lower | -9.9 ± 8.8 * | -1.4% | 0.027 | not in family | no | 29/50 |
| throughput (jobs / time unit) | higher | +0.00133 ± 0.00111 * | +1.5% | 0.019 | not in family | yes | 29/50 |

## Subgroups (post hoc)

Subgroups are defined from the job (its tier ladder and class), so they are the same jobs in both configurations of a seed. Mean JCT over seeds where the subgroup is non-empty; Δ = ours − stock-dra ± 95% CI.

| load | subgroup | share of jobs % | seeds | stock-dra | ours | Δ ± 95% CI | Δ % | p |
|---|---|---|---|---|---|---|---|---|
| medium | two_tier | 49.1 | 50 | 59.3 | 52.9 | -6.37 ± 2.37 * | -10.7% | <0.001 |
| medium | two_tier.training | 18.6 | 50 | 64.0 | 55.2 | -8.76 ± 2.89 * | -13.7% | <0.001 |
| medium | two_tier.io_heavy | 30.5 | 50 | 56.7 | 51.8 | -4.89 ± 2.93 * | -8.6% | 0.001 |
| medium | one_tier | 50.9 | 50 | 107.0 | 102.3 | -4.68 ± 3.47 * | -4.4% | 0.008 |
| high | two_tier | 49.1 | 50 | 79.2 | 73.1 | -6.13 ± 3.30 * | -7.7% | <0.001 |
| high | two_tier.training | 18.6 | 50 | 88.3 | 80.5 | -7.77 ± 4.50 * | -8.8% | <0.001 |
| high | two_tier.io_heavy | 30.5 | 50 | 74.2 | 69.0 | -5.13 ± 2.93 * | -6.9% | <0.001 |
| high | one_tier | 50.9 | 50 | 142.6 | 134.9 | -7.70 ± 2.96 * | -5.4% | <0.001 |
| very-high | two_tier | 49.1 | 50 | 96.4 | 91.4 | -5.03 ± 3.17 * | -5.2% | 0.002 |
| very-high | two_tier.training | 18.6 | 50 | 108.2 | 102.9 | -5.27 ± 4.42 * | -4.9% | 0.020 |
| very-high | two_tier.io_heavy | 30.5 | 50 | 89.7 | 84.7 | -5.07 ± 2.68 * | -5.6% | <0.001 |
| very-high | one_tier | 50.9 | 50 | 156.0 | 149.3 | -6.68 ± 2.85 * | -4.3% | <0.001 |

## Scheduling latency of the decision step

**Offline** (re-run in this folder; `evaluate.latency`, unchanged): policy decide → frag_aware ranking → claim built (enforce.scored_claim + tier trim) → JSON, on synthetic clusters of copies of the lab's plain nodes, ~60% of GPUs busy, FIFO queue of 4 jobs per copy; one process, wall clock. No Kubernetes API calls, no allocator. The stock-dra row runs policy A through the same controller step: stock Kubernetes has no such step (the scheduler's DRA allocator does first fit), so it shows the cost of the wait/fall-back rule, not of kube-scheduler.

| configuration | nodes | GPUs | samples | median ms | p95 ms | max ms |
|---|---|---|---|---|---|---|
| stock-dra (policy A) | 3 | 16 | 200 | 0.06 | 0.11 | 0.20 |
| ours (policy C) | 3 | 16 | 200 | 0.12 | 0.18 | 0.40 |
| stock-dra (policy A) | 12 | 64 | 200 | 0.12 | 0.22 | 0.33 |
| ours (policy C) | 12 | 64 | 200 | 0.88 | 2.33 | 4.05 |
| stock-dra (policy A) | 30 | 160 | 200 | 0.38 | 0.63 | 1.61 |
| ours (policy C) | 30 | 160 | 200 | 7.94 | 17.26 | 21.18 |
| stock-dra (policy A) | 99 | 528 | 200 | 1.27 | 1.97 | 3.42 |
| ours (policy C) | 99 | 528 | 200 | 76.85 | 176.17 | 262.35 |

**Live** (*cited*, not re-run: `results/latency-live-20261129-063312.json`; kind cluster, 10 placements each): decision step (decide + reasons + claim build) median 1.7 ms / p95 1.9 ms for ours, 1.5 / 1.9 ms for policy A. The Kubernetes calls around it (cluster snapshot 754 ms, claim create 161 ms, ungate 310 ms, gate removed → allocated 154 ms; medians, ours) add up to ≈1.4 s; one kubectl call through the lab's docker-exec transport costs 149 ms.

End-to-end (*cited*, `results/controller-20261128-140101.json`, scenarios L4/L5, immediate fall-back): pod created → scheduling gate removed in 2.6–4.1 s. This time is almost entirely outside the decision step (≈1.7 ms): Kubernetes API calls via the docker-exec kubectl transport (≈1.4 s per placement) plus waiting for the controller's next reconcile pass (resync every 5 s); the released-at timestamp has whole-second precision.

## Figures (`figures/`, PNG 300 dpi + SVG + CSV of the plotted data)

- `f1_mean_jct_by_load`: Mean job completion time per load (mean over seeds, 95% CI); label = relative change of ours vs stock-dra; * = paired CI excludes 0, † = Holm-significant in the original 5-configuration family.
- `f2_p95_jct_by_load`: 95th-percentile JCT per load (per-run p95, averaged over seeds; 95% CI); marks as F1.
- `f3_best_tier_pct_by_load`: Share of multi-tier jobs placed on their best tier (95% CI); label = paired difference in percentage points; marks as F1.
- `f4_jct_cdf_medium`: CDF of per-job JCT, medium load, all seeds pooled (job count in the legend).
- `f4_jct_cdf_high`: CDF of per-job JCT, high load, all seeds pooled.
- `f4_jct_cdf_very-high`: CDF of per-job JCT, very-high load, all seeds pooled.
- `f5_paired_delta_by_load`: Per-seed paired difference in mean JCT (ours − stock-dra); box = quartiles, dots = seeds, dashed line = no difference.
- `f6_wait_vs_runtime`: Mean wait + mean runtime = mean JCT, per configuration and load: where the gain comes from.
- `f7_latency_vs_nodes`: Offline decision-step latency vs cluster size (median, band to p95), log-log; policy A (stock-dra's wait/fall-back rule) vs policy C (ours), both with the frag_aware claim build.
- `f8_subgroups`: Post hoc: paired Δ mean JCT per job subgroup at high load (95% CI).
- `f9_colocation_by_load`: Multi-GPU jobs on one PCIe root (left) and NIC jobs with GPUs and NIC on one root (right), per load (95% CI); label = paired difference in points.

## Limitations

- Simulation with a performance model: runtime = base × factor(c, placement quality), with ASSUMED per-class sensitivities c (generic 0, io_heavy 0.3, training 0.4; `strictness/common.py` C_BY_CLASS) and an illustrative cost table (GPU-NIC across roots = 0.65 × same root; `scoring/cost_table.yaml`). The gains scale with these assumptions; they are not measured GPU speed-ups.
- Mock GPUs: the cluster is the example DRA driver's devices on kind; no real GPU workload was run.
- GPU utilisation: no significant gain at any load; it is significantly LOWER for ours at medium, very-high (medium -2.29 ± 1.58 points, very-high -1.12 ± 0.79 points). No utilisation gain is claimed.
- Throughput = jobs / (last completion − first arrival) = 60 / that window, so it mirrors the makespan and is not independent evidence. Utilisation uses the same window (the code's definition, unchanged from the final evaluation).
- "Slowdown" follows the code's definition (JCT / base runtime, as in earlier result files); the plan's runtime / base runtime is reported separately as "runtime stretch".
- "ours" combines two changes (policy C and the frag_aware scorer); this two-configuration comparison cannot split their contributions (the final evaluation's other arms address that).
- Subgroups and the two-configuration Holm family are post hoc; the original 5-configuration Holm marks are the primary ones.
- One small cluster (16 GPUs), 60 jobs per run, 50 seeds.

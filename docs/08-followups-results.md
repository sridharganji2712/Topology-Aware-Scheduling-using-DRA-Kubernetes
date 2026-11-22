# Follow-ups to the strategies results (plan 07: FU1–FU7)

*Topology-aware DRA scheduling lab (CS754 Major Project). Builds on `docs/06-strategies-results.md`. Branch `strategies`, 2026-11-22.*

**These verdicts replace those in 06 §0 and §7.** Every number below comes from `results/strictness-20261122-144220.md` / `.json` (full run, 50 seeds × 60 tasks, 412 s), unless stated otherwise.

---

## 0. Bottom line

| | Result |
|---|---|
| Items done | FU1–FU7. Commits `088327d` (FU1), `32b6c0b` (FU2), `026f32e` (FU3), `0045771` (FU4), `4282c09` (FU5), `0f0133b` (FU6), FU7 = the commit with this file |
| Tests | **134 passed** (`.venv/bin/python -m pytest -q`; was 101) |
| Reproducibility guard | ✅ Legacy report identical (E5), new engine == legacy per seed (100/100) |
| Rule 4 (existing arms unchanged) | ✅ All **148** old arm tables of E1–E4 equal `strictness-20261122-134924.json` exactly (report check); E1 also as a pytest |
| Sanity checks | ✅ All PASS, including the three FU2 checks on every subgroup table |
| **H2** | **Supported** (unchanged). FU4 adds: `explain.py` and `inventory.py` agree on 4,500 per-node verdicts |
| **H4, all jobs** | **Partly supported.** Holm-significant only at high load: **D −3.15 ± 1.66** (p = 0.0002), **D+ −2.87 ± 1.64** (p = 0.0006). F and F_r: not significant |
| **H4, the jobs a policy can affect** (post hoc) | **Partly supported.** Only **D+** is Holm-significant at the default c: −4.55 ± 2.44 (−7.9%) for two-tier jobs at medium load. With c × 1.5 at high load, D, D+ and F_r are Holm-significant for two-tier jobs |
| **H4b** (F robust to noise) | **Supported in the weak sense.** After Holm, no F or F_r cell is significantly worse in E2 or E3 (all jobs). F_r reduces F's overestimation penalty but does not make it significant. In the FU2 tables, F and F_r are Holm-significantly worse for two-tier jobs at c × 0.5, high load |

All JCT numbers assume the modelled performance (actual = base × ((1 − c) + c/q), c = 0.4 / 0.3 / 0 per class) and the cost table: same root 25, crossing roots 10, GPU–NIC across roots 16.25. GPU–GPU values are illustrative.

---

## 1. What changed

| Item | Files | Tests |
|---|---|---|
| FU1 | `docs/06-strategies-results.md`: three text fixes; no table number changed (checked by diffing every table row) | — |
| FU2 | `simulate.py`: `SUBGROUPS`, `subgroup_stats`, `sub_paired`, `sub_tables`, `subgroup_sanity`; subgroup tables for E1 and E3 | `tests/test_subgroups.py` (4), `tests/test_existing_arms.py` (1, rule 4) |
| FU3 | `simulate.py`: `p_value`, `holm`, `holm_family`; † marks and p-values (`p_vs_A`, `holm_vs_A` in the JSON) | `tests/test_holm.py` (4) |
| FU4 | — (no model change needed) | `tests/test_consistency.py` (3) |
| FU5 | `strictness/completion_q.py` (D+); `strictness/common.py`: optional `ahead` argument; simulator passes the queued jobs ahead | `tests/test_new_policies.py`: 9 D+ cases |
| FU6 | `strictness/skirental_rand.py` (F_r); `simulate.enrich` adds a per-job seeded `u` | `tests/test_new_policies.py`: 7 F_r cases |
| FU7 | `simulate.py`: `rule4_check` in the sanity table; new arms D+ and F_r in E1–E4; `results/strictness-20261122-144220.*`; this document | — |

Test count: 101 → 134 (+4 subgroups, +1 rule 4, +4 Holm, +3 consistency, +21 D+/F_r, counting parametrized cases).

---

## 2. Deviations from plan 07

| # | Plan | What was done | Why |
|---|---|---|---|
| 1 | "Read docs/05-strategies-and-pipeline.md" | That file is not in the repository. The plan text from the conversation was used | The plan was never saved under that name |
| 2 | FU2 tables in the FU2 commit | The FU2 commit has the code, tests and sanity checks. The full subgroup tables were produced in the FU7 run, so they include D+ and F_r (plan: "plus D+ and F_r if FU5/FU6 are done first") | One full run instead of two |
| 3 | Descriptive count "tier 1 busy on arrival" | Not reported | Optional ("may report") |
| 4 | Holm family | One family per metric per table. For the subgroup tables, one family per metric **and subgroup column**. The families include the new arms D+ and F_r, so E1 families have 10 members (the plan's example has 8) | One subgroup column = one comparison set. Larger families are more conservative; no headline mark depends on it (E1 high: D p = 0.0002, C(0.01) 0.0003, C(0.02) 0.0034 all pass the 10-member Holm thresholds) |
| 5 | Holm on "Δ mean JCT and Δ tier-1 %, and the FU2 tables" | In the FU2 tables Holm is applied to all three metrics (JCT, slowdown, wait) | Same cost; avoids an unmarked metric |
| 6 | One commit per item | FU3 was **amended** once. My first FU3 test expected p = 0.05 exactly at z = 1.96; the true value is 0.0499958 (1.96 is a rounded quantile). The commit had gone through because my helper script piped pytest into `tail` and lost its exit code. The expectation was corrected to `erfc(1.96/√2)` (the same threshold as the CI's `*`; nothing loosened) and the scripts now use `pipefail` | Keep FU3 one commit; the code itself did not change |
| 7 | D+ interface | `guarded()` passes `ahead` (the queued jobs before this one, FIFO) only to policies that set `wants_ahead`; existing policies and `completion.py` are byte-identical | Rule 4 |
| 8 | D+ replay | A job ahead takes its first feasible tier as soon as one fits, as the plan says, even if its own policy would choose to wait | As specified; a known simplification |
| 9 | F_r's u | Drawn in `simulate.enrich` from its own stream `random.Random("skirental-u-<seed>")`; the estimate-noise stream is untouched | Same draw in every arm of a seed; existing arms unchanged (rule 4 passes) |
| 10 | Rule-4 test on E1 | Done as a pytest (~30 s). The report additionally compares all 148 old arm tables in E1–E4 | Stronger check at no extra run cost |
| 11 | FU2 E3 tables | The full E3 subgroup tables are in the strictness report. This document shows the two-tier Δ JCT row per setting | Length |

---

## 3. FU4: consistency of the two device models

| Check | Result |
|---|---|
| Same GPUs and NICs with the same pcieRoot on n1–n3 (empty cluster) | ✅ identical |
| Random states (seed 20261122): holds of 0–8 GPUs per node × 3 random claims (1/2/4/5/8 GPUs, NIC or not, required or preferred) | **500 states, 1,500 claims, 4,500 per-node verdicts, 0 disagreements** |
| Coverage | Every (locality × NIC) combination seen both feasible and infeasible (now asserted in the test) |

No model needed fixing.

---

## 4. FU2: JCT for the jobs a policy can affect (post-hoc secondary analysis)

**Subgroups** are defined from the job, so they are the same jobs in every arm:

| Subgroup | Definition |
|---|---|
| `two_tier` | Ladder [root, node] |
| `two_tier.training` | `two_tier`, multi-GPU without a NIC (c 0.4) |
| `two_tier.io_heavy` | `two_tier`, with a NIC (c 0.3) |
| `one_tier` | Everything else: 1-GPU jobs without a NIC, 8-GPU jobs, required jobs |

**Shares** (mean over seeds; same in E1 and E3): two_tier **49.1%** (training 18.6, io_heavy 30.5), one_tier **50.9%**.

All three FU2 sanity checks pass on every table (E1 both loads, E3 all c scales × both loads):
- the shares add up;
- the all-job Δ JCT equals the share-weighted subgroup Δ per seed (max difference 4.2e-14);
- at c = 0, D and F have Δ = 0 exactly in every subgroup.

`*` = uncorrected 95% CI excludes 0; `†` = significant after Holm (α = 0.05) within the column.

### 4.1 E1, medium load: Δ JCT vs A per subgroup

| Arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(5) | +1.46 ± 2.38 | +1.65 ± 3.66 | +1.17 ± 1.73 | −1.05 ± 2.48 |
| B(10) | −0.22 ± 2.33 | −1.59 ± 3.37 | +0.41 ± 2.16 | −0.09 ± 3.66 |
| B(20) | −0.62 ± 2.73 | −2.70 ± 3.52 | +0.60 ± 2.63 | +3.08 ± 4.98 |
| C(0.005) | +3.43 ± 3.16 * | +0.50 ± 3.80 | +5.16 ± 3.21 * † | −0.13 ± 4.65 |
| C(0.01) | +1.95 ± 2.91 | −0.92 ± 3.97 | +3.68 ± 2.81 * | −1.24 ± 4.85 |
| C(0.02) | +1.36 ± 2.96 | +0.37 ± 3.60 | +1.83 ± 2.99 | −1.27 ± 4.98 |
| D | −2.65 ± 3.10 | −3.84 ± 4.08 | −2.16 ± 2.86 | +0.47 ± 4.04 |
| F | −2.58 ± 2.72 | −4.16 ± 3.52 * | −2.02 ± 2.84 | +2.44 ± 4.59 |
| **D+** | **−4.55 ± 2.44 * †** | **−6.67 ± 3.45 * †** | **−3.51 ± 2.42 * †** | +2.49 ± 3.69 |
| F_r | −2.26 ± 2.58 | −3.54 ± 3.59 | −1.91 ± 2.59 | +0.61 ± 4.03 |

A's absolute two_tier JCT is 57.45 (training 61.90, io_heavy 55.30); one_tier 99.84.

### 4.2 E1, high load: Δ JCT vs A per subgroup

| Arm vs A | two_tier | two_tier.training | two_tier.io_heavy | one_tier |
|---|---|---|---|---|
| B(5) | −0.11 ± 1.36 | −0.93 ± 2.10 | +0.47 ± 1.21 | +0.06 ± 2.00 |
| B(10) | −0.10 ± 1.26 | −1.18 ± 2.18 | +0.71 ± 1.09 | −0.84 ± 1.90 |
| B(20) | +1.24 ± 1.98 | −0.59 ± 3.43 | +2.56 ± 1.69 * † | −1.47 ± 2.10 |
| C(0.005) | +2.79 ± 2.77 * | −3.90 ± 4.69 | +7.27 ± 2.34 * † | −3.92 ± 2.29 * † |
| C(0.01) | −1.15 ± 2.92 | −8.28 ± 3.80 * † | +3.50 ± 3.08 * | −4.54 ± 2.22 * † |
| C(0.02) | −0.69 ± 2.80 | −5.80 ± 3.69 * † | +2.46 ± 2.78 | −3.65 ± 2.28 * † |
| D | −3.32 ± 3.33 | −3.74 ± 4.63 | −2.84 ± 2.82 * | −2.58 ± 2.19 * |
| F | −0.51 ± 1.51 | −1.56 ± 2.66 | +0.26 ± 1.25 | −1.13 ± 2.05 |
| D+ | −3.33 ± 3.10 * | −3.90 ± 4.21 | −2.92 ± 2.69 * | −2.09 ± 2.24 |
| F_r | −0.19 ± 1.35 | −0.75 ± 2.18 | +0.10 ± 1.17 | −0.81 ± 2.41 |

A's absolute two_tier JCT is 76.44 (training 84.40, io_heavy 71.93); one_tier 136.99.

The full tables with slowdown and wait are in the report. Highlights:
- **Medium load:** D+ is also Holm-significant on two-tier slowdown, −0.11 ± 0.06. C(0.005) and C(0.01) make two-tier jobs wait Holm-significantly longer (+6.82, +4.23).
- **High load:** C's waits for io_heavy jobs are Holm-significantly longer (+4.07 to +10.54).

### 4.3 E3: two-tier Δ JCT vs A per communication scale

| c × | Load | B(10) | C(0.01) | D | D+ | F | F_r |
|---|---|---|---|---|---|---|---|
| 0 | medium | +1.69 ± 1.27 * † | +5.05 ± 1.62 * † | 0.00 | 0.00 | 0.00 | 0.00 |
| 0 | high | +2.08 ± 0.94 * † | +7.69 ± 1.42 * † | 0.00 | 0.00 | 0.00 | 0.00 |
| 0.5 | medium | +0.24 ± 1.39 | +1.77 ± 2.33 | −1.48 ± 1.53 | −1.49 ± 1.46 * | +0.52 ± 1.59 | +0.58 ± 1.03 |
| 0.5 | high | +1.89 ± 0.86 * † | +5.17 ± 1.62 * † | +0.05 ± 0.98 | −0.20 ± 0.89 | **+1.60 ± 0.96 * †** | **+1.28 ± 0.98 * †** |
| 1 | medium | −0.22 ± 2.33 | +1.95 ± 2.91 | −2.65 ± 3.10 | −4.55 ± 2.44 * † | −2.58 ± 2.72 | −2.26 ± 2.58 |
| 1 | high | −0.10 ± 1.26 | −1.15 ± 2.92 | −3.32 ± 3.33 | −3.33 ± 3.10 * | −0.51 ± 1.51 | −0.19 ± 1.35 |
| 1.5 | medium | −0.11 ± 3.21 | +0.92 ± 2.78 | −2.40 ± 2.99 | −4.26 ± 3.12 * † | −0.16 ± 3.67 | −2.05 ± 3.46 |
| 1.5 | high | −1.63 ± 1.77 | −4.40 ± 3.68 * | **−5.07 ± 2.99 * †** | **−6.61 ± 4.07 * †** | −3.52 ± 3.10 * | **−4.01 ± 2.05 * †** |

### 4.4 What the subgroup analysis shows

1. **The hypothesis as worded** ("for communication-heavy jobs"): at the default c, only **D+** lowers two-tier JCT significantly after Holm. At medium load: −4.55 ± 2.44 (−7.9%, p = 0.0003); training −6.67 (p = 0.0002), io_heavy −3.51 (p = 0.005). D and F move the same way at medium load (−2.65, −2.58) but are not significant (p = 0.09, 0.06).
2. **At high load, part of the all-job gain is not on the two-tier jobs.**
   - D's two-tier Δ is −3.32 (p = 0.050, not significant); its one-tier Δ is −2.58 (p = 0.021, not Holm-significant).
   - C's all-job gain comes from training and one-tier jobs (Holm-significant), while C makes io_heavy jobs significantly slower.
   - So when a 2-tier job waits, it frees capacity that one-tier jobs backfill. The plan expected one-tier jobs to be slightly *hurt*; at high load they are helped.
3. **F and F_r can hurt the jobs they target.** At c × 0.5, high load, they make two-tier jobs Holm-significantly slower (+1.60, +1.28): their break-even waits are not repaid when communication matters little.
4. **At c × 1.5, high load,** D, D+ and F_r help two-tier jobs Holm-significantly (−5.07, −6.61, −4.01).

---

## 5. D+ and F_r against D and F (all jobs)

### 5.1 E1 (σ = 0, bias = 1)

| Load | Arm | Mean JCT | Tier-1 % | Fallbacks | Timer wake-ups | Δ mean JCT vs A | p | Δ tier-1 % vs A |
|---|---|---|---|---|---|---|---|---|
| medium | A | 78.57 | 71.7 | 8.30 | 0 | — | — | — |
| medium | D | 77.86 | 84.8 | 4.40 | 66.6 | −0.71 ± 1.33 | 0.30 | +13.07 ± 2.20 * † |
| medium | **D+** | 77.87 | 83.3 | 4.86 | **24.8** | −0.70 ± 1.26 | 0.28 | +11.56 ± 2.42 * † |
| medium | F | 78.91 | 82.8 | 5.06 | 9.8 | +0.34 ± 1.72 | 0.70 | +11.02 ± 2.58 * † |
| medium | **F_r** | 78.10 | 79.2 | 6.16 | 11.8 | −0.48 ± 1.43 | 0.51 | +7.44 ± 2.81 * † |
| high | A | 106.86 | 61.2 | 11.42 | 0 | — | — | — |
| high | D | 103.71 | 77.6 | 6.60 | 144.6 | **−3.15 ± 1.66 * †** | 0.0002 | +16.43 ± 3.17 * † |
| high | **D+** | 103.99 | 74.4 | 7.64 | **42.1** | **−2.87 ± 1.64 * †** | 0.0006 | +13.17 ± 3.05 * † |
| high | F | 106.03 | 70.5 | 8.68 | 18.1 | −0.83 ± 1.55 | 0.30 | +9.28 ± 2.63 * † |
| high | **F_r** | 106.41 | 67.5 | 9.52 | 19.9 | −0.46 ± 1.64 | 0.59 | +6.32 ± 2.40 * † |

Other arms after Holm:
- At high load, C(0.01) −3.00 ± 1.64 † and C(0.02) −2.32 ± 1.55 † are significant; B(5/10/20), C(0.005), F and F_r are not.
- At medium load no arm's Δ mean JCT is Holm-significant.
- Every arm's Δ tier-1 % is Holm-significant in both loads.

### 5.2 E2: noise sweep, high load (Δ mean JCT vs A; A = 106.86; Holm family = B(10), D, F, D+, F_r)

| σ, bias | D | D+ | F | F_r |
|---|---|---|---|---|
| 0, 1 | −3.15 ± 1.66 * † | −2.87 ± 1.64 * † | −0.83 ± 1.55 | −0.46 ± 1.64 |
| 0, 2 | −1.76 ± 1.29 * † | −1.52 ± 1.30 * | −1.33 ± 2.26 | −2.50 ± 1.80 * † |
| 0, 5 | −0.57 ± 0.78 | −0.38 ± 0.57 | −0.94 ± 2.13 | −1.15 ± 1.95 |
| 0.5, 1 | −1.90 ± 1.37 * † | −1.57 ± 1.25 * † | −2.05 ± 1.54 * † | −0.46 ± 1.70 |
| 0.5, 2 | −2.68 ± 1.35 * † | −1.78 ± 1.16 * † | −1.39 ± 2.04 | −2.32 ± 1.92 * |
| 0.5, 5 | −1.26 ± 1.04 * | −0.46 ± 1.09 | −1.78 ± 1.92 | −1.44 ± 1.91 |
| 1, 1 | −2.06 ± 1.53 * † | −2.50 ± 1.42 * † | −2.61 ± 1.86 * † | −1.68 ± 1.54 * |
| 1, 2 | −2.93 ± 1.49 * † | −1.71 ± 1.46 * | −1.96 ± 1.87 * | −2.31 ± 1.76 * † |
| 1, 5 | −1.98 ± 1.54 * | −1.61 ± 1.42 * | −1.10 ± 1.92 | −1.88 ± 1.92 |

| Arm | Holm-significant | Uncorrected `*` |
|---|---|---|
| D | 6 of 9 | 8 of 9 |
| D+ | 4 of 9 | 7 of 9 |
| F | 2 of 9 | 3 of 9 |
| F_r | 2 of 9 | 5 of 9 |

**Medium load:** no cell is Holm-significant for any arm. The worst F cell is +1.73 ± 1.70 at σ 0.5, bias 5 (uncorrected `*` only); F_r's worst is +1.33 ± 1.61 (σ 0, bias 5, n.s.).

**Overestimation (bias 5), tier-1 %:**

| Load | F | F_r | D | D+ |
|---|---|---|---|---|
| medium | 92.7 | 88.5 | 73.1 | 72.9 |
| high | 86.1 | 78.6 | 63.4 | 64.0 |

F_r waits less than F, as designed. The medium-load JCT penalty shrinks (+1.64 → +1.33), but neither is significant.

### 5.3 E3: all jobs (Δ mean JCT vs A)

| c × | Load | D | D+ | F | F_r |
|---|---|---|---|---|---|
| 0 | both | 0.00 (exact) | 0.00 | 0.00 | 0.00 |
| 0.5 | medium | +0.63 ± 1.16 | +0.75 ± 1.11 | +1.67 ± 1.29 * | +0.73 ± 0.84 |
| 0.5 | high | −0.73 ± 0.93 | −0.11 ± 0.73 | +0.41 ± 0.90 | +0.27 ± 1.02 |
| 1.5 | medium | −1.07 ± 1.68 | −1.76 ± 1.42 * | −0.19 ± 1.49 | −1.68 ± 1.51 * |
| 1.5 | high | −6.68 ± 2.19 * † | −6.59 ± 2.27 * † | −5.30 ± 2.60 * † | −4.41 ± 2.16 * † |

At c = 0, B(10) and C(0.01) are Holm-significantly worse in both loads: medium +1.78 †, +3.71 †; high +1.13 †, +4.63 †.

### 5.4 E4 (W_max)

Unchanged picture:
- D and D+ are Holm-significant at high load for W_max 60 / 120 / 240: D −3.24 / −3.15 / −3.29; D+ −2.57 / −2.87 / −2.74.
- F and F_r are unaffected by W_max (their thresholds stay below 60).

### 5.5 Reading

- **D+ vs D.** For all jobs, D+ equals D: medium −0.70 vs −0.71; high −2.87 vs −3.15, both Holm-significant. For the two-tier jobs at medium load, D+ is clearly better (−4.55 † vs −2.65 n.s.). It also needs about a third of D's timer wake-ups (24.8 vs 66.6 medium, 42.1 vs 144.6 high), because its E[wait] is not falsely short. Under noise at high load it is a little weaker than D (4 vs 6 Holm-significant cells).
- **F_r vs F.** F_r reduces F's overestimation behaviour (lower tier-1 %, smaller penalty at bias 5) and has no Holm-significantly worse all-job cell. It does not beat immediate fallback at the default c (−0.48 medium, −0.46 high, n.s.). Its Holm-significant gains appear only in some noisy high-load cells and at c × 1.5.

---

## 6. Updated verdicts (Holm-corrected marks)

| Hypothesis | Verdict | Numbers (all JCT figures assume the modelled c and cost table) |
|---|---|---|
| **H2:** a feasibility check gives specific reasons where the scheduler does not | **Supported** | Unchanged from 06: 15/15 Pending claims explained (scheduler specific in 1/15); positive control 63/63, negative 15/15. FU4: 4,500 per-node verdicts agree with `inventory.py` |
| **H4:** a wait-aware policy lowers mean JCT vs immediate fallback (A), all jobs | **Partly supported** | Holm-significant only at high load: **D −3.15 ± 1.66** (−2.9%, p = 0.0002), **D+ −2.87 ± 1.64** (p = 0.0006), C(0.01) −3.00, C(0.02) −2.32. Medium load: no arm. F and F_r: never at the default c. With c × 1.5 at high load, every wait-aware arm is Holm-significant (D −6.68, D+ −6.59, F −5.30, F_r −4.41) |
| **H4 as worded:** for the communication-heavy jobs a policy can affect (two-tier, 49% of jobs; post hoc) | **Partly supported** | Holm-significant at the default c only for **D+ at medium load: −4.55 ± 2.44** (−7.9%, p = 0.0003; training −6.67, io_heavy −3.51). D: −2.65 (medium, p = 0.09), −3.32 (high, p = 0.050), not significant. At c × 1.5, high load: D −5.07 †, D+ −6.61 †, F_r −4.01 † |
| **H4b:** F stays robust when runtime estimates are noisy | **Supported in the weak sense** | After Holm, no F or F_r all-job cell in E2/E3 is significantly worse (the two `*` cells of 06, +1.73 and +1.67, do not survive). F is Holm-significantly better in 2/9 high-load noise cells, F_r in 2/9. Caveat: for two-tier jobs at c × 0.5, high load, F (+1.60) and F_r (+1.28) are Holm-significantly worse |

**Framing check (agreed framing applied; where the numbers extend it, that is said):**
- **D is the headline policy.**
  - Its information (running pods' start times and runtime annotations) is available to a live controller, and its wake-ups are cheap re-scorings.
  - D's contrast with C holds after Holm: at c = 0, D is exactly neutral while C(0.01) is significantly worse (+3.71 †, +4.63 †); at high load, D gains as much as the best C (−3.15 † vs −3.00 †).
  - *Extension from the new numbers:* the queue-aware **D+** keeps D's all-job result with a third of the wake-ups, and is the only policy with a Holm-significant gain for the two-tier jobs at the default c. D+ is the better version of the headline policy for the jobs the hypothesis is about.
- **F and F_r are the low-information variants** (own estimate only, worst-case bound: F 2-competitive, F_r e/(e − 1) in expectation). The Holm-corrected numbers do **not** show them beating immediate fallback at the default c, and they can hurt two-tier jobs when c is small.
- **Every JCT claim depends on the assumed c and cost table.** Effects are 3–8% here and grow with c (E3). A measured c decides whether a real workload is in the regime where waiting pays.

---

## 7. What changed in the conclusions vs 06

1. **The multiple-comparison correction removes the "significantly worse" F cells.** Both of 06's F penalties (+1.73 at E2 medium σ 0.5 bias 5, +1.67 at E3 medium c × 0.5) are uncorrected-only. H4b is now stated after Holm.
2. **D's high-load gain survives Holm** (p = 0.0002), but in E2 it is Holm-significant in 6 of 9 noise settings, not "8 of 9" (8/9 was the uncorrected count).
3. **H4 as worded is now tested** (FU2). For the two-tier jobs at the default c, only D+ shows a Holm-significant gain. Part of D's and C's high-load all-job gain comes from **one-tier** jobs, through backfill.
4. **C's high-load gain is uneven:** it speeds up training and one-tier jobs but slows down io_heavy jobs (Holm-significant both ways).
5. **New arm D+** (queue-aware D) gives the same all-job gain as D with a third of the timer wake-ups, and a Holm-significant two-tier gain at medium load. **New arm F_r** reduces F's overestimation behaviour but does not change F's verdict.
6. **F and F_r can hurt the targeted jobs** at low c (c × 0.5, high load), a cost the all-job means in 06 hid.
7. **FU4** confirms the two device models agree (0 / 4,500 disagreements), so the explain results and the scorer/simulator results describe the same cluster.

---

## 8. Reproduce

Run inside WSL, in `~/dra-lab`.

```bash
.venv/bin/python -m pytest -q                       # 134 tests (~45 s; includes the rule-4 E1 re-run and the guard)
python3 simulate.py --experiment all                # ~7 min on 8 CPUs -> results/strictness-<time>.md / .json
                                                    # (E1-E4 with D+ and F_r, FU2 subgroup tables for E1/E3,
                                                    #  Holm marks and p-values, rule-4 and E5 checks)
python3 simulate.py --perf-model off --policy immediate --outdir /tmp/guard    # legacy guard
diff <(sed 3d /tmp/guard/scoring-*.md) <(sed 3d results/scoring-20261104-151349.md) && echo IDENTICAL
python3 simulate.py --perf-model on --policy completion_q      # D+ vs A alone
python3 simulate.py --perf-model on --policy skirental_rand --sigma 0.5 --bias 5
```

The tables in §4–§5 were extracted from `results/strictness-20261122-144220.json` (keys `agg`, `paired_vs_A`, `p_vs_A`, `holm_vs_A`, `subgroups`); every cell is also in the `.md` report.

---

## 9. Next

Phase 5, the live controller (plan 05 §6), remains the next step, unchanged:
1. Recreate the cluster.
2. `topo.py test` → 52/52.
3. SC1–SC3.
4. Gate-and-release.
5. One scenario per policy, now including D+.

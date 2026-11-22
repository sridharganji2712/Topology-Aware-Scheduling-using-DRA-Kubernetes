# 07 — Follow-ups to the strategies results

*Plan text as given by the user on 2026-11-22 (pasted into the Claude Code session). Saved to the repository in step P0 of plan 09; tables were re-flowed into markdown from the pasted tab-separated text, the content is unchanged.*

For Claude Code, working in `~/dra-lab` on the branch `strategies`. Read `docs/05-strategies-and-pipeline.md` and `docs/06-strategies-results.md` first.

| | |
|---|---|
| Date | 2026-11-22 |
| Builds on | 06-strategies-results.md (Phases 0–4 done, 101 tests, results/strictness-20261122-134924.md) |
| Scope | Offline only: text fixes, one missing analysis, statistics, one consistency test, two optional new policies |
| Not in scope | Phase 5 (live controller). It stays next, after this document |

## 0. Rules (same as plan 05)

- Stay on `strategies`. One commit per item (FU1 … FU7), with the item ID in the message.
- Never overwrite files in `results/`. New runs write new timestamped files.
- Reproducibility guard after every `simulate.py` change: `--perf-model off --policy immediate` must still reproduce `scoring-20261104-151349.md` exactly, and `tests/test_regression.py` must pass.
- Existing arms must not change. After FU5/FU6, re-running E1 for A, B, C, D, F must give the same numbers as `strictness-20261122-134924.json`. Add this as a test.
- Stop at the first failure; don't loosen a test to make it pass.
- Record every deviation from this document, with the reason, in the results doc (FU7).

## FU1. Text fixes in docs/06-strategies-results.md

| Where | Change |
|---|---|
| §0, H4 evidence, "Tier 1" bullet | "+9 to +25 points" → "+3 to +25 points" (B(5) at medium load is +2.77) |
| §7, H4b row | "One setting is significantly worse" → two: E2 medium σ 0.5 bias 5 (+1.73 ± 1.70) and E3 medium c × 0.5 (+1.67 ± 1.29) |
| §7, "What this means for the thesis" | Replace "F is the deployable choice" with the framing in FU7 |

Do not change any number in the tables.

## FU2. JCT for the jobs the policy can affect (the main missing analysis)

Problem. H4 is stated "for communication-heavy jobs", but every JCT in 06 is a mean over all jobs. By deviation 12, 1-GPU jobs without a NIC and 8-GPU jobs have a single tier, so no policy can change their placement. The hypothesis as worded is therefore untested.

Label all of this as a post-hoc secondary analysis in the report.

Subgroups. Define them from the job, not from what happened to it, so they are identical in every arm (the same job stream per seed):

| Subgroup | Definition |
|---|---|
| two_tier | Every job whose ladder has 2 tiers (preferred, multi-GPU or NIC, not 8-GPU) |
| two_tier.training | two_tier and class training (c 0.4) |
| two_tier.io_heavy | two_tier and class io_heavy (c 0.3) |
| one_tier | Every other job (control: the policies should not help it, and may hurt it slightly through waiting jobs holding back the queue) |

Per subgroup, report:

- Share of all jobs in the subgroup (mean over seeds)
- Mean JCT, mean slowdown, mean wait (absolute, per arm)
- Paired Δ vs A with 95% CI, as in 06: per seed, the subgroup mean in the arm minus the subgroup mean in A

Do not define a subgroup by "tier 1 was busy on arrival": that state differs between arms, so the pairing would break. You may report it per arm as a descriptive count only.

Run for: E1 (both loads) and E3 (both loads, all c scales). Arms: all existing arms plus D+ and F_r if FU5/FU6 are done first.

Sanity checks:

- The subgroup shares add up to 100%.
- At c = 0, Δ for D and F is exactly 0 in every subgroup.
- The all-job Δ equals the share-weighted combination of the subgroup Δs (check per seed, to rounding).

## FU3. Multiple-comparison correction

Problem. E1 alone has 8 arms × 2 loads × several metrics. Some "significant" cells are expected by chance.

Method:

- p-value per cell with the same normal approximation as the CIs: z = mean / (sd / √n), two-sided p = 2·(1 − Φ(|z|)), n = 50 seeds.
- Holm–Bonferroni at α = 0.05.
- A family = all arm-vs-A comparisons of one metric in one table (one experiment × one load × one setting row). Example: Δ mean JCT for B(5), B(10), B(20), C(0.005), C(0.01), C(0.02), D, F at E1 high load is one family of 8.
- Apply this to Δ mean JCT and Δ tier-1 % in E1, E2, E3, E4, and to the FU2 tables.

Output: keep the existing * (uncorrected), and add † where the Holm-corrected test is significant. Add the p-values to the .json.

Unit test: a hand-made family of p-values with a known Holm result.

## FU4. Consistency test between explain.py and scoring/inventory.py

Problem. Deviation 3: the two device models can drift apart.

Test (`tests/test_consistency.py`):

- Generate, from a seeded RNG, at least 500 random states of the plain nodes n1–n3: random holds of 0–8 GPUs per node, plus random claims of 1/2/4/5/8 GPUs, with or without a NIC, required or preferred.
- For each state and claim, the feasibility verdict per node must match between explain.py and inventory.py's candidate enumeration.
- Also check that both models list the same devices with the same pcieRoot for n1–n3 on the empty cluster.

If they disagree, don't patch the test. Find which model is wrong against topology.yaml and the live results, fix it, and record it as a deviation.

## FU5 (optional, recommended). D+: queue-aware E[wait]

Problem. Deviation 14: D's E[wait] ignores the queued jobs ahead of this one, so it is optimistic.

Change: a new arm D+ (`strictness/completion_q.py`, `--policy completion_q`). It is D with a different E[wait]:

- Replay events in time order on a copy of the inventory: releases of running jobs (by estimated end), and, in FIFO order, the queued jobs ahead of this one.
- A queued job ahead takes the frag_aware placement of its first feasible tier as soon as one fits, and holds it for its estimated runtime × its factor.
- E[wait_k] is the first replayed time at which tier k fits this job. Cap at W_max as in D.
- Keep D unchanged as its own arm.

Unit tests:

- With no queued jobs ahead, D+ gives exactly the same E[wait] as D.
- With a queued job ahead that needs the same root, D+'s E[wait] is larger than D's.

## FU6 (optional, recommended). F_r: randomized ski-rental

Problem. F waits too long when runtimes are overestimated (E2, bias 5), and its deterministic threshold is only 2-competitive.

Change: a new arm F_r (`strictness/skirental_rand.py`, `--policy skirental_rand`):

- Let B = est × (factor_2 − factor_1), the same threshold as F.
- Per job, draw u ~ U(0, 1) from a per-job seeded RNG (same draw in every run of that seed), and fall back once waited ≥ x where x = B · ln(1 + (e − 1)·u).
- This is the standard randomized ski-rental rule (density ∝ e^{x/B} on [0, B]). It is e/(e − 1) ≈ 1.58-competitive in expectation, and its mean threshold is B/(e − 1) ≈ 0.58·B.
- Same guards as every policy (required → tier 1 only; W_max).

Unit tests:

- x always lies in [0, B].
- Over 100 000 draws, the mean of x / B is 1/(e − 1) ≈ 0.582 within ±0.005.
- B = 0 → falls back immediately.

## FU7. Re-run, update the verdicts, write the results

Runs (new report files; old ones untouched):

- E1, E2, E3, E4 with all arms: A, B(5/10/20), C(0.005/0.01/0.02), D, F, plus D+ and F_r if built.
- FU2 subgroup tables for E1 and E3.
- FU3 Holm marks on every table listed there.
- E5 regression, plus the rule-4 check (existing arms unchanged).

New doc: `docs/08-followups-results.md`, with:

- What changed (files, tests, total test count passed).
- Deviations from this document.
- FU2 tables: subgroup shares, absolute values, paired Δ with * and †.
- D+ and F_r against D and F: E1, E2 (the noise sweep matters most for F_r), E3.
- FU4 result: number of states checked, number of disagreements found and fixed.
- Updated verdict table for H2, H4, H4b, using the Holm-corrected marks.
- A short "what changed in the conclusions" list against 06.

Framing for the verdicts (agreed with the user; apply it unless the new numbers contradict it, and say so if they do):

- D is the headline policy. A live controller knows the running pods' start times and runtime annotations, so D's information is available in practice. Its timer wake-ups are cheap re-scorings.
- D's strongest property is the contrast with C: at c = 0, D is exactly neutral while C is significantly worse; at high load, D gains as much as the best C.
- F (and F_r) are the low-information variants, using only the job's own estimate, with a worst-case bound. Don't claim F beats immediate fallback unless the Holm-corrected numbers show it.
- Every JCT claim depends on the assumed c and cost table. Say so next to each headline number.

Then update `docs/06-strategies-results.md`: apply FU1, and add one line at the top pointing to `08-followups-results.md` for the corrected verdicts.

## Done when

| Item | Done when |
|---|---|
| FU1 | The three text fixes are in 06; no table number changed |
| FU2 | Subgroup tables for E1 and E3 exist; the three FU2 sanity checks pass |
| FU3 | † marks and p-values exist on every listed table; the Holm unit test passes |
| FU4 | ≥ 500 random states agree, or every disagreement is fixed and recorded |
| FU5 | D+ arm and its two unit tests pass (or skipped, recorded as a deviation) |
| FU6 | F_r arm and its three unit tests pass (or skipped, recorded) |
| FU7 | 08-followups-results.md written; the guard and the rule-4 check pass; all tests pass |

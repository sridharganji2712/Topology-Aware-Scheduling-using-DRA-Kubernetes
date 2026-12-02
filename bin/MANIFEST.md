# bin/ — holding area (cleanup P2, 2026-11-29)

Files here are **not part of the project**: unused, superseded or duplicate. They were moved (not deleted) so nothing
is lost. Nothing in the main tree imports or references them; pytest never collects them (`pytest.ini`:
`norecursedirs = bin`). Code here may no longer run as is (its imports point at the old layout).

## Backup (verified before any move)

- File: `~/dra-lab-pre-cleanup-20261129.tar.gz` (the whole repository before the cleanup, including `.git`; excluding
  `.venv`, the upstream driver clone and caches)
- Entries: 623 (433 files); gzip integrity OK
- SHA-256: `10613b11a4bf7d45ec0c7ff0dbaff028d9129cd2198e3b56cc58c1ae2488c990` (matches the value recorded in cleanup P0)
- Content check: `simulate.py`, `strictness/rl.py`, `train_rl_override.py`, `evaluate.py`,
  `results/evaluation-20261129-060003.json`, `knowledge/DRA-LAB-A-TO-Z.md`, `docs/04-handover.md`,
  `models/rl_override_v1/policy.pt` are byte-identical to the repository at backup time
- Restore: `mkdir /tmp/r && tar -xzf ~/dra-lab-pre-cleanup-20261129.tar.gz -C /tmp/r`

## Moved files

| original path | path in bin/ | files | reason |
|---|---|---|---|
| `rl_env.py` | `bin/rl/rl_env.py` | 1 | RL stopped on 2026-11-29 (option 3; docs/10-progress-log.md §6.6) |
| `rl_features.py` | `bin/rl/rl_features.py` | 1 | RL stopped on 2026-11-29 (option 3; docs/10-progress-log.md §6.6) |
| `train_rl.py` | `bin/rl/train_rl.py` | 1 | RL stopped on 2026-11-29 (option 3; docs/10-progress-log.md §6.6) |
| `train_rl_override.py` | `bin/rl/train_rl_override.py` | 1 | RL stopped on 2026-11-29 (option 3; docs/10-progress-log.md §6.6) |
| `requirements-rl.txt` | `bin/rl/requirements-rl.txt` | 1 | RL stopped on 2026-11-29 (option 3; docs/10-progress-log.md §6.6) |
| `strictness/rl.py` | `bin/rl/strictness_rl.py` | 1 | RL stopped on 2026-11-29 (option 3; docs/10-progress-log.md §6.6); policy D |
| `models` | `bin/rl/models` | 14 | RL stopped on 2026-11-29 (option 3; docs/10-progress-log.md §6.6); trained models v1, v2, override v1 |
| `tests/test_rl_env.py` | `bin/rl/tests/test_rl_env.py` | 1 | RL stopped on 2026-11-29 (option 3; docs/10-progress-log.md §6.6) |
| `tests/test_rl_override.py` | `bin/rl/tests/test_rl_override.py` | 1 | RL stopped on 2026-11-29 (option 3; docs/10-progress-log.md §6.6) |
| `tests/test_rl_engine.py` | `bin/rl/tests/test_rl_engine.py` | 1 | RL stopped on 2026-11-29 (option 3; docs/10-progress-log.md §6.6); split: its engine tests now live in tests/test_simulator_engine.py (unchanged) |
| `docs/02-scoring-comparison.md` | `bin/docs/02-scoring-comparison.md` | 1 | superseded by docs/10-progress-log.md (plan K3) |
| `docs/03-slides-raw-data.md` | `bin/docs/03-slides-raw-data.md` | 1 | superseded by docs/10-progress-log.md (plan K3) |
| `docs/04-handover.md` | `bin/docs/04-handover.md` | 1 | superseded by docs/10-progress-log.md (plan K3) |
| `docs/05-strategies-and-pipeline.md` | `bin/docs/05-strategies-and-pipeline.md` | 1 | superseded by docs/10-progress-log.md (plan K3) |
| `docs/06-strategies-results.md` | `bin/docs/06-strategies-results.md` | 1 | superseded by docs/10-progress-log.md (plan K3) |
| `docs/07-followups.md` | `bin/docs/07-followups.md` | 1 | superseded by docs/10-progress-log.md (plan K3) |
| `docs/08-followups-results.md` | `bin/docs/08-followups-results.md` | 1 | superseded by docs/10-progress-log.md (plan K3) |
| `knowledge` | `bin/knowledge` | 12 | outdated duplicate copies (7-policy state, before the 2026-11-28 re-ID) |
| `results/controller-20261128-134918.md` | `bin/results/controller-20261128-134918.md` | 1 | superseded: controller-20261128-140101 repeats L1 and L2 |
| `results/controller-20261128-134918.json` | `bin/results/controller-20261128-134918.json` | 1 | superseded: controller-20261128-140101 repeats L1 and L2 |
| `252CS012_MAJOR.pdf:Zone.Identifier` | `bin/misc/252CS012_MAJOR.pdf:Zone.Identifier` | 1 | Windows download marker, not project content |

The policies removed on 2026-11-28 (delay, expected_wait, skirental, skirental_rand) are not in bin/: they were deleted before the cleanup and exist only in git history (inside the backup's `.git`).

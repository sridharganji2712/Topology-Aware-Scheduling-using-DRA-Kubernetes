# two-config-20261129-194827

Created 2026-11-29 19:49:47 in 79 s.

- command: `python3 two_config_report.py` (from `~/dra-lab`, with `.venv/bin/python`)
- git commit: `4e7d7dff81d28374c50d7b89a71805202e47ed11` on branch `restructure` (working tree has 127 uncommitted changes)
- backup: `/home/sridhar/dra-lab-pre-cleanup-20261129.tar.gz`
- config hash (sha256 of the setting JSON): `78e49e74b045159ef80dcf4897dee6b425be3d31df387d35db1bbd4b0e355456`
- code hash (sha256 over 21 files: evaluate.py, scoring/__init__.py, scoring/best_fit.py, scoring/dra_default.py, scoring/enforce.py, scoring/frag_aware.py, scoring/inventory.py, scoring/plain_first_fit.py, scoring/random_fit.py, scoring/topology_first.py, simulate.py, strictness/__init__.py, strictness/always_wait.py, strictness/common.py, strictness/completion.py, strictness/completion_q.py, strictness/completion_q_cap.py, strictness/estimate.py, strictness/immediate.py, topology.yaml, two_config_report.py): `f422569cf3391b66b3457075fcaad81dc9832d345cecc8f8c65cc5eb8a5ec702`
- reference: `results/evaluation-20261129-060003.json`; live latency cited from `results/latency-live-20261129-063312.json` and `results/controller-20261128-140101.json`

Setting:

```json
{
 "configs": {
  "stock-dra": {
   "arm": "default DRA",
   "policy": "immediate",
   "scorer": "dra_default"
  },
  "ours": {
   "arm": "ours",
   "policy": "completion_q",
   "scorer": "frag_aware"
  }
 },
 "loads": {
  "medium": 7.0,
  "high": 4.0,
  "very-high": 3.0
 },
 "seeds_first": 0,
 "seeds_last": 49,
 "tasks": 60,
 "wmax": 120.0,
 "perf_model": true,
 "sigma": 0.0,
 "bias": 1.0,
 "c_scale": 1.0,
 "reference": "results/evaluation-20261129-060003.json"
}
```

Contents: `reproduction_check.md`, `raw/` (per_seed.csv, per_job.csv, latency.json), `tables/` (absolute, paired, subgroups, latency), `figures/` (f1-f9: .png 300 dpi, .svg, .csv), `summary.md`, `key_numbers.json`.

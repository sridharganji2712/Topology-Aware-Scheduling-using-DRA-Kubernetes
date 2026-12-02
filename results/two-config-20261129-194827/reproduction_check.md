# Reproduction check

Reference: `results/evaluation-20261129-060003.json` (final evaluation). Every number it stores for stock-dra ("default DRA") and ours, recomputed from this run's `raw/per_seed.csv` exactly as `evaluate.simulation()` computes it, compared with `==` (no tolerance). Latency is excluded.

**Result: PASS** — 198/198 equal.

Holm marks of ours vs stock-dra are identical in the reference's two tables (vs default DRA, vs ours): yes.

| load | scope | metric | statistic | reference | this run | equal |
|---|---|---|---|---|---|---|
| medium | stock-dra | mean_jct | mean over seeds | 83.08119204508098 | 83.08119204508098 | yes |
| medium | stock-dra | mean_jct | std over seeds (population) | 20.432682532320953 | 20.432682532320953 | yes |
| medium | stock-dra | p95_jct | mean over seeds | 301.0229987781519 | 301.0229987781519 | yes |
| medium | stock-dra | p95_jct | std over seeds (population) | 120.91871235037414 | 120.91871235037414 | yes |
| medium | stock-dra | best_tier_pct | mean over seeds | 64.684573644922 | 64.684573644922 | yes |
| medium | stock-dra | best_tier_pct | std over seeds (population) | 10.517727380617888 | 10.517727380617888 | yes |
| medium | stock-dra | stranded_gpus | mean over seeds | 3.601914550677121 | 3.601914550677121 | yes |
| medium | stock-dra | stranded_gpus | std over seeds (population) | 1.1567550965719218 | 1.1567550965719218 | yes |
| medium | stock-dra | util_pct | mean over seeds | 68.11585347386254 | 68.11585347386254 | yes |
| medium | stock-dra | util_pct | std over seeds (population) | 6.678063877165124 | 6.678063877165124 | yes |
| medium | stock-dra | throughput | mean over seeds | 0.08461428505402345 | 0.08461428505402345 | yes |
| medium | stock-dra | throughput | std over seeds (population) | 0.013513002150526506 | 0.013513002150526506 | yes |
| medium | stock-dra | makespan | mean over seeds | 732.8618339197228 | 732.8618339197228 | yes |
| medium | stock-dra | makespan | std over seeds (population) | 111.44724191156901 | 111.44724191156901 | yes |
| medium | stock-dra | multi_gpu_one_root_pct | mean over seeds | 63.04953050867582 | 63.04953050867582 | yes |
| medium | stock-dra | multi_gpu_one_root_pct | std over seeds (population) | 8.465133694860594 | 8.465133694860594 | yes |
| medium | stock-dra | mean_wait | mean over seeds | 37.998856779578894 | 37.998856779578894 | yes |
| medium | stock-dra | mean_wait | std over seeds (population) | 19.317964891725744 | 19.317964891725744 | yes |
| medium | stock-dra | fallbacks | mean over seeds | 10.38 | 10.38 | yes |
| medium | stock-dra | fallbacks | std over seeds (population) | 3.480747046253146 | 3.480747046253146 | yes |
| medium | ours | mean_jct | mean over seeds | 77.86982016314894 | 77.86982016314894 | yes |
| medium | ours | mean_jct | std over seeds (population) | 18.638211545401973 | 18.638211545401973 | yes |
| medium | ours | p95_jct | mean over seeds | 297.57465974204706 | 297.57465974204706 | yes |
| medium | ours | p95_jct | std over seeds (population) | 128.20437194517964 | 128.20437194517964 | yes |
| medium | ours | best_tier_pct | mean over seeds | 83.2934819406662 | 83.2934819406662 | yes |
| medium | ours | best_tier_pct | std over seeds (population) | 7.441777994021963 | 7.441777994021963 | yes |
| medium | ours | stranded_gpus | mean over seeds | 3.6876179655749364 | 3.6876179655749364 | yes |
| medium | ours | stranded_gpus | std over seeds (population) | 1.303310539549927 | 1.303310539549927 | yes |
| medium | ours | util_pct | mean over seeds | 65.82541557683237 | 65.82541557683237 | yes |
| medium | ours | util_pct | std over seeds (population) | 6.411701833490984 | 6.411701833490984 | yes |
| medium | ours | throughput | mean over seeds | 0.08542065344940675 | 0.08542065344940675 | yes |
| medium | ours | throughput | std over seeds (population) | 0.013855213746935543 | 0.013855213746935543 | yes |
| medium | ours | makespan | mean over seeds | 726.9799941685227 | 726.9799941685227 | yes |
| medium | ours | makespan | std over seeds (population) | 114.69248931928554 | 114.69248931928554 | yes |
| medium | ours | multi_gpu_one_root_pct | mean over seeds | 76.77243187308339 | 76.77243187308339 | yes |
| medium | ours | multi_gpu_one_root_pct | std over seeds (population) | 6.748930302463493 | 6.748930302463493 | yes |
| medium | ours | mean_wait | mean over seeds | 34.730274383689654 | 34.730274383689654 | yes |
| medium | ours | mean_wait | std over seeds (population) | 17.5416727338536 | 17.5416727338536 | yes |
| medium | ours | fallbacks | mean over seeds | 4.86 | 4.86 | yes |
| medium | ours | fallbacks | std over seeds (population) | 2.172648153751546 | 2.172648153751546 | yes |
| medium | ours − stock-dra | mean_jct | paired mean Δ | -5.211371881932035 | -5.211371881932035 | yes |
| medium | ours − stock-dra | mean_jct | paired 95% CI half-width | 1.774694883633884 | 1.774694883633884 | yes |
| medium | ours − stock-dra | mean_jct | paired p | 8.637636119838679e-09 | 8.637636119838679e-09 | yes |
| medium | ours − stock-dra | p95_jct | paired mean Δ | -3.448339036104834 | -3.448339036104834 | yes |
| medium | ours − stock-dra | p95_jct | paired 95% CI half-width | 20.77916049160651 | 20.77916049160651 | yes |
| medium | ours − stock-dra | p95_jct | paired p | 0.7449801218111813 | 0.7449801218111813 | yes |
| medium | ours − stock-dra | best_tier_pct | paired mean Δ | 18.608908295744193 | 18.608908295744193 | yes |
| medium | ours − stock-dra | best_tier_pct | paired 95% CI half-width | 3.1417238463051462 | 3.1417238463051462 | yes |
| medium | ours − stock-dra | best_tier_pct | paired p | 3.692913374639603e-31 | 3.692913374639603e-31 | yes |
| medium | ours − stock-dra | stranded_gpus | paired mean Δ | 0.08570341489781565 | 0.08570341489781565 | yes |
| medium | ours − stock-dra | stranded_gpus | paired 95% CI half-width | 0.30053727677704506 | 0.30053727677704506 | yes |
| medium | ours − stock-dra | util_pct | paired mean Δ | -2.290437897030168 | -2.290437897030168 | yes |
| medium | ours − stock-dra | util_pct | paired 95% CI half-width | 1.5782818301115937 | 1.5782818301115937 | yes |
| medium | stock-dra − ours | mean_jct | paired mean Δ | 5.211371881932035 | 5.211371881932035 | yes |
| medium | stock-dra − ours | mean_jct | paired 95% CI half-width | 1.774694883633884 | 1.774694883633884 | yes |
| medium | stock-dra − ours | mean_jct | paired p | 8.637636119838679e-09 | 8.637636119838679e-09 | yes |
| medium | stock-dra − ours | p95_jct | paired mean Δ | 3.448339036104834 | 3.448339036104834 | yes |
| medium | stock-dra − ours | p95_jct | paired 95% CI half-width | 20.77916049160651 | 20.77916049160651 | yes |
| medium | stock-dra − ours | p95_jct | paired p | 0.7449801218111813 | 0.7449801218111813 | yes |
| medium | stock-dra − ours | best_tier_pct | paired mean Δ | -18.608908295744193 | -18.608908295744193 | yes |
| medium | stock-dra − ours | best_tier_pct | paired 95% CI half-width | 3.1417238463051462 | 3.1417238463051462 | yes |
| medium | stock-dra − ours | best_tier_pct | paired p | 3.692913374639603e-31 | 3.692913374639603e-31 | yes |
| medium | stock-dra − ours | stranded_gpus | paired mean Δ | -0.08570341489781565 | -0.08570341489781565 | yes |
| medium | stock-dra − ours | stranded_gpus | paired 95% CI half-width | 0.30053727677704506 | 0.30053727677704506 | yes |
| medium | stock-dra − ours | util_pct | paired mean Δ | 2.290437897030168 | 2.290437897030168 | yes |
| medium | stock-dra − ours | util_pct | paired 95% CI half-width | 1.5782818301115937 | 1.5782818301115937 | yes |
| high | stock-dra | mean_jct | mean over seeds | 111.03409232152538 | 111.03409232152538 | yes |
| high | stock-dra | mean_jct | std over seeds (population) | 25.06215294319631 | 25.06215294319631 | yes |
| high | stock-dra | p95_jct | mean over seeds | 415.07924684250384 | 415.07924684250384 | yes |
| high | stock-dra | p95_jct | std over seeds (population) | 126.93671296871827 | 126.93671296871827 | yes |
| high | stock-dra | best_tier_pct | mean over seeds | 57.77700146380208 | 57.77700146380208 | yes |
| high | stock-dra | best_tier_pct | std over seeds (population) | 10.783156314883987 | 10.783156314883987 | yes |
| high | stock-dra | stranded_gpus | mean over seeds | 3.961872508897926 | 3.961872508897926 | yes |
| high | stock-dra | stranded_gpus | std over seeds (population) | 0.9305605199338848 | 0.9305605199338848 | yes |
| high | stock-dra | util_pct | mean over seeds | 68.91666381776805 | 68.91666381776805 | yes |
| high | stock-dra | util_pct | std over seeds (population) | 4.789120356899915 | 4.789120356899915 | yes |
| high | stock-dra | throughput | mean over seeds | 0.08544103239666188 | 0.08544103239666188 | yes |
| high | stock-dra | throughput | std over seeds (population) | 0.014097994152021093 | 0.014097994152021093 | yes |
| high | stock-dra | makespan | mean over seeds | 725.7717791175231 | 725.7717791175231 | yes |
| high | stock-dra | makespan | std over seeds (population) | 123.6762094148111 | 123.6762094148111 | yes |
| high | stock-dra | multi_gpu_one_root_pct | mean over seeds | 62.101864394219405 | 62.101864394219405 | yes |
| high | stock-dra | multi_gpu_one_root_pct | std over seeds (population) | 8.570721904952592 | 8.570721904952592 | yes |
| high | stock-dra | mean_wait | mean over seeds | 65.6589765756067 | 65.6589765756067 | yes |
| high | stock-dra | mean_wait | std over seeds (population) | 24.009162704417598 | 24.009162704417598 | yes |
| high | stock-dra | fallbacks | mean over seeds | 12.3 | 12.3 | yes |
| high | stock-dra | fallbacks | std over seeds (population) | 3.306055050963308 | 3.306055050963308 | yes |
| high | ours | mean_jct | mean over seeds | 103.9926158617261 | 103.9926158617261 | yes |
| high | ours | mean_jct | std over seeds (population) | 23.438222126381973 | 23.438222126381973 | yes |
| high | ours | p95_jct | mean over seeds | 399.36407698991 | 399.36407698991 | yes |
| high | ours | p95_jct | std over seeds (population) | 117.16922806889453 | 117.16922806889453 | yes |
| high | ours | best_tier_pct | mean over seeds | 74.38035074798402 | 74.38035074798402 | yes |
| high | ours | best_tier_pct | std over seeds (population) | 8.104611391835636 | 8.104611391835636 | yes |
| high | ours | stranded_gpus | mean over seeds | 3.8560065177641882 | 3.8560065177641882 | yes |
| high | ours | stranded_gpus | std over seeds (population) | 1.037925916700285 | 1.037925916700285 | yes |
| high | ours | util_pct | mean over seeds | 68.5117582662931 | 68.5117582662931 | yes |
| high | ours | util_pct | std over seeds (population) | 5.288273866317749 | 5.288273866317749 | yes |
| high | ours | throughput | mean over seeds | 0.08789131861062818 | 0.08789131861062818 | yes |
| high | ours | throughput | std over seeds (population) | 0.01483319151460367 | 0.01483319151460367 | yes |
| high | ours | makespan | mean over seeds | 706.4079434474571 | 706.4079434474571 | yes |
| high | ours | makespan | std over seeds (population) | 121.76842401899452 | 121.76842401899452 | yes |
| high | ours | multi_gpu_one_root_pct | mean over seeds | 73.40468694294366 | 73.40468694294366 | yes |
| high | ours | multi_gpu_one_root_pct | std over seeds (population) | 7.140520111672215 | 7.140520111672215 | yes |
| high | ours | mean_wait | mean over seeds | 60.27243874921584 | 60.27243874921584 | yes |
| high | ours | mean_wait | std over seeds (population) | 22.219017280456804 | 22.219017280456804 | yes |
| high | ours | fallbacks | mean over seeds | 7.64 | 7.64 | yes |
| high | ours | fallbacks | std over seeds (population) | 2.889705867385122 | 2.889705867385122 | yes |
| high | ours − stock-dra | mean_jct | paired mean Δ | -7.041476459799289 | -7.041476459799289 | yes |
| high | ours − stock-dra | mean_jct | paired 95% CI half-width | 1.779024346662552 | 1.779024346662552 | yes |
| high | ours − stock-dra | mean_jct | paired p | 8.64234076237342e-15 | 8.64234076237342e-15 | yes |
| high | ours − stock-dra | p95_jct | paired mean Δ | -15.715169852593831 | -15.715169852593831 | yes |
| high | ours − stock-dra | p95_jct | paired 95% CI half-width | 14.37459181387739 | 14.37459181387739 | yes |
| high | ours − stock-dra | p95_jct | paired p | 0.03212995728799156 | 0.03212995728799156 | yes |
| high | ours − stock-dra | best_tier_pct | paired mean Δ | 16.603349284181945 | 16.603349284181945 | yes |
| high | ours − stock-dra | best_tier_pct | paired 95% CI half-width | 3.862501618489122 | 3.862501618489122 | yes |
| high | ours − stock-dra | best_tier_pct | paired p | 3.599626301374821e-17 | 3.599626301374821e-17 | yes |
| high | ours − stock-dra | stranded_gpus | paired mean Δ | -0.10586599113373746 | -0.10586599113373746 | yes |
| high | ours − stock-dra | stranded_gpus | paired 95% CI half-width | 0.2132192221185761 | 0.2132192221185761 | yes |
| high | ours − stock-dra | util_pct | paired mean Δ | -0.4049055514749425 | -0.4049055514749425 | yes |
| high | ours − stock-dra | util_pct | paired 95% CI half-width | 1.1980929268838474 | 1.1980929268838474 | yes |
| high | stock-dra − ours | mean_jct | paired mean Δ | 7.041476459799289 | 7.041476459799289 | yes |
| high | stock-dra − ours | mean_jct | paired 95% CI half-width | 1.779024346662552 | 1.779024346662552 | yes |
| high | stock-dra − ours | mean_jct | paired p | 8.64234076237342e-15 | 8.64234076237342e-15 | yes |
| high | stock-dra − ours | p95_jct | paired mean Δ | 15.715169852593831 | 15.715169852593831 | yes |
| high | stock-dra − ours | p95_jct | paired 95% CI half-width | 14.37459181387739 | 14.37459181387739 | yes |
| high | stock-dra − ours | p95_jct | paired p | 0.03212995728799156 | 0.03212995728799156 | yes |
| high | stock-dra − ours | best_tier_pct | paired mean Δ | -16.603349284181945 | -16.603349284181945 | yes |
| high | stock-dra − ours | best_tier_pct | paired 95% CI half-width | 3.862501618489122 | 3.862501618489122 | yes |
| high | stock-dra − ours | best_tier_pct | paired p | 3.599626301374821e-17 | 3.599626301374821e-17 | yes |
| high | stock-dra − ours | stranded_gpus | paired mean Δ | 0.10586599113373746 | 0.10586599113373746 | yes |
| high | stock-dra − ours | stranded_gpus | paired 95% CI half-width | 0.2132192221185761 | 0.2132192221185761 | yes |
| high | stock-dra − ours | util_pct | paired mean Δ | 0.4049055514749425 | 0.4049055514749425 | yes |
| high | stock-dra − ours | util_pct | paired 95% CI half-width | 1.1980929268838474 | 1.1980929268838474 | yes |
| very-high | stock-dra | mean_jct | mean over seeds | 126.17882507653282 | 126.17882507653282 | yes |
| very-high | stock-dra | mean_jct | std over seeds (population) | 26.08997012478566 | 26.08997012478566 | yes |
| very-high | stock-dra | p95_jct | mean over seeds | 433.49305385832264 | 433.49305385832264 | yes |
| very-high | stock-dra | p95_jct | std over seeds (population) | 115.73157509387144 | 115.73157509387144 | yes |
| very-high | stock-dra | best_tier_pct | mean over seeds | 56.266371221912244 | 56.266371221912244 | yes |
| very-high | stock-dra | best_tier_pct | std over seeds (population) | 11.25106567510546 | 11.25106567510546 | yes |
| very-high | stock-dra | stranded_gpus | mean over seeds | 3.682630426355228 | 3.682630426355228 | yes |
| very-high | stock-dra | stranded_gpus | std over seeds (population) | 0.9300064368255541 | 0.9300064368255541 | yes |
| very-high | stock-dra | util_pct | mean over seeds | 71.11250901956025 | 71.11250901956025 | yes |
| very-high | stock-dra | util_pct | std over seeds (population) | 4.884162226109119 | 4.884162226109119 | yes |
| very-high | stock-dra | throughput | mean over seeds | 0.0875736160282136 | 0.0875736160282136 | yes |
| very-high | stock-dra | throughput | std over seeds (population) | 0.014676745648660134 | 0.014676745648660134 | yes |
| very-high | stock-dra | makespan | mean over seeds | 707.6021017043656 | 707.6021017043656 | yes |
| very-high | stock-dra | makespan | std over seeds (population) | 121.17758906453805 | 121.17758906453805 | yes |
| very-high | stock-dra | multi_gpu_one_root_pct | mean over seeds | 60.25569954527762 | 60.25569954527762 | yes |
| very-high | stock-dra | multi_gpu_one_root_pct | std over seeds (population) | 9.24127571173955 | 9.24127571173955 | yes |
| very-high | stock-dra | mean_wait | mean over seeds | 80.5623835646177 | 80.5623835646177 | yes |
| very-high | stock-dra | mean_wait | std over seeds (population) | 25.028616133711658 | 25.028616133711658 | yes |
| very-high | stock-dra | fallbacks | mean over seeds | 12.8 | 12.8 | yes |
| very-high | stock-dra | fallbacks | std over seeds (population) | 3.423448553724738 | 3.423448553724738 | yes |
| very-high | ours | mean_jct | mean over seeds | 120.46111976719205 | 120.46111976719205 | yes |
| very-high | ours | mean_jct | std over seeds (population) | 24.867094484857407 | 24.867094484857407 | yes |
| very-high | ours | p95_jct | mean over seeds | 422.64990980666107 | 422.64990980666107 | yes |
| very-high | ours | p95_jct | std over seeds (population) | 117.99783356679309 | 117.99783356679309 | yes |
| very-high | ours | best_tier_pct | mean over seeds | 68.78226440275542 | 68.78226440275542 | yes |
| very-high | ours | best_tier_pct | std over seeds (population) | 7.539629590545506 | 7.539629590545506 | yes |
| very-high | ours | stranded_gpus | mean over seeds | 3.7707474954037745 | 3.7707474954037745 | yes |
| very-high | ours | stranded_gpus | std over seeds (population) | 0.9694885404639937 | 0.9694885404639937 | yes |
| very-high | ours | util_pct | mean over seeds | 69.9894067833237 | 69.9894067833237 | yes |
| very-high | ours | util_pct | std over seeds (population) | 5.388861603299189 | 5.388861603299189 | yes |
| very-high | ours | throughput | mean over seeds | 0.08890007213617329 | 0.08890007213617329 | yes |
| very-high | ours | throughput | std over seeds (population) | 0.015153310286740246 | 0.015153310286740246 | yes |
| very-high | ours | makespan | mean over seeds | 697.7067326036006 | 697.7067326036006 | yes |
| very-high | ours | makespan | std over seeds (population) | 120.3053999786504 | 120.3053999786504 | yes |
| very-high | ours | multi_gpu_one_root_pct | mean over seeds | 71.13193289303055 | 71.13193289303055 | yes |
| very-high | ours | multi_gpu_one_root_pct | std over seeds (population) | 8.134830091998525 | 8.134830091998525 | yes |
| very-high | ours | mean_wait | mean over seeds | 76.31986575830126 | 76.31986575830126 | yes |
| very-high | ours | mean_wait | std over seeds (population) | 23.805640948146667 | 23.805640948146667 | yes |
| very-high | ours | fallbacks | mean over seeds | 9.2 | 9.2 | yes |
| very-high | ours | fallbacks | std over seeds (population) | 2.6229754097208002 | 2.6229754097208002 | yes |
| very-high | ours − stock-dra | mean_jct | paired mean Δ | -5.717705309340769 | -5.717705309340769 | yes |
| very-high | ours − stock-dra | mean_jct | paired 95% CI half-width | 2.1605189085214906 | 2.1605189085214906 | yes |
| very-high | ours − stock-dra | mean_jct | paired p | 2.136605124174416e-07 | 2.136605124174416e-07 | yes |
| very-high | ours − stock-dra | p95_jct | paired mean Δ | -10.843144051661547 | -10.843144051661547 | yes |
| very-high | ours − stock-dra | p95_jct | paired 95% CI half-width | 8.369970420625203 | 8.369970420625203 | yes |
| very-high | ours − stock-dra | p95_jct | paired p | 0.011112399228369065 | 0.011112399228369065 | yes |
| very-high | ours − stock-dra | best_tier_pct | paired mean Δ | 12.515893180843175 | 12.515893180843175 | yes |
| very-high | ours − stock-dra | best_tier_pct | paired 95% CI half-width | 3.680837242665455 | 3.680837242665455 | yes |
| very-high | ours − stock-dra | best_tier_pct | paired p | 2.6546435858131894e-11 | 2.6546435858131894e-11 | yes |
| very-high | ours − stock-dra | stranded_gpus | paired mean Δ | 0.08811706904854666 | 0.08811706904854666 | yes |
| very-high | ours − stock-dra | stranded_gpus | paired 95% CI half-width | 0.1374828739335775 | 0.1374828739335775 | yes |
| very-high | ours − stock-dra | util_pct | paired mean Δ | -1.1231022362365541 | -1.1231022362365541 | yes |
| very-high | ours − stock-dra | util_pct | paired 95% CI half-width | 0.7917289270895956 | 0.7917289270895956 | yes |
| very-high | stock-dra − ours | mean_jct | paired mean Δ | 5.717705309340769 | 5.717705309340769 | yes |
| very-high | stock-dra − ours | mean_jct | paired 95% CI half-width | 2.1605189085214906 | 2.1605189085214906 | yes |
| very-high | stock-dra − ours | mean_jct | paired p | 2.136605124174416e-07 | 2.136605124174416e-07 | yes |
| very-high | stock-dra − ours | p95_jct | paired mean Δ | 10.843144051661547 | 10.843144051661547 | yes |
| very-high | stock-dra − ours | p95_jct | paired 95% CI half-width | 8.369970420625203 | 8.369970420625203 | yes |
| very-high | stock-dra − ours | p95_jct | paired p | 0.011112399228369065 | 0.011112399228369065 | yes |
| very-high | stock-dra − ours | best_tier_pct | paired mean Δ | -12.515893180843175 | -12.515893180843175 | yes |
| very-high | stock-dra − ours | best_tier_pct | paired 95% CI half-width | 3.680837242665455 | 3.680837242665455 | yes |
| very-high | stock-dra − ours | best_tier_pct | paired p | 2.6546435858131894e-11 | 2.6546435858131894e-11 | yes |
| very-high | stock-dra − ours | stranded_gpus | paired mean Δ | -0.08811706904854666 | -0.08811706904854666 | yes |
| very-high | stock-dra − ours | stranded_gpus | paired 95% CI half-width | 0.1374828739335775 | 0.1374828739335775 | yes |
| very-high | stock-dra − ours | util_pct | paired mean Δ | 1.1231022362365541 | 1.1231022362365541 | yes |
| very-high | stock-dra − ours | util_pct | paired 95% CI half-width | 0.7917289270895956 | 0.7917289270895956 | yes |

## Determinism

The simulation was run 3 times in fresh worker pools; SHA-256 of the raw CSVs (per_seed + per_job) per run:

| run | sha256 | identical to run 1 |
|---|---|---|
| 1 | `e53d618de4f6f3e4597d849231e2a565d9ace60f25d45deb9896f8f5fb22a6c3` | yes |
| 2 | `e53d618de4f6f3e4597d849231e2a565d9ace60f25d45deb9896f8f5fb22a6c3` | yes |
| 3 | `e53d618de4f6f3e4597d849231e2a565d9ace60f25d45deb9896f8f5fb22a6c3` | yes |

## Internal checks (raw data)

| check | result | detail |
|---|---|---|
| every job placed | PASS |  |
| no required job on a fallback tier | PASS |  |
| no strict job without its one-root guarantee | PASS |  |
| W_max respected (voluntary wait <= 120) | PASS | max 42.81 |
| 60 job rows per run | PASS | 300 runs |
| per-job JCT / wait means equal the simulator's per-run means (exact) | PASS | 0 differ |
| subgroup means from per_job.csv equal the simulator's subgroup stats (exact) | PASS |  |
| mean wait + mean runtime = mean JCT per run | PASS | max |difference| 2.8e-14 |

# HERD — résultats scientifiques

Même corpus, Full50 gelé face à deux réentraînements complets. Résultats agrégés, non opérationnels.

## 2025_H2

| Modèle | Courses | Log loss | Brier | ECE | Top 1 |
|---|---:|---:|---:|---:|---:|
| Full50 | 3242 | 2.146285 | 0.848559 | 0.004074 | 25.5089% |
| HERD51 | 3242 | 2.145897 | 0.848464 | 0.004012 | 25.5089% |
| HERD52 | 3242 | 2.145973 | 0.848458 | 0.003932 | 25.5089% |

Écarts appariés (challenger − référence) :
- HERD51_vs_Full50 : -0.000388 ; IC95 [-0.00047048452995784856, -0.00030558870908336985] ; p permutation 0.00005.
- HERD52_vs_Full50 : -0.000312 ; IC95 [-0.0005288773426610698, -8.119467118589149e-05] ; p permutation 0.01730.
- HERD52_vs_HERD51 : +0.000076 ; IC95 [-0.0001338055273614715, 0.00028111795714364006] ; p permutation 0.47493.

## 2026_Jan_Sep

| Modèle | Courses | Log loss | Brier | ECE | Top 1 |
|---|---:|---:|---:|---:|---:|
| Full50 | 4661 | 2.065759 | 0.835700 | 0.005491 | 28.1914% |
| HERD51 | 4661 | 2.065207 | 0.835542 | 0.005368 | 28.1485% |
| HERD52 | 4661 | 2.065393 | 0.835610 | 0.005277 | 28.2128% |

Écarts appariés (challenger − référence) :
- HERD51_vs_Full50 : -0.000552 ; IC95 [-0.000632313902222918, -0.0004722849206762835] ; p permutation 0.00005.
- HERD52_vs_Full50 : -0.000366 ; IC95 [-0.0005565172356197551, -0.00018073591637191562] ; p permutation 0.00035.
- HERD52_vs_HERD51 : +0.000186 ; IC95 [2.4058937866766767e-05, 0.00033732389150843223] ; p permutation 0.02970.

## Décision
{"status": "APPROFONDIR", "eligible": ["HERD51", "HERD52"], "coherent_nonconclusive": [], "gates": {"HERD51": {"delta_2025_H2": -0.00038813090757683355, "delta_2026": -0.0005519786017251782, "holm_p_2026": 9.99950002499875e-05, "improved_months": 9, "months": 9, "delta_ece": -0.00012280445016763734, "passes": true}, "HERD52": {"delta_2025_H2": -0.0003121826758163415, "delta_2026": -0.00036630005654281206, "holm_p_2026": 0.00034998250087495624, "improved_months": 7, "months": 9, "delta_ece": -0.00021455193590603008, "passes": true}}, "activation": false}

## Limites
- Historical declarations and gains are retrospectively archived; original prestart publication not independently proven.
- Temporal feature computation and daily prior residual updates use no target-day result; early warmup is missing for both variants.
- Rank expectation is a pairwise approximation from raw winner levels, not observed physical trajectories.
- Reused historical 2026 sample; weekly bootstrap/sign flip is exploratory and repeated horses may induce cross-week dependence.
- No biological proof of herd behaviour, no prospective validation, no operational activation.

Détails, couverture, redondance, stabilité mensuelle, coefficients et preuves : RESULTS.json et PROTOCOL.md.

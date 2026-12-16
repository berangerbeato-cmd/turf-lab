# METAMORPHOSE — résultats

NO_ACTIVATION

| Période | Modèle | Log loss | Brier | ECE | Top1 |
|---|---|---:|---:|---:|---:|
| 2025_H2 | Full50 | 2.146285 | 0.848559 | 0.004074 | 25.51% |
| 2025_H2 | METAMORPHOSE51 | 2.146238 | 0.848565 | 0.004104 | 25.54% |
| 2026_Jan_Sep | Full50 | 2.065759 | 0.835700 | 0.005491 | 28.19% |
| 2026_Jan_Sep | METAMORPHOSE51 | 2.065625 | 0.835701 | 0.005815 | 28.34% |

## Gates

```json
{
  "relative_gain": {
    "2025_H2": 2.2145008789335378e-05,
    "2026_Jan_Sep": 6.471591550532386e-05
  },
  "test_ci95": [
    -0.00035027995207225084,
    7.800216758425325e-05
  ],
  "delta_ece": 0.00032411016928967935,
  "pass": false
}
```

## Couverture et redondance
```json
{
  "coverage": {
    "2022": {
      "races": 5373,
      "runners": 69360,
      "known": 735,
      "residual_known": 29150,
      "positive": 376,
      "negative": 359
    },
    "2023": {
      "races": 6344,
      "runners": 82024,
      "known": 42960,
      "residual_known": 80727,
      "positive": 21292,
      "negative": 21668
    },
    "2024": {
      "races": 5815,
      "runners": 76260,
      "known": 54557,
      "residual_known": 75176,
      "positive": 26866,
      "negative": 27691
    },
    "2025": {
      "races": 6398,
      "runners": 83041,
      "known": 60478,
      "positive": 30151,
      "negative": 30327,
      "residual_known": 81960
    },
    "2026": {
      "races": 4661,
      "runners": 58303,
      "known": 43670,
      "positive": 21531,
      "negative": 22139,
      "residual_known": 57550
    }
  },
  "max_abs_correlation": {
    "train": {
      "feature_index_zero_based": 45,
      "pearson": 0.4098319921919448,
      "n": 98252
    },
    "validation": {
      "feature_index_zero_based": 45,
      "pearson": 0.4238491227258709,
      "n": 60478
    },
    "test": {
      "feature_index_zero_based": 45,
      "pearson": 0.431015814169751,
      "n": 43670
    }
  }
}
```

## Limites
- Refit of winner, DQ and context only; no ordered ranking model.
- Retrospective splits previously inspected; not prospective confirmation.
- State from observed archive only; not necessarily complete career and not medical diagnosis.
- Week bootstrap does not fully capture cross-week horse dependence.

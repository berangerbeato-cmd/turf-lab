# SYMBIOSIS — results

NO_FULL_RETRAIN; KEEP_OR_ABANDON_AFTER_REVIEW

| Period | Model | Log loss | Brier | ECE | Top1 |
|---|---|---:|---:|---:|---:|
| 2025_H2 | Full50 | 2.146285 | 0.848559 | 0.004074 | 25.5089% |
| 2025_H2 | driver_control | 2.146378 | 0.848609 | 0.004260 | 25.8174% |
| 2025_H2 | SYMBIOSIS_long | 2.146145 | 0.848729 | 0.004502 | 25.8482% |
| 2025_H2 | SYMBIOSIS_recent | 2.146193 | 0.848619 | 0.004196 | 25.7557% |
| 2026_Jan_Sep | Full50 | 2.065759 | 0.835700 | 0.005491 | 28.1914% |
| 2026_Jan_Sep | driver_control | 2.066115 | 0.835863 | 0.005236 | 28.1056% |
| 2026_Jan_Sep | SYMBIOSIS_long | 2.065981 | 0.835881 | 0.005398 | 28.0412% |
| 2026_Jan_Sep | SYMBIOSIS_recent | 2.065991 | 0.835843 | 0.005321 | 28.1056% |

## Decision gates

{
  "SYMBIOSIS_long": {
    "relative_gain": {
      "2025_H2": 6.556948837440456e-05,
      "2026_Jan_Sep": -0.00010769942079460893
    },
    "vs_control_ci97_5": [
      -0.0007077263665568903,
      0.0004300059687593327
    ],
    "delta_ece": -9.371002199669038e-05,
    "pass": false
  },
  "SYMBIOSIS_recent": {
    "relative_gain": {
      "2025_H2": 4.328749208441243e-05,
      "2026_Jan_Sep": -0.00011244524764259095
    },
    "vs_control_ci97_5": [
      -0.00035110366358692214,
      8.024663874697552e-05
    ],
    "delta_ece": -0.0001700071707781822,
    "pass": false
  }
}

## Limits
- Stage-one fixed-offset pilot only, no full retraining or operational activation.
- Prior same-day outcomes excluded; historical publication not fully certified.
- Assignment of drivers nonrandom; association is not causal. Winner subgroups are retrospective and not a selection mechanism.
- Reused historical evaluation; weekly uncertainty may miss cross-week dependence.

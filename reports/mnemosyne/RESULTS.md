# MNEMOSYNE-01 — temporal reconstruction pilot
Status: EXPLORATORY_ONLY — NO PROMOTION. Research branch, no production or workflow changes.

## Source and coverage
Repository inventory reports 29,948 retained races, 395,038 participant records, 56 complete months out of 58; this is archive inventory, not individual-level exhaustive coverage. The consolidated historical split manifest specifies 17,532 train, 6,398 validation and 4,661 test races. Connectors returned transport errors for the larger train and validation files. The 2026 test file was retrieved and SHA-256 verified against its manifest: 5ecb75c8661ded0b77da38347413b1482384d28d33bf26167c8d16e469bd852a.
This file contains derived pre-event 38-feature snapshots, horse IDs and winner labels, not raw career histories, ranks or times. January–September 2026: 4,661 races, 58,303 active participation records, 13,183 distinct identifiers; 5,473 with >=5 observed starts, 988 with >=10, 1 with >=20. No complete career claim. Counted starts are only retained observations in this period.

## Protocol
Dates January–April training, May–June validation, July–September assessment, all within the previously studied official test archive. This is a new exploratory internal split, **not an untouched independent holdout**. No same-day history enters target inputs; previous up to 5 snapshots (38 features + time gap) padded and missing values masked. Require >=2 prior snapshots and 3 observed target fields. Target: reconstruct withheld terminal snapshot's three historical rates (win, top3 and DQ), not actual current-event outcome. No use of odds or winner labels. Standardization fitted on training inputs only. Compare training average, last available persistence, Ridge(alpha=10) and MLP(48,16), seed 42, 30 epochs, no hyperparameter search. MLPRegressor maximum iteration warning: not converged. Bootstrap assessment difference by day, 3,000 draws.
Examples: 9,213 / 8,437 / 12,678. 
MSE (lower better):
| Model | Training | Validation | Assessment |
|---|---:|---:|---:|
| Mean | .081137 | .095608 | .098584 |
| Persistence | .070436 | .102381 | .109465 |
| Ridge | .047490 | .070659 | .075627 |
| MLP | .041132 | .084686 | .097428 |
MLP minus Ridge assessment MSE +.02180082; day bootstrap 95% interval [.02053505,.02314239]. MLP about 28.8% higher MSE, despite lower training MSE. No evidence that this small neural architecture adds value on this reconstruction target. This does not evaluate ranking, generalizability on fresh cohorts, or true raw-history self-supervised pretraining. Do not select or tune architectures on the already inspected assessment period. If revisiting, first retrieve the independent full earlier archives and reconstruct raw chronological observations; lock a new protocol and future assessment dates.
Run from repo root: `python -m scripts.mnemosyne_pilot` (numpy + scikit-learn); path can be overruled via --data, hash is mandatory.
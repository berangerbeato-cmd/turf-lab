# HORIZON — research protocol and pilot, 2026-12-14
Research only. No operational model modification, promotion, live outputs, odds, or wagering strategy.

The initial source is the SHA-256 verified 2026 frozen 38-feature archive (4,661 races; prior research has inspected this period). The pilot uses 2,541 January–May races for training, 555 June races for scalar temperature calibration, and 1,565 July–September races for assessment. Learning fractions 12.5%, 25%, 50%, 100%, nested whole-race samples within training, three fixed seeds for partial fractions, full fit once. Model 1: conditional multinomial logit with missing indicators, ridge 0.002. Model 2: fixed histogram gradient boosting, normalized at race level, validation-fitted temperature. No assessment tuning. Primary metric race mean log loss. Test comparisons use 2,000 day-clustered bootstrap replicates, nominal intervals. Block omissions refit the linear model and recalibrate. They do not prove causal or independent physical effects. The exploratory archive has final field status and historical derived inputs, not verified prospectively frozen snapshots.

Pilot mean log loss:
| Races | Linear | Tree |
|--:|--:|--:|
|317|2.167782|2.278020|
|635|2.155223|2.238061|
|1270|2.140024|2.189404|
|2541|2.132738|2.159211|
Full minus half: linear -0.007286, 95% day bootstrap [-0.011258,-0.003240]; tree -0.030192 [-0.042572,-0.018043]. Tree minus linear full +0.026473 [0.004310,0.047125]. Uniform distribution log loss 2.486397. This rejects an observed flat learning curve at the investigated scale; it is not an absolute information ceiling. Driver, opposition/DQ, equipment blocks have the largest marginal degradation when omitted in this fixed linear model. See pilot_results.json for all numbers. The assessment interval has previously been used in research; further conclusions require a fresh untouched cohort.

Full archive isolated workflow uses original periods 2022–2024 train, 2025 validation, 2026 test and verifies all three original digests. Workflow run 49383051774. It uploads only a historical aggregate research result artifact if successful, with contents:read; no main edits. No prediction files generated. A full historical test is not a prospective independent confirmation of the pilot.
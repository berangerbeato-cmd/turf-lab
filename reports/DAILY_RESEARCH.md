# Daily autonomous research pipeline

At 06:00 Europe/Paris, GitHub Actions starts **Turf Lab - Daily V3 V4 V5 and Excel**. It first runs the existing incremental history synchronization and yesterday's strict readiness gate. Only after success does the existing V5 batch execute: each eligible French harness race runs frozen V3, integrated V4, then V5 with exact history and probability parity checks. Races may run in parallel (eight jobs). No model retraining, recommendations, or changes to the scientific cohort.

The workbook is archived at reports/daily_excel/latest.xlsx and under reports/daily_excel/YYYY-MM-DD/; the run also has a downloadable artifact retained for up to 90 days. The workbook includes the planned/skipped races, three models' all-runner research probabilities, V4/V5 archived TopK data, model status and timestamps. Missing/late/invalid evidence is not substituted with older outputs, and incomplete runs are marked INCOMPLETE. The pipeline can also be started in Actions using Run workflow; it uses the current Paris date with no venue filter. If rerunning a failed run, use Re-run all jobs (the workbook only accepts the current attempt).

The scheduled time is the requested launch time, not a guaranteed start or completion time; GitHub runners may queue. The redundant existing history refreshes remain active to recover missing data.

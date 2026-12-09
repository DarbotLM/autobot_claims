# Copilot instructions for autobot_claims

This repository publishes the Autobot Claims page (`docs/`, served by GitHub Pages) and renders
a narrated status video for each claim.

- `docs/claims.csv` and `data/claims.csv` hold the same claims table and must stay identical.
  Columns follow the Dataverse `autobot_claim` table; choice columns hold option values
  (for example `286170003` for Repair) and dates are UTC.
- New claims and video renders go through `.github/workflows/claim-pipeline.yml` and the scripts
  in `a2swe/pipeline/` (`intake.py`, `render.py`, `report.py`, `claims.py`). Don't add claims or
  videos by hand; fix the pipeline instead.
- `docs/assets/index-*.js` is a prebuilt bundle with no source in this repository. Keep changes
  to it small, keep the content-hashed file name in step with `docs/index.html` and
  `docs/404.html`, and check it with `node --check`.
- Validate workflow changes with `actionlint`, and pipeline changes by running `intake.py` against
  a sample event in a scratch copy and `render.py` for one claim (see README.md).
- All claims are synthetic `SAMPLE-` style records. Never add real personal data.

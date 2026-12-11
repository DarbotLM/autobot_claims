# autobot_claims

The Autobot Claims workspace as a standalone web page for GitHub Pages, with a pipeline that
publishes new claims and renders a narrated status video for each one.

Page: https://darbotlm.github.io/autobot_claims/

## How a new claim reaches the page

1. A claim is created in one of two places:
   - **The page.** "Start a claim", then "Add claim", opens a prefilled **New claim** issue on
     GitHub. Submitting it publishes the claim. You need to be signed in to GitHub.
   - **Dataverse.** A flow on the `autobot_claim` table files the same issue when a row is added.
2. `.github/workflows/claim-pipeline.yml` checks the record, adds it to both `claims.csv` files,
   commits, and deploys the page. The claim is on the page about a minute later.
3. The same run renders `docs/videos/<claim number>.mp4` and deploys again. The Studio tab plays
   it under "Rendered video (a2swe)".
4. The run comments on the issue with the video and closes it. If the claim is rejected (missing
   fields, a claim number already in use), the comment says why. Edit the issue to try again.

Issues from people who aren't members or collaborators wait until a maintainer adds the
`approved` label.

Claims that happened in New York (a location ending in `NY` or naming New York) always go to a
person first, because New York policies can differ. The pipeline labels the issue
`needs-review` and explains why; adding the `approved` label publishes the claim and renders its
video. Other states continue automatically.

## What is here

| Path | What it is |
|------|------------|
| `docs/` | The built page. The **Publish the page** workflow deploys this folder to Pages. |
| `docs/claims.csv` | The claims table the page reads. Same columns as the Dataverse `autobot_claim` table. |
| `data/claims.csv` | The same table, kept outside the site folder. The pipeline writes both. |
| `docs/videos/` | One `.mp4` per claim, plus a poster `.jpg` and a `.json` with the script, voice and source commit. |
| `a2swe/pipeline/` | The pipeline: `intake.py` (issue to `claims.csv`), `render.py` (status video), `report.py` (issue comment), `claims.py` (shared table rules). |
| `a2swe/FEEDBACK.md` | What a2swe needs before it can replace the render step. |
| `.github/ISSUE_TEMPLATE/new-claim.yml` | The form the page and the Dataverse flow fill in. |
| `.github/ISSUE_TEMPLATE/regen-status-video.yml` | The form behind "Request a render on GitHub" in the Studio tab. |
| `.github/workflows/claim-pipeline.yml` | New claim and regen issues, manual runs. |
| `.github/workflows/status-video-schedule.yml` | Weekly sweep: renders any video that is missing or out of date. |
| `.github/workflows/pages.yml` | Deploys `docs/` to Pages. |
| `.github/workflows/assign-copilot.yml` | Assigns every new issue to the Copilot coding agent. Needs the `COPILOT_ASSIGN_TOKEN` secret. |
| `.github/copilot-instructions.md` | How Copilot should work in this repository. |

## Status videos

Each video follows the Studio tab's script for the claim: the claim, what happened, where it
stands, the money, and what's next. Narration is Kokoro (`kokoro-onnx`, voice `af_heart`), one clip
per sentence so captions follow the voice. Scenes are drawn at 1920x1080, 30 fps, with the page's
Geist typeface.

- A regen issue renders the claim again. Paste an edited script from "Download script" under
  **Script** to render your edits.
- Run **Claim pipeline** by hand with `all`, `changed`, or claim numbers.
- A video is only re-rendered when its script changes, unless the run is forced.

To render locally (Python 3.13, ffmpeg on PATH; kokoro-onnx 0.6.1 needs Python below 3.14):

    pip install -r a2swe/pipeline/requirements.txt
    set KOKORO_MODEL=...\kokoro-v1.0.onnx
    set KOKORO_VOICES=...\voices-v1.0.bin
    python a2swe/pipeline/render.py --claims SAMPLE-1001 --force --out .pipeline/out

The model files are the `model-files-v1.0` release of `thewh1teagle/kokoro-onnx`; the workflow
checks their SHA-256.

## How the page differs from the app

- It reads `docs/claims.csv`. It does not sign in to Dataverse.
- New claims are published through GitHub as above. Other changes on the page (edits, stage
  moves, deletes) last until the page is reloaded. To change an existing claim, edit both CSV files.
- "Open agent chat" opens the autobot_claims agent in Microsoft 365 for people who can use it.
  The page itself cannot send requests to the agent.
- Until a claim's video is rendered, the Studio tab plays a version drawn in the page and
  narrated by the browser's on-device voice.

## The claims table

`claims.csv` started with the six `SAMPLE-` records from the Dataverse table as of 2026-12-08.
Choice columns hold the Dataverse option values, for example `286170003` for the Repair stage;
`autobot_claim_stagename` repeats the stage as text for readers. Dates are UTC.

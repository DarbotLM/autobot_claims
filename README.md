# autobot_claims

The Autobot Claims workspace as a standalone web page for GitHub Pages.

## What is here

| Path | What it is |
|------|------------|
| `docs/` | The built page. GitHub Pages serves this folder. |
| `docs/claims.csv` | The claims table the page reads. Same columns as the Dataverse `autobot_claim` table. |
| `data/claims.csv` | The same table, kept outside the site folder for editing and review. |
| `docs/videos/` | Where a2swe renders go, one `.mp4` per claim number. Empty for now. |
| `a2swe/FEEDBACK.md` | What a2swe needs before it can render per-claim status videos here. |
| `a2swe/ISSUE.md` | The body of the scheduled render request issue. |
| `.github/ISSUE_TEMPLATE/regen-status-video.yml` | The form behind "Request a render on GitHub" in the Studio tab. |
| `.github/workflows/status-video-schedule.yml` | Opens the render request issue weekly, or on demand. |

## Publish

1. Create the repository `DarbotLM/autobot_claims` and push this folder to `main`.
2. In the repository, open Settings > Pages, choose "Deploy from a branch", then `main` and `/docs`.
3. The page is then served at `https://darbotlm.github.io/autobot_claims/`.

The Studio tab links to `DarbotLM/autobot_claims`. If the repository has another owner or
name, the page must be rebuilt with that name.

## How the page differs from the app

- It reads `docs/claims.csv`. It does not sign in to Dataverse.
- Changes made on the page (new claims, edits, stage moves, deletes) last until the page is
  reloaded. Nothing is written back to the file. To change the table, edit both CSV files.
- "Open agent chat" opens the autobot_claims agent in Microsoft 365 for people who can use it.
  The page itself cannot send requests to the agent.
- The video in the Studio tab is drawn in the page and narrated by the browser's on-device
  voice. It is not an a2swe render.

## The claims table

`claims.csv` holds the six `SAMPLE-` records from the Dataverse table as of 2026-12-08.
Choice columns hold the Dataverse option values, for example `286170003` for the Repair stage;
`autobot_claim_stagename` repeats the stage as text for readers. Dates are UTC.

## Status

The page was built and loaded in a simulated browser, where it listed the six claims without
errors. It has not been opened in a real browser or on GitHub Pages. The workflow and the issue
form have not been run.

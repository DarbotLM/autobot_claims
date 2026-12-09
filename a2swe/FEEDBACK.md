# Feedback for a2swe: per-claim status videos

Goal: one narrated status video per claim, published at `docs/videos/<claim number>.mp4`, so the
Studio tab of the Autobot Claims page plays it. A fresh render is requested by issue (label
`regen`), by the Regen button's link, or on the weekly schedule.

## What the page already produces

"Download script" in the Studio tab saves the video script for one claim as JSON:

```json
{
  "claim": "SAMPLE-1001",
  "revision": 1,
  "scenes": [
    {
      "id": "claim",
      "title": "The claim",
      "facts": [{ "label": "Name", "value": "Maya Okafor" }],
      "narration": "Status update for claim SAMPLE-1001, for Maya Okafor. Vehicle: 2022 Toyota RAV4 XLE."
    }
  ]
}
```

There are five scenes: `claim`, `loss`, `standing`, `money`, `next`. Each scene is one layer
group: a title, up to six label and value pairs, and one narration paragraph. Every sentence is
read from the claim record. Edits made in "Edit video" (retitle, rewrite, cut a scene) are
included in the download.

## What is needed from a2swe

1. A documented way to turn this script into the inputs `release-produce` needs (DomainPack,
   ContentIR, RenderSpec, ApprovalManifest), or a shorter path for a small record-backed update
   that does not need a full domain pack.
2. A single non-interactive command that takes one script file and writes one 1080p MP4 with
   narration, for use on a hosted runner.
3. The runner requirements in one place. The source distribution notes list Node 26, Python
   3.15, FFmpeg and ffprobe, a Chromium headless shell, and the Kokoro ONNX export (about
   310 MiB) supplied separately. A hosted runner needs a place to get that model from.
4. A stable output name. The page expects `<claim number>.mp4`, with characters other than
   letters, digits, dash and underscore replaced by a dash.
5. For the Copilot Cowork and Copilot Studio plugin: the a2swe MCP server is local to the desktop
   app today. Attaching it to an agent needs an endpoint the agent can reach, and a tool that
   accepts the script above and returns the video or a link to it.

## What this repository does in the meantime

`a2swe/pipeline/` renders the videos on a hosted runner without a2swe. It builds the same script
from the claim's row (or uses an edited script attached to a regen issue), narrates each sentence
with Kokoro (kokoro-onnx, voice `af_heart`), draws 1080p30 scenes with Pillow, and encodes with
ffmpeg. `.github/workflows/claim-pipeline.yml` runs it for new-claim issues, regen issues, the
weekly sweep and manual runs. Items 1 to 5 above are still open for an a2swe-native render; when
they close, the render step in that workflow is the one place to swap.

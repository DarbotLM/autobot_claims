"""Post the pipeline result on the issue that asked for it, and close it when everything is live."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claims as C  # noqa: E402


def main() -> int:
    issue = os.environ.get("ISSUE", "").strip()
    status = os.environ.get("STATUS", "")
    message = os.environ.get("MESSAGE", "").strip()
    run_url = os.environ.get("RUN_URL", "")
    rendered = json.loads(os.environ.get("RENDERED") or "[]")
    steps = (("Publishing the claim", os.environ.get("TABLE_PAGES", "")),
             ("Rendering the video", os.environ.get("RENDER", "")),
             ("Publishing the video", os.environ.get("VIDEO_PAGES", "")))
    if not issue or status in ("", "skipped") or (status == "waiting" and not message):
        return 0

    lines, close = [], False
    if status == "waiting":
        lines = [message]
    elif status == "review":
        lines = [message]
        subprocess.run(["gh", "issue", "edit", issue, "--add-label", "needs-review"], check=True)
    elif status == "rejected":
        lines = [message, "", "Edit this issue to fix it and the pipeline runs again."]
    else:
        if message:
            lines += [message, ""]
        # A queued Pages deploy is cancelled when a newer one replaces it; the newer one publishes main.
        failed = [name for name, result in steps
                  if result == "failure" or (result == "cancelled" and name == "Rendering the video")]
        if failed:
            lines.append(f"{', '.join(failed)} didn't finish. The run has the details.")
        else:
            for item in rendered:
                name = C.video_name(item["claim"])
                lines += [f"[![{item['claim']} status video]({C.SITE}videos/{name}.jpg)]({C.SITE}{item['file']})", "",
                          f"Status video v{item['revision']}: {C.SITE}{item['file']} "
                          f"({round(item['seconds'])} s, voice {item['voice']})."]
            if not rendered:
                lines.append("The status video was already up to date.")
            lines.append(f"It's live on the page: {C.SITE}")
            close = True
    if run_url:
        lines += ["", f"[Pipeline run]({run_url})"]
    subprocess.run(["gh", "issue", "comment", issue, "--body-file", "-"], input="\n".join(lines),
                   text=True, check=True)
    if close:
        subprocess.run(["gh", "issue", "edit", issue, "--remove-label", "needs-review"], check=False)
        subprocess.run(["gh", "issue", "close", issue, "--reason", "completed"], check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

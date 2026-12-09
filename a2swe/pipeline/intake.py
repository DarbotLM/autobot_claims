"""Decide what a pipeline run publishes: read the GitHub event, check the claim, update claims.csv.

    python a2swe/pipeline/intake.py --result .pipeline/intake.json
    python a2swe/pipeline/intake.py --emit .pipeline/intake.json     # write step outputs

New claims arrive as issues titled "New claim: <number>" (the page's form, or the Dataverse
flow) carrying the claim record as JSON. Regen issues ask for a fresh video of one claim.
Manual and scheduled runs pass --claims ("changed", "all", or claim numbers).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claims as C  # noqa: E402

TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
NEW_CLAIM, REGEN, APPROVED = "new-claim", "regen", "approved"


def kind_of(issue: dict) -> str | None:
    labels = {label["name"] for label in issue.get("labels", [])}
    title = (issue.get("title") or "").strip().lower()
    if NEW_CLAIM in labels or title.startswith("new claim"):
        return NEW_CLAIM
    if REGEN in labels or title.startswith(("regen status video", "scheduled status video regen")):
        return REGEN
    return None


def from_issue(event: dict) -> dict:
    issue, action = event["issue"], event.get("action", "")
    result = {"status": "skipped", "kind": "", "issue": str(issue["number"]), "claims": [],
              "force": False, "table_changed": False, "message": "", "commit": ""}
    kind = kind_of(issue)
    labels = {label["name"] for label in issue.get("labels", [])}
    if not kind or issue.get("state") != "open":
        return result
    # Labels set by the issue form also send "labeled"; only the approval label starts a run there.
    if action == "labeled" and event.get("label", {}).get("name") != APPROVED:
        return result
    if action == "edited" and "body" not in event.get("changes", {}):
        return result
    result["kind"] = kind
    # Event payloads report private org members as outsiders, so the workflow also passes the
    # author's real repository permission.
    permission = os.environ.get("AUTHOR_PERMISSION", "").strip().lower()
    if (issue.get("author_association") not in TRUSTED and permission not in ("admin", "maintain", "write")
            and APPROVED not in labels):
        result["status"] = "waiting"
        if action == "opened":
            result["message"] = ("Thanks. A maintainer needs to add the `approved` label before this is "
                                 "published.")
        return result

    sections = C.issue_sections(issue.get("body"))
    if kind == REGEN:
        number = sections.get("claim number", "").strip()
        if not number and ":" in (issue.get("title") or ""):
            number = issue["title"].split(":", 1)[1].strip()
        _, rows = C.read_table()
        known = {row["autobot_claim_number"].strip().lower(): row["autobot_claim_number"].strip() for row in rows}
        if (issue.get("title") or "").lower().startswith("scheduled status video regen") or not number:
            result.update(status="ok", claims=["all"], force=False,
                          message="Rendering every claim whose status video is missing or out of date.")
        elif number.lower() in known:
            result.update(status="ok", claims=[known[number.lower()]], force=True,
                          message=f"Rendering a fresh status video for {known[number.lower()]}.")
        else:
            result.update(status="rejected",
                          message=f"`{number}` isn't in `docs/claims.csv`, so there is nothing to render.")
        return result

    record = C.json_block(sections.get("claim record")) or C.json_block(issue.get("body"))
    if not isinstance(record, dict):
        result.update(status="rejected", message=(
            "I couldn't find the claim record. Put the claim as JSON under **Claim record**, using the "
            "`autobot_` column names from `docs/claims.csv`."))
        return result
    number = sections.get("claim number", "").strip()
    if number and not str(record.get("autobot_claim_number") or "").strip():
        record["autobot_claim_number"] = number
    row, problems = C.clean_record(record)
    if problems:
        result.update(status="rejected", message="This claim wasn't published:\n\n" + "\n".join(
            f"- {p}" for p in problems))
        return result
    state = C.review_state(row)
    if state and APPROVED not in labels:
        result.update(status="review", message=(
            f"**{row['autobot_claim_number']}** happened in {state}, where policies can differ, so it goes to a "
            f"person before it continues. Review the claim record above, then add the `approved` label to publish "
            f"it and render its status video. Edit the issue first if anything needs to change."))
        return result

    header, rows = C.read_table()
    number = row["autobot_claim_number"]
    match = next((i for i, r in enumerate(rows)
                  if r["autobot_claim_number"].strip().lower() == number.lower()), None)
    if match is None:
        rows.append(row)
        verb = "Added"
    elif rows[match]["autobot_claimid"] == row["autobot_claimid"]:
        row["createdon"] = rows[match]["createdon"]
        rows[match] = row
        verb = "Updated"
    else:
        result.update(status="rejected", message=(
            f"`{number}` is already on the page as a different claim. Use a new claim number."))
        return result
    C.write_table(header, rows)
    result.update(status="ok", claims=[number], force=True, table_changed=True,
                  message=f"{verb} **{number}** ({row['autobot_name']}) in `claims.csv`.",
                  commit=f"{verb} claim {number} from issue #{issue['number']}")
    return result


def from_dispatch(claims: str, force: bool) -> dict:
    wanted = [c.strip() for c in (claims or "changed").replace("\n", ",").split(",") if c.strip()]
    return {"status": "ok", "kind": "render", "issue": "", "claims": wanted or ["changed"], "force": force,
            "table_changed": False, "message": "", "commit": ""}


def emit(path: Path) -> None:
    result = json.loads(path.read_text(encoding="utf-8"))
    delimiter = f"EOF_{uuid.uuid4().hex}"
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for key in ("status", "kind", "issue", "commit"):
            out.write(f"{key}={result[key]}\n")
        out.write(f"claims={json.dumps(result['claims'])}\n")
        out.write(f"force={'true' if result['force'] else 'false'}\n")
        out.write(f"table_changed={'true' if result['table_changed'] else 'false'}\n")
        out.write(f"message<<{delimiter}\n{result['message']}\n{delimiter}\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--result", type=Path)
    parser.add_argument("--emit", type=Path)
    parser.add_argument("--event", type=Path, default=os.environ.get("GITHUB_EVENT_PATH"))
    parser.add_argument("--event-name", default=os.environ.get("GITHUB_EVENT_NAME", ""))
    parser.add_argument("--claims", default=os.environ.get("PIPELINE_CLAIMS", "changed"))
    parser.add_argument("--force", default=os.environ.get("PIPELINE_FORCE", "false"))
    args = parser.parse_args()
    if args.emit:
        emit(args.emit)
        return 0
    if args.event_name == "issues":
        result = from_issue(json.loads(Path(args.event).read_text(encoding="utf-8")))
    else:
        result = from_dispatch(args.claims, str(args.force).lower() == "true")
    args.result.parent.mkdir(parents=True, exist_ok=True)
    args.result.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("status", "kind", "claims", "table_changed")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

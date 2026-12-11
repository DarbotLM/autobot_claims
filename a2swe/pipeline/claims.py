"""The Autobot Claims table: columns, labels, record checks and the Studio status script.

Mirrors the page bundle (docs/assets/index-*.js) so a rendered video says what the Studio tab
says for the same claim.
"""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
TABLES = (ROOT / "data" / "claims.csv", ROOT / "docs" / "claims.csv")
VIDEOS = ROOT / "docs" / "videos"
LOCAL_TZ = ZoneInfo("America/Los_Angeles")
REPO = "DarbotLM/autobot_claims"
SITE = "https://darbotlm.github.io/autobot_claims/"

STAGE = {286170000: "Reported", 286170001: "Inspection", 286170002: "Estimate",
         286170003: "Repair", 286170004: "Settlement", 286170005: "Closed"}
STAGES = list(STAGE)
CLOSED = 286170005
CLAIM_TYPE = {286170000: "Accident", 286170001: "Disaster", 286170002: "Injury",
              286170003: "Loss", 286170004: "Other"}
DEDUCTIBLE_RECOVERY = {286170000: "Not applicable", 286170001: "Pursuing", 286170002: "Recovered",
                       286170003: "Partly recovered", 286170004: "Not recovered"}
ESTIMATE_METHOD = {286170000: "Photo estimate", 286170001: "Network shop",
                   286170002: "Shop of choice", 286170003: "Drive-in inspection"}
FAULT = {286170000: "Not determined", 286170001: "Insured at fault",
         286170002: "Other party at fault", 286170003: "Shared"}
LOSS_CATEGORY = {286170000: "Accident", 286170001: "Glass", 286170002: "Theft or vandalism",
                 286170003: "Fire", 286170004: "Weather", 286170005: "Other"}
POINT_OF_IMPACT = {286170000: "Front", 286170001: "Rear", 286170002: "Driver side",
                   286170003: "Passenger side", 286170004: "Roof", 286170005: "Glass",
                   286170006: "Multiple areas", 286170007: "Not applicable"}
PRIMARY_COVERAGE = {286170000: "Collision", 286170001: "Comprehensive",
                    286170002: "Bodily injury liability", 286170003: "Property damage liability",
                    286170004: "Uninsured/underinsured motorist", 286170005: "Medical payments",
                    286170006: "Personal injury protection", 286170007: "Rental car reimbursement",
                    286170008: "Loan/lease payoff", 286170009: "Roadside assistance",
                    286170010: "Custom parts and equipment", 286170011: "Pet injury"}
REPORTING_CHANNEL = {286170000: "Phone", 286170001: "Website", 286170002: "Virtual agent",
                     286170003: "Mobile", 286170004: "Other", 286170005: "Agent"}
RESOLUTION_PATH = {286170000: "Repair", 286170001: "Payment without repair",
                   286170002: "Total loss", 286170003: "Glass repair",
                   286170004: "Glass replacement"}
RESOLVED_STATE = {286170000: "Withdrawn", 286170001: "Approved", 286170002: "Rejected"}

TEXT, LONG_TEXT, PHONE, CHOICE, MONEY, DATETIME, YESNO = (
    "text", "longText", "phone", "choice", "money", "dateTime", "yesNo")


@dataclass(frozen=True)
class Column:
    name: str
    label: str
    kind: str
    required: bool = False
    max_length: int | None = None
    choices: dict[int, str] | None = None


COLUMNS = [
    Column("autobot_name", "Claim title", TEXT, True, 100),
    Column("autobot_claim_number", "Claim number", TEXT, True, 100),
    Column("autobot_claim_type", "Claim type", CHOICE, choices=CLAIM_TYPE),
    Column("autobot_loss_category", "Type of loss", CHOICE, choices=LOSS_CATEGORY),
    Column("autobot_point_of_impact", "Where it was hit", CHOICE, choices=POINT_OF_IMPACT),
    Column("autobot_date_of_loss", "When it happened", DATETIME, True),
    Column("autobot_first_notice_of_loss_date", "When it was reported", DATETIME),
    Column("autobot_reporting_channel", "How it was reported", CHOICE, choices=REPORTING_CHANNEL),
    Column("autobot_loss_location", "Where it happened", TEXT, max_length=250),
    Column("autobot_description", "What happened", LONG_TEXT, max_length=2000),
    Column("autobot_police_report_number", "Police report number", TEXT, max_length=100),
    Column("autobot_injuries_reported", "Injuries reported", YESNO),
    Column("autobot_claimant_name", "Name", TEXT, True, 200),
    Column("autobot_claimant_phone", "Phone", PHONE, max_length=50),
    Column("autobot_policy_number", "Policy number", TEXT, True, 100),
    Column("autobot_vehicle", "Vehicle", TEXT, max_length=200),
    Column("autobot_vin", "VIN", TEXT, max_length=100),
    Column("autobot_lienholder", "Lender", TEXT, max_length=200),
    Column("autobot_rental_needed", "Needs a rental", YESNO),
    Column("autobot_claim_stage", "Stage", CHOICE, choices=STAGE),
    Column("autobot_fault", "Who's at fault", CHOICE, choices=FAULT),
    Column("autobot_primary_coverage", "Main coverage", CHOICE, choices=PRIMARY_COVERAGE),
    Column("autobot_resolution_path", "The plan", CHOICE, choices=RESOLUTION_PATH),
    Column("autobot_estimate_method", "How we estimate it", CHOICE, choices=ESTIMATE_METHOD),
    Column("autobot_repair_shop", "Repair shop", TEXT, max_length=200),
    Column("autobot_assessment_date", "When it was inspected", DATETIME),
    Column("autobot_claim_guideline", "Handling notes", LONG_TEXT, max_length=2000),
    Column("autobot_amount_requested", "Amount asked for", MONEY),
    Column("autobot_amount_adjuster_submitted", "Adjuster's estimate", MONEY),
    Column("autobot_amount_paid", "Amount paid", MONEY),
    Column("autobot_deductible_amount", "Deductible", MONEY),
    Column("autobot_deductible_recovery", "Getting the deductible back", CHOICE,
           choices=DEDUCTIBLE_RECOVERY),
    Column("autobot_actual_cash_value", "Vehicle value (ACV)", MONEY),
    Column("autobot_resolved_state", "Outcome", CHOICE, choices=RESOLVED_STATE),
    Column("autobot_resolved_date", "When it wrapped up", DATETIME),
    Column("autobot_rejection_reason", "Why it was rejected", TEXT, max_length=100),
]
BY_NAME = {c.name: c for c in COLUMNS}
MONEY_COLUMNS = ["autobot_amount_requested", "autobot_amount_adjuster_submitted",
                 "autobot_amount_paid", "autobot_deductible_amount"]


# ---------------------------------------------------------------- table file

def read_table(path: Path = TABLES[1]) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), [dict(row) for row in reader]


def write_table(header: list[str], rows: list[dict[str, str]]) -> None:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=header, lineterminator="\r\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key, "") for key in header})
    for path in TABLES:
        path.write_text(buffer.getvalue(), encoding="utf-8", newline="")


# ------------------------------------------------------------- record values

def typed(row: dict[str, str]) -> dict[str, object]:
    """Read a CSV row the way the page does: numbers for choices and money, booleans for yes/no."""
    record: dict[str, object] = {}
    for key, raw in row.items():
        text = (raw or "").strip()
        if text == "":
            continue
        column = BY_NAME.get(key)
        if column and column.kind in (CHOICE, MONEY):
            try:
                record[key] = float(text) if column.kind == MONEY else int(float(text))
            except ValueError:
                continue
        elif column and column.kind == YESNO:
            record[key] = text.lower() in ("true", "yes", "1")
        else:
            record[key] = raw
    return record


def parse_when(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=LOCAL_TZ)
    return moment.astimezone(timezone.utc)


def _hour(moment: datetime) -> str:
    hour = moment.hour % 12 or 12
    return f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def format_date(value: object) -> str:
    moment = parse_when(value)
    if not moment:
        return "Not set" if value in (None, "") else "Unavailable"
    local = moment.astimezone(LOCAL_TZ)
    return f"{local:%b} {local.day}, {local.year}"


def format_datetime(value: object) -> str:
    moment = parse_when(value)
    if not moment:
        return "Not set" if value in (None, "") else "Unavailable"
    local = moment.astimezone(LOCAL_TZ)
    return f"{local:%b} {local.day}, {local.year}, {_hour(local)}"


def format_money(value: float) -> str:
    return f"{value:,.2f}"


def display(record: dict[str, object], name: str) -> str | None:
    """The value as the page shows it, or None when the column is empty."""
    value = record.get(name)
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    column = BY_NAME[name]
    if column.kind == CHOICE:
        return (column.choices or {}).get(int(value), "Unavailable") if isinstance(value, (int, float)) else "Unavailable"
    if column.kind == MONEY:
        return format_money(float(value)) if isinstance(value, (int, float)) else "Unavailable"
    if column.kind == DATETIME:
        return format_datetime(value)
    if column.kind == YESNO:
        return ("Yes" if value else "No") if isinstance(value, bool) else "Unavailable"
    return str(value).strip() or None


def facts(record: dict[str, object], names: list[str]) -> list[dict[str, str]]:
    out = []
    for name in names:
        value = display(record, name)
        if value is not None:
            out.append({"label": BY_NAME[name].label, "value": value})
    return out


def claim_number(record: dict[str, object]) -> str:
    for key in ("autobot_claim_number", "autobot_name"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "Unnumbered claim"


def stage_of(record: dict[str, object]) -> int | None:
    value = record.get("autobot_claim_stage")
    return int(value) if isinstance(value, (int, float)) and int(value) in STAGE else None


def next_stage(stage: int | None) -> int | None:
    if stage is None:
        return None
    index = STAGES.index(stage)
    return STAGES[index + 1] if index + 1 < len(STAGES) else None


def attention(record: dict[str, object]) -> list[str]:
    flags = []
    missing = [c.label for c in COLUMNS if c.required and display(record, c.name) is None]
    if missing:
        flags.append(f"Missing: {', '.join(missing)}")
    if record.get("autobot_injuries_reported") is True:
        flags.append("Someone was hurt")
    if record.get("autobot_rental_needed") is True:
        flags.append("Needs a rental")
    if stage_of(record) is None:
        flags.append("No stage yet")
    return flags


def video_name(number: str) -> str:
    """Same rule as the page: anything but letters, digits, dash and underscore becomes a dash."""
    return re.sub(r"[^A-Za-z0-9_-]+", "-", number.strip()).strip("-") or "claim"


REVIEW_STATES = {"NY": "New York"}


def review_state(record: dict[str, object]) -> str | None:
    """The state whose claims need a human review before they continue, read from the loss location."""
    place = str(record.get("autobot_loss_location") or "").strip()
    code = re.search(r",\s*([A-Z]{2})\.?\s*(?:\d{5}(?:-\d{4})?)?$", place)
    if code and code.group(1) in REVIEW_STATES:
        return REVIEW_STATES[code.group(1)]
    for name in REVIEW_STATES.values():
        if re.search(rf"\b{name}\s*(?:State)?\s*$", place, re.I) or re.search(rf",\s*{name}\b", place, re.I):
            return name
    return None


def build_script(record: dict[str, object], revision: int = 1) -> dict[str, object]:
    """The Studio tab's status script (scenes, facts and narration) for one claim."""
    number = claim_number(record)
    stage = stage_of(record)
    upcoming = next_stage(stage)
    flags = attention(record)
    name = display(record, "autobot_claimant_name")
    vehicle = display(record, "autobot_vehicle")
    loss = display(record, "autobot_loss_category")
    place = display(record, "autobot_loss_location")
    when = format_date(record.get("autobot_date_of_loss")) if record.get("autobot_date_of_loss") else None
    impact = display(record, "autobot_point_of_impact")
    fault = display(record, "autobot_fault")
    plan = display(record, "autobot_resolution_path")
    shop = display(record, "autobot_repair_shop")
    outcome = RESOLVED_STATE.get(int(record["autobot_resolved_state"])) if isinstance(record.get("autobot_resolved_state"), (int, float)) else None
    rejection = display(record, "autobot_rejection_reason")

    intro = f"Status update for claim {number}" + (f", for {name}" if name else "") + (
        f". Vehicle: {vehicle}" if vehicle else "") + "."
    happened = f"{loss or 'A loss'} was reported" + (f" for {when}" if when else "") + (
        f" at {place}" if place else "") + "." + (f" Point of impact: {impact}." if impact else "") + (
        f" Fault: {fault}." if fault else "")
    if stage is None:
        standing = "This claim has no stage yet."
    elif stage == CLOSED:
        standing = "This claim is closed" + (f", with the outcome {outcome}" if outcome else "") + "."
    else:
        standing = f"This claim is in {STAGE[stage]}, step {STAGES.index(stage) + 1} of {len(STAGES)}."
    standing += (f" The plan is {plan}." if plan else "") + (f" Repair shop: {shop}." if shop else "") + (
        f" Rejection reason: {rejection}." if rejection else "")
    money = facts(record, MONEY_COLUMNS)
    money_line = " ".join(f"{m['label']}: {m['value']}." for m in money) if money else "No amounts are on file yet."
    if stage is None:
        step = "Next step: set a stage for this claim."
    elif upcoming is None:
        step = "No further steps. The claim is closed."
    else:
        step = f"Next step: move to {STAGE[upcoming]}."
    closing = (f"Needs attention: {'; '.join(flags)}. " if flags else "Nothing is flagged for attention. ") + step

    return {
        "claim": number,
        "revision": revision,
        "scenes": [
            {"id": "claim", "title": "The claim",
             "facts": facts(record, ["autobot_claimant_name", "autobot_policy_number", "autobot_vehicle"]),
             "narration": intro},
            {"id": "loss", "title": "What happened",
             "facts": facts(record, ["autobot_loss_category", "autobot_date_of_loss", "autobot_loss_location",
                                     "autobot_point_of_impact", "autobot_fault"]),
             "narration": happened},
            {"id": "standing", "title": "Where it stands",
             "facts": facts(record, ["autobot_claim_stage", "autobot_resolution_path", "autobot_estimate_method",
                                     "autobot_repair_shop", "autobot_resolved_state"]),
             "narration": standing},
            {"id": "money", "title": "The money", "facts": money, "narration": money_line},
            {"id": "next", "title": "What's next",
             "facts": [{"label": f"Flag {i + 1}", "value": flag} for i, flag in enumerate(flags)],
             "narration": closing},
        ],
    }


# ------------------------------------------------------- status explainer

_STATES = {"WA": "Washington", "OR": "Oregon", "ID": "Idaho", "CA": "California"}
_STREETS = {"St": "Street", "Ave": "Avenue", "Blvd": "Boulevard", "Rd": "Road", "Hwy": "Highway",
            "Dr": "Drive", "Pkwy": "Parkway", "Ln": "Lane", "Ct": "Court", "Pl": "Place"}
_DIRECTIONS = {"N": "North", "S": "South", "E": "East", "W": "West",
               "NE": "Northeast", "NW": "Northwest", "SE": "Southeast", "SW": "Southwest"}


def _day(value: object) -> str | None:
    moment = parse_when(value)
    if not moment:
        return None
    local = moment.astimezone(LOCAL_TZ)
    return f"{local:%B} {local.day}, {local.year}"


def _clock(value: object) -> str | None:
    moment = parse_when(value)
    return _hour(moment.astimezone(LOCAL_TZ)) if moment else None


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else text + "."


def spoken_text(text: str) -> str:
    """Rewrite written claim copy so the voice reads it the way a person would."""
    def code(match: re.Match) -> str:
        letters, number = match.group(1), match.group(2)
        word = " ".join(letters) if len(letters) <= 3 else letters.capitalize()
        return f"{word} {' '.join(number) if len(number) >= 4 else number}"
    text = re.sub(r"\b([A-Z]{1,12})-(\d+)\b", code, text)
    text = re.sub(r"\b(" + "|".join(_DIRECTIONS) + r")(?= \d| [A-Z][a-z])", lambda m: _DIRECTIONS[m.group(1)], text)
    text = re.sub(r"\b(" + "|".join(_STREETS) + r")\b(?=[ ,.]|$)", lambda m: _STREETS[m.group(1)], text)
    text = re.sub(r", (" + "|".join(_STATES) + r")\b", lambda m: ", " + _STATES[m.group(1)], text)
    text = re.sub(r"\$(\d{1,3}(?:,\d{3})*)\.00\b", r"\1 dollars", text)
    text = re.sub(r"\$(\d{1,3}(?:,\d{3})*)\.(\d{2})\b", r"\1 dollars and \2 cents", text)
    return re.sub(r"\s+", " ", text).strip()


def build_explainer(record: dict[str, object]) -> list[str]:
    """A spoken status explainer, one paragraph per topic, using only what the claim record holds."""
    number = claim_number(record)
    title = display(record, "autobot_name")
    name = display(record, "autobot_claimant_name")
    first = name.split()[0] if name else None
    vehicle = display(record, "autobot_vehicle")
    loss = display(record, "autobot_loss_category")
    place = display(record, "autobot_loss_location")
    impact = display(record, "autobot_point_of_impact")
    channel = display(record, "autobot_reporting_channel")
    stage = stage_of(record)
    upcoming = next_stage(stage)
    paragraphs = []

    opener = f"Here's the latest on claim {number}"
    opener += f", {title}" if title and title != number else ""
    opener += f", for {name}." if name else "."
    paragraphs.append(opener)

    day = _day(record.get("autobot_date_of_loss"))
    what = []
    happened = {"Accident": "was in an accident", "Glass": "had glass damage",
                "Theft or vandalism": "was hit by theft or vandalism", "Fire": "was damaged by fire",
                "Weather": "was damaged by weather"}.get(loss or "", "had a loss")
    lead = f"On {day}, " if day else ""
    subject = f"the {vehicle}" if vehicle else "the vehicle"
    what.append(_sentence(lead + (subject if lead else subject.capitalize()) + f" {happened}"))
    if place:
        what.append(_sentence(f"Location: {place}"))
    if impact and impact != "Not applicable":
        what.append(f"The damage is to the {impact.lower()}." if impact not in ("Multiple areas",) else
                    "The damage covers multiple areas of the vehicle.")
    story = str(record.get("autobot_description") or "").strip()
    if story:
        what.append(f"The report says: {_sentence(story)}")
    reported_day = _day(record.get("autobot_first_notice_of_loss_date"))
    if reported_day:
        when = "the same day" if reported_day == day else f"on {reported_day}"
        how = {"Phone": " by phone", "Website": " on the website", "Virtual agent": " through the virtual agent",
               "Mobile": " in the mobile app", "Agent": " through an agent"}.get(channel or "", "")
        what.append(f"It was reported {when}{how}.")
    if display(record, "autobot_police_report_number"):
        what.append("A police report is on file.")
    if record.get("autobot_injuries_reported") is True:
        what.append("Injuries were reported.")
    paragraphs.append(" ".join(what))

    standing = []
    if stage is None:
        standing.append("The claim doesn't have a stage yet.")
    elif stage == CLOSED:
        outcome = display(record, "autobot_resolved_state")
        closed_on = _day(record.get("autobot_resolved_date"))
        standing.append(_sentence("The claim is closed" + (f" as of {closed_on}" if closed_on else "")
                                  + (f", with the outcome {outcome.lower()}" if outcome else "")))
        if display(record, "autobot_rejection_reason"):
            standing.append(f"The reason given: {_sentence(display(record, 'autobot_rejection_reason'))}")
    else:
        standing.append(f"The claim is in {STAGE[stage]}, step {STAGES.index(stage) + 1} of {len(STAGES)}.")
    fault = display(record, "autobot_fault")
    if fault:
        standing.append({"Not determined": "Fault hasn't been determined.",
                         "Insured at fault": "Fault rests with our insured.",
                         "Other party at fault": "The other party is at fault.",
                         "Shared": "Fault is shared."}.get(fault, f"Fault: {fault}."))
    coverage = display(record, "autobot_primary_coverage")
    if coverage:
        standing.append(f"{coverage} coverage applies.")
    plan = display(record, "autobot_resolution_path")
    shop = display(record, "autobot_repair_shop")
    method = display(record, "autobot_estimate_method")
    if plan:
        standing.append(_sentence({"Repair": "The plan is to repair the vehicle",
                                   "Payment without repair": "The plan is a payment without repair",
                                   "Total loss": "The vehicle is being handled as a total loss",
                                   "Glass repair": "The plan is a glass repair",
                                   "Glass replacement": "The plan is a glass replacement"}.get(plan, f"The plan: {plan}")
                                  + (f" at {shop}" if shop else "")))
    elif shop:
        standing.append(f"The repair shop is {shop}.")
    if method:
        standing.append({"Photo estimate": "The estimate is based on photos.",
                         "Network shop": "A network shop is handling the estimate.",
                         "Shop of choice": "The customer's shop of choice is handling the estimate.",
                         "Drive-in inspection": "The estimate comes from a drive-in inspection."}.get(
                             method, f"Estimate method: {method}."))
    inspected = _day(record.get("autobot_assessment_date"))
    if inspected:
        standing.append(f"The vehicle was inspected on {inspected}.")
    paragraphs.append(" ".join(standing))

    notes = str(record.get("autobot_claim_guideline") or "").strip()
    if notes:
        paragraphs.append(f"Handling notes: {_sentence(notes)}")

    money = []
    amount = lambda column: (f"${format_money(float(record[column]))}"
                             if isinstance(record.get(column), (int, float)) else None)
    asked, estimate, paid = amount("autobot_amount_requested"), amount("autobot_amount_adjuster_submitted"), amount(
        "autobot_amount_paid")
    deductible, acv = amount("autobot_deductible_amount"), amount("autobot_actual_cash_value")
    if asked:
        money.append(f"{first or 'The claimant'} asked for {asked}.")
    if estimate:
        money.append(f"The adjuster's estimate is {estimate}.")
    if acv:
        money.append(f"The vehicle's actual cash value is {acv}.")
    if deductible == "$0.00":
        money.append("There's no deductible.")
    elif deductible:
        recovery = display(record, "autobot_deductible_recovery")
        line = f"The deductible is {deductible}"
        line += {"Pursuing": ", and recovering it is in progress", "Recovered": ", and it has been recovered",
                 "Partly recovered": ", and part of it has been recovered",
                 "Not recovered": ", and it was not recovered"}.get(recovery or "", "")
        money.append(line + ".")
    if paid:
        money.append(f"{paid} has been paid.")
    elif asked or estimate:
        money.append("No payment is recorded yet.")
    if money:
        paragraphs.append(" ".join(money))

    closing = []
    if record.get("autobot_rental_needed") is True:
        closing.append(f"{first or 'The claimant'} needs a rental car.")
    missing = [c.label.lower() for c in COLUMNS if c.required and display(record, c.name) is None]
    if missing:
        closing.append(f"Still missing: {', '.join(missing)}.")
    if stage is None:
        closing.append("Next step: set a stage for this claim.")
    elif upcoming is None:
        closing.append("There are no further steps.")
    else:
        closing.append("Next step: " + {"Inspection": "inspecting the vehicle.", "Estimate": "the estimate.",
                                         "Repair": "repairs.", "Settlement": "settlement.",
                                         "Closed": "closing the claim."}[STAGE[upcoming]])
    paragraphs.append(" ".join(closing))
    return paragraphs

# ------------------------------------------------------------ issue reading

def issue_sections(body: str | None) -> dict[str, str]:
    """Split an issue form body into {heading: answer}; GitHub writes "_No response_" for blanks."""
    sections: dict[str, str] = {}
    current = None
    lines: list[str] = []
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        heading = re.match(r"^###\s+(.+?)\s*$", line)
        if heading:
            if current is not None:
                sections[current] = "\n".join(lines).strip()
            current, lines = heading.group(1).strip().lower(), []
        elif current is not None:
            lines.append(line)
    if current is not None:
        sections[current] = "\n".join(lines).strip()
    return {k: ("" if v == "_No response_" else v) for k, v in sections.items()}


def json_block(text: str | None) -> object | None:
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*\n(.*?)\n\s*```", text, re.S)
    candidate = fenced.group(1) if fenced else text
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(candidate[start:end + 1])
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------- record cleaning

def _choice(column: Column, value: object) -> tuple[str, str | None]:
    if isinstance(value, bool):
        return "", f"{column.label} must be one of: {', '.join((column.choices or {}).values())}."
    if isinstance(value, (int, float)) and int(value) in (column.choices or {}):
        return str(int(value)), None
    text = str(value).strip()
    if text.lstrip("-").isdigit() and int(text) in (column.choices or {}):
        return text, None
    for code, label in (column.choices or {}).items():
        if label.lower() == text.lower():
            return str(code), None
    return "", f"{column.label} must be one of: {', '.join((column.choices or {}).values())}."


def _money(column: Column, value: object) -> tuple[str, str | None]:
    try:
        amount = float(str(value).replace(",", "").replace("$", "").strip())
    except ValueError:
        return "", f"{column.label} must be a number."
    if amount < 0:
        return "", f"{column.label} can't be less than zero."
    return (str(int(amount)) if amount.is_integer() else repr(round(amount, 2))), None


def clean_record(raw: dict[str, object], now: datetime | None = None) -> tuple[dict[str, str], list[str]]:
    """Turn a page or Dataverse record into a claims.csv row. Returns the row and any problems."""
    now = now or datetime.now(timezone.utc)
    row: dict[str, str] = {}
    problems: list[str] = []
    for column in COLUMNS:
        value = raw.get(column.name)
        if value is None or (isinstance(value, str) and value.strip() == ""):
            continue
        if column.kind == CHOICE:
            row[column.name], problem = _choice(column, value)
        elif column.kind == MONEY:
            row[column.name], problem = _money(column, value)
        elif column.kind == YESNO:
            row[column.name] = "true" if value is True or str(value).strip().lower() in ("true", "yes", "1") else "false"
            problem = None
        elif column.kind == DATETIME:
            moment = parse_when(value)
            row[column.name] = moment.strftime("%Y-%m-%dT%H:%M:%SZ") if moment else ""
            problem = None if moment else f"{column.label} needs a real date and time."
        else:
            text = str(value).strip()
            if column.kind != LONG_TEXT:
                text = re.sub(r"\s+", " ", text)
            problem = f"{column.label} is longer than {column.max_length} characters." if (
                column.max_length and len(text) > column.max_length) else None
            row[column.name] = text
        if problem:
            problems.append(problem)
    missing = [c.label for c in COLUMNS if c.required and not row.get(c.name)]
    if missing:
        problems.append(f"Please fill in: {', '.join(missing)}.")
    number = row.get("autobot_claim_number", "")
    if number and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _.-]*", number):
        problems.append("Claim number can only use letters, digits, spaces, dots, dashes and underscores.")
    row.setdefault("autobot_claim_stage", str(STAGES[0]))
    row["autobot_claim_stagename"] = STAGE.get(int(row["autobot_claim_stage"]), "") if row["autobot_claim_stage"] else ""

    claim_id = str(raw.get("autobot_claimid") or "").strip()
    try:
        row["autobot_claimid"] = str(uuid.UUID(claim_id))
    except ValueError:
        row["autobot_claimid"] = str(uuid.uuid4())
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    created = parse_when(raw.get("createdon"))
    row["createdon"] = created.strftime("%Y-%m-%dT%H:%M:%SZ") if created else stamp
    row["modifiedon"] = stamp
    return row, problems

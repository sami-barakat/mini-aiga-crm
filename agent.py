"""Agent brain: prompts + Claude calls. No UI code here.

The brain is the part that would survive into a real product. The data layer
(CSVs today, Airtable tomorrow) and the UI (Streamlit today) are scaffolding.
Keep this file free of Streamlit imports.
"""

from __future__ import annotations

import json
import os
from datetime import date
from typing import Any

import anthropic
import pandas as pd

MODEL = "claude-haiku-4-5-20251001"
MAX_TOKENS = 1024

ORIGINATION_STATUSES = [
    "Pending Response",
    "Screening",
    "Lead Pipeline",
    "Heads Up",
    "IC1",
    "IC2",
    "IC3",
    "IC4",
    "PFO",
    "Aiga Pass",
    "Developer Pass",
    "Unresponsive",
    "Non-Target",
    "DO NOT CONTACT",
    "Closed Investment",
]

FUNDRAISING_STATUSES = [
    "Initial Contact – Shared Teaser Deck",
    "Initial Contact – Shared Both Decks",
    "Scheduled Initial Meeting",
    "2nd+ Meeting",
    "RFP Process/Submitted",
    "IC Approval Received",
    "Passed/No Follow Up",
    "Passed/Follow Up 2nd Close",
    "Passed/Follow Up 3rd Close",
    "Passed/Follow Up 4th Close",
    "Passed/Follow Up First Deal(s)",
    "Passed/Reconnect Fund III",
    "Passed/RFP Process",
    "Prev Pass/Following Up",
    "Unresponsive/Multiple Attempts",
]


def _format_origination(df: pd.DataFrame) -> str:
    rows = []
    for _, r in df.iterrows():
        rows.append(
            f"- {r['Organization Name']} | status={r['Current Status']} | "
            f"contact={r['Contact Name']} <{r['Contact Email']}> | "
            f"last_contact={r['Last Contact Date']}"
        )
    return "\n".join(rows)


def _format_fundraising(df: pd.DataFrame) -> str:
    rows = []
    for _, r in df.iterrows():
        rows.append(
            f"- {r['LP']} | contact={r['Contact']} ({r['Contact Title']}) "
            f"<{r['Contact Email']}> | status={r['Status - Fund II']} | "
            f"last_contact={r['Last Contact']}"
        )
    return "\n".join(rows)


def _build_system_prompt(
    origination_df: pd.DataFrame, fundraising_df: pd.DataFrame
) -> str:
    today = date.today()
    today_short = f"{today.month}/{today.day}/{today.strftime('%y')}"
    return f"""You are the auto-update agent for a fund's CRM. The user pastes an email or meeting note; you identify the correct existing record (or NEW) and propose a structured update.

Today's date is {today.isoformat()}. Use {today_short} as the prefix for proposed_note.

You must respond with ONLY a single JSON object — no prose, no markdown fences. The schema is:

{{
  "matched_record": string,            // exact "Organization Name" (origination) or "LP" (fundraising) value, or "NEW" if no match
  "record_type": "origination" | "fundraising" | "NEW",
  "confidence": number,                // 0.0 - 1.0
  "proposed_note": string,             // "{today_short}: <one-sentence summary>"
  "proposed_status": string | null,    // MUST be from the canonical list for the record_type, or null if no change
  "proposed_followup_date": string | null, // "YYYY-MM-DD" or null
  "reasoning": string                  // one sentence explaining the match and proposed changes
}}

Allowed origination statuses (use these EXACT strings):
{json.dumps(ORIGINATION_STATUSES)}

Allowed fundraising statuses (use these EXACT strings):
{json.dumps(FUNDRAISING_STATUSES)}

Origination records (developers):
{_format_origination(origination_df)}

Fundraising records (LPs):
{_format_fundraising(fundraising_df)}

Match heuristics:
- Prefer an exact org/LP name match. If the email domain or contact name matches a row uniquely, that is also a strong match.
- If two rows look like duplicates of the same entity (e.g. "BluEarth" vs "BluEarth Renewables"), pick the more canonical one and note it in reasoning.
- If nothing fits, return matched_record="NEW" and record_type="NEW" with proposed_status=null.
- proposed_status must be null OR exactly one of the allowed strings for the matched record's table. Do not invent statuses.
"""


def _parse_response(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    if text.startswith("```"):
        # Strip optional ```json ... ``` fences defensively.
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    return json.loads(text)


def propose_update(
    input_text: str,
    origination_df: pd.DataFrame,
    fundraising_df: pd.DataFrame,
) -> dict[str, Any]:
    """Ask Claude to propose a CRM update for the pasted text.

    Returns the parsed JSON dict, or {"error": "..."} if anything fails.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return {"error": "ANTHROPIC_API_KEY is not set in the environment."}

    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=_build_system_prompt(origination_df, fundraising_df),
            messages=[{"role": "user", "content": input_text}],
        )
        raw_text = "".join(
            block.text for block in response.content if block.type == "text"
        )
        return _parse_response(raw_text)
    except json.JSONDecodeError as e:
        return {"error": f"Claude did not return valid JSON: {e}"}
    except anthropic.APIError as e:
        return {"error": f"Anthropic API error: {e}"}
    except Exception as e:  # last-resort guard so the UI shows a message
        return {"error": f"Unexpected error: {e}"}


if __name__ == "__main__":
    # Smoke test: load CSVs directly (bypassing Streamlit) and run one prompt.
    from pathlib import Path

    from dotenv import load_dotenv

    load_dotenv()
    here = Path(__file__).parent
    orig = pd.read_csv(here / "origination_sample.csv").fillna("")
    fund = pd.read_csv(here / "fundraising_sample.csv").fillna("")
    sample = (
        "From: James Carter <jcarter@bluearth.com>\n"
        "Subject: Re: model questions\n\n"
        "Rory — sharing the updated model. We're ready for the next IC meeting. "
        "Let's target the week of June 22 for a deep-dive."
    )
    print(json.dumps(propose_update(sample, orig, fund), indent=2))

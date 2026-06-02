"""Agent brain: prompts + Claude calls. No UI code here.

The brain is the part that would survive into a real product. The data layer
(CSVs today, Airtable tomorrow) and the UI (Streamlit today) are scaffolding.
Keep this file free of Streamlit imports.
"""

from __future__ import annotations

import json
import os
from datetime import date
from difflib import SequenceMatcher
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
            f"- {r['Organization Name']} | lead={r['Lead']} | "
            f"status={r['Current Status']} | sector={r['Sector']} | "
            f"contact={r['Contact Name']} <{r['Contact Email']}> | "
            f"hq={r['Location HQ']} | "
            f"last_contact={r['Last Contact Date']} | "
            f"follow_up={r['Follow Up Date']} | "
            f"notes={r['Notes']}"
        )
    return "\n".join(rows)


def _format_fundraising(df: pd.DataFrame) -> str:
    rows = []
    for _, r in df.iterrows():
        rows.append(
            f"- {r['LP']} | contact={r['Contact']} ({r['Contact Title']}) "
            f"<{r['Contact Email']}> | lead={r['Lead']} | tier={r['Tier']} | "
            f"firm_cat={r['Firm Cat.']} | status={r['Status - Fund II']} | "
            f"consultant={r['Consultant']} | "
            f"last_contact={r['Last Contact']} | "
            f"follow_up={r['Follow Up Date']} | "
            f"notes={r['Notes']}"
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


# --- De-dup detector -------------------------------------------------------

DUP_DEFINITE_THRESHOLD = 0.9   # >= this: propose merge with no Claude call
DUP_CANDIDATE_THRESHOLD = 0.7  # in [0.7, 0.9): ask Claude to judge


def _norm(s: str) -> str:
    return (s or "").strip().lower()


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _email_domain(email: str) -> str:
    e = _norm(email)
    return e.split("@", 1)[1] if "@" in e else ""


def find_duplicate_candidates(
    df: pd.DataFrame, table_type: str
) -> list[dict[str, Any]]:
    """Deterministic pairwise scan for likely duplicates.

    Returns a list of {idx_a, idx_b, similarity, needs_claude, reason} dicts.
    - table_type='origination': pair on org-name similarity, boosted by shared email domain.
    - table_type='fundraising': pair on (LP, Contact) similarity. A firm with multiple
      distinct contacts is NOT a duplicate (the schema treats one row = one person).
    """
    out: list[dict[str, Any]] = []
    indices = df.index.tolist()
    for i_pos, i in enumerate(indices):
        for j in indices[i_pos + 1 :]:
            row_a, row_b = df.loc[i], df.loc[j]
            if table_type == "origination":
                name_sim = _similarity(row_a["Organization Name"], row_b["Organization Name"])
                same_domain = (
                    _email_domain(row_a["Contact Email"])
                    and _email_domain(row_a["Contact Email"])
                    == _email_domain(row_b["Contact Email"])
                )
                score = max(name_sim, 0.85 if same_domain and name_sim >= 0.4 else 0.0)
                reason_bits = [f"name {name_sim:.0%}"]
                if same_domain:
                    reason_bits.append("same email domain")
            else:  # fundraising
                lp_sim = _similarity(row_a["LP"], row_b["LP"])
                contact_sim = _similarity(row_a["Contact"], row_b["Contact"])
                # Require BOTH LP and contact to look similar — same firm + different
                # people is intentional (Barings has 2 contacts), not a dup.
                if lp_sim < 0.7 or contact_sim < 0.6:
                    continue
                score = min(lp_sim, contact_sim + 0.1)
                reason_bits = [
                    f"LP name {lp_sim:.0%}",
                    f"contact name {contact_sim:.0%}",
                ]
            if score >= DUP_CANDIDATE_THRESHOLD:
                out.append(
                    {
                        "idx_a": int(i),
                        "idx_b": int(j),
                        "similarity": round(score, 3),
                        "needs_claude": score < DUP_DEFINITE_THRESHOLD,
                        "reason": ", ".join(reason_bits),
                    }
                )
    out.sort(key=lambda c: -c["similarity"])
    return out


def _format_row_for_judge(row: pd.Series, table_type: str) -> str:
    if table_type == "origination":
        return (
            f"Organization Name: {row['Organization Name']}\n"
            f"Contact: {row['Contact Name']} <{row['Contact Email']}>\n"
            f"Status: {row['Current Status']}\n"
            f"Lead: {row['Lead']}\n"
            f"Location HQ: {row['Location HQ']}\n"
            f"Notes: {row['Notes']}"
        )
    return (
        f"LP: {row['LP']}\n"
        f"Contact: {row['Contact']} ({row['Contact Title']}) <{row['Contact Email']}>\n"
        f"Status - Fund II: {row['Status - Fund II']}\n"
        f"Lead: {row['Lead']}\n"
        f"Notes: {row['Notes']}"
    )


def judge_duplicate(
    row_a: pd.Series, row_b: pd.Series, table_type: str
) -> dict[str, Any]:
    """Ask Claude whether two rows are the same entity. Strict JSON in, out."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return {"error": "ANTHROPIC_API_KEY is not set in the environment."}

    name_key = "Organization Name" if table_type == "origination" else "LP"
    system = f"""You are a CRM data-quality assistant. Decide whether two rows represent the same {table_type} entity.

Respond with ONLY a single JSON object — no prose, no markdown fences:

{{
  "is_duplicate": boolean,
  "canonical_name": string,   // exact "{name_key}" of the row to KEEP (the more canonical / formal one); empty string if not a duplicate
  "reasoning": string         // one sentence
}}

Rules:
- For fundraising, a single firm with two different contact people is NOT a duplicate — only flag if it's the SAME person represented twice.
- canonical_name must exactly match the "{name_key}" value of one of the two rows."""

    user = f"Row A:\n{_format_row_for_judge(row_a, table_type)}\n\nRow B:\n{_format_row_for_judge(row_b, table_type)}"

    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=MODEL,
            max_tokens=512,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        raw_text = "".join(
            block.text for block in response.content if block.type == "text"
        )
        return _parse_response(raw_text)
    except json.JSONDecodeError as e:
        return {"error": f"Claude did not return valid JSON: {e}"}
    except anthropic.APIError as e:
        return {"error": f"Anthropic API error: {e}"}
    except Exception as e:
        return {"error": f"Unexpected error: {e}"}


# --- Ask the CRM (natural-language query) ----------------------------------


def answer_query(
    question: str,
    origination_df: pd.DataFrame,
    fundraising_df: pd.DataFrame,
) -> dict[str, Any]:
    """Answer a natural-language question over both tables.

    Returns {answer, matched_rows:[{table, name, why}], reasoning} or {"error": ...}.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return {"error": "ANTHROPIC_API_KEY is not set in the environment."}

    today = date.today()
    system = f"""You are a read-only analyst over a fund's CRM. Today is {today.isoformat()}.

Answer the user's question using ONLY the rows below. Respond with a single JSON object — no prose, no fences:

{{
  "answer": string,            // one to three sentences, plain English
  "matched_rows": [            // rows that support the answer; empty list if none
    {{
      "table": "origination" | "fundraising",
      "name": string,          // exact "Organization Name" or "LP" value
      "why": string            // one short clause explaining why this row matches
    }}
  ],
  "reasoning": string          // one sentence on how you interpreted the question
}}

Rules:
- Do not invent rows. Every entry in matched_rows must correspond to a row below.
- If the question is ambiguous, answer the most reasonable interpretation and state it in reasoning.
- Date math is allowed — e.g., "not contacted in 60 days" means last_contact < {today.isoformat()} - 60 days.

Origination records:
{_format_origination(origination_df)}

Fundraising records:
{_format_fundraising(fundraising_df)}
"""

    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=MODEL,
            max_tokens=1024,
            system=system,
            messages=[{"role": "user", "content": question}],
        )
        raw_text = "".join(
            block.text for block in response.content if block.type == "text"
        )
        return _parse_response(raw_text)
    except json.JSONDecodeError as e:
        return {"error": f"Claude did not return valid JSON: {e}"}
    except anthropic.APIError as e:
        return {"error": f"Anthropic API error: {e}"}
    except Exception as e:
        return {"error": f"Unexpected error: {e}"}


# --- Pipeline analytics (pure pandas, NO Claude calls) --------------------
#
# Linear progressions used for stage-to-stage conversion rates. Terminal /
# exit statuses (Aiga Pass, Developer Pass, Unresponsive, Non-Target,
# DO NOT CONTACT, Passed/*) are intentionally excluded — they're outcomes,
# not pipeline steps.

ORIGINATION_PIPELINE = [
    "Pending Response",
    "Screening",
    "Lead Pipeline",
    "Heads Up",
    "IC1",
    "IC2",
    "IC3",
    "IC4",
    "PFO",
    "Closed Investment",
]

FUNDRAISING_PIPELINE = [
    "Initial Contact – Shared Teaser Deck",
    "Initial Contact – Shared Both Decks",
    "Scheduled Initial Meeting",
    "2nd+ Meeting",
    "RFP Process/Submitted",
    "IC Approval Received",
]


def _pipeline_for(table_type: str) -> list[str]:
    if table_type == "origination":
        return ORIGINATION_PIPELINE
    if table_type == "fundraising":
        return FUNDRAISING_PIPELINE
    raise ValueError(f"Unknown table_type: {table_type!r}")


def _histories_for_type(
    history: dict[tuple[str, str], list[dict[str, str]]], table_type: str
) -> list[list[dict[str, str]]]:
    """Return the inner stage-list for every record of the given type."""
    if table_type not in ("origination", "fundraising"):
        raise ValueError(f"Unknown table_type: {table_type!r}")
    return [entries for (rtype, _name), entries in history.items() if rtype == table_type]


def _parse_iso(d: str):
    return date.fromisoformat(d)


def avg_days_per_stage(
    history: dict[tuple[str, str], list[dict[str, str]]], table_type: str
) -> dict[str, float]:
    """Average CLOSED days each record spent in a stage.

    A record's current (last) stage isn't counted — we don't know how long
    they'll stay there. Stages with no closed observations are omitted.
    """
    totals: dict[str, list[int]] = {}
    for entries in _histories_for_type(history, table_type):
        for i in range(len(entries) - 1):
            stage = entries[i]["status"]
            try:
                duration = (
                    _parse_iso(entries[i + 1]["date"]) - _parse_iso(entries[i]["date"])
                ).days
            except ValueError:
                continue
            if duration < 0:
                continue
            totals.setdefault(stage, []).append(duration)
    return {stage: sum(samples) / len(samples) for stage, samples in totals.items()}


def stage_conversion_rates(
    history: dict[tuple[str, str], list[dict[str, str]]], table_type: str
) -> list[dict[str, Any]]:
    """For each adjacent transition in the linear pipeline, what fraction of
    records that reached the from-stage went on to reach the to-stage.

    Each item: {from_stage, to_stage, reached_from, reached_to, rate}.
    rate is None if reached_from == 0.
    """
    pipeline = _pipeline_for(table_type)
    histories = _histories_for_type(history, table_type)
    out: list[dict[str, Any]] = []
    for i in range(len(pipeline) - 1):
        from_stage, to_stage = pipeline[i], pipeline[i + 1]
        reached_from = 0
        reached_to = 0
        for entries in histories:
            statuses = [e["status"] for e in entries]
            if from_stage not in statuses:
                continue
            reached_from += 1
            first_from = statuses.index(from_stage)
            if to_stage in statuses[first_from + 1 :]:
                reached_to += 1
        rate = (reached_to / reached_from) if reached_from > 0 else None
        out.append(
            {
                "from_stage": from_stage,
                "to_stage": to_stage,
                "reached_from": reached_from,
                "reached_to": reached_to,
                "rate": rate,
            }
        )
    return out


def avg_days_between(
    history: dict[tuple[str, str], list[dict[str, str]]],
    table_type: str,
    from_stage: str,
    to_stage: str,
) -> dict[str, Any]:
    """Mean days between two arbitrary stages, computed over records whose
    history contains both with from_stage occurring before to_stage."""
    durations: list[int] = []
    for entries in _histories_for_type(history, table_type):
        statuses = [e["status"] for e in entries]
        if from_stage not in statuses:
            continue
        first_from = statuses.index(from_stage)
        to_index = next(
            (idx for idx in range(first_from + 1, len(statuses)) if statuses[idx] == to_stage),
            None,
        )
        if to_index is None:
            continue
        try:
            duration = (
                _parse_iso(entries[to_index]["date"]) - _parse_iso(entries[first_from]["date"])
            ).days
        except ValueError:
            continue
        if duration < 0:
            continue
        durations.append(duration)
    if not durations:
        return {"avg_days": None, "sample_size": 0}
    return {"avg_days": sum(durations) / len(durations), "sample_size": len(durations)}


# --- Daily Digest (UC-X-03 / F-X-6) ----------------------------------------
#
# Deterministic computation (pure pandas) finds the overdue / stale records,
# then Claude writes a morning-briefing narrative over those exact lists.
# Numbers don't depend on the LLM; only the tone does.


def _try_iso(d: Any) -> date | None:
    s = str(d or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def find_overdue_followups(
    orig_df: pd.DataFrame,
    fund_df: pd.DataFrame,
    lead_filter: str | None = None,
    today: date | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Records whose Follow Up Date is in the past.

    Returns {"origination": [...], "fundraising": [...]}, each sorted by
    days_overdue descending. If lead_filter is set, only rows whose Lead
    matches (case-insensitive) are included.
    """
    today = today or date.today()
    lead_norm = lead_filter.strip().lower() if lead_filter else None

    out: dict[str, list[dict[str, Any]]] = {"origination": [], "fundraising": []}

    for _, r in orig_df.iterrows():
        if lead_norm and str(r["Lead"]).strip().lower() != lead_norm:
            continue
        fu = _try_iso(r["Follow Up Date"])
        if not fu or fu >= today:
            continue
        out["origination"].append(
            {
                "name": str(r["Organization Name"]),
                "lead": str(r["Lead"]),
                "status": str(r["Current Status"]),
                "follow_up": fu.isoformat(),
                "days_overdue": (today - fu).days,
                "contact": str(r["Contact Name"]),
            }
        )

    for _, r in fund_df.iterrows():
        if lead_norm and str(r["Lead"]).strip().lower() != lead_norm:
            continue
        fu = _try_iso(r["Follow Up Date"])
        if not fu or fu >= today:
            continue
        out["fundraising"].append(
            {
                "lp": str(r["LP"]),
                "contact": str(r["Contact"]),
                "lead": str(r["Lead"]),
                "tier": str(r["Tier"]),
                "status": str(r["Status - Fund II"]),
                "follow_up": fu.isoformat(),
                "days_overdue": (today - fu).days,
            }
        )

    out["origination"].sort(key=lambda x: -x["days_overdue"])
    out["fundraising"].sort(key=lambda x: -x["days_overdue"])
    return out


def find_stale_tier1(
    fund_df: pd.DataFrame,
    days_threshold: int = 60,
    lead_filter: str | None = None,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Tier-1 LP contacts whose Last Contact is older than the threshold.

    No status exclusions: a Tier-1 LP marked Passed/Reconnect is still
    useful to surface as a "circle back" reminder.
    """
    today = today or date.today()
    lead_norm = lead_filter.strip().lower() if lead_filter else None
    cutoff = today

    out: list[dict[str, Any]] = []
    for _, r in fund_df.iterrows():
        if str(r["Tier"]).strip() != "1":
            continue
        if lead_norm and str(r["Lead"]).strip().lower() != lead_norm:
            continue
        last = _try_iso(r["Last Contact"])
        if last is None:
            continue
        days = (cutoff - last).days
        if days < days_threshold:
            continue
        out.append(
            {
                "lp": str(r["LP"]),
                "contact": str(r["Contact"]),
                "lead": str(r["Lead"]),
                "status": str(r["Status - Fund II"]),
                "last_contact": last.isoformat(),
                "days_since_contact": days,
            }
        )

    out.sort(key=lambda x: -x["days_since_contact"])
    return out


def generate_digest(
    lead_name: str | None,
    overdue: dict[str, list[dict[str, Any]]],
    stale_tier1: list[dict[str, Any]],
    today: date | None = None,
) -> dict[str, Any]:
    """Claude writes a morning briefing over the precomputed lists.

    Returns {headline, summary, action_items: [str]} or {"error": ...}.
    Claude only narrates — it does not invent or reorder rows.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return {"error": "ANTHROPIC_API_KEY is not set in the environment."}

    today = today or date.today()
    scope = lead_name if lead_name else "the team"
    payload = {
        "today": today.isoformat(),
        "scope": scope,
        "overdue_followups_origination": overdue.get("origination", []),
        "overdue_followups_fundraising": overdue.get("fundraising", []),
        "stale_tier1_lps": stale_tier1,
    }

    system = f"""You are writing a short morning briefing for {scope} at a fund (Aiga Capital Partners). Today is {today.isoformat()}.

You receive a JSON payload of records that are objectively overdue or stale (computed deterministically — these counts are correct, do not recompute). Write a calm, factual executive briefing.

Respond with ONLY a single JSON object — no prose, no markdown fences:

{{
  "headline": string,            // one short line, e.g. "3 follow-ups overdue, 1 Tier 1 LP stale"
  "summary": string,             // 2-3 sentences, plain English, conversational but professional
  "action_items": [string]       // up to 6 short imperative sentences, most urgent first
}}

Rules:
- Only reference records that appear in the payload. Do NOT invent names.
- Use the person's first name in the greeting if the scope is a single name.
- If both lists are empty, congratulate them on a clean inbox and return an empty action_items list.
- Keep action items concrete: name the record + the action (e.g. "Call Summit Pension — 179 days since last contact").
- Do not restate the numbers in both headline and summary; vary the framing.
"""

    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=MODEL,
            max_tokens=1024,
            system=system,
            messages=[{"role": "user", "content": json.dumps(payload, indent=2)}],
        )
        raw_text = "".join(
            block.text for block in response.content if block.type == "text"
        )
        return _parse_response(raw_text)
    except json.JSONDecodeError as e:
        return {"error": f"Claude did not return valid JSON: {e}"}
    except anthropic.APIError as e:
        return {"error": f"Anthropic API error: {e}"}
    except Exception as e:
        return {"error": f"Unexpected error: {e}"}


# --- Personalized follow-up drafting (UC-O-02 / UC-F-02) -------------------


def _record_payload_for_draft(
    record_type: str,
    record_name: str,
    orig_df: pd.DataFrame,
    fund_df: pd.DataFrame,
    stage_history: dict | None,
) -> dict[str, Any] | None:
    """Locate the row and assemble a flat dict for the drafting prompt."""
    if record_type == "origination":
        rows = orig_df.index[orig_df["Organization Name"] == record_name].tolist()
        if not rows:
            return None
        r = orig_df.loc[rows[0]]
        payload = {
            "record_type": "origination",
            "name": str(r["Organization Name"]),
            "status": str(r["Current Status"]),
            "lead_owner": str(r["Lead"]),
            "sector": str(r["Sector"]),
            "location_hq": str(r["Location HQ"]),
            "contact_name": str(r["Contact Name"]),
            "contact_email": str(r["Contact Email"]),
            "last_contact": str(r["Last Contact Date"]),
            "follow_up_date": str(r["Follow Up Date"]),
            "notes": str(r["Notes"]),
        }
    elif record_type == "fundraising":
        rows = fund_df.index[fund_df["LP"] == record_name].tolist()
        if not rows:
            return None
        r = fund_df.loc[rows[0]]
        payload = {
            "record_type": "fundraising",
            "name": str(r["LP"]),
            "status": str(r["Status - Fund II"]),
            "lead_owner": str(r["Lead"]),
            "tier": str(r["Tier"]),
            "firm_category": str(r["Firm Cat."]),
            "consultant": str(r["Consultant"]),
            "contact_name": str(r["Contact"]),
            "contact_title": str(r["Contact Title"]),
            "contact_email": str(r["Contact Email"]),
            "last_contact": str(r["Last Contact"]),
            "follow_up_date": str(r["Follow Up Date"]),
            "notes": str(r["Notes"]),
        }
    else:
        return None

    if stage_history:
        history_entries = stage_history.get((record_type, record_name), [])
        if history_entries:
            payload["stage_history"] = history_entries
    return payload


def draft_followup_email(
    record_type: str,
    record_name: str,
    orig_df: pd.DataFrame,
    fund_df: pd.DataFrame,
    purpose: str | None = None,
    stage_history: dict | None = None,
) -> dict[str, Any]:
    """Draft a personalized follow-up email for one record.

    Returns {subject, body, recipient_name, recipient_email, tone, reasoning}
    or {"error": ...}.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return {"error": "ANTHROPIC_API_KEY is not set in the environment."}

    record = _record_payload_for_draft(
        record_type, record_name, orig_df, fund_df, stage_history
    )
    if record is None:
        return {"error": f"No {record_type} record found for {record_name!r}."}

    purpose_clause = (
        f"The Aiga team member wants the email to: {purpose.strip()}"
        if purpose and purpose.strip()
        else "The Aiga team member did not specify a purpose — infer one from the record's current status and recent notes."
    )

    system = f"""You are drafting a personalized follow-up email on behalf of an Aiga Capital Partners team member to a CRM contact. Today is {date.today().isoformat()}.

{purpose_clause}

Tone guidance (you pick what fits the status):
- Pending Response / Screening / Initial Contact stages → discovery, relationship-building, warm.
- Lead Pipeline / Heads Up → light progress nudge.
- IC1-IC4 / 2nd+ Meeting / RFP → professional, momentum, specific next-step.
- PFO / IC Approval Received → closing / celebratory.
- Aiga Pass / Developer Pass / Passed/* → graceful "keep in touch" or warm re-engage; no pressure.
- Unresponsive / Unresponsive/Multiple Attempts → short, light final ping; offer to step back.

Respond with ONLY a single JSON object — no prose, no markdown fences:

{{
  "subject": string,                     // 4-9 words
  "body": string,                        // 3-5 sentences, plain text, no greeting block or signature — just the email content
  "recipient_name": string,              // first name only, taken from contact_name
  "recipient_email": string,             // exact contact_email from the record
  "tone": string,                        // one short phrase describing the tone you picked
  "reasoning": string                    // one sentence on why this approach fits this record
}}

Rules:
- Reference at least one specific detail from the record (status, notes, last_contact, or stage_history) so the email doesn't read generic.
- Sign off the body with "Best," or "Thanks," — DO NOT include the sender's name or title.
- Do NOT invent facts the record doesn't support (no fake meetings, no fake commitments).
- If the status is DO NOT CONTACT or similar, set subject="(no email recommended)" and body="" and explain in reasoning."""

    user = json.dumps(record, indent=2)

    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=MODEL,
            max_tokens=1024,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        raw_text = "".join(
            block.text for block in response.content if block.type == "text"
        )
        return _parse_response(raw_text)
    except json.JSONDecodeError as e:
        return {"error": f"Claude did not return valid JSON: {e}"}
    except anthropic.APIError as e:
        return {"error": f"Anthropic API error: {e}"}
    except Exception as e:
        return {"error": f"Unexpected error: {e}"}


# --- 24-hour meeting prep brief (UC-X-04) ---------------------------------


def generate_prep_brief(
    record_type: str,
    record_name: str,
    orig_df: pd.DataFrame,
    fund_df: pd.DataFrame,
    stage_history: dict | None = None,
    meeting_context: str | None = None,
) -> dict[str, Any]:
    """One-page brief for an upcoming meeting with one CRM contact.

    Returns {
        who_they_are,
        current_status_summary,
        recent_touchpoints: [{date, summary}],
        open_asks: [str],
        talking_points: [str],
        risks_or_watchouts: [str],
        reasoning
    } or {"error": ...}.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return {"error": "ANTHROPIC_API_KEY is not set in the environment."}

    record = _record_payload_for_draft(
        record_type, record_name, orig_df, fund_df, stage_history
    )
    if record is None:
        return {"error": f"No {record_type} record found for {record_name!r}."}

    if meeting_context and meeting_context.strip():
        context_clause = f"Meeting context: {meeting_context.strip()}"
    else:
        context_clause = "No specific meeting context was provided — assume a routine 30-minute check-in tomorrow."

    system = f"""You are preparing a senior team member at Aiga Capital Partners for a meeting tomorrow with one CRM contact. Today is {date.today().isoformat()}.

{context_clause}

You will receive a JSON payload describing the record (status, notes, dates, contact, and possibly a stage_history list of past status changes). Write a tight, factual one-page brief. The reader needs to walk into the meeting feeling caught up.

Respond with ONLY a single JSON object — no prose, no markdown fences:

{{
  "who_they_are": string,              // 2-3 sentences: firm or org, sector/tier, what they do, who the contact is
  "current_status_summary": string,    // 1-2 sentences placing them in the pipeline today (status + context)
  "recent_touchpoints": [               // up to 3, NEWEST FIRST. Sourced ONLY from stage_history entries and dated lines in notes. Do not invent.
    {{ "date": "YYYY-MM-DD", "summary": string }}
  ],
  "open_asks": [string],               // questions or requests THEY raised that we owe a response on, sourced from notes. Empty list if none.
  "talking_points": [string],          // 3-5 concrete things FOR THE AIGA TEAM MEMBER TO LEAD WITH, calibrated to their current status
  "risks_or_watchouts": [string],      // anything to be careful of (e.g. "passed previously — don't oversell"). Empty list if none.
  "reasoning": string                  // one sentence on how the brief was put together
}}

Rules:
- Do NOT invent touchpoints, asks, or facts not in the payload. If the record is sparse (single-entry history, empty notes), say so honestly in current_status_summary and lean talking_points toward discovery questions.
- Touchpoints come from stage_history + Notes only. Dates must match what's in the record.
- Calibrate tone of talking_points to status: IC stages → momentum + specifics; Pending/Screening → discovery; Aiga Pass / Passed-* → preserve relationship, no re-pitch; Unresponsive → "respect their silence, offer one easy off-ramp."
- Keep each list item to one short sentence."""

    user = json.dumps(record, indent=2)

    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=MODEL,
            max_tokens=1500,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        raw_text = "".join(
            block.text for block in response.content if block.type == "text"
        )
        return _parse_response(raw_text)
    except json.JSONDecodeError as e:
        return {"error": f"Claude did not return valid JSON: {e}"}
    except anthropic.APIError as e:
        return {"error": f"Anthropic API error: {e}"}
    except Exception as e:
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

"""Streamlit UI for the Mini Aiga CRM prototype."""

from datetime import date, datetime
from typing import Any

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

import agent  # noqa: E402  — imported after load_dotenv so the SDK sees the key
import data  # noqa: E402

ORIG_NAME_COL = "Organization Name"
ORIG_STATUS_COL = "Current Status"
ORIG_LAST_CONTACT_COL = "Last Contact Date"
FUND_NAME_COL = "LP"
FUND_STATUS_COL = "Status - Fund II"
FUND_LAST_CONTACT_COL = "Last Contact"
FOLLOWUP_COL = "Follow Up Date"
NOTES_COL = "Notes"


# --- Stage-history seed data ----------------------------------------------
# Sample multi-step histories so the Pipeline Analytics view isn't empty at
# demo time. The LAST entry of each list must equal the row's current status
# (the invariant _apply_proposal preserves). Every other row gets a single
# starter entry inferred from current state.

DEEP_SEED_ORIGINATION: dict[str, list[tuple[str, str]]] = {
    "BluEarth Renewables": [
        ("Lead Pipeline", "2026-03-20"),
        ("Heads Up",      "2026-04-22"),
        ("IC1",           "2026-05-10"),
    ],
    "Cascade Wind Partners": [
        ("Lead Pipeline", "2026-02-25"),
        ("Heads Up",      "2026-03-25"),
        ("IC1",           "2026-04-25"),
        ("IC2",           "2026-05-25"),
    ],
    "Sunwave Power": [
        ("Pending Response", "2026-04-15"),
        ("Screening",        "2026-05-01"),
        ("Lead Pipeline",    "2026-05-18"),
    ],
    "EVolve Mobility": [
        ("Screening",      "2025-11-05"),
        ("IC1",            "2025-12-10"),
        ("Developer Pass", "2026-01-20"),
    ],
}

DEEP_SEED_FUNDRAISING: dict[str, list[tuple[str, str]]] = {
    "Maple Family Office": [
        ("Initial Contact – Shared Teaser Deck", "2026-02-15"),
        ("Initial Contact – Shared Both Decks",  "2026-03-05"),
        ("Scheduled Initial Meeting",            "2026-04-01"),
        ("2nd+ Meeting",                         "2026-04-25"),
        ("RFP Process/Submitted",                "2026-05-22"),
    ],
    "Cornerstone Endowment": [
        ("Initial Contact – Shared Teaser Deck", "2025-11-20"),
        ("Scheduled Initial Meeting",            "2025-12-15"),
        ("2nd+ Meeting",                         "2026-01-20"),
        ("Passed/Follow Up 2nd Close",           "2026-02-10"),
    ],
    "Summit Pension": [
        ("Initial Contact – Shared Teaser Deck", "2025-10-15"),
        ("Scheduled Initial Meeting",            "2025-11-10"),
        ("Passed/Reconnect Fund III",            "2025-12-05"),
    ],
}


def _seed_stage_history() -> dict[tuple[str, str], list[dict[str, str]]]:
    """Build initial stage_history from current DataFrames + deep seed rows."""
    today_iso = datetime.now().date().isoformat()
    history: dict[tuple[str, str], list[dict[str, str]]] = {}

    for _, row in st.session_state["origination"].iterrows():
        name = str(row[ORIG_NAME_COL])
        if name in DEEP_SEED_ORIGINATION:
            history[("origination", name)] = [
                {"status": s, "date": d} for s, d in DEEP_SEED_ORIGINATION[name]
            ]
        else:
            seed_date = str(row[ORIG_LAST_CONTACT_COL]).strip() or today_iso
            history[("origination", name)] = [
                {"status": str(row[ORIG_STATUS_COL]), "date": seed_date}
            ]

    for _, row in st.session_state["fundraising"].iterrows():
        name = str(row[FUND_NAME_COL])
        # Fundraising has multi-contact rows under the same LP — dedupe by name
        if ("fundraising", name) in history:
            continue
        if name in DEEP_SEED_FUNDRAISING:
            history[("fundraising", name)] = [
                {"status": s, "date": d} for s, d in DEEP_SEED_FUNDRAISING[name]
            ]
        else:
            seed_date = str(row[FUND_LAST_CONTACT_COL]).strip() or today_iso
            history[("fundraising", name)] = [
                {"status": str(row[FUND_STATUS_COL]), "date": seed_date}
            ]

    return history


def _ensure_state() -> None:
    data.load_csvs_into_session()
    st.session_state.setdefault("pending_proposal", None)
    st.session_state.setdefault("audit_log", [])
    st.session_state.setdefault("dedup_candidates", {"origination": [], "fundraising": []})
    if "stage_history" not in st.session_state:
        st.session_state["stage_history"] = _seed_stage_history()


def _find_row_index(df: pd.DataFrame, name_col: str, name: str) -> int | None:
    matches = df.index[df[name_col] == name].tolist()
    return matches[0] if matches else None


def _append_note(existing: str, new_note: str) -> str:
    existing = (existing or "").strip()
    if not existing:
        return new_note
    return f"{existing}\n{new_note}"


def _apply_proposal(proposal: dict[str, Any]) -> dict[str, Any] | None:
    """Mutate the right session-state DataFrame; return a changes dict for audit."""
    record_type = proposal.get("record_type")
    name = proposal.get("matched_record")
    if record_type == "origination":
        df = st.session_state["origination"]
        name_col, status_col, last_contact_col = (
            ORIG_NAME_COL,
            ORIG_STATUS_COL,
            ORIG_LAST_CONTACT_COL,
        )
    elif record_type == "fundraising":
        df = st.session_state["fundraising"]
        name_col, status_col, last_contact_col = (
            FUND_NAME_COL,
            FUND_STATUS_COL,
            FUND_LAST_CONTACT_COL,
        )
    else:
        return None

    idx = _find_row_index(df, name_col, name)
    if idx is None:
        return None

    today_iso = datetime.now().date().isoformat()
    changes: dict[str, dict[str, Any]] = {}

    # Status
    new_status = proposal.get("proposed_status")
    if new_status:
        before = df.at[idx, status_col]
        if before != new_status:
            df.at[idx, status_col] = new_status
            changes[status_col] = {"before": before, "after": new_status}
            # Stage history: append only when the status actually changed.
            history_key = (record_type, name)
            st.session_state["stage_history"].setdefault(history_key, [])
            st.session_state["stage_history"][history_key].append(
                {"status": new_status, "date": today_iso}
            )

    # Follow-up date
    new_followup = proposal.get("proposed_followup_date")
    if new_followup:
        before = df.at[idx, FOLLOWUP_COL]
        if before != new_followup:
            df.at[idx, FOLLOWUP_COL] = new_followup
            changes[FOLLOWUP_COL] = {"before": before, "after": new_followup}

    # Last contact (always bumped to today on approval)
    before_lc = df.at[idx, last_contact_col]
    if before_lc != today_iso:
        df.at[idx, last_contact_col] = today_iso
        changes[last_contact_col] = {"before": before_lc, "after": today_iso}

    # Note
    new_note = proposal.get("proposed_note")
    if new_note:
        before_notes = df.at[idx, NOTES_COL]
        after_notes = _append_note(before_notes, new_note)
        df.at[idx, NOTES_COL] = after_notes
        changes[NOTES_COL] = {"before": before_notes, "after": after_notes}

    return {"record_key": name, "changes": changes}


def _record_snapshot(proposal: dict[str, Any]) -> dict[str, Any] | None:
    record_type = proposal.get("record_type")
    name = proposal.get("matched_record")
    if record_type == "origination":
        df = st.session_state["origination"]
        idx = _find_row_index(df, ORIG_NAME_COL, name)
        if idx is None:
            return None
        row = df.loc[idx]
        return {
            "Status": row[ORIG_STATUS_COL],
            "Last Contact": row[ORIG_LAST_CONTACT_COL],
            "Follow Up": row[FOLLOWUP_COL],
            "Notes": row[NOTES_COL],
        }
    if record_type == "fundraising":
        df = st.session_state["fundraising"]
        idx = _find_row_index(df, FUND_NAME_COL, name)
        if idx is None:
            return None
        row = df.loc[idx]
        return {
            "Status": row[FUND_STATUS_COL],
            "Last Contact": row[FUND_LAST_CONTACT_COL],
            "Follow Up": row[FOLLOWUP_COL],
            "Notes": row[NOTES_COL],
        }
    return None


def _render_before_after(proposal: dict[str, Any]) -> None:
    if "error" in proposal:
        st.error(proposal["error"])
        return

    record_type = proposal.get("record_type")
    if record_type == "NEW":
        st.warning(
            "No existing record matched. NEW-record creation is a later "
            "milestone — for now, reject and add the record manually."
        )
        st.json(proposal)
        return

    snapshot = _record_snapshot(proposal)
    if snapshot is None:
        st.error(
            f"Claude proposed a match against \"{proposal.get('matched_record')}\" "
            f"but no such row exists in the {record_type} table."
        )
        st.json(proposal)
        return

    confidence = proposal.get("confidence", 0.0)
    st.markdown(
        f"**Matched:** `{proposal.get('matched_record')}` "
        f"({record_type}) · **Confidence:** {confidence:.0%}"
    )
    st.caption(proposal.get("reasoning", ""))

    proposed_note_preview = _append_note(snapshot["Notes"], proposal.get("proposed_note") or "")
    proposed = {
        "Status": proposal.get("proposed_status") or snapshot["Status"],
        "Last Contact": datetime.now().date().isoformat(),
        "Follow Up": proposal.get("proposed_followup_date") or snapshot["Follow Up"],
        "Notes": proposed_note_preview,
    }

    left, right = st.columns(2)
    with left:
        st.markdown("**Before**")
        for k, v in snapshot.items():
            st.write(f"**{k}:** {v if v != '' else '—'}")
    with right:
        st.markdown("**After (proposed)**")
        for k, v in proposed.items():
            changed = str(v) != str(snapshot[k])
            label = f"**{k}:**"
            value = v if v != "" else "—"
            if changed:
                st.markdown(f"{label} :green[{value}]")
            else:
                st.write(f"{label} {value}")


def _render_agent_tab() -> None:
    st.subheader("Auto-Update Agent")
    st.caption(
        "Paste an email or meeting note. Claude proposes a dated note + status. "
        "Nothing changes until you click Approve."
    )

    input_text = st.text_area("Email or meeting note", height=200, key="agent_input")

    process_col, clear_col, _ = st.columns([1, 1, 4])
    with process_col:
        process_clicked = st.button("Process", type="primary")
    with clear_col:
        if st.button("Clear pending"):
            st.session_state["pending_proposal"] = None

    if process_clicked:
        if not input_text.strip():
            st.warning("Paste something first.")
        else:
            with st.spinner("Asking Claude..."):
                result = agent.propose_update(
                    input_text,
                    st.session_state["origination"],
                    st.session_state["fundraising"],
                )
            st.session_state["pending_proposal"] = {
                "input_text": input_text,
                "claude_output": result,
            }

    pending = st.session_state.get("pending_proposal")
    if not pending:
        return

    st.divider()
    proposal = pending["claude_output"]
    _render_before_after(proposal)

    if "error" in proposal or proposal.get("record_type") == "NEW":
        return

    approve_col, reject_col, _ = st.columns([1, 1, 4])
    with approve_col:
        if st.button("Approve", type="primary", key="approve_btn"):
            applied = _apply_proposal(proposal)
            if applied is None:
                st.error("Could not apply — record not found.")
            else:
                st.session_state["audit_log"].append(
                    {
                        "timestamp": datetime.now().isoformat(timespec="seconds"),
                        "input_text": pending["input_text"],
                        "claude_output": proposal,
                        "record_key": applied["record_key"],
                        "changes": applied["changes"],
                    }
                )
                st.session_state["pending_proposal"] = None
                st.success(f"Updated {applied['record_key']}.")
                st.rerun()
    with reject_col:
        if st.button("Reject", key="reject_btn"):
            st.session_state["pending_proposal"] = None
            st.rerun()


EXAMPLE_QUERIES = [
    "Which Tier 1 LPs haven't been contacted in the last 60 days?",
    "List origination deals currently in IC1 or IC2.",
    "Which LPs has Albourne consulted on?",
    "Show developers I (Rory) own that are past their follow-up date.",
]


def _render_query_tab() -> None:
    st.subheader("Ask the CRM")
    st.caption(
        "Natural-language questions over both tables. Read-only — no records change."
    )

    if "query_result" not in st.session_state:
        st.session_state["query_result"] = None
    if "query_question" not in st.session_state:
        st.session_state["query_question"] = ""

    with st.expander("Example questions"):
        for q in EXAMPLE_QUERIES:
            if st.button(q, key=f"example_{hash(q)}"):
                st.session_state["query_question"] = q

    question = st.text_input(
        "Your question",
        value=st.session_state["query_question"],
        key="query_input",
    )

    ask_col, clear_col, _ = st.columns([1, 1, 4])
    with ask_col:
        ask_clicked = st.button("Ask", type="primary", key="ask_btn")
    with clear_col:
        if st.button("Clear", key="clear_query"):
            st.session_state["query_result"] = None
            st.session_state["query_question"] = ""
            st.rerun()

    if ask_clicked:
        if not question.strip():
            st.warning("Type a question first.")
        else:
            with st.spinner("Asking Claude..."):
                st.session_state["query_result"] = agent.answer_query(
                    question,
                    st.session_state["origination"],
                    st.session_state["fundraising"],
                )
                st.session_state["query_question"] = question

    result = st.session_state.get("query_result")
    if not result:
        return

    st.divider()
    if "error" in result:
        st.error(result["error"])
        return

    st.markdown(f"**Answer:** {result.get('answer', '')}")
    if result.get("reasoning"):
        st.caption(f"Interpretation: {result['reasoning']}")

    matched = result.get("matched_rows") or []
    if not matched:
        st.info("No matching records.")
        return

    rows = []
    for m in matched:
        table = m.get("table")
        name = m.get("name")
        why = m.get("why", "")
        df = (
            st.session_state["origination"]
            if table == "origination"
            else st.session_state["fundraising"]
        )
        name_col = ORIG_NAME_COL if table == "origination" else FUND_NAME_COL
        idx = _find_row_index(df, name_col, name)
        if idx is None:
            rows.append({"Table": table, "Name": name, "Why": why, "Status": "(not found)"})
            continue
        row = df.loc[idx]
        if table == "origination":
            rows.append(
                {
                    "Table": "origination",
                    "Name": name,
                    "Status": row[ORIG_STATUS_COL],
                    "Last Contact": row[ORIG_LAST_CONTACT_COL],
                    "Follow Up": row[FOLLOWUP_COL],
                    "Why": why,
                }
            )
        else:
            rows.append(
                {
                    "Table": "fundraising",
                    "Name": name,
                    "Status": row[FUND_STATUS_COL],
                    "Last Contact": row[FUND_LAST_CONTACT_COL],
                    "Follow Up": row[FOLLOWUP_COL],
                    "Why": why,
                }
            )
    st.dataframe(pd.DataFrame(rows), use_container_width=True)


ANALYTICS_DOMAIN_CONFIG = {
    "origination": {
        "pipeline": agent.ORIGINATION_PIPELINE,
        "all_statuses": agent.ORIGINATION_STATUSES,
        "label": "Origination",
        "headline_metrics": [
            ("Avg Lead Pipeline → IC1", "Lead Pipeline", "IC1", "days"),
            ("Heads Up → IC1 conversion", "Heads Up", "IC1", "rate"),
            ("IC1 → IC2 conversion", "IC1", "IC2", "rate"),
        ],
    },
    "fundraising": {
        "pipeline": agent.FUNDRAISING_PIPELINE,
        "all_statuses": agent.FUNDRAISING_STATUSES,
        "label": "Fundraising",
        "headline_metrics": [
            (
                "Avg Initial Contact → Scheduled Mtg",
                "Initial Contact – Shared Teaser Deck",
                "Scheduled Initial Meeting",
                "days",
            ),
            (
                "Scheduled Mtg → 2nd+ Meeting",
                "Scheduled Initial Meeting",
                "2nd+ Meeting",
                "rate",
            ),
            (
                "2nd+ Meeting → RFP Submitted",
                "2nd+ Meeting",
                "RFP Process/Submitted",
                "rate",
            ),
        ],
    },
}


def _conversion_rate(rates: list[dict[str, Any]], from_stage: str, to_stage: str) -> float | None:
    for r in rates:
        if r["from_stage"] == from_stage and r["to_stage"] == to_stage:
            return r["rate"]
    return None


def _days_between(history, table_type: str, from_stage: str, to_stage: str) -> float | None:
    return agent.avg_days_between(history, table_type, from_stage, to_stage)["avg_days"]


def _render_analytics_tab() -> None:
    st.subheader("Pipeline Analytics")
    st.caption(
        "Stage history is retained for every status change. Numbers below are pure "
        "pandas — no LLM in the loop."
    )

    domain = st.radio(
        "Domain",
        options=["origination", "fundraising"],
        horizontal=True,
        format_func=lambda v: ANALYTICS_DOMAIN_CONFIG[v]["label"],
        key="analytics_domain",
    )
    cfg = ANALYTICS_DOMAIN_CONFIG[domain]
    history = st.session_state["stage_history"]

    # Headline metrics
    avg_stage = agent.avg_days_per_stage(history, domain)
    conv_rates = agent.stage_conversion_rates(history, domain)

    metric_cols = st.columns(len(cfg["headline_metrics"]))
    for col, (label, from_s, to_s, kind) in zip(metric_cols, cfg["headline_metrics"]):
        with col:
            if kind == "days":
                v = _days_between(history, domain, from_s, to_s)
                st.metric(label, "—" if v is None else f"{v:.0f} days")
            else:
                v = _conversion_rate(conv_rates, from_s, to_s)
                st.metric(label, "—" if v is None else f"{v:.0%}")

    st.divider()

    # Avg time-in-stage bar chart, in pipeline order
    st.markdown("**Average time spent in each stage** (closed durations only)")
    pipeline = cfg["pipeline"]
    ordered = [(stage, avg_stage.get(stage)) for stage in pipeline]
    bar_data = pd.DataFrame(
        {"avg days": [v for _, v in ordered]},
        index=[stage for stage, _ in ordered],
    )
    if bar_data["avg days"].fillna(0).sum() == 0:
        st.info("No closed stage durations yet — approve a status change to populate.")
    else:
        st.bar_chart(bar_data)

    st.divider()

    # Conversion rates table
    st.markdown("**Stage-to-stage conversion**")
    conv_rows = []
    for r in conv_rates:
        conv_rows.append(
            {
                "From": r["from_stage"],
                "To": r["to_stage"],
                "Reached from": r["reached_from"],
                "Reached to": r["reached_to"],
                "Rate": "—" if r["rate"] is None else f"{r['rate']:.0%}",
            }
        )
    st.dataframe(pd.DataFrame(conv_rows), use_container_width=True, hide_index=True)

    st.divider()

    # Stage transition explorer (any two stages, any direction)
    st.markdown("**Stage transition explorer**")
    explorer_cols = st.columns(2)
    with explorer_cols[0]:
        from_stage = st.selectbox(
            "From stage",
            options=cfg["all_statuses"],
            key=f"explorer_from_{domain}",
        )
    with explorer_cols[1]:
        to_stage = st.selectbox(
            "To stage",
            options=cfg["all_statuses"],
            index=min(1, len(cfg["all_statuses"]) - 1),
            key=f"explorer_to_{domain}",
        )
    explorer = agent.avg_days_between(history, domain, from_stage, to_stage)
    if explorer["sample_size"] == 0:
        st.caption(f"No records have gone {from_stage!r} → {to_stage!r}.")
    else:
        st.caption(
            f"Average **{explorer['avg_days']:.1f} days** "
            f"across {explorer['sample_size']} record(s)."
        )

    st.divider()

    # Per-record timeline
    st.markdown("**Record timeline**")
    domain_records = sorted(
        name for (rtype, name) in history.keys() if rtype == domain
    )
    if not domain_records:
        st.info("No records in history yet.")
        return
    chosen = st.selectbox(
        "Record",
        options=domain_records,
        key=f"timeline_record_{domain}",
    )
    entries = history.get((domain, chosen), [])
    if not entries:
        st.caption("No history entries.")
        return
    timeline_rows = []
    for i, entry in enumerate(entries):
        if i == 0:
            days = "—"
        else:
            try:
                d = (
                    date.fromisoformat(entry["date"])
                    - date.fromisoformat(entries[i - 1]["date"])
                ).days
                days = f"{d} days"
            except ValueError:
                days = "—"
        timeline_rows.append(
            {"Step": i + 1, "Status": entry["status"], "Date": entry["date"], "Days from previous": days}
        )
    st.dataframe(pd.DataFrame(timeline_rows), use_container_width=True, hide_index=True)


def _all_leads() -> list[str]:
    leads = set()
    for col_df, col in (
        (st.session_state["origination"], "Lead"),
        (st.session_state["fundraising"], "Lead"),
    ):
        for v in col_df[col].tolist():
            v = str(v).strip()
            if v:
                leads.add(v)
    return sorted(leads)


def _render_digest_tab() -> None:
    st.subheader("Daily Digest")
    st.caption(
        "Deterministic: overdue follow-ups and stale Tier-1 contacts are computed "
        "from the data. Claude only writes the narrative — it cannot invent records."
    )

    st.session_state.setdefault("digest_result", None)

    leads = ["All"] + _all_leads()
    cols = st.columns([2, 2, 1])
    with cols[0]:
        lead_choice = st.selectbox("Scope", options=leads, key="digest_lead")
    with cols[1]:
        threshold = st.slider(
            "Tier-1 stale threshold (days)", min_value=7, max_value=180, value=60, step=1
        )
    with cols[2]:
        st.write("")
        st.write("")
        generate_clicked = st.button("Generate", type="primary", key="digest_generate")

    if generate_clicked:
        lead_filter = None if lead_choice == "All" else lead_choice
        overdue = agent.find_overdue_followups(
            st.session_state["origination"],
            st.session_state["fundraising"],
            lead_filter=lead_filter,
        )
        stale = agent.find_stale_tier1(
            st.session_state["fundraising"],
            days_threshold=threshold,
            lead_filter=lead_filter,
        )
        with st.spinner("Asking Claude to write the briefing..."):
            narrative = agent.generate_digest(
                lead_filter, overdue, stale
            )
        st.session_state["digest_result"] = {
            "lead": lead_choice,
            "overdue": overdue,
            "stale": stale,
            "narrative": narrative,
        }

    result = st.session_state["digest_result"]
    if not result:
        st.info("Pick a scope and click Generate.")
        return

    st.divider()
    narrative = result["narrative"]
    if "error" in narrative:
        st.error(narrative["error"])
    else:
        st.markdown(f"### {narrative.get('headline', '')}")
        st.markdown(narrative.get("summary", ""))
        action_items = narrative.get("action_items") or []
        if action_items:
            st.markdown("**Action items**")
            for item in action_items:
                st.markdown(f"- {item}")

    st.divider()
    st.caption(
        "Source data Claude was shown (trust-but-verify). The narrative above must "
        "only reference names that appear in these tables."
    )

    overdue = result["overdue"]
    total_overdue = len(overdue["origination"]) + len(overdue["fundraising"])
    with st.expander(f"Overdue follow-ups ({total_overdue})", expanded=total_overdue > 0):
        if overdue["origination"]:
            st.markdown("**Origination**")
            st.dataframe(
                pd.DataFrame(overdue["origination"]),
                use_container_width=True,
                hide_index=True,
            )
        if overdue["fundraising"]:
            st.markdown("**Fundraising**")
            st.dataframe(
                pd.DataFrame(overdue["fundraising"]),
                use_container_width=True,
                hide_index=True,
            )
        if total_overdue == 0:
            st.caption("None.")

    with st.expander(f"Stale Tier-1 LPs ({len(result['stale'])})", expanded=len(result["stale"]) > 0):
        if result["stale"]:
            st.dataframe(
                pd.DataFrame(result["stale"]),
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.caption("None.")


def _render_audit_tab() -> None:
    st.subheader("Audit Log")
    log = st.session_state.get("audit_log", [])
    if not log:
        st.info("No approved changes yet.")
        return
    for entry in reversed(log):
        with st.container(border=True):
            st.markdown(
                f"**{entry['timestamp']}** · `{entry['record_key']}`"
            )
            if entry["changes"]:
                for field, ba in entry["changes"].items():
                    st.write(f"**{field}:** {ba['before'] or '—'} → {ba['after']}")
            else:
                st.caption("No field changes recorded.")
            with st.expander("Raw input + Claude output"):
                st.markdown("**Input:**")
                st.code(entry["input_text"])
                st.markdown("**Claude output:**")
                st.json(entry["claude_output"])


DEDUP_TABLE_CONFIG = {
    "origination": {
        "name_col": ORIG_NAME_COL,
        "last_contact_col": ORIG_LAST_CONTACT_COL,
        "session_key": "origination",
    },
    "fundraising": {
        "name_col": FUND_NAME_COL,
        "last_contact_col": FUND_LAST_CONTACT_COL,
        "session_key": "fundraising",
    },
}


def _later_date(a: str, b: str) -> str:
    """Pick the later ISO date string. Empty/invalid loses."""
    a, b = (a or "").strip(), (b or "").strip()
    if not a:
        return b
    if not b:
        return a
    return max(a, b)  # ISO-8601 strings sort lexicographically


def _merge_rows(
    table_type: str, idx_keep: int, idx_drop: int
) -> dict[str, Any]:
    cfg = DEDUP_TABLE_CONFIG[table_type]
    df = st.session_state[cfg["session_key"]]
    keep_row = df.loc[idx_keep].copy()
    drop_row = df.loc[idx_drop].copy()

    before_snapshot = {
        "kept": keep_row.to_dict(),
        "dropped": drop_row.to_dict(),
    }

    # Merge notes
    notes_keep = (keep_row[NOTES_COL] or "").strip()
    notes_drop = (drop_row[NOTES_COL] or "").strip()
    if notes_drop and notes_drop != notes_keep:
        merged_notes = (
            f"{notes_keep}\n[merged from \"{drop_row[cfg['name_col']]}\"]: {notes_drop}"
            if notes_keep
            else f"[merged from \"{drop_row[cfg['name_col']]}\"]: {notes_drop}"
        )
        df.at[idx_keep, NOTES_COL] = merged_notes

    # Take more-recent dates
    df.at[idx_keep, cfg["last_contact_col"]] = _later_date(
        str(keep_row[cfg["last_contact_col"]]), str(drop_row[cfg["last_contact_col"]])
    )
    df.at[idx_keep, FOLLOWUP_COL] = _later_date(
        str(keep_row[FOLLOWUP_COL]), str(drop_row[FOLLOWUP_COL])
    )

    # Drop the duplicate row
    st.session_state[cfg["session_key"]] = df.drop(index=idx_drop).reset_index(drop=True)

    return {
        "record_key": str(keep_row[cfg["name_col"]]),
        "dropped_name": str(drop_row[cfg["name_col"]]),
        "before": before_snapshot,
        "after_notes": str(df.at[idx_keep, NOTES_COL])
        if idx_keep in df.index
        else None,
    }


def _render_candidate_card(
    table_type: str, position: int, candidate: dict[str, Any]
) -> None:
    cfg = DEDUP_TABLE_CONFIG[table_type]
    df = st.session_state[cfg["session_key"]]
    idx_a, idx_b = candidate["idx_a"], candidate["idx_b"]

    # Defensive: rows may have been merged already in this session
    if idx_a not in df.index or idx_b not in df.index:
        return

    row_a, row_b = df.loc[idx_a], df.loc[idx_b]

    with st.container(border=True):
        verdict = candidate.get("verdict")
        confidence_label = (
            "**High-confidence duplicate**"
            if not candidate["needs_claude"]
            else "**Possible duplicate**"
        )
        st.markdown(
            f"{confidence_label} · similarity **{candidate['similarity']:.0%}** · "
            f"_{candidate['reason']}_"
        )

        left, right = st.columns(2)
        with left:
            st.markdown(f"**Row A:** `{row_a[cfg['name_col']]}`")
            if table_type == "origination":
                st.caption(
                    f"{row_a['Contact Name']} <{row_a['Contact Email']}> · "
                    f"{row_a['Current Status']}"
                )
            else:
                st.caption(
                    f"{row_a['Contact']} <{row_a['Contact Email']}> · "
                    f"{row_a['Status - Fund II']}"
                )
        with right:
            st.markdown(f"**Row B:** `{row_b[cfg['name_col']]}`")
            if table_type == "origination":
                st.caption(
                    f"{row_b['Contact Name']} <{row_b['Contact Email']}> · "
                    f"{row_b['Current Status']}"
                )
            else:
                st.caption(
                    f"{row_b['Contact']} <{row_b['Contact Email']}> · "
                    f"{row_b['Status - Fund II']}"
                )

        # Need Claude's verdict in the gray zone before exposing merge buttons
        if candidate["needs_claude"] and verdict is None:
            if st.button("Ask Claude", key=f"judge_{table_type}_{position}"):
                with st.spinner("Asking Claude..."):
                    candidate["verdict"] = agent.judge_duplicate(row_a, row_b, table_type)
                st.rerun()
            return

        # Determine canonical: Claude's pick if available, else the longer name
        if verdict and not verdict.get("error"):
            if not verdict.get("is_duplicate", False):
                st.info(f"Claude says not a duplicate: {verdict.get('reasoning', '')}")
                if st.button("Dismiss", key=f"dismiss_{table_type}_{position}"):
                    candidate["dismissed"] = True
                    st.rerun()
                return
            canonical_name = verdict.get("canonical_name") or ""
            st.caption(f"Claude: {verdict.get('reasoning', '')}")
        elif verdict and verdict.get("error"):
            st.error(verdict["error"])
            return
        else:
            canonical_name = ""

        canonical_idx = (
            idx_a
            if canonical_name == row_a[cfg["name_col"]]
            else idx_b
            if canonical_name == row_b[cfg["name_col"]]
            else (idx_a if len(str(row_a[cfg["name_col"]])) >= len(str(row_b[cfg["name_col"]])) else idx_b)
        )
        drop_idx = idx_b if canonical_idx == idx_a else idx_a
        canonical_display = df.at[canonical_idx, cfg["name_col"]]
        drop_display = df.at[drop_idx, cfg["name_col"]]

        merge_col, skip_col, _ = st.columns([2, 1, 3])
        with merge_col:
            if st.button(
                f"Merge into '{canonical_display}'",
                key=f"merge_{table_type}_{position}",
                type="primary",
            ):
                result = _merge_rows(table_type, canonical_idx, drop_idx)
                st.session_state["audit_log"].append(
                    {
                        "timestamp": datetime.now().isoformat(timespec="seconds"),
                        "input_text": (
                            f"De-dup merge in {table_type}: "
                            f"dropped '{result['dropped_name']}' into '{result['record_key']}'"
                        ),
                        "claude_output": verdict or {"note": "deterministic high-similarity merge"},
                        "record_key": result["record_key"],
                        "changes": {
                            NOTES_COL: {
                                "before": result["before"]["kept"].get(NOTES_COL, ""),
                                "after": result["after_notes"] or "",
                            },
                            "dropped_row": {"before": result["dropped_name"], "after": "(removed)"},
                        },
                    }
                )
                candidate["merged"] = True
                st.success(f"Merged '{drop_display}' into '{canonical_display}'.")
                st.rerun()
        with skip_col:
            if st.button("Not a dup", key=f"skip_{table_type}_{position}"):
                candidate["dismissed"] = True
                st.rerun()


def _render_prep_tab() -> None:
    st.subheader("Meeting Prep Brief")
    st.caption(
        "One-page brief for a meeting tomorrow. Touchpoints come only from "
        "stage history and notes — Claude does not invent facts."
    )

    st.session_state.setdefault("current_brief", None)

    record_type = st.radio(
        "Domain",
        options=["origination", "fundraising"],
        horizontal=True,
        format_func=lambda v: "Origination" if v == "origination" else "Fundraising",
        key="prep_domain",
    )
    if record_type == "origination":
        record_names = sorted(st.session_state["origination"][ORIG_NAME_COL].unique().tolist())
    else:
        record_names = sorted(st.session_state["fundraising"][FUND_NAME_COL].unique().tolist())

    record_name = st.selectbox("Record", options=record_names, key="prep_record")
    meeting_context = st.text_input(
        "Meeting context (optional)",
        placeholder="e.g. 30 min Zoom tomorrow 10am · in-person at their office · IC2 readout",
        key="prep_context",
    )

    if st.button("Generate brief", type="primary", key="prep_generate_btn"):
        with st.spinner("Claude is drafting the brief..."):
            result = agent.generate_prep_brief(
                record_type=record_type,
                record_name=record_name,
                orig_df=st.session_state["origination"],
                fund_df=st.session_state["fundraising"],
                stage_history=st.session_state["stage_history"],
                meeting_context=meeting_context or None,
            )
        st.session_state["current_brief"] = {
            "record_type": record_type,
            "record_name": record_name,
            "meeting_context": meeting_context,
            "claude_output": result,
        }

    brief_state = st.session_state.get("current_brief")
    if not brief_state:
        st.info("Pick a record and click Generate brief.")
        return

    st.divider()
    brief = brief_state["claude_output"]
    if "error" in brief:
        st.error(brief["error"])
        return

    with st.container(border=True):
        st.markdown(f"### {brief_state['record_name']}")
        if brief_state["meeting_context"]:
            st.caption(f"Meeting: {brief_state['meeting_context']}")

        st.markdown("**Who they are**")
        st.write(brief.get("who_they_are", ""))

        st.markdown("**Current status**")
        st.write(brief.get("current_status_summary", ""))

        st.markdown("**Recent touchpoints**")
        touchpoints = brief.get("recent_touchpoints") or []
        if touchpoints:
            for tp in touchpoints:
                st.markdown(f"- **{tp.get('date', '—')}** — {tp.get('summary', '')}")
        else:
            st.caption("No touchpoints on record.")

        st.markdown("**Open asks**")
        asks = brief.get("open_asks") or []
        if asks:
            for a in asks:
                st.markdown(f"- {a}")
        else:
            st.caption("None.")

        st.markdown("**Suggested talking points**")
        points = brief.get("talking_points") or []
        if points:
            for i, p in enumerate(points, 1):
                st.markdown(f"{i}. {p}")
        else:
            st.caption("None proposed.")

        watchouts = brief.get("risks_or_watchouts") or []
        if watchouts:
            st.markdown("**Watchouts**")
            for w in watchouts:
                st.markdown(f"- {w}")

        st.divider()
        st.caption(f"_How this was put together:_ {brief.get('reasoning', '')}")

    if st.button("Clear brief", key="prep_clear_btn"):
        st.session_state["current_brief"] = None
        st.rerun()


def _send_draft(
    record_type: str, record_name: str, subject: str, edited_body: str
) -> dict[str, Any] | None:
    """Mark a draft as sent: append note, bump Last Contact, audit. No status change."""
    if record_type == "origination":
        df = st.session_state["origination"]
        name_col = ORIG_NAME_COL
        last_contact_col = ORIG_LAST_CONTACT_COL
    elif record_type == "fundraising":
        df = st.session_state["fundraising"]
        name_col = FUND_NAME_COL
        last_contact_col = FUND_LAST_CONTACT_COL
    else:
        return None

    idx = _find_row_index(df, name_col, record_name)
    if idx is None:
        return None

    today = datetime.now().date()
    today_short = f"{today.month}/{today.day}/{today.strftime('%y')}"
    today_iso = today.isoformat()
    note_line = f"{today_short}: Sent followup — {subject}"

    before_notes = df.at[idx, NOTES_COL]
    after_notes = _append_note(before_notes, note_line)
    df.at[idx, NOTES_COL] = after_notes

    before_lc = df.at[idx, last_contact_col]
    df.at[idx, last_contact_col] = today_iso

    st.session_state["audit_log"].append(
        {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "input_text": f"Drafted + sent email to {record_name} (subject: {subject})",
            "claude_output": {"action": "draft_sent", "body": edited_body},
            "record_key": record_name,
            "changes": {
                NOTES_COL: {"before": before_notes, "after": after_notes},
                last_contact_col: {"before": before_lc, "after": today_iso},
            },
        }
    )
    return {"record_key": record_name}


def _render_drafts_tab() -> None:
    st.subheader("Drafts")
    st.caption(
        "Claude drafts a personalized follow-up using the record's status, "
        "notes, and stage history. Nothing leaves the app — Mark as sent "
        "records the action and bumps Last Contact."
    )

    st.session_state.setdefault("current_draft", None)

    record_type = st.radio(
        "Domain",
        options=["origination", "fundraising"],
        horizontal=True,
        format_func=lambda v: "Origination" if v == "origination" else "Fundraising",
        key="drafts_domain",
    )
    if record_type == "origination":
        record_names = sorted(st.session_state["origination"][ORIG_NAME_COL].unique().tolist())
    else:
        record_names = sorted(st.session_state["fundraising"][FUND_NAME_COL].unique().tolist())

    record_name = st.selectbox("Record", options=record_names, key="drafts_record")
    purpose = st.text_input(
        "Purpose (optional)",
        placeholder="e.g. confirm IC2 timing · re-engage after silence · share updated model",
        key="drafts_purpose",
    )

    draft_col, regen_col, _ = st.columns([1, 1, 4])
    with draft_col:
        draft_clicked = st.button("Draft email", type="primary", key="drafts_draft_btn")
    with regen_col:
        regen_clicked = st.button("Regenerate", key="drafts_regen_btn")

    if draft_clicked or regen_clicked:
        with st.spinner("Claude is drafting..."):
            result = agent.draft_followup_email(
                record_type=record_type,
                record_name=record_name,
                orig_df=st.session_state["origination"],
                fund_df=st.session_state["fundraising"],
                purpose=purpose or None,
                stage_history=st.session_state["stage_history"],
            )
        st.session_state["current_draft"] = {
            "record_type": record_type,
            "record_name": record_name,
            "purpose": purpose,
            "claude_output": result,
        }

    draft = st.session_state.get("current_draft")
    if not draft:
        st.info("Pick a record and click Draft email.")
        return

    st.divider()
    claude_output = draft["claude_output"]
    if "error" in claude_output:
        st.error(claude_output["error"])
        return

    subject = claude_output.get("subject", "")
    body = claude_output.get("body", "")
    recipient_name = claude_output.get("recipient_name", "")
    recipient_email = claude_output.get("recipient_email", "")
    tone = claude_output.get("tone", "")
    reasoning = claude_output.get("reasoning", "")

    with st.container(border=True):
        st.markdown(f"**To:** {recipient_name} <{recipient_email}>")
        st.markdown(f"**Subject:** {subject}")
        edited_body = st.text_area(
            "Body (edit before sending if you like)",
            value=body,
            height=220,
            key=f"drafts_body_{draft['record_name']}",
        )
        st.caption(f"_Tone:_ {tone} · _{reasoning}_")

    send_col, discard_col, _ = st.columns([1, 1, 4])
    with send_col:
        if st.button("Mark as sent", type="primary", key="drafts_send_btn"):
            result = _send_draft(
                draft["record_type"], draft["record_name"], subject, edited_body
            )
            if result is None:
                st.error("Could not mark as sent — record not found.")
            else:
                st.session_state["current_draft"] = None
                st.success(f"Recorded sent email to {result['record_key']}.")
                st.rerun()
    with discard_col:
        if st.button("Discard", key="drafts_discard_btn"):
            st.session_state["current_draft"] = None
            st.rerun()


def _render_dedup_tab() -> None:
    st.subheader("De-dup detector")
    st.caption(
        "Fuzzy scan flags candidate duplicates. High-similarity pairs are proposed "
        "directly; gray-zone pairs get a Claude judgment. Nothing merges until you click."
    )

    table_type = st.radio(
        "Table to scan",
        options=["origination", "fundraising"],
        horizontal=True,
        format_func=lambda v: "Origination" if v == "origination" else "Fundraising",
        key="dedup_table_choice",
    )

    if st.button("Scan", type="primary", key="dedup_scan"):
        df = st.session_state[DEDUP_TABLE_CONFIG[table_type]["session_key"]]
        st.session_state["dedup_candidates"][table_type] = agent.find_duplicate_candidates(
            df, table_type
        )

    candidates = st.session_state["dedup_candidates"].get(table_type, [])
    active = [c for c in candidates if not c.get("merged") and not c.get("dismissed")]
    if not candidates:
        st.info("Click Scan to look for duplicate candidates.")
        return
    if not active:
        st.success("No remaining candidates. Re-scan if you've made changes.")
        return

    st.divider()
    for position, candidate in enumerate(candidates):
        if candidate.get("merged") or candidate.get("dismissed"):
            continue
        _render_candidate_card(table_type, position, candidate)


def _render_sidebar() -> None:
    with st.sidebar:
        st.markdown("### Demo controls")
        orig_count = len(st.session_state["origination"])
        fund_count = len(st.session_state["fundraising"])
        audit_count = len(st.session_state["audit_log"])
        st.caption(
            f"Origination: **{orig_count}** rows · "
            f"Fundraising: **{fund_count}** rows · "
            f"Audit: **{audit_count}** entries"
        )
        if st.button("Reset demo data", help="Reload both CSVs from disk and clear in-session state"):
            data.reset_session_data()
            st.session_state["pending_proposal"] = None
            st.session_state["audit_log"] = []
            st.session_state["dedup_candidates"] = {"origination": [], "fundraising": []}
            st.session_state["query_result"] = None
            st.session_state["digest_result"] = None
            st.session_state["current_draft"] = None
            st.session_state["current_brief"] = None
            st.session_state["stage_history"] = _seed_stage_history()
            st.success("Reset complete.")
            st.rerun()


def main() -> None:
    st.set_page_config(page_title="Mini Aiga CRM", layout="wide")
    st.title("Mini Aiga CRM")
    _ensure_state()
    _render_sidebar()

    (
        origination_tab,
        fundraising_tab,
        agent_tab,
        digest_tab,
        prep_tab,
        drafts_tab,
        dedup_tab,
        analytics_tab,
        query_tab,
        audit_tab,
    ) = st.tabs(
        [
            "Origination",
            "Fundraising",
            "Auto-Update Agent",
            "Daily Digest",
            "Meeting Prep",
            "Drafts",
            "De-dup",
            "Pipeline Analytics",
            "Ask the CRM",
            "Audit Log",
        ]
    )

    with origination_tab:
        st.subheader("Developer pipeline")
        st.dataframe(st.session_state["origination"], use_container_width=True)

    with fundraising_tab:
        st.subheader("LP pipeline (Fund II)")
        st.dataframe(st.session_state["fundraising"], use_container_width=True)

    with agent_tab:
        _render_agent_tab()

    with digest_tab:
        _render_digest_tab()

    with prep_tab:
        _render_prep_tab()

    with drafts_tab:
        _render_drafts_tab()

    with dedup_tab:
        _render_dedup_tab()

    with analytics_tab:
        _render_analytics_tab()

    with query_tab:
        _render_query_tab()

    with audit_tab:
        _render_audit_tab()


if __name__ == "__main__":
    main()

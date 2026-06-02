"""Streamlit UI for the Mini Aiga CRM prototype."""

from datetime import datetime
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


def _ensure_state() -> None:
    data.load_csvs_into_session()
    st.session_state.setdefault("pending_proposal", None)
    st.session_state.setdefault("audit_log", [])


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


def main() -> None:
    st.set_page_config(page_title="Mini Aiga CRM", layout="wide")
    st.title("Mini Aiga CRM")
    _ensure_state()

    origination_tab, fundraising_tab, agent_tab, audit_tab = st.tabs(
        ["Origination", "Fundraising", "Auto-Update Agent", "Audit Log"]
    )

    with origination_tab:
        st.subheader("Developer pipeline")
        st.dataframe(st.session_state["origination"], use_container_width=True)

    with fundraising_tab:
        st.subheader("LP pipeline (Fund II)")
        st.dataframe(st.session_state["fundraising"], use_container_width=True)

    with agent_tab:
        _render_agent_tab()

    with audit_tab:
        _render_audit_tab()


if __name__ == "__main__":
    main()

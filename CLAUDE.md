# Mini Aiga CRM — Project Context (CLAUDE.md)

## What this is
A working prototype of an AI-native CRM for a fund (Aiga Capital Partners). It is being built to **demo the core concept in an interview**, not to be a production system. It runs locally on sample CSV data. The point is to prove the central loop works end to end and that I can build it.

## The demo must show (end to end)
Paste an email or meeting note → the AI identifies the right record → it proposes a dated note + a status change → **a human approves** → the record updates → the change is logged.

## Cardinal rules (do not violate)
1. **Get one feature fully working before starting the next.** A rough app where the core loop runs beats a polished app with five half-built features.
2. **Draft-only.** The AI never changes a record without a human clicking "Approve."
3. **This is a demo, not production.** Do not add authentication, real integrations, hosting, or multi-user. Keep it simple.
4. **Commit to git after each working feature** so we can always roll back.

## Architecture — KEEP THESE SEPARATE
The logic is the valuable part that would survive into a real product; the UI and data layer are demo scaffolding that would later be swapped. So isolate them:

- **`agent.py`** — the brain. All prompts and all functions that call Claude (match a record, propose an update, detect duplicates, answer queries). **No UI code here.** Receives DataFrames + the stage_history dict from `app.py`; returns plain dicts. Does not know whether the data is backed by SQLite, Airtable, or anything else.
- **`app.py`** — the Streamlit UI only. Tabs, buttons, displaying tables and before/after cards. It calls functions from `agent.py` and writes mutations through the `DataStore`.
- **`data.py`** — the data layer, structured as a backend-agnostic `DataStore` interface (abstract base class) with a concrete `SQLiteDataStore` implementation today. There is a clearly-commented placeholder for `AirtableDataStore` — every method signature on `DataStore` takes/returns plain Python types or pandas DataFrames, so a real backend can drop in without touching `app.py` or `agent.py`.

### Data layer contract (the only thing the rest of the app sees)
- **`open_store() -> DataStore`** returns the configured store (today: `SQLiteDataStore` at `crm.sqlite` in the project root).
- **Reads** (all called from `_ensure_state` at the top of every Streamlit rerun, so the UI is always fresh and there is no in-memory cache to keep in sync):
  - `get_origination() -> DataFrame` (indexed by row id, columns match the CSV headers, empty cells as `""`).
  - `get_fundraising() -> DataFrame` (same shape rules).
  - `get_audit_log() -> list[dict]` (entries shaped exactly like the old in-memory list).
  - `get_stage_history() -> dict[(record_type, record_name) -> list[{status, date}]]`.
- **Writes** (the only mutation points in `app.py`):
  - `update_record(record_type, record_name, field_updates)` — updates the FIRST matching row by id ASC. Preserves the pre-existing "first match wins" behavior for fundraising LPs that have multiple rows.
  - `append_stage_history(record_type, record_name, status, date_iso)`.
  - `append_audit_log(entry)`.
  - `merge_records(record_type, keep_id, drop_id, merged_fields)` — takes ids (not names) because two rows can share a name; de-dup is how multi-row LPs get cleaned up.
- **Lifecycle:**
  - First run on an empty DB seeds from `origination_sample.csv` + `fundraising_sample.csv` and seeds `stage_history` (deep multi-step histories for 4 origination + 3 fundraising records; single starter entry for everything else).
  - **Sidebar Reset** calls `store.reset_and_seed()` — wipes all tables and re-seeds.
  - **CSVs are the immutable seed source.** They are never written to by the app. To start completely fresh: `rm crm.sqlite` and restart.

### Source of truth
The **database is authoritative.** The DataFrames in `st.session_state["origination"]` / `st.session_state["fundraising"]` are computed from the store at the top of every Streamlit rerun. The Approve / Merge / Mark-as-sent flows write to the DB then `st.rerun()`; the next rerun re-reads, the UI shows fresh data. There is no dual-write — the in-memory DataFrames are never mutated in place anymore.

## Data files & schema
- **`origination_sample.csv`** (developers; one row = one company). Columns: `Organization Name, Lead, Current Status, Sector, Last Contact Date, Follow Up Date, Contact Name, Contact Email, Location HQ, Notes`
- **`fundraising_sample.csv`** (investors/"LPs"; one row = one person, so a firm can appear on many rows). Columns: `LP, Contact, Contact Title, Lead, Tier, Firm Cat., Status - Fund II, Last Contact, Follow Up Date, Consultant, Contact Email, Notes`
- **`sample_inbox.md`** — sample emails/meeting notes to paste into the agent for demos.

## Canonical statuses (the AI must only propose these)
- **Origination:** Pending Response, Screening, Lead Pipeline, Heads Up, IC1, IC2, IC3, IC4, PFO, Aiga Pass, Developer Pass, Unresponsive, Non-Target, DO NOT CONTACT, Closed Investment.
- **Fundraising (Status - Fund II):** Initial Contact – Shared Teaser Deck, Initial Contact – Shared Both Decks, Scheduled Initial Meeting, 2nd+ Meeting, RFP Process/Submitted, IC Approval Received, Passed/No Follow Up, Passed/Follow Up 2nd Close, Passed/Follow Up 3rd Close, Passed/Follow Up 4th Close, Passed/Follow Up First Deal(s), Passed/Reconnect Fund III, Passed/RFP Process, Prev Pass/Following Up, Unresponsive/Multiple Attempts.

## Tech & conventions
- Python, **Streamlit**, pandas, the `anthropic` Python SDK.
- Use the **current Claude Sonnet model** via the Anthropic Messages API (check docs.claude.com for the exact model string).
- API key comes from the **`ANTHROPIC_API_KEY`** environment variable — never hard-code it.
- Every Claude call should return **strict JSON**; wrap the API call and the JSON parsing in `try/except` so a bad response shows an error message instead of crashing.
- Run with: `streamlit run app.py`.

## Working style (for Claude Code)
When I ask for a feature: implement it the simplest way that works, put any AI/logic in `agent.py`, keep `app.py` for UI only, and after building it tell me exactly how to test it.

## TODO — phased

### Phase 1 — Core (must work for the demo)
- [ ] Load both CSVs into session state; show them in "Origination" and "Fundraising" tabs.
- [ ] "Auto-Update Agent" tab: text box + Process button. Claude returns JSON: `matched_record` (org/LP name or "NEW"), `confidence` (0–1), `proposed_note` ("M/D/YY: summary"), `proposed_status` (or null), `proposed_followup_date` (YYYY-MM-DD or null), `reasoning` (one sentence).
- [ ] Show a before/after card with Approve / Reject. Draft-only — nothing changes until Approve.
- [ ] On Approve: append the note, update status/follow-up, and add an entry to an in-memory audit log (timestamp, input text, Claude output, what changed).
- [ ] "Audit Log" tab showing every change.

### Phase 2 — Stretch (only after Phase 1 fully works)
- [ ] De-dup detector: scan a table for likely duplicate orgs/LPs (fuzzy name match + Claude to judge the close calls), propose merges, human confirms. *(This mirrors a name-standardization engine I built at SelectQuote.)*
- [ ] "Ask the CRM": natural-language query box over both tables (e.g., "which Tier 1 LPs haven't been contacted in 60 days?").

### Phase 3 — Polish (only if time)
- [ ] Tidy the UI.
- [ ] Autonomy toggle (draft vs. auto) to illustrate the SOW's autonomy-level concept.
- [ ] Handle the "NEW"/unmatched-sender case by proposing a new record.

## Stage history + analytics (F-O-5, F-F-5)
Every status change must be timestamped and retained so we can answer questions like "average time from Lead Pipeline to IC1" and "IC1 → IC2 conversion rate."

- **Storage:** lives in the `stage_history` table in `crm.sqlite`. The UI reads it via `store.get_stage_history()` which returns a dict keyed by `(record_type, record_name)` -> chronological list of `{"status": str, "date": "YYYY-MM-DD"}` — same shape the rest of the app already expects. NOT stored in DataFrame cells.
- **Invariant:** the last entry's status always equals the record's current `Current Status` / `Status - Fund II`. Seeder enforces it; `_apply_proposal` preserves it.
- **The only mutation point:** when an approved proposal changes a record's status, `_apply_proposal` calls `store.append_stage_history(record_type, name, new_status, today_iso)`.
- **Analytics live in `agent.py`** and are pure pandas — no Claude calls. The exact pipeline math shouldn't depend on an LLM:
  - `avg_days_per_stage(history, table_type)` → `{stage: avg_days}` (closed durations only; the currently-active last entry doesn't contribute).
  - `stage_conversion_rates(history, table_type)` → list of `{from_stage, to_stage, reached_from, reached_to, rate}` for each adjacent pair in the linear pipeline.
  - `avg_days_between(history, table_type, from_stage, to_stage)` → `{avg_days, sample_size}`.
- **Linear pipelines** in `agent.py` (`ORIGINATION_PIPELINE`, `FUNDRAISING_PIPELINE`) define adjacency for conversion rates. Terminal/exit statuses (Aiga Pass, Developer Pass, Passed/*, Unresponsive, Non-Target, DO NOT CONTACT) are excluded — outcomes, not pipeline steps.
- **Demo seed:** 4 origination + 3 fundraising records get rich multi-step histories (see `DEEP_SEED_ORIGINATION` / `DEEP_SEED_FUNDRAISING` in `data.py`); every other row gets a single starter entry from current state. Reset re-seeds.
- **Pipeline Analytics tab:** domain picker, headline `st.metric`s, bar chart of avg time-in-stage (pipeline-ordered), conversion-rate table, stage-transition explorer (any two stages), per-record timeline.

## Daily Digest (UC-X-03 / F-X-6)
Morning briefing for a Lead (or "All"): what's overdue, who's gone cold. Same pattern as analytics — **deterministic math first, Claude narrates over the precomputed lists.** The numbers do not depend on the LLM; only the prose does.

- **Deterministic (pure pandas in `agent.py`):**
  - `find_overdue_followups(orig_df, fund_df, lead_filter=None, today=None)` → `{"origination": [...], "fundraising": [...]}`. Rows whose `Follow Up Date` is in the past; sorted by `days_overdue` desc.
  - `find_stale_tier1(fund_df, days_threshold=60, lead_filter=None, today=None)` → list of Tier-1 LPs whose `Last Contact` is older than the threshold. No status exclusions — a Passed/Reconnect LP is still a useful "circle back" reminder.
- **Claude narration:** `generate_digest(lead_name, overdue, stale_tier1, today=None)` → `{headline, summary, action_items: [str]}` or `{"error": ...}`. The Claude prompt is locked down: "do not invent records; only reference names that appear in the input."
- **Daily Digest tab UI:** scope dropdown (each unique `Lead` + "All"), stale-threshold slider (default 60 days), Generate button. Renders the headline, summary, and action items, then exposes the source rows in two collapsed expanders ("trust but verify").

## Personalized follow-up drafting (UC-O-02 / UC-F-02)
Draft-only by default — same trust model as the core loop. Claude writes; the human reviews and (optionally) edits inline; the human commits.

- **`agent.draft_followup_email(record_type, record_name, orig_df, fund_df, purpose=None, stage_history=None)`** → `{subject, body, recipient_name, recipient_email, tone, reasoning}` or `{"error": ...}`. Claude picks the tone from the record's status (Aiga Pass → warm wind-down; IC1-4 / 2nd+ Meeting → momentum; Passed/Reconnect → warm re-engage; etc.). The system prompt forbids inventing facts not in the record and requires referencing at least one specific detail.
- **Drafts tab:** domain + record picker, optional purpose nudge, Draft / Regenerate buttons. The body is shown in an editable `st.text_area` so the human can tweak before sending.
- **"Mark as sent" is the approve step:** appends `"M/D/YY: Sent followup — <subject>"` to `Notes`, bumps `Last Contact` to today, adds an audit entry. Does NOT change `Current Status` / `Status - Fund II` and does NOT append to `stage_history` — drafting a reply doesn't move the pipeline. Status changes still go through the Auto-Update Agent.

## 24-hour meeting prep brief (UC-X-04)
One record → one Claude call → a structured one-page brief for a meeting tomorrow. Read-only — no mutations, no audit log entry.

- **`agent.generate_prep_brief(record_type, record_name, orig_df, fund_df, stage_history=None, meeting_context=None)`** → `{who_they_are, current_status_summary, recent_touchpoints:[{date, summary}], open_asks:[str], talking_points:[str], risks_or_watchouts:[str], reasoning}` or `{"error": ...}`. Reuses `_record_payload_for_draft` to assemble the record payload (status, notes, dates, contact, stage_history).
- **No-fabrication rule:** the prompt forbids inventing touchpoints or asks — they must come from `stage_history` entries or dated lines in `Notes`. Sparse records get an honest "limited history" statement and discovery-oriented talking points.
- **Meeting Prep tab UI:** domain + record picker, optional meeting-context input, Generate button. Renders the brief as a single bordered card with one heading per section so it scans like a one-pager.

## Out of scope — do NOT build
- Real Gmail / Calendar / Drive integration, or any OAuth.
- A real Airtable backend (sample CSVs only).
- Hosting, scheduling, multi-user, security/compliance.
- The close-probability model or the news monitor.

## For the eventual production version (reference only — NOT now)
The path from this prototype to the real system swaps the scaffolding, not the brain: the `data.py` CSV layer → Airtable; the pasted text → a real Gmail connection (needs Google Workspace access provisioned via Aiga's MSP, Altourage); plus server-side scheduling and hardened logging. The `agent.py` logic carries over largely unchanged.

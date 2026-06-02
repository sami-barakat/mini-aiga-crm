"""Data layer: backend-agnostic DataStore interface + SQLite implementation.

The rest of the app talks to a `DataStore`. Records, audit log, and stage
history all live in the database — the in-memory DataFrames the UI uses
are re-read from the store on every Streamlit rerun, so there is no dual-
write to keep in sync.

The CSVs in this directory are the immutable seed source. They are read on
first run (empty DB) or when the sidebar Reset button calls
`store.reset_and_seed()`. They are never written back to.

To swap in Airtable later, implement the `AirtableDataStore(DataStore)`
placeholder at the bottom of this file. Every method signature must take
and return plain Python types or pandas DataFrames — no sqlite-specific
or Airtable-specific objects cross the boundary.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from abc import ABC, abstractmethod
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

DATA_DIR = Path(__file__).parent
ORIGINATION_CSV = DATA_DIR / "origination_sample.csv"
FUNDRAISING_CSV = DATA_DIR / "fundraising_sample.csv"
DB_PATH = DATA_DIR / "crm.sqlite"

# Column names must match the CSV headers exactly so DataFrames returned
# from the store carry the same shape the rest of the app already expects.
ORIGINATION_COLUMNS = [
    "Organization Name",
    "Lead",
    "Current Status",
    "Sector",
    "Last Contact Date",
    "Follow Up Date",
    "Contact Name",
    "Contact Email",
    "Location HQ",
    "Notes",
]
FUNDRAISING_COLUMNS = [
    "LP",
    "Contact",
    "Contact Title",
    "Lead",
    "Tier",
    "Firm Cat.",
    "Status - Fund II",
    "Last Contact",
    "Follow Up Date",
    "Consultant",
    "Contact Email",
    "Notes",
]

ORIG_NAME_COL = "Organization Name"
ORIG_STATUS_COL = "Current Status"
ORIG_LAST_CONTACT_COL = "Last Contact Date"
FUND_NAME_COL = "LP"
FUND_STATUS_COL = "Status - Fund II"
FUND_LAST_CONTACT_COL = "Last Contact"

# Deep-seed multi-step stage histories. The last entry in each list must
# equal the row's current status in the CSV — that invariant is what makes
# the seeded history consistent with the snapshot.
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


def _quote_cols(cols: list[str]) -> str:
    return ", ".join(f'"{c}"' for c in cols)


_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS origination (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    {", ".join(f'"{c}" TEXT' for c in ORIGINATION_COLUMNS)}
);

CREATE TABLE IF NOT EXISTS fundraising (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    {", ".join(f'"{c}" TEXT' for c in FUNDRAISING_COLUMNS)}
);

CREATE TABLE IF NOT EXISTS audit_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp     TEXT NOT NULL,
    record_key    TEXT,
    input_text    TEXT,
    claude_output TEXT,
    changes       TEXT
);

CREATE TABLE IF NOT EXISTS stage_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    record_type TEXT NOT NULL,
    record_name TEXT NOT NULL,
    status      TEXT NOT NULL,
    date        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_stage_history_record
    ON stage_history(record_type, record_name);
"""


class DataStore(ABC):
    """Backend-agnostic interface. Implementations: SQLiteDataStore today,
    AirtableDataStore (placeholder) later.

    Contract for every implementation:
    - get_origination / get_fundraising return DataFrames indexed by the
      backend's row id (so callers can pass that id back for mutations),
      with columns exactly matching ORIGINATION_COLUMNS / FUNDRAISING_COLUMNS,
      and empty cells as "" (NOT NaN).
    - update_record updates the FIRST row matching record_name (by id ASC).
      This preserves the pre-existing "first match wins" behavior used by
      _apply_proposal and _send_draft when an LP name has multiple rows.
    - merge_records takes ids (not names) because two rows can share a name.
    """

    # --- Reads ---
    @abstractmethod
    def get_origination(self) -> pd.DataFrame: ...

    @abstractmethod
    def get_fundraising(self) -> pd.DataFrame: ...

    @abstractmethod
    def get_audit_log(self) -> list[dict[str, Any]]: ...

    @abstractmethod
    def get_stage_history(self) -> dict[tuple[str, str], list[dict[str, str]]]: ...

    # --- Writes ---
    @abstractmethod
    def update_record(
        self, record_type: str, record_name: str, field_updates: dict[str, str]
    ) -> None: ...

    @abstractmethod
    def append_stage_history(
        self, record_type: str, record_name: str, status: str, date_iso: str
    ) -> None: ...

    @abstractmethod
    def append_audit_log(self, entry: dict[str, Any]) -> None: ...

    @abstractmethod
    def merge_records(
        self,
        record_type: str,
        keep_id: int,
        drop_id: int,
        merged_fields: dict[str, str],
    ) -> None: ...

    # --- Lifecycle ---
    @abstractmethod
    def reset_and_seed(self) -> None: ...


class SQLiteDataStore(DataStore):
    def __init__(self, db_path: Path = DB_PATH):
        self._db_path = Path(db_path)
        self._initialize()

    @contextlib.contextmanager
    def _conn(self):
        conn = sqlite3.connect(self._db_path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _initialize(self) -> None:
        """Create tables if absent; seed if origination is empty."""
        with self._conn() as conn:
            conn.executescript(_SCHEMA_SQL)
            cur = conn.execute("SELECT COUNT(*) FROM origination")
            if cur.fetchone()[0] == 0:
                self._seed(conn)

    def _seed(self, conn: sqlite3.Connection) -> None:
        """Load CSVs into origination/fundraising and seed stage history.

        Stage-history seed rule: deep-seeded records get their full multi-step
        history; every other record gets a single starter entry whose status
        is the row's current status and whose date is Last Contact (or today
        if empty). For records whose name appears in multiple rows (Aksia x2,
        Barings x2), only the FIRST row's status seeds the single entry —
        preserves the existing behavior; de-dup is still the tool to clean up.
        """
        orig_df = pd.read_csv(ORIGINATION_CSV).fillna("")
        fund_df = pd.read_csv(FUNDRAISING_CSV).fillna("")

        orig_df = orig_df[ORIGINATION_COLUMNS]
        fund_df = fund_df[FUNDRAISING_COLUMNS]
        orig_df.to_sql("origination", conn, if_exists="append", index=False)
        fund_df.to_sql("fundraising", conn, if_exists="append", index=False)

        today_iso = date.today().isoformat()
        rows: list[tuple[str, str, str, str]] = []

        seen_orig: set[str] = set()
        for _, row in orig_df.iterrows():
            name = str(row[ORIG_NAME_COL])
            if name in seen_orig:
                continue
            seen_orig.add(name)
            if name in DEEP_SEED_ORIGINATION:
                for status, d in DEEP_SEED_ORIGINATION[name]:
                    rows.append(("origination", name, status, d))
            else:
                seed_date = str(row[ORIG_LAST_CONTACT_COL]).strip() or today_iso
                rows.append(("origination", name, str(row[ORIG_STATUS_COL]), seed_date))

        seen_fund: set[str] = set()
        for _, row in fund_df.iterrows():
            name = str(row[FUND_NAME_COL])
            if name in seen_fund:
                continue
            seen_fund.add(name)
            if name in DEEP_SEED_FUNDRAISING:
                for status, d in DEEP_SEED_FUNDRAISING[name]:
                    rows.append(("fundraising", name, status, d))
            else:
                seed_date = str(row[FUND_LAST_CONTACT_COL]).strip() or today_iso
                rows.append(("fundraising", name, str(row[FUND_STATUS_COL]), seed_date))

        conn.executemany(
            "INSERT INTO stage_history (record_type, record_name, status, date) "
            "VALUES (?, ?, ?, ?)",
            rows,
        )

    @staticmethod
    def _table_for(record_type: str) -> tuple[str, str]:
        if record_type == "origination":
            return "origination", ORIG_NAME_COL
        if record_type == "fundraising":
            return "fundraising", FUND_NAME_COL
        raise ValueError(f"Unknown record_type: {record_type!r}")

    # --- Reads ---

    def get_origination(self) -> pd.DataFrame:
        with self._conn() as conn:
            df = pd.read_sql_query(
                'SELECT * FROM origination ORDER BY id', conn, index_col="id"
            )
        return df.fillna("")

    def get_fundraising(self) -> pd.DataFrame:
        with self._conn() as conn:
            df = pd.read_sql_query(
                'SELECT * FROM fundraising ORDER BY id', conn, index_col="id"
            )
        return df.fillna("")

    def get_audit_log(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT timestamp, record_key, input_text, claude_output, changes "
                "FROM audit_log ORDER BY id"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for ts, rkey, inp, claude_out, changes in rows:
            out.append(
                {
                    "timestamp": ts,
                    "record_key": rkey,
                    "input_text": inp,
                    "claude_output": json.loads(claude_out) if claude_out else {},
                    "changes": json.loads(changes) if changes else {},
                }
            )
        return out

    def get_stage_history(self) -> dict[tuple[str, str], list[dict[str, str]]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT record_type, record_name, status, date "
                "FROM stage_history ORDER BY id"
            ).fetchall()
        history: dict[tuple[str, str], list[dict[str, str]]] = {}
        for rtype, rname, status, d in rows:
            history.setdefault((rtype, rname), []).append({"status": status, "date": d})
        return history

    # --- Writes ---

    def update_record(
        self, record_type: str, record_name: str, field_updates: dict[str, str]
    ) -> None:
        if not field_updates:
            return
        table, name_col = self._table_for(record_type)
        set_clause = ", ".join(f'"{c}" = ?' for c in field_updates)
        params = list(field_updates.values()) + [record_name]
        with self._conn() as conn:
            cur = conn.execute(
                f'SELECT id FROM "{table}" WHERE "{name_col}" = ? ORDER BY id LIMIT 1',
                (record_name,),
            )
            row = cur.fetchone()
            if not row:
                return
            target_id = row[0]
            conn.execute(
                f'UPDATE "{table}" SET {set_clause} WHERE id = ?',
                list(field_updates.values()) + [target_id],
            )

    def append_stage_history(
        self, record_type: str, record_name: str, status: str, date_iso: str
    ) -> None:
        if record_type not in ("origination", "fundraising"):
            raise ValueError(f"Unknown record_type: {record_type!r}")
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO stage_history (record_type, record_name, status, date) "
                "VALUES (?, ?, ?, ?)",
                (record_type, record_name, status, date_iso),
            )

    def append_audit_log(self, entry: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO audit_log "
                "(timestamp, record_key, input_text, claude_output, changes) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    entry.get("timestamp"),
                    entry.get("record_key"),
                    entry.get("input_text"),
                    json.dumps(entry.get("claude_output", {}), default=str),
                    json.dumps(entry.get("changes", {}), default=str),
                ),
            )

    def merge_records(
        self,
        record_type: str,
        keep_id: int,
        drop_id: int,
        merged_fields: dict[str, str],
    ) -> None:
        table, _ = self._table_for(record_type)
        with self._conn() as conn:
            if merged_fields:
                set_clause = ", ".join(f'"{c}" = ?' for c in merged_fields)
                conn.execute(
                    f'UPDATE "{table}" SET {set_clause} WHERE id = ?',
                    list(merged_fields.values()) + [int(keep_id)],
                )
            conn.execute(f'DELETE FROM "{table}" WHERE id = ?', (int(drop_id),))

    # --- Lifecycle ---

    def reset_and_seed(self) -> None:
        with self._conn() as conn:
            for tbl in ("origination", "fundraising", "audit_log", "stage_history"):
                conn.execute(f"DELETE FROM {tbl}")
            # Reset autoincrement counters so ids stay small across resets.
            conn.execute(
                "DELETE FROM sqlite_sequence "
                "WHERE name IN ('origination','fundraising','audit_log','stage_history')"
            )
            self._seed(conn)


# class AirtableDataStore(DataStore):
#     """Future drop-in for production.
#
#     Implement every abstract method on DataStore against the Airtable REST
#     API. The shapes must match: DataFrames indexed by Airtable record id,
#     with the same column names as ORIGINATION_COLUMNS / FUNDRAISING_COLUMNS;
#     audit_log entries as dicts of {timestamp, record_key, input_text,
#     claude_output, changes}; stage_history as a dict keyed by
#     (record_type, record_name) -> chronological list of {status, date}.
#
#     The rest of the app does not change when this lands — open_store() is
#     the only call site that needs to choose between backends.
#     """


def open_store() -> DataStore:
    """Return the configured DataStore. Today: SQLite at DB_PATH."""
    return SQLiteDataStore(DB_PATH)

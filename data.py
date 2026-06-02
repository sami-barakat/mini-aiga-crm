"""Data layer: load CSVs into Streamlit session state and write edits back.

Kept intentionally small — in the real product this gets swapped for Airtable.
"""

from pathlib import Path

import pandas as pd
import streamlit as st

DATA_DIR = Path(__file__).parent
ORIGINATION_CSV = DATA_DIR / "origination_sample.csv"
FUNDRAISING_CSV = DATA_DIR / "fundraising_sample.csv"


def load_csvs_into_session() -> None:
    if "origination" not in st.session_state:
        st.session_state["origination"] = pd.read_csv(ORIGINATION_CSV).fillna("")
    if "fundraising" not in st.session_state:
        st.session_state["fundraising"] = pd.read_csv(FUNDRAISING_CSV).fillna("")


def save_csvs() -> None:
    st.session_state["origination"].to_csv(ORIGINATION_CSV, index=False)
    st.session_state["fundraising"].to_csv(FUNDRAISING_CSV, index=False)


def reset_session_data() -> None:
    """Force-reload both CSVs from disk into session state."""
    st.session_state["origination"] = pd.read_csv(ORIGINATION_CSV).fillna("")
    st.session_state["fundraising"] = pd.read_csv(FUNDRAISING_CSV).fillna("")

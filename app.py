"""Streamlit UI for the Mini Aiga CRM prototype."""

import streamlit as st

import data


def main() -> None:
    st.set_page_config(page_title="Mini Aiga CRM", layout="wide")
    st.title("Mini Aiga CRM")

    data.load_csvs_into_session()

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
        st.info("Auto-Update Agent — coming next milestone.")

    with audit_tab:
        st.info("Audit Log — coming next milestone.")


if __name__ == "__main__":
    main()

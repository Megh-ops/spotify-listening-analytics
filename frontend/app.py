"""Streamlit dashboard and natural-language analytics chat."""

from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

import anthropic
import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv

# Streamlit adds the app folder, not always the project root, to Python's import path.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from analytics_client import get_analytics_json
from frontend.assistant import run_chat_turn

load_dotenv()

API_BASE_URL = os.environ.get("LISTENING_API_URL", "http://127.0.0.1:8000").rstrip("/")
AI_PROVIDER = os.environ.get("AI_PROVIDER", "ollama").strip().lower()
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
if AI_PROVIDER == "ollama":
    AI_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:4b")
elif AI_PROVIDER == "anthropic":
    AI_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-5")
else:
    raise ValueError("AI_PROVIDER must be either 'ollama' or 'anthropic'.")

st.set_page_config(page_title="Listening History", page_icon="🎧", layout="wide")
st.markdown(
    """
    <style>
    .stApp {
        background:
            radial-gradient(ellipse at 12% 0%, rgba(29, 185, 84, 0.13), transparent 38%),
            #0e1117;
    }
    div[data-testid="stMetric"] {
        background: rgba(255, 255, 255, 0.045);
        border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 14px;
        padding: 16px 18px;
    }
    div[data-testid="stMetric"] label {
        color: #b7c1bd;
    }
    </style>
    """,
    unsafe_allow_html=True,
)
st.title("🎧 Listening History")
st.caption("A private dashboard and read-only AI analyst for your exported listening history.")


def fetch(path: str, params: dict[str, Any]) -> Any:
    """Read one analytics endpoint and show a useful UI error if it is unavailable."""
    try:
        return get_analytics_json(path, params, API_BASE_URL)
    except RuntimeError as error:
        st.error(str(error))
        st.stop()


def date_filters() -> dict[str, str] | None:
    use_dates = st.sidebar.checkbox("Filter by date", value=False)
    if not use_dates:
        return None

    start_date = st.sidebar.date_input("From", value=date(2019, 1, 1))
    end_date = st.sidebar.date_input("Through", value=date.today())
    if end_date < start_date:
        st.sidebar.error("The end date must be on or after the start date.")
        st.stop()
    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
    }


def show_bar_chart(
    title: str,
    rows: list[dict[str, Any]],
    label_column: str,
    value_column: str = "listening_hours",
) -> None:
    st.subheader(title)
    if not rows:
        st.info("No records to show for this selection.")
        return
    frame = pd.DataFrame(rows).dropna(subset=[label_column, value_column])
    if frame.empty:
        st.info("No records to show for this selection.")
        return
    frame[value_column] = pd.to_numeric(frame[value_column], errors="coerce")
    frame = frame.dropna(subset=[value_column]).sort_values(value_column)
    if frame.empty:
        st.info("No numeric values to show for this selection.")
        return

    chart = px.bar(
        frame,
        x=value_column,
        y=label_column,
        orientation="h",
        text=value_column,
        color=value_column,
        color_continuous_scale=["#285d43", "#1db954", "#8ce5a9"],
        hover_data={
            column: True
            for column in ("play_events", "unique_artists", "unique_items")
            if column in frame.columns
        },
        labels={
            value_column: "Listening hours",
            label_column: "",
            "play_events": "Play events",
        },
    )
    chart.update_traces(
        texttemplate="%{text:,.1f}h",
        textposition="outside",
        cliponaxis=False,
        marker_line_width=0,
    )
    chart.update_layout(
        template="plotly_dark",
        height=max(300, min(520, 48 * len(frame) + 100)),
        margin=dict(l=8, r=32, t=18, b=8),
        showlegend=False,
        coloraxis_showscale=False,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#e7eee9"),
        xaxis=dict(showgrid=True, gridcolor="rgba(255,255,255,0.10)", zeroline=False),
        yaxis=dict(showgrid=False, automargin=True),
    )
    st.plotly_chart(chart, width="stretch", config={"displayModeBar": False})
    with st.expander("View chart data"):
        st.dataframe(frame, width="stretch", hide_index=True)


def show_catalog_cards(
    title: str,
    rows: list[dict[str, Any]],
    name_column: str,
) -> None:
    if not rows:
        return
    st.subheader(title)
    for offset in range(0, len(rows), 4):
        cards = st.columns(4)
        for card, item in zip(cards, rows[offset : offset + 4]):
            with card:
                if item.get("image_url"):
                    st.image(item["image_url"], width=180)
                else:
                    st.caption("Artwork not available for this match.")
                st.markdown(f"**{item.get(name_column, 'Unknown')}**")
                if name_column == "album_name":
                    st.caption(
                        f"{item.get('artist_name', 'Unknown artist')} · "
                        f"{item.get('listening_hours', 0):,.1f} listening hours"
                    )
                    if item.get("release_date"):
                        st.caption(f"Released {item['release_date']}")
                else:
                    st.caption(
                        f"{item.get('listening_hours', 0):,.1f} listening hours · "
                        f"{item.get('play_events', 0):,} plays"
                    )
                if item.get("spotify_url"):
                    st.link_button(
                        "Open on Spotify", item["spotify_url"], width="stretch"
                    )


with st.sidebar:
    st.header("Data connection")
    st.caption(f"API: `{API_BASE_URL}`")
    health = fetch("/api/v1/health", {})
    st.success(f"Connected · {health['event_count']:,} events")
    st.caption("Date filters use UTC dates from the export.")
    filters = date_filters()

summary = fetch("/api/v1/summary", filters or {})
if summary["play_events"] == 0:
    st.warning("The database is empty. Import a Spotify history export before exploring.")

metric_columns = st.columns(4)
metric_columns[0].metric("Play events", f"{summary['play_events']:,}")
metric_columns[1].metric("Listening hours", f"{summary['listening_hours']:,.1f}")
metric_columns[2].metric("Unique artists", f"{summary['unique_artists']:,}")
metric_columns[3].metric("Unique tracks/items", f"{summary['unique_items']:,}")

yearly_rows = fetch("/api/v1/analytics/yearly", filters or {})
if yearly_rows:
    st.subheader("Listening by year")
    yearly_frame = pd.DataFrame(yearly_rows).dropna(subset=["year"])
    if not yearly_frame.empty:
        yearly_frame["year"] = yearly_frame["year"].astype(int).astype(str)
        chart = px.line(
            yearly_frame,
            x="year",
            y="listening_hours",
            markers=True,
            custom_data=["play_events", "unique_artists", "unique_items"],
            labels={"year": "Year", "listening_hours": "Listening hours"},
        )
        chart.update_traces(
            line=dict(color="#1db954", width=3),
            marker=dict(size=9, color="#8ce5a9", line=dict(width=2, color="#0e1117")),
            hovertemplate=(
                "<b>%{x}</b><br>Listening hours: %{y:,.1f}"
                "<br>Play events: %{customdata[0]:,}"
                "<br>Unique artists: %{customdata[1]:,}"
                "<br>Unique items: %{customdata[2]:,}"
                "<extra></extra>"
            ),
        )
        chart.update_layout(
            template="plotly_dark",
            height=360,
            margin=dict(l=8, r=20, t=18, b=8),
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            font=dict(color="#e7eee9"),
            xaxis=dict(showgrid=False, title=None),
            yaxis=dict(
                showgrid=True,
                gridcolor="rgba(255,255,255,0.10)",
                title="Listening hours",
                rangemode="tozero",
            ),
        )
        st.plotly_chart(chart, width="stretch", config={"displayModeBar": False})
        with st.expander("View yearly data"):
            st.dataframe(yearly_frame, width="stretch", hide_index=True)
    else:
        st.info("No timestamped records are available for this range.")

top_rows = fetch(
    "/api/v1/analytics/top-artists",
    {"limit": 20, **(filters or {})},
)
country_rows = fetch("/api/v1/analytics/by-country", filters or {})
device_rows = fetch("/api/v1/analytics/by-device", filters or {})
location_rows = fetch("/api/v1/analytics/by-location-period", filters or {})
artwork_unavailable_message = None
try:
    catalog = get_analytics_json(
        "/api/v1/spotify/enrichment",
        {"limit": 8, **(filters or {})},
        API_BASE_URL,
    )
except RuntimeError as error:
    error_message = str(error)
    if "HTTP 404" in error_message:
        artwork_unavailable_message = (
            "The running API needs a restart to load the Spotify artwork feature."
        )
    else:
        st.warning(f"Spotify artwork is unavailable right now: {error_message}")
        artwork_unavailable_message = None
    catalog = {"enabled": False, "message": None, "artists": [], "albums": []}

if artwork_unavailable_message:
    st.info(artwork_unavailable_message, icon="🎨")
elif catalog["enabled"]:
    show_catalog_cards("Artist artwork", catalog["artists"], "artist_name")
    show_catalog_cards("Album artwork", catalog["albums"], "album_name")
else:
    if catalog["message"]:
        st.info("Spotify artwork is optional. " + catalog["message"], icon="🎨")

left, right = st.columns(2)
with left:
    show_bar_chart("Top artists by listening time", top_rows[:10], "artist_name")
with right:
    show_bar_chart("Listening by device/platform", device_rows[:10], "device")

left, right = st.columns(2)
with left:
    st.caption(
        "Country is the value in Spotify's export; VPN use can make it differ from "
        "your physical location."
    )
    show_bar_chart("Listening by recorded country", country_rows[:10], "country")
with right:
    assigned_locations = [
        row for row in location_rows if row["location_period"] != "Unassigned"
    ]
    if assigned_locations:
        show_bar_chart(
            "Listening by configured location period",
            assigned_locations[:10],
            "location_period",
        )
    else:
        st.subheader("Listening by configured location period")
        st.info(
            "No location periods are configured yet. Add date ranges to compare "
            "listening preferences across places you have lived or traveled."
        )

st.divider()
st.header("Ask your listening history")
st.warning(
    (
        f"Chat uses Ollama at `{OLLAMA_BASE_URL}`. Keep this as localhost to run "
        "the model on this computer; raw listening rows and IP addresses are not "
        "available to the chat tools."
        if AI_PROVIDER == "ollama"
        else
        "Chat uses Anthropic's hosted API. Your question and the aggregate analytics "
        "needed to answer it are sent to Anthropic. Raw listening rows and IP addresses "
        "are not available to the chat tools."
    )
)
st.caption(f"Provider: `{AI_PROVIDER}` · Model: `{AI_MODEL}` · Tools are read-only.")

if "chat_display" not in st.session_state:
    st.session_state.chat_display = []
if "chat_messages" not in st.session_state:
    st.session_state.chat_messages = []

for message in st.session_state.chat_display:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])

question = st.chat_input("Ask about artists, listening time, years, country or device…")
if question:
    st.session_state.chat_display.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        try:
            with st.spinner(f"{AI_PROVIDER.title()} is generating your answer..."):
                messages, answer = run_chat_turn(
                    st.session_state.chat_messages,
                    question,
                    AI_PROVIDER,
                    AI_MODEL,
                    API_BASE_URL,
                    api_key=ANTHROPIC_API_KEY,
                    ollama_base_url=OLLAMA_BASE_URL,
                )
        except ValueError as error:
            st.error(str(error))
        except RuntimeError as error:
            st.error(str(error))
        except anthropic.APIError as error:
            st.error(f"{AI_PROVIDER.title()} chat request failed: {error}")
        else:
            st.markdown(answer)
            st.session_state.chat_messages = messages
            st.session_state.chat_display.append(
                {"role": "assistant", "content": answer}
            )

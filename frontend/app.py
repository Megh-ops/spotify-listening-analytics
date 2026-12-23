"""Streamlit dashboard and natural-language analytics chat."""

from __future__ import annotations

import os
import sys
from datetime import date
from html import escape
from math import ceil, expm1, log1p
from pathlib import Path
from typing import Any

import anthropic
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pycountry
import streamlit as st
from dotenv import load_dotenv
from plotly.subplots import make_subplots

# Streamlit adds the app folder, not always the project root, to Python's import path.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from analytics_client import get_analytics_json
from frontend.assistant import (
    fast_top_artists_year_answer,
    fast_top_tracks_answer,
    run_chat_turn,
)

load_dotenv()

API_BASE_URL = os.environ.get("LISTENING_API_URL", "http://127.0.0.1:8000").rstrip("/")
AI_PROVIDER = os.environ.get("AI_PROVIDER", "ollama").strip().lower()
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
if AI_PROVIDER == "ollama":
    AI_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:4b-instruct")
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
    .dashboard-card {
        min-height: 142px;
        padding: 18px 20px;
        border: 1px solid rgba(29, 185, 84, 0.22);
        border-radius: 16px;
        background: linear-gradient(
            145deg,
            rgba(29, 185, 84, 0.13),
            rgba(255, 255, 255, 0.035) 68%
        );
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
        overflow-wrap: anywhere;
    }
    .dashboard-card-label {
        color: #b7c1bd;
        font-size: 0.76rem;
        font-weight: 650;
        letter-spacing: 0.08em;
        text-transform: uppercase;
    }
    .dashboard-card-value {
        margin-top: 12px;
        color: #f2fff5;
        font-size: clamp(1.3rem, 2vw, 1.85rem);
        font-weight: 750;
        line-height: 1.15;
    }
    .dashboard-card-detail {
        margin-top: 10px;
        color: #b7c1bd;
        font-size: 0.84rem;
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


def show_stat_cards(cards: list[tuple[str, str, str, str]]) -> None:
    columns = st.columns(len(cards), gap="medium")
    for column, (icon, label, value, detail) in zip(columns, cards):
        safe_icon, safe_label = escape(icon), escape(label)
        safe_value, safe_detail = escape(value), escape(detail)
        with column:
            st.markdown(
                f"""
                <div class="dashboard-card">
                    <div class="dashboard-card-label">{safe_icon} {safe_label}</div>
                    <div class="dashboard-card-value">{safe_value}</div>
                    <div class="dashboard-card-detail">{safe_detail}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )


def format_utc_date(value: Any) -> str:
    if value is None:
        return "No date available"
    timestamp = pd.to_datetime(value, utc=True, errors="coerce")
    if pd.isna(timestamp):
        return "Unknown date"
    return timestamp.strftime("%d %B %Y").lstrip("0")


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
    description: str = "",
) -> None:
    with st.container(border=True):
        st.subheader(title)
        if description:
            st.caption(description)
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


def show_country_globe(rows: list[dict[str, Any]]) -> None:
    with st.container(border=True):
        st.subheader("Listening by recorded country")
        st.caption(
            "The export records a connection country, not confirmed physical location. "
            "VPN use can affect it. Hover over a highlighted country for details."
        )
        if not rows:
            st.info("No recorded-country data to show for this selection.")
            return

        frame = pd.DataFrame(rows).dropna(subset=["country", "listening_hours"]).copy()
        frame["country_code"] = frame["country"].astype(str).str.strip().str.upper()
        country_records = frame["country_code"].map(
            lambda code: pycountry.countries.get(alpha_2=code)
        )
        frame["country_iso3"] = country_records.map(
            lambda country: country.alpha_3 if country else None
        )
        frame["country_name"] = country_records.map(
            lambda country: country.name if country else None
        )
        frame["listening_hours"] = pd.to_numeric(
            frame["listening_hours"], errors="coerce"
        )
        frame = frame.dropna(subset=["listening_hours"])
        frame["log_listening_hours"] = frame["listening_hours"].map(log1p)
        mapped_frame = frame.dropna(subset=["country_name"])

        if mapped_frame.empty:
            st.info("No recognized country codes can be displayed on the globe.")
        else:
            chart = px.choropleth(
                mapped_frame,
                locations="country_iso3",
                locationmode="ISO-3",
                color="log_listening_hours",
                hover_name="country_name",
                hover_data={
                    "country_code": True,
                    "country_iso3": False,
                    "listening_hours": ":,.2f",
                    "play_events": ":,",
                    "unique_artists": ":,",
                    "log_listening_hours": False,
                },
                color_continuous_scale=["#285d43", "#1db954", "#8ce5a9"],
                labels={
                    "country_code": "Export code",
                    "listening_hours": "Listening hours",
                    "play_events": "Play events",
                    "unique_artists": "Unique artists",
                    "log_listening_hours": "Listening hours (log scale)",
                },
            )
            max_log_hours = float(mapped_frame["log_listening_hours"].max())
            tick_values = [
                tick for tick in range(ceil(max_log_hours) + 1) if tick <= max_log_hours
            ]
            chart.update_geos(
                projection_type="orthographic",
                showcoastlines=True,
                coastlinecolor="rgba(231, 238, 233, 0.45)",
                showcountries=True,
                countrycolor="rgba(231, 238, 233, 0.25)",
                showland=True,
                landcolor="#202a25",
                showocean=True,
                oceancolor="#101820",
                showframe=False,
                bgcolor="rgba(0, 0, 0, 0)",
                lataxis_showgrid=True,
                lonaxis_showgrid=True,
                lataxis_gridcolor="rgba(255, 255, 255, 0.08)",
                lonaxis_gridcolor="rgba(255, 255, 255, 0.08)",
            )
            chart.update_layout(
                template="plotly_dark",
                height=460,
                margin=dict(l=0, r=0, t=12, b=0),
                paper_bgcolor="rgba(0, 0, 0, 0)",
                font=dict(color="#e7eee9"),
                coloraxis_colorbar=dict(
                    title="Listening<br>hours",
                    tickmode="array",
                    tickvals=tick_values,
                    ticktext=[f"{expm1(tick):,.0f}" for tick in tick_values],
                ),
            )
            st.plotly_chart(chart, width="stretch", config={"displayModeBar": False})

        with st.expander("View country data"):
            display_frame = frame[
                ["country_code", "country_name", "listening_hours"]
            ].copy()
            display_frame["country_name"] = display_frame["country_name"].fillna(
                "Unknown / not mapped"
            )
            for column in ("play_events", "unique_artists"):
                if column in frame.columns:
                    display_frame[column] = frame[column]
            display_frame = display_frame.drop(columns="log_listening_hours", errors="ignore")
            st.dataframe(display_frame, width="stretch", hide_index=True)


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

yearly_rows = fetch("/api/v1/analytics/yearly", filters or {})
top_rows = fetch(
    "/api/v1/analytics/top-artists",
    {"limit": 20, **(filters or {})},
)
country_rows = fetch("/api/v1/analytics/by-country", filters or {})
device_rows = fetch("/api/v1/analytics/by-device", filters or {})
location_rows = fetch("/api/v1/analytics/by-location-period", filters or {})
ip_city_rows = fetch("/api/v1/analytics/by-ip-city", filters or {})

yearly_frame = pd.DataFrame(yearly_rows).dropna(subset=["year"])
if not yearly_frame.empty:
    yearly_frame["year"] = yearly_frame["year"].astype(int).astype(str)

period_start = format_utc_date(summary["first_played_at"])
period_end = format_utc_date(summary["last_played_at"])
st.caption(f"Listening period: {period_start} – {period_end} · UTC")

st.subheader("Your listening at a glance")
show_stat_cards(
    [
        ("▶", "Play events", f"{summary['play_events']:,}", "Recorded listening events"),
        (
            "◷",
            "Listening time",
            f"{summary['listening_hours']:,.1f} hours",
            f"About {summary['listening_hours'] / 24:,.1f} full days",
        ),
        ("♫", "Artists", f"{summary['unique_artists']:,}", "Distinct artist names"),
        ("▣", "Tracks & items", f"{summary['unique_items']:,}", "Distinct items in the export"),
    ]
)

highlights: list[tuple[str, str, str, str]] = []
if top_rows:
    artist = top_rows[0]
    highlights.append(
        (
            "🎤",
            "Top artist",
            str(artist["artist_name"]),
            f"{artist['listening_hours']:,.1f} listening hours",
        )
    )
if not yearly_frame.empty:
    peak_year = yearly_frame.loc[yearly_frame["listening_hours"].idxmax()]
    highlights.append(
        (
            "📈",
            "Busiest year",
            str(peak_year["year"]),
            f"{peak_year['listening_hours']:,.1f} listening hours",
        )
    )
if device_rows:
    top_device = max(device_rows, key=lambda row: row["listening_hours"])
    highlights.append(
        (
            "📱",
            "Top platform",
            str(top_device["device"]),
            f"{top_device['listening_hours']:,.1f} listening hours",
        )
    )
if country_rows:
    top_country = max(country_rows, key=lambda row: row["listening_hours"])
    highlights.append(
        (
            "🌍",
            "Top recorded country",
            str(top_country["country"]),
            f"{top_country['listening_hours']:,.1f} hours · VPN may affect this",
        )
    )
if highlights:
    st.subheader("Listening highlights")
    show_stat_cards(highlights)

if yearly_rows:
    st.subheader("Listening by year")
    if not yearly_frame.empty:
        chart = make_subplots(specs=[[{"secondary_y": True}]])
        chart.add_trace(
            go.Bar(
                x=yearly_frame["year"],
                y=yearly_frame["play_events"],
                name="Play events",
                marker_color="#3c78d8",
                customdata=yearly_frame[
                    ["listening_hours", "unique_artists", "unique_items"]
                ],
                hovertemplate=(
                    "<b>%{x}</b><br>Play events: %{y:,}"
                    "<br>Listening hours: %{customdata[0]:,.1f}"
                    "<br>Unique artists: %{customdata[1]:,}"
                    "<br>Unique items: %{customdata[2]:,}"
                    "<extra></extra>"
                ),
            ),
            secondary_y=False,
        )
        chart.add_trace(
            go.Scatter(
                x=yearly_frame["year"],
                y=yearly_frame["listening_hours"],
                name="Listening hours",
                mode="lines+markers",
                line=dict(color="#1db954", width=3),
                marker=dict(
                    size=9,
                    color="#8ce5a9",
                    line=dict(width=2, color="#0e1117"),
                ),
                customdata=yearly_frame[
                    ["play_events", "unique_artists", "unique_items"]
                ],
                hovertemplate=(
                    "<b>%{x}</b><br>Listening hours: %{y:,.1f}"
                    "<br>Play events: %{customdata[0]:,}"
                    "<br>Unique artists: %{customdata[1]:,}"
                    "<br>Unique items: %{customdata[2]:,}"
                    "<extra></extra>"
                ),
            ),
            secondary_y=True,
        )
        chart.update_layout(
            template="plotly_dark",
            height=360,
            margin=dict(l=8, r=20, t=18, b=8),
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            font=dict(color="#e7eee9"),
            legend=dict(orientation="h", y=1.08, x=0),
        )
        chart.update_xaxes(showgrid=False, title=None)
        chart.update_yaxes(
            title_text="Play events",
            showgrid=True,
            gridcolor="rgba(255,255,255,0.10)",
            rangemode="tozero",
            secondary_y=False,
        )
        chart.update_yaxes(
            title_text="Listening hours",
            showgrid=False,
            rangemode="tozero",
            secondary_y=True,
        )
        st.plotly_chart(chart, width="stretch", config={"displayModeBar": False})
        with st.expander("View yearly data"):
            st.dataframe(yearly_frame, width="stretch", hide_index=True)
    else:
        st.info("No timestamped records are available for this range.")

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
    show_bar_chart(
        "Top artists by listening time",
        top_rows[:10],
        "artist_name",
        description="Ranked by total hours across plays; hover or expand for play counts.",
    )
with right:
    show_bar_chart(
        "Listening by device/platform",
        device_rows[:10],
        "device",
        description="Platform labels come from the export and can vary by device or app version.",
    )

left, right = st.columns(2)
with left:
    show_country_globe(country_rows)
with right:
    if ip_city_rows:
        places = [
            {
                **row,
                "place": (
                    f"{row['city']}, {row['region']}"
                    if row["region"] != "Unknown"
                    else row["city"]
                ),
            }
            for row in sorted(
                ip_city_rows,
                key=lambda row: row["listening_hours"],
                reverse=True,
            )[:10]
        ]
        show_bar_chart(
            "Listening by estimated IP location",
            places,
            "place",
            description=(
                "Approximate city/region from local IP lookup. VPNs or proxies may "
                "show their exit location; raw IPs are not stored."
            ),
        )
    else:
        assigned_locations = [
            row for row in location_rows if row["location_period"] != "Unassigned"
        ]
        if assigned_locations:
            show_bar_chart(
                "Listening by configured location period",
                assigned_locations[:10],
                "location_period",
                description="Periods are labels you assign to date ranges in the configuration.",
            )
        else:
            with st.container(border=True):
                st.subheader("Listening by estimated IP location")
                st.caption(
                    "This uses a local GeoLite2 City database; estimates may reflect "
                    "a VPN or proxy exit location."
                )
                st.info(
                    "No city/region estimates are available yet. Enable local IP "
                    "geolocation and re-import to populate this chart. Raw IP "
                    "addresses will not be stored."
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

for message_index, message in enumerate(st.session_state.chat_display):
    with st.chat_message(message["role"]):
        st.markdown(message["content"])
        next_offset = message.get("top_tracks_next_offset")
        if next_offset is not None and st.button(
            "Show 20 more songs",
            key=f"show_more_top_tracks_{message_index}",
        ):
            try:
                with st.spinner("Loading more songs..."):
                    next_page = fast_top_tracks_answer(
                        message["top_tracks_query"],
                        API_BASE_URL,
                        offset=next_offset,
                    )
                if next_page is None:
                    raise RuntimeError("Unable to load the next top-songs page.")
                next_answer, has_more = next_page
            except ValueError as error:
                st.error(str(error))
            except RuntimeError as error:
                st.error(str(error))
            except anthropic.APIError as error:
                st.error(f"{AI_PROVIDER.title()} chat request failed: {error}")
            else:
                message["content"] += f"\n\n{next_answer}"
                if has_more:
                    message["top_tracks_next_offset"] = next_offset + 20
                else:
                    message.pop("top_tracks_next_offset")
                if (
                    st.session_state.chat_messages
                    and st.session_state.chat_messages[-1]["role"] == "assistant"
                    and isinstance(st.session_state.chat_messages[-1]["content"], str)
                ):
                    st.session_state.chat_messages[-1]["content"] += (
                        f"\n\n{next_answer}"
                    )
                st.rerun()

question = st.chat_input("Ask about songs, artists, listening time, years, country or device…")
if question:
    st.session_state.chat_display.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        top_tracks_has_more = False
        try:
            fast_artist_answer = fast_top_artists_year_answer(
                question,
                API_BASE_URL,
            )
            fast_track_answer = (
                None
                if fast_artist_answer is not None
                else fast_top_tracks_answer(question, API_BASE_URL)
            )
            if fast_artist_answer is not None:
                answer = fast_artist_answer
                messages = [
                    *st.session_state.chat_messages,
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": answer},
                ]
            elif fast_track_answer is None:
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
            else:
                answer, top_tracks_has_more = fast_track_answer
                messages = [
                    *st.session_state.chat_messages,
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": answer},
                ]
        except ValueError as error:
            st.error(str(error))
        except RuntimeError as error:
            st.error(str(error))
        except anthropic.APIError as error:
            st.error(f"{AI_PROVIDER.title()} chat request failed: {error}")
        else:
            st.markdown(answer)
            st.session_state.chat_messages = messages
            assistant_message = {"role": "assistant", "content": answer}
            if top_tracks_has_more:
                assistant_message["top_tracks_query"] = question
                assistant_message["top_tracks_next_offset"] = 20
            st.session_state.chat_display.append(assistant_message)
            if top_tracks_has_more:
                st.button(
                    "Show 20 more songs",
                    key=f"show_more_top_tracks_{len(st.session_state.chat_display) - 1}",
                )

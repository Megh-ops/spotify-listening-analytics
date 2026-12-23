"""Anthropic chat with a small allow-list of read-only analytics tools."""

from __future__ import annotations

import json
import re
from typing import Any

from anthropic import Anthropic

from analytics_client import get_analytics_json

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_listening_summary",
        "description": "Get total play events, unique artists/items, hours, and date range.",
        "input_schema": {
            "type": "object",
            "properties": {
                "start_date": {"type": "string", "description": "Inclusive YYYY-MM-DD date."},
                "end_date": {"type": "string", "description": "Inclusive YYYY-MM-DD date."},
            },
        },
    },
    {
        "name": "get_yearly_trends",
        "description": "Get play events, hours, distinct items and artists for each year.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_top_artists",
        "description": (
            "Get the artists with the most listening hours in a date range. "
            "For a named calendar year, use January 1 as start_date and December 31 "
            "as end_date."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                "start_date": {"type": "string", "description": "Inclusive YYYY-MM-DD date."},
                "end_date": {"type": "string", "description": "Inclusive YYYY-MM-DD date."},
            },
        },
    },
    {
        "name": "get_top_tracks",
        "description": (
            "Get separate top-song rankings by recorded play events and total "
            "listening hours, grouped by normalized title and artist. Matching "
            "ignores case, punctuation and extra spaces, and strips recognized "
            "trailing Live, Remix, Remastered or Radio Edit labels. Titles are not "
            "translated."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                "start_date": {"type": "string", "description": "Inclusive YYYY-MM-DD date."},
                "end_date": {"type": "string", "description": "Inclusive YYYY-MM-DD date."},
            },
        },
    },
    {
        "name": "get_country_summary",
        "description": "Summarize listens by the country recorded in the source export.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_device_summary",
        "description": "Summarize listens by the device/platform string in the export.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_location_period_summary",
        "description": "Summarize listens by user-configured date-to-location labels.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

SYSTEM_PROMPT = """
You are a careful analyst for the user's personal listening-history data.
Use the read-only analytics tools for data-specific answers. Never invent results.
The source country is the country recorded by the listening service and may be
affected by VPNs; do not present it as confirmed physical location. Device values
are source-export labels and may not identify an exact browser model.
For top songs, use the top-tracks tool and present both rankings it returns: by
recorded play events and by listening hours. Tracks are grouped by normalized title
and artist using limited version-label rules; titles are not translated.
For top artists in a named year, use the top-artists tool with that year's inclusive
January 1 through December 31 date range. Do not say that the data cannot provide
year-specific top artists.
Location-period labels are user-configured date labels, not GPS-confirmed places.
The tools return aggregate analytics, not raw listening events or IP addresses.
Explain uncertainty and say when the available tools cannot answer a question.
""".strip()

TOOL_PATHS = {
    "get_listening_summary": "/api/v1/summary",
    "get_yearly_trends": "/api/v1/analytics/yearly",
    "get_top_artists": "/api/v1/analytics/top-artists",
    "get_top_tracks": "/api/v1/analytics/top-tracks",
    "get_country_summary": "/api/v1/analytics/by-country",
    "get_device_summary": "/api/v1/analytics/by-device",
    "get_location_period_summary": "/api/v1/analytics/by-location-period",
}


_FAST_TOP_TRACKS_QUERY = re.compile(
    r"^\s*(?:(?:what\s+(?:are|is)(?:\s+the)?|show(?:\s+me)?|list|"
    r"give\s+me|display)\s+)?"
    r"(?:my\s+)?"
    r"(?:top\s*(?P<top_limit>\d+)?|most[\s-]+(?:played|listened(?:\s+to)?)"
    r"\s*(?P<most_limit>\d+)?)\s*(?:songs?|tracks?)"
    r"(?:\s+by\s+(?:listening\s+hours?|listening\s+time|"
    r"hours?\s+listened|time\s+listened))?\s*[?.!]*\s*$",
    re.IGNORECASE,
)

_FAST_TOP_ARTISTS_YEAR_QUERY = re.compile(
    r"^\s*(?:(?:what\s+(?:are|were|is)|who\s+(?:are|were)|show(?:\s+me)?|"
    r"list|give\s+me|display)\s+)?"
    r"(?:my\s+)?top\s*(?P<limit>\d+)?\s+artists?"
    r"\s+(?:in|for|during|of)\s+(?P<year>\d{4})"
    r"(?:\s+by\s+listening\s+hours?)?\s*[?.!]*\s*$",
    re.IGNORECASE,
)


def fast_top_artists_year_answer(question: str, api_base_url: str) -> str | None:
    """Answer simple top-artist questions for one calendar year directly."""
    match = _FAST_TOP_ARTISTS_YEAR_QUERY.fullmatch(question)
    if match is None:
        return None

    limit = int(match.group("limit")) if match.group("limit") else 10
    year = int(match.group("year"))
    if not 1 <= limit <= 20:
        return "I can show between 1 and 20 artists at a time."
    if not 1 <= year <= 9999:
        return "Please provide a valid four-digit calendar year."

    year_text = f"{year:04d}"
    artists = execute_analytics_tool(
        "get_top_artists",
        {
            "limit": limit,
            "start_date": f"{year_text}-01-01",
            "end_date": f"{year_text}-12-31",
        },
        api_base_url,
    )
    if not artists:
        return f"I couldn't find artist records for {year_text}."

    lines = [f"Top {len(artists)} artists in {year_text} by listening hours:"]
    for rank, artist in enumerate(artists, 1):
        artist_name = " ".join(str(artist["artist_name"]).split())
        lines.append(
            f"{rank}. {artist_name} — "
            f"{artist['listening_hours']:.2f} hours · "
            f"{artist['play_events']:,} plays"
        )
    return "\n".join(lines)


def fast_top_tracks_answer(
    question: str,
    api_base_url: str,
    offset: int = 0,
) -> tuple[str, bool] | None:
    """Return one page of a simple top-tracks answer and whether more exists."""
    match = _FAST_TOP_TRACKS_QUERY.fullmatch(question)
    if match is None:
        return None

    limit_text = match.group("top_limit") or match.group("most_limit")
    is_unnumbered = limit_text is None
    page_size = 20 if is_unnumbered else int(limit_text)
    if not 1 <= page_size <= 100:
        return (
            "I can show between 1 and 100 songs at a time. Please ask for 100 or fewer.",
            False,
        )
    if offset < 0:
        raise ValueError("The track offset cannot be negative.")

    rankings = execute_analytics_tool(
        "get_top_tracks",
        {
            "limit": page_size + 1 if is_unnumbered else page_size,
            "offset": offset,
        },
        api_base_url,
    )
    if not rankings["by_play_events"] and not rankings["by_listening_hours"]:
        return (
            "I couldn't find any track records in the selected listening history.",
            False,
        )

    has_more = is_unnumbered and any(
        len(rankings[key]) > page_size
        for key in ("by_play_events", "by_listening_hours")
    )

    lines: list[str] = []
    for ranking_key, rank_label in (
        ("by_play_events", "play events"),
        ("by_listening_hours", "listening hours"),
    ):
        tracks = rankings[ranking_key][:page_size]
        if offset:
            ranking_title = f"Songs ranked {offset + 1}–{offset + len(tracks)}"
        else:
            ranking_title = f"Top {len(tracks)} songs"
        lines.append(f"{ranking_title} by {rank_label}:")
        for rank, track in enumerate(tracks, offset + 1):
            track_name = " ".join(str(track["track_name"]).split())
            artist_name = " ".join(str(track["artist_name"]).split())
            lines.append(
                f"{rank}. {track_name} — {artist_name} · "
                f"{track['play_events']:,} plays · "
                f"{track['listening_hours']:.2f} hours"
            )
        if ranking_key == "by_play_events":
            lines.append("")
    return "\n".join(lines), has_more


def execute_analytics_tool(
    name: str,
    arguments: dict[str, Any],
    api_base_url: str,
) -> Any:
    """Run one named, allow-listed aggregate query against the local API."""
    if name not in TOOL_PATHS:
        raise ValueError(f"Unknown analytics tool: {name}")
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object.")

    params: dict[str, Any] = {}
    if name in {"get_listening_summary", "get_top_artists", "get_top_tracks"}:
        for date_key in ("start_date", "end_date"):
            date_value = arguments.get(date_key)
            if date_value is not None:
                params[date_key] = date_value
    if name in {"get_top_artists", "get_top_tracks"}:
        limit = arguments.get("limit", 10)
        maximum = 100 if name == "get_top_tracks" else 20
        if not isinstance(limit, int) or not 1 <= limit <= maximum:
            raise ValueError(f"The limit must be an integer from 1 to {maximum}.")
        params["limit"] = limit
    if name == "get_top_tracks":
        offset = arguments.get("offset", 0)
        if not isinstance(offset, int) or offset < 0:
            raise ValueError("The track offset must be a non-negative integer.")
        if offset:
            params["offset"] = offset
        return {
            "by_play_events": get_analytics_json(
                TOOL_PATHS[name],
                params,
                api_base_url,
            ),
            "by_listening_hours": get_analytics_json(
                TOOL_PATHS[name],
                {**params, "sort_by": "listening_hours"},
                api_base_url,
            ),
        }

    return get_analytics_json(TOOL_PATHS[name], params, api_base_url)


def run_chat_turn(
    conversation: list[dict[str, Any]],
    user_message: str,
    provider: str,
    model: str,
    api_base_url: str,
    api_key: str = "",
    ollama_base_url: str = "http://127.0.0.1:11434",
    client: Any | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Ask a local Ollama or hosted Anthropic model to use approved analytics tools."""
    if provider == "ollama":
        if client is None:
            client = Anthropic(
                api_key="ollama",
                base_url=ollama_base_url,
                timeout=180.0,
                max_retries=0,
            )
    elif provider == "anthropic":
        if not api_key.strip():
            raise ValueError("Set ANTHROPIC_API_KEY in your local .env file first.")
        if client is None:
            client = Anthropic(api_key=api_key)
    else:
        raise ValueError("AI_PROVIDER must be either 'ollama' or 'anthropic'.")
    messages = [*conversation, {"role": "user", "content": user_message}]

    for _ in range(5):
        request: dict[str, Any] = {
            "model": model,
            "max_tokens": 768,
            "system": SYSTEM_PROMPT,
            "tools": TOOLS,
            "messages": messages,
        }
        if provider == "ollama":
            request["thinking"] = {"type": "disabled"}
        response = client.messages.create(**request)
        response_blocks = [
            block.model_dump(exclude_none=True) for block in response.content
        ]
        messages.append({"role": "assistant", "content": response_blocks})

        tool_calls = [
            block for block in response_blocks if block.get("type") == "tool_use"
        ]
        if response.stop_reason != "tool_use":
            if response.stop_reason == "max_tokens":
                raise RuntimeError(
                    "The AI response reached its length limit. Please ask a narrower question."
                )
            answer = "\n".join(
                block["text"]
                for block in response_blocks
                if block.get("type") == "text"
            ).strip()
            if not answer:
                raise RuntimeError("The AI returned no text answer.")
            return messages, answer
        if not tool_calls:
            raise RuntimeError("The AI requested a tool but provided no tool call.")

        tool_results = []
        for tool_call in tool_calls:
            tool_use_id = tool_call["id"]
            try:
                result = execute_analytics_tool(
                    tool_call["name"],
                    tool_call.get("input", {}),
                    api_base_url,
                )
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_use_id,
                        "content": json.dumps(result, ensure_ascii=False, default=str),
                    }
                )
            except (RuntimeError, ValueError) as error:
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_use_id,
                        "content": str(error),
                        "is_error": True,
                    }
                )
        messages.append({"role": "user", "content": tool_results})

    raise RuntimeError("The AI requested too many data lookups for one question.")

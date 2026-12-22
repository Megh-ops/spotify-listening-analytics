"""Anthropic chat with a small allow-list of read-only analytics tools."""

from __future__ import annotations

import json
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
        "description": "Get the artists with the most listening hours in a date range.",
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
Location-period labels are user-configured date labels, not GPS-confirmed places.
The tools return aggregate analytics, not raw listening events or IP addresses.
Explain uncertainty and say when the available tools cannot answer a question.
""".strip()

TOOL_PATHS = {
    "get_listening_summary": "/api/v1/summary",
    "get_yearly_trends": "/api/v1/analytics/yearly",
    "get_top_artists": "/api/v1/analytics/top-artists",
    "get_country_summary": "/api/v1/analytics/by-country",
    "get_device_summary": "/api/v1/analytics/by-device",
    "get_location_period_summary": "/api/v1/analytics/by-location-period",
}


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
    if name in {"get_listening_summary", "get_top_artists"}:
        for date_key in ("start_date", "end_date"):
            date_value = arguments.get(date_key)
            if date_value is not None:
                params[date_key] = date_value
    if name == "get_top_artists":
        limit = arguments.get("limit", 10)
        if not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError("The artist limit must be an integer from 1 to 20.")
        params["limit"] = limit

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

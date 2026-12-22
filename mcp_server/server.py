"""Read-only MCP tools that call the local analytics API."""

from __future__ import annotations

import os
from typing import Any

from mcp.server.fastmcp import FastMCP

from analytics_client import get_analytics_json

API_BASE_URL = os.environ.get("LISTENING_API_URL", "http://127.0.0.1:8000").rstrip("/")
mcp = FastMCP(
    "listening-history",
    instructions=(
        "Answer questions about the user's imported streaming history using the "
        "read-only analytics tools. Do not claim that derived IP city data is exact."
    ),
)


def _get(path: str, params: dict[str, Any] | None = None) -> Any:
    return get_analytics_json(path, params, API_BASE_URL)


def _date_params(start_date: str | None, end_date: str | None) -> dict[str, str | None]:
    return {"start_date": start_date, "end_date": end_date}


@mcp.tool()
def listening_summary(start_date: str | None = None, end_date: str | None = None) -> dict:
    """Summarize play events, unique artists/items, listening hours and date range.

    Dates use YYYY-MM-DD and are inclusive. Omit dates to use all imported history.
    """
    return _get("/api/v1/summary", _date_params(start_date, end_date))


@mcp.tool()
def top_artists(
    limit: int = 20,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict]:
    """Return the most-played artists by listening hours in an optional date range."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100.")
    return _get(
        "/api/v1/analytics/top-artists",
        {"limit": limit, **_date_params(start_date, end_date)},
    )


@mcp.tool()
def listening_by_country(
    start_date: str | None = None, end_date: str | None = None
) -> list[dict]:
    """Compare listening volume by country from the source export."""
    return _get("/api/v1/analytics/by-country", _date_params(start_date, end_date))


@mcp.tool()
def listening_by_device(
    start_date: str | None = None, end_date: str | None = None
) -> list[dict]:
    """Compare listening volume by exported device or platform string."""
    return _get("/api/v1/analytics/by-device", _date_params(start_date, end_date))


@mcp.tool()
def listening_by_location_period(
    start_date: str | None = None, end_date: str | None = None
) -> list[dict]:
    """Compare listening across user-configured date-to-location periods."""
    return _get(
        "/api/v1/analytics/by-location-period",
        _date_params(start_date, end_date),
    )


@mcp.tool()
def listening_by_ip_city(
    start_date: str | None = None, end_date: str | None = None
) -> list[dict]:
    """Compare coarse IP-derived city labels, if local geolocation was explicitly enabled."""
    return _get("/api/v1/analytics/by-ip-city", _date_params(start_date, end_date))


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

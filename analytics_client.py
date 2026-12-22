"""Small HTTP client shared by the dashboard and MCP tools."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen


def get_analytics_json(
    path: str,
    params: dict[str, Any] | None = None,
    base_url: str = "http://127.0.0.1:8000",
) -> Any:
    """Fetch JSON from a local analytics API endpoint."""
    if not path.startswith("/api/v1/") or "://" in path:
        raise ValueError("Only relative /api/v1/ analytics paths are allowed.")

    query = urlencode(
        {key: value for key, value in (params or {}).items() if value is not None}
    )
    url = f"{base_url.rstrip('/')}{path}"
    if query:
        url = f"{url}?{query}"

    try:
        with urlopen(url, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Analytics API returned HTTP {error.code}: {detail}") from error
    except URLError as error:
        raise RuntimeError(
            f"Cannot reach the analytics API at {base_url}. Start the API first."
        ) from error

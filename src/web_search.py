"""Tavily Search API integration for current public-web context."""

from __future__ import annotations

import html
import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


TAVILY_SEARCH_URL = "https://api.tavily.com/search"
API_KEY_ENV = "TAVILY_API_KEY"
TIMEOUT_SECONDS = 10
MAX_RESULTS = 5
MAX_CONTENT_LENGTH = 1000


class TavilySearchError(ValueError):
    """Raised when a Tavily Search request or response is invalid."""


def _normalize_results(payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise TavilySearchError("Tavily returned an invalid response.")

    results: list[dict[str, Any]] = []
    for item in raw_results[:MAX_RESULTS]:
        if not isinstance(item, dict):
            raise TavilySearchError("Tavily returned an invalid search result.")
        title = item.get("title")
        url = item.get("url")
        content = item.get("content", "")
        parsed_url = urlparse(url) if isinstance(url, str) else None
        if (
            not isinstance(title, str)
            or not title.strip()
            or parsed_url is None
            or parsed_url.scheme not in {"http", "https"}
            or not parsed_url.netloc
            or not isinstance(content, str)
        ):
            raise TavilySearchError("Tavily returned an invalid search result.")

        published_date = item.get("published_date")
        if published_date is not None and not isinstance(published_date, str):
            raise TavilySearchError("Tavily returned an invalid search result.")
        result = {
            "title": title.strip()[:300],
            "url": url,
            "content": html.unescape(content.strip())[:MAX_CONTENT_LENGTH],
        }
        if published_date:
            result["published_date"] = published_date
        results.append(result)
    return results


def search_web(query: str) -> dict[str, Any]:
    """Search public web sources and return a small set of cited results."""
    if not isinstance(query, str) or not query.strip():
        raise TavilySearchError("Search query must be non-empty text.")
    normalized_query = query.strip()

    api_key = os.environ.get(API_KEY_ENV, "").strip()
    if not api_key:
        raise TavilySearchError(
            f"{API_KEY_ENV} is not set. Add your Tavily key to your local .env file."
        )

    request_body = json.dumps(
        {
            "query": normalized_query,
            "search_depth": "fast",
            "topic": "general",
            "max_results": MAX_RESULTS,
            "include_answer": False,
            "include_raw_content": False,
            "include_published_date": True,
        }
    ).encode("utf-8")
    request = Request(
        TAVILY_SEARCH_URL,
        data=request_body,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 401:
            message = "Tavily rejected the API key."
        elif exc.code == 429:
            message = "Tavily rate limit exceeded."
        elif exc.code in {432, 433}:
            message = "Tavily usage limit or credits exhausted."
        elif exc.code == 434:
            message = "Tavily is temporarily unable to serve this request."
        else:
            message = f"Tavily request failed (HTTP {exc.code})."
        raise TavilySearchError(message) from exc
    except TimeoutError as exc:
        raise TavilySearchError("Tavily search request timed out.") from exc
    except (URLError, OSError) as exc:
        raise TavilySearchError(
            f"Tavily network request failed ({type(exc).__name__})."
        ) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TavilySearchError("Tavily returned invalid JSON.") from exc
    if not isinstance(payload, dict):
        raise TavilySearchError("Tavily returned an invalid response.")

    return {
        "provider": "Tavily",
        "query": normalized_query,
        "results": _normalize_results(payload),
        "coverage_note": (
            "These are indexed public web results, not a complete or representative "
            "measure of social-media discussion."
        ),
    }

"""Researcher: ADK's google_search becomes a Wikipedia search tool, so nothing needs a key.

The tool returns the lead section of the top articles with their URLs; the model writes the findings.
"""

import logging
import os
import time

import httpx
from strands import Agent, tool

from common import PORTS, model, serve

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("researcher")
WIKI = os.environ.get("WIKI_API", "https://en.wikipedia.org/w/api.php")
PAGES = int(os.environ.get("WIKI_PAGES", "4"))
CHARS = int(os.environ.get("WIKI_CHARS", "1500"))  # per article
# Wikimedia answers 403 to a bare client name over HTTP/1.1; its User-Agent policy asks for a contact URL.
USER_AGENT = os.environ.get(
    "WIKI_USER_AGENT",
    "strands-multi-agent-loop-bedrock/0.1 (https://github.com/xbill9/strands-multi-agent-loop-bedrock)",
)


def format_pages(pages: list[dict]) -> str:
    """Wikipedia query pages, best match first, as text: title, URL and lead, then the source list."""
    pages = sorted(pages, key=lambda p: p.get("index", 0))
    if not pages:
        return (
            "No Wikipedia articles matched. Try a broader or differently worded query."
        )
    out = []
    for p in pages:
        text = (p.get("extract") or "").strip()
        if len(text) > CHARS:
            text = text[:CHARS].rsplit(" ", 1)[0] + " ..."
        out.append(f"## {p['title']}\n{p['fullurl']}\n{text}")
    return (
        "\n\n".join(out)
        + "\n\nSources:\n"
        + "\n".join(f"- {p['fullurl']}" for p in pages)
    )


@tool
def web_search(query: str) -> str:
    """Search Wikipedia and return the lead section of the best-matching articles with their URLs.

    Args:
        query: What to look up.
    """
    t0 = time.time()
    r = httpx.get(
        WIKI,
        params={
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "generator": "search",
            "gsrsearch": query,
            "gsrlimit": PAGES,
            "prop": "extracts|info",
            "inprop": "url",
            "exintro": 1,
            "explaintext": 1,
            "exlimit": PAGES,
        },
        headers={"User-Agent": USER_AGENT},
        timeout=30,
    )
    if r.status_code != 200:
        log.warning("web_search_failed query=%r status=%d", query, r.status_code)
    r.raise_for_status()
    pages = r.json().get("query", {}).get("pages", [])
    log.info(
        "web_search query=%r pages=%d secs=%.1f", query, len(pages), time.time() - t0
    )
    return format_pages(pages)


def make_researcher() -> Agent:
    return Agent(
        name="researcher",
        model=model(),
        description="Gathers information on a topic using web search.",
        system_prompt="""
    You are an expert researcher. Your goal is to find comprehensive and accurate information on the user's topic.
    Summarize your findings clearly.
    If you receive feedback that your research is insufficient, use the feedback to refine your next search.
    DO NOT output any function calls. Provide your research directly as text.
    """,
        tools=[web_search],
        callback_handler=None,
    )


if __name__ == "__main__":
    serve(make_researcher(), PORTS["researcher"])

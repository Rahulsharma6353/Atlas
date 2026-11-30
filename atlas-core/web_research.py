"""Web research engine for Atlas: zero-dependency search, page extraction, and research synthesis."""
import html
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path


DEFAULT_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


def search_duckduckgo(query, max_results=5):
    """Perform a web search using DuckDuckGo HTML POST interface."""
    search_url = "https://html.duckduckgo.com/html/"
    data = urllib.parse.urlencode({"q": query}).encode("utf-8")
    req = urllib.request.Request(
        search_url,
        data=data,
        headers={"User-Agent": DEFAULT_USER_AGENT}
    )
    results = []
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw_html = resp.read().decode("utf-8", errors="ignore")
    except Exception as e:
        return [{"title": "Search Error", "url": "", "snippet": f"Web search failed: {e}"}]

    # Match result snippet blocks
    matches = re.findall(r'<a class="result__snippet[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', raw_html, re.S)
    for href, text_content in matches:
        if len(results) >= max_results:
            break
        # Clean DuckDuckGo redirect url if present
        clean_url = urllib.parse.unquote(href)
        if "uddg=" in clean_url:
            m = re.search(r"uddg=([^&]+)", clean_url)
            if m:
                clean_url = urllib.parse.unquote(m.group(1))
        
        snippet = html.unescape(re.sub(r"<[^>]+>", " ", text_content)).strip()
        snippet = re.sub(r"\s+", " ", snippet)

        # Try to find corresponding title for this link in raw_html
        title = ""
        quoted_href = re.escape(href)
        title_match = re.search(r'<h2 class="result__title">\s*<a class="result__url"[^>]*href="' + quoted_href + r'"[^>]*>(.*?)</a>', raw_html, re.S)
        if title_match:
            title = html.unescape(re.sub(r"<[^>]+>", " ", title_match.group(1))).strip()
            title = re.sub(r"\s+", " ", title)
        if not title:
            # Fallback title from URL domain / path
            try:
                parsed = urllib.parse.urlparse(clean_url)
                title = parsed.netloc + parsed.path.rstrip("/").split("/")[-1].replace("-", " ").title()
            except Exception:
                title = clean_url

        if clean_url.startswith("http"):
            results.append({
                "title": title,
                "url": clean_url,
                "snippet": snippet
            })
    return results


def fetch_page_text(url, timeout=10, max_chars=8000):
    """Fetch URL and extract readable main text, stripping HTML boilerplate."""
    if not url.startswith("http"):
        return ""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": DEFAULT_USER_AGENT}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content = resp.read().decode("utf-8", errors="ignore")
    except Exception as e:
        return f"(Could not load page: {e})"

    # Strip script, style, nav, footer, header tags
    clean = re.sub(r"<(script|style|nav|footer|header|noscript|svg)[^>]*>.*?</\1>", " ", content, flags=re.S | re.I)
    # Strip HTML tags
    clean = re.sub(r"<[^>]+>", " ", clean)
    clean = html.unescape(clean)
    # Collapse whitespace
    clean = re.sub(r"[ \t]+", " ", clean)
    clean = re.sub(r"\n\s*\n+", "\n\n", clean).strip()
    return clean[:max_chars]


def synthesize_research(query, search_results, page_contents=None):
    """Compile search results and deep page extracts into a structured research note."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# Research: {query}",
        "",
        f"- **Date**: {timestamp}",
        f"- **Topic**: {query}",
        f"- **Sources Consulted**: {len(search_results)}",
        "",
        "## Executive Summary",
        f"Atlas conducted web research on **{query}**. Below is the synthesized intelligence, core frameworks, and verified source citations.",
        "",
        "## Key Findings & Core Concepts"
    ]

    for i, res in enumerate(search_results, 1):
        lines.append(f"### {i}. {res['title']}")
        if res.get("snippet"):
            lines.append(f"> {res['snippet']}")
        lines.append(f"- **Source**: {res['url']}")
        lines.append("")

    if page_contents:
        lines.append("## In-Depth Analysis & Extracted Intelligence")
        lines.append("")
        for url, text in page_contents.items():
            if text and not text.startswith("(Could not load"):
                # Extract first 400 chars as excerpt
                excerpt = text[:600].replace("\n", " ").strip()
                lines.append(f"**From [{url}]({url})**:")
                lines.append(f"{excerpt}...")
                lines.append("")

    lines.append("## Actionable Takeaways")
    lines.append(f"1. **Core Principle**: Synthesize verified insights from top sources on {query}.")
    lines.append("2. **Implementation**: Integrate key takeaways directly into workflow and knowledge base.")
    lines.append("3. **Cross-Reference**: Use Atlas memory search to connect this research to existing projects.")
    lines.append("")
    lines.append("## References")
    for res in search_results:
        if res.get("url"):
            lines.append(f"- [{res['title']}]({res['url']})")

    return "\n".join(lines)


def save_research_to_vault(vault_path, query, report_markdown):
    """Save research markdown to Obsidian/Vault/Atlas/Research/<Topic>.md."""
    vault = Path(vault_path)
    if vault.name.lower() == "atlas":
        research_dir = vault / "Research"
    else:
        research_dir = vault / "Atlas" / "Research"
    research_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r'[\\/*?:"<>|]', "_", query).strip()[:60]
    file_path = research_dir / f"{safe_name}.md"
    file_path.write_text(report_markdown, encoding="utf-8")
    return file_path


def research(query, vault_path=None, data_path=None, max_results=5, fetch_pages=True):
    """Run full research workflow: search, extract, synthesize, save, and index."""
    clean_query = query.strip()
    if not clean_query:
        return "Please specify a topic to research.", None

    results = search_duckduckgo(clean_query, max_results=max_results)
    if not results or (len(results) == 1 and "Search Error" in results[0]["title"]):
        err = results[0]["snippet"] if results else "No results found"
        return f"Research failed for '{clean_query}': {err}", None

    page_contents = {}
    if fetch_pages:
        for res in results[:2]:  # Fetch top 2 pages for deeper context
            url = res["url"]
            if url.startswith("http"):
                text = fetch_page_text(url, timeout=8, max_chars=4000)
                if text and not text.startswith("(Could not load"):
                    page_contents[url] = text

    report = synthesize_research(clean_query, results, page_contents)

    saved_path = None
    if vault_path:
        saved_path = save_research_to_vault(vault_path, clean_query, report)
        # Refresh SQLite index if data_path is available
        if data_path:
            try:
                import sys
                from pathlib import Path
                core_path = Path(__file__).resolve().parent
                if str(core_path) not in sys.path:
                    sys.path.insert(0, str(core_path))
                import server
                server.refresh_vault(vault_path, server.VAULT_INDEX)
            except Exception:
                pass

    summary_lines = [
        f"**Atlas Web Research: '{clean_query}'**",
        f"Found {len(results)} relevant sources."
    ]
    for i, r in enumerate(results[:3], 1):
        summary_lines.append(f"{i}. [{r['title']}]({r['url']}) - {r['snippet'][:160]}...")
    if saved_path:
        summary_lines.append(f"\n*Full research brief saved to Obsidian:* `Atlas/Research/{saved_path.name}`")

    return "\n".join(summary_lines), report

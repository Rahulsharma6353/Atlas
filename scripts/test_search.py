import urllib.request
import re
import html

def fetch_page_text(url, timeout=10, max_chars=8000):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content = resp.read().decode("utf-8", errors="ignore")
    except Exception as e:
        return f"(Could not load page: {e})"

    # Strip script and style tags
    clean = re.sub(r"<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", content, flags=re.S | re.I)
    # Strip HTML tags
    clean = re.sub(r"<[^>]+>", " ", clean)
    clean = html.unescape(clean)
    # Collapse whitespace
    clean = re.sub(r"[ \t]+", " ", clean)
    clean = re.sub(r"\n\s*\n+", "\n\n", clean).strip()
    return clean[:max_chars]

if __name__ == "__main__":
    text = fetch_page_text("https://docs.python.org/3/")
    print("Page text length:", len(text))
    print("Sample:\n", text[:200])

    import urllib.parse
    search_url = "https://html.duckduckgo.com/html/"
    data = urllib.parse.urlencode({"q": "Alex Hormozi business framework"}).encode("utf-8")
    req = urllib.request.Request(
        search_url,
        data=data,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw_html = resp.read().decode("utf-8", errors="ignore")
        print("DDG HTML len:", len(raw_html))
        # Match result titles and snippets
        pattern = r'<h2 class="result__title">\s*<a class="result__url"[^>]*href="([^"]+)"[^>]*>(.*?)</a>\s*</h2>\s*<a class="result__snippet"[^>]*>(.*?)</a>'
        matches = re.findall(r'<a class="result__snippet[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', raw_html, re.S)
        print("Snippet matches:", len(matches))
        # Find results using snippet or result links
        results = re.findall(r'<a class="result__snippet[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', raw_html, re.S)
        for i, (href, text_content) in enumerate(results[:5]):
            # Clean DuckDuckGo redirect url if needed
            clean_href = urllib.parse.unquote(href)
            if "uddg=" in clean_href:
                m = re.search(r'uddg=([^&]+)', clean_href)
                if m:
                    clean_href = urllib.parse.unquote(m.group(1))
            snippet_text = html.unescape(re.sub(r'<[^>]+>', '', text_content)).strip()
            print(f"[{i+1}] Link: {clean_href}\n    Snippet: {snippet_text}\n")
    except Exception as e:
        print("Search error:", e)

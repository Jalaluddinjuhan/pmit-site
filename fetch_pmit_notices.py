import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
import re
import time

URL = "https://pmit.iitju.edu.bd/all-notices"
KEYWORDS = ["bus", "transport", "exam", "examination", "class", "routine", "schedule", "notice"]

def fetch_html(url: str) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    resp = requests.get(url, headers=headers, timeout=20)
    resp.raise_for_status()
    return resp.text

def parse_notices(html: str, base_url: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    results = []

    for a in soup.find_all("a", href=True):
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        href = urljoin(base_url, a["href"].strip())
        if len(title) >= 4 and ("notice" in href.lower() or "storage" in href.lower() or any(k in title.lower() for k in KEYWORDS)):
            results.append({"title": title, "url": href})

    # Deduplicate while preserving order
    seen = set()
    unique = []
    for item in results:
        key = (item["title"], item["url"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique

def filter_notices(notices: list[dict], categories: list[str]) -> list[dict]:
    cats = [c.lower() for c in categories]
    return [n for n in notices if any(c in n["title"].lower() or c in n["url"].lower() for c in cats)]

def main():
    html = fetch_html(URL)
    all_notices = parse_notices(html, URL)

    print(f"Total notices found: {len(all_notices)}\n")
    for idx, n in enumerate(all_notices, 1):
        print(f"{idx}. {n['title']} -> {n['url']}")

    filtered = filter_notices(all_notices, ["bus", "exam", "class"])
    print(f"\nFiltered (bus / exam / class): {len(filtered)}")
    for n in filtered:
        print(f" - [{n['title']}]({n['url']})")

if __name__ == "__main__":
    main()
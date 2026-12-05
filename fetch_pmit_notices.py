import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

URL = "https://pmit.iitju.edu.bd/all-notices"
BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "notices_state.json"
PDF_CACHE_DIR = BASE_DIR / "downloaded_notices"

CATEGORY_KEYWORDS = {
    "bus": ["bus", "transport", "shuttle", "commute", "বাস", "পরিবহন"],
    "exam": ["exam", "examination", "midterm", "final", "routine", "admit", "পরীক্ষা", "রুটিন"],
    "class": ["class", "lecture", "schedule", "timetable", "course", "ক্লাস", "লেকচার", "শিডিউল"],
}

ALL_KEYWORDS = [kw for words in CATEGORY_KEYWORDS.values() for kw in words] + [
    "notice",
    "circular",
    "announcement",
    "নোটিশ",
]


def fetch_html(url: str) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    resp = requests.get(url, headers=headers, timeout=20)
    resp.raise_for_status()
    return resp.text


def extract_pdf_text(pdf_url: str, max_pages: int = 5) -> str:
    if PdfReader is None:
        return ""
    PDF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", pdf_url.split("/")[-1].split("?")[0]) or "notice.pdf"
    if not safe_name.lower().endswith(".pdf"):
        safe_name += ".pdf"
    local_pdf = PDF_CACHE_DIR / safe_name

    try:
        if not local_pdf.exists():
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            }
            resp = requests.get(pdf_url, headers=headers, timeout=25)
            resp.raise_for_status()
            local_pdf.write_bytes(resp.content)

        reader = PdfReader(str(local_pdf))
        chunks = []
        for page in reader.pages[:max_pages]:
            txt = page.extract_text() or ""
            if txt.strip():
                chunks.append(txt.strip())
        return re.sub(r"\s+", " ", " ".join(chunks))[:4000]
    except Exception:
        return ""


def classify_notice(title: str, url: str, pdf_text: str = "") -> list[str]:
    haystack = f"{title} {url} {pdf_text}".lower()
    matched = []
    for cat, words in CATEGORY_KEYWORDS.items():
        if any(w.lower() in haystack for w in words):
            matched.append(cat)
    return matched


def parse_notices(html: str, base_url: str, inspect_pdfs: bool = True) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    raw_items = []

    for a in soup.find_all("a", href=True):
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        href = urljoin(base_url, a["href"].strip())
        is_pdf = href.lower().split("?")[0].endswith(".pdf")
        if len(title) >= 3 and (
            is_pdf
            or "notice" in href.lower()
            or "storage" in href.lower()
            or any(k.lower() in title.lower() for k in ALL_KEYWORDS)
        ):
            raw_items.append({"title": title, "url": href, "is_pdf": is_pdf})

    seen = set()
    unique = []
    for item in raw_items:
        key = (item["title"], item["url"])
        if key not in seen:
            seen.add(key)
            unique.append(item)

    enriched = []
    for item in unique:
        pdf_text = ""
        if inspect_pdfs and item["is_pdf"]:
            pdf_text = extract_pdf_text(item["url"])
        categories = classify_notice(item["title"], item["url"], pdf_text)
        enriched.append(
            {
                "title": item["title"],
                "url": item["url"],
                "is_pdf": item["is_pdf"],
                "categories": categories,
                "pdf_text_preview": pdf_text[:300],
            }
        )
    return enriched


def load_previous_urls(state_path: Path) -> set[str]:
    if not state_path.exists():
        return set()
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return {n["url"] for n in data.get("notices", []) if "url" in n}
    except Exception:
        return set()


def save_state(state_path: Path, notices: list[dict]) -> None:
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(notices),
        "notices": notices,
    }
    state_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    inspect_pdfs = os.environ.get("INSPECT_PDFS", "1").strip() not in ("0", "false", "no")
    prev_urls = load_previous_urls(STATE_FILE)

    html = fetch_html(URL)
    notices = parse_notices(html, URL, inspect_pdfs=inspect_pdfs)

    new_notices = [n for n in notices if n["url"] not in prev_urls]
    save_state(STATE_FILE, notices)

    print(f"Total notices found: {len(notices)}")
    print(f"New notices since last run: {len(new_notices)}\n")

    for idx, n in enumerate(notices, 1):
        cats = ", ".join(n["categories"]) if n["categories"] else "general"
        marker = " [NEW]" if n["url"] in {x["url"] for x in new_notices} else ""
        print(f"{idx}. [{cats}]{marker} {n['title']} -> {n['url']}")

    relevant = [n for n in notices if any(c in n["categories"] for c in ("bus", "exam", "class"))]
    print(f"\nFiltered (bus / exam / class): {len(relevant)}")
    for n in relevant:
        print(f" - ({', '.join(n['categories'])}) {n['title']} -> {n['url']}")


if __name__ == "__main__":
    main()
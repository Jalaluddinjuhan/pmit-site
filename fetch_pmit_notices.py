import html as html_lib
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
SITE_DATA_FILE = BASE_DIR / "src" / "data" / "notices.json"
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


def fetch_html(url: str) -> tuple[str, int]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    resp = requests.get(url, headers=headers, timeout=25)
    resp.raise_for_status()
    return resp.text, resp.status_code


def clean_pdf_url(raw_url: str, base_url: str) -> str:
    decoded = html_lib.unescape(raw_url).replace("\\/", "/").strip()
    m = re.search(
        r"https?://[^\s\"'<>]+?\.pdf(?:\?[^\s\"'<>]*)?|/[^\s\"'<>]+?\.pdf(?:\?[^\s\"'<>]*)?",
        decoded,
        flags=re.IGNORECASE,
    )
    candidate = m.group(0) if m else decoded
    candidate = candidate.lstrip(">\"'`,;(").rstrip("\"'`,;)>}")
    return urljoin(base_url, candidate)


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


def find_context_title(html: str, soup: BeautifulSoup, pdf_url: str) -> str:
    for a in soup.find_all("a", href=True):
        if clean_pdf_url(a["href"], URL) == pdf_url:
            txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
            if len(txt) >= 4:
                return txt[:180]
            parent = a.find_parent(["tr", "li", "article", "div"])
            if parent:
                ptxt = re.sub(r"\s+", " ", parent.get_text(" ", strip=True))
                if 4 <= len(ptxt) <= 220:
                    return ptxt[:180]

    unescaped = html_lib.unescape(html).replace("\\/", "/")
    token = pdf_url.rstrip("/").split("/")[-1].split("?")[0]
    pos = unescaped.find(token)
    if pos != -1:
        snippet = unescaped[max(0, pos - 900) : min(len(unescaped), pos + 400)]
        m_title = re.search(
            r'"(?:title|name|subject|notice_title|heading)"\s*:\s*"([^"]{3,180})"',
            snippet,
            flags=re.IGNORECASE,
        )
        if m_title:
            return re.sub(r"\s+", " ", m_title.group(1)).strip()
        text_only = re.sub(r"<[^>]+>", " ", snippet)
        text_only = re.sub(r"\s+", " ", text_only).strip()
        if text_only:
            return text_only[-140:].strip()

    return token or "PMIT Notice PDF"


def collect_pdf_urls(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    unescaped = html_lib.unescape(html).replace("\\/", "/")
    pdfs = set()

    for a in soup.find_all("a", href=True):
        u = clean_pdf_url(a["href"], base_url)
        if ".pdf" in u.lower():
            pdfs.add(u)

    for tag in soup.find_all(["iframe", "embed", "object", "source", "link"]):
        src = tag.get("src") or tag.get("href")
        if src and ".pdf" in str(src).lower():
            pdfs.add(clean_pdf_url(str(src), base_url))

    for m in re.findall(
        r"""https?://[^\s"'<>]+?\.pdf(?:\?[^\s"'<>]*)?|/[^\s"'<>]+?\.pdf(?:\?[^\s"'<>]*)?""",
        unescaped,
        flags=re.IGNORECASE,
    ):
        pdfs.add(clean_pdf_url(m, base_url))

    return sorted(pdfs)


def parse_notices(html: str, base_url: str, inspect_pdfs: bool = True) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    pdf_urls = collect_pdf_urls(html, base_url)
    raw_items = []

    for pdf_url in pdf_urls:
        title = find_context_title(html, soup, pdf_url)
        raw_items.append({"title": title, "url": pdf_url, "is_pdf": True})

    for a in soup.find_all("a", href=True):
        href = clean_pdf_url(a["href"], base_url)
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        is_pdf = ".pdf" in href.lower().split("?")[0]
        if not is_pdf and len(title) >= 3 and (
            "notice" in href.lower()
            or any(k.lower() in title.lower() for k in ALL_KEYWORDS)
        ):
            raw_items.append({"title": title, "url": href, "is_pdf": False})

    seen_urls = set()
    unique = []
    for item in raw_items:
        if item["url"] not in seen_urls:
            seen_urls.add(item["url"])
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


def extract_notice_date(notice: dict, fallback_date: str) -> str:
    combined = f"{notice.get('title', '')} {notice.get('pdf_text_preview', '')}"
    m = re.search(r"(\d{1,2}\s+[A-Za-z]+\s+\d{4}|\d{4}-\d{2}-\d{2})", combined)
    if m:
        raw_date = m.group(1)
        for fmt in ("%d %B %Y", "%d %b %Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(raw_date, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        return raw_date
    return fallback_date


def load_previous_urls(state_path: Path) -> set[str]:
    if not state_path.exists():
        return set()
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return {n["url"] for n in data.get("notices", []) if "url" in n}
    except Exception:
        return set()


def save_state(state_path: Path, site_data_path: Path, notices: list[dict]) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    fallback_date = now_iso[:10]

    payload = {
        "updated_at": now_iso,
        "count": len(notices),
        "notices": notices,
    }
    state_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    site_entries = [
        {
            "title": n.get("title", ""),
            "date": extract_notice_date(n, fallback_date),
            "url": n.get("url", ""),
            "type": (n.get("categories") or ["notice"])[0],
        }
        for n in notices
    ]
    site_entries.sort(key=lambda x: x["date"], reverse=True)

    site_data_path.parent.mkdir(parents=True, exist_ok=True)
    site_data_path.write_text(json.dumps(site_entries, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    inspect_pdfs = os.environ.get("INSPECT_PDFS", "1").strip() not in ("0", "false", "no")
    prev_urls = load_previous_urls(STATE_FILE)

    html, status = fetch_html(URL)
    pdf_urls = collect_pdf_urls(html, URL)
    print(f"HTTP Status: {status} | HTML length: {len(html)} | PDF URLs found: {len(pdf_urls)}")

    notices = parse_notices(html, URL, inspect_pdfs=inspect_pdfs)
    new_notices = [n for n in notices if n["url"] not in prev_urls]
    save_state(STATE_FILE, SITE_DATA_FILE, notices)

    print(f"\nTotal notices found: {len(notices)}")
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
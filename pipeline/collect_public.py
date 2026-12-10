"""Collect publicly accessible Urban Company feedback and corporate disclosures.

Rules enforced here (see docs/public_collection_2026-11-28.md):
  * Only unauthenticated public pages; robots.txt is checked for every URL
    with this client's user agent, and disallowed URLs are never fetched.
  * No login, no private/internal APIs, no bot-protection bypass: a 403/429
    or challenge page is recorded as "blocked" and the source is skipped.
  * Polite pacing (>= REQUEST_DELAY_SECONDS between requests per host).
  * Data minimisation: author names, profile URLs and user IDs are not
    stored. Text is kept verbatim (privacy masking happens downstream).
  * Every output is a NEW file under data/raw/...; existing raw files are
    never modified. A provenance log records every request and decision.

Usage (network; no provider/LLM calls):
    python -m pipeline.collect_public --run-id 20261128
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
USER_AGENT = "UC-Discovery-Research/1.0 (academic project; respects robots.txt)"
REQUEST_DELAY_SECONDS = 4.0
TIMEOUT_SECONDS = 60
WINDOW_START = "2026-08-01"
WINDOW_END = "2026-11-28"

CONSUMERCOMPLAINTS_LISTING = "https://www.consumercomplaints.in/urban-company-b115885"
APPLE_APP_PAGE = "https://apps.apple.com/in/app/urban-company/id1032480595"
APPLE_APP_ID = "1032480595"
IR_SOURCE_PAGE = "https://investorrelations.urbancompany.com/financials"
CORPORATE_DOCUMENTS = (
    # (document_type, period, url) — linked from the official investor-relations site.
    ("shareholder_letter", "Q1 FY27", "https://uc-investor-reports.s3.ap-southeast-1.amazonaws.com/Urban_Company_Shareholders%27_Letter_and_Results_Q1_FY27.pdf"),
    ("earnings_call_transcript", "Q1 FY27", "https://uc-investor-reports.s3.ap-southeast-1.amazonaws.com/Q1_FY27_Earnings_Conference_Call_Transcript.pdf"),
    ("results_press_release", "Q1 FY27", "https://uc-investor-reports.s3.ap-southeast-1.amazonaws.com/Urban_Company_Q1%20FY27_results_Press_release.pdf"),
    ("shareholder_letter", "Q2 FY27", "https://uc-investor-reports.s3.ap-southeast-1.amazonaws.com/Urban_Company_Shareholders%27_Letter_and_Results_Q2_FY27.pdf"),
    ("earnings_call_transcript", "Q2 FY27", "https://uc-investor-reports.s3.ap-southeast-1.amazonaws.com/Q2%20FY27%20Earnings%20Conference%20Call%20Transcript.pdf"),
    ("results_press_release", "Q2 FY27", "https://uc-investor-reports.s3.ap-southeast-1.amazonaws.com/Urban_Company_Q2%20FY27_results_Press_release.pdf"),
)

# Sources assessed but not collected, with the verified reason (2026-11-28).
NOT_COLLECTED = {
    "Play Store": "No public API; available collection uses Google's internal endpoint, excluded by the access rules. Existing export (to 2026-11-21) is retained.",
    "App Store RSS feed": "itunes.apple.com robots.txt: 'Disallow: /*/rss/*'.",
    "Trustpilot": "robots.txt: 'User-agent: * Disallow: /'.",
    "MouthShut": "robots.txt allows, but every request returned HTTP 403 (bot protection); not bypassed.",
    "Reddit": "robots.txt: 'User-agent: * Disallow: /'; the API requires OAuth registration.",
    "X/Twitter": "Search and timelines require login.",
    "YouTube": "Comments are available only through the authenticated Data API (API key) or by scraping, which its terms prohibit.",
    "Quora": "robots.txt disallows all content paths for '*'.",
    "Team-BHP": "robots.txt allows threads, but requests returned HTTP 403 (bot protection); not bypassed.",
    "NSE archive": "nsearchives.nseindia.com timed out on robots.txt (non-browser clients dropped); not used. FY27 documents are taken from the company's investor-relations links instead.",
}


class CollectionBlocked(RuntimeError):
    """The source refused access (robots, 403/429, challenge) — never bypassed."""


@dataclass
class PoliteFetcher:
    log: list[dict[str, Any]] = field(default_factory=list)
    _robots: dict[str, RobotFileParser] = field(default_factory=dict)
    _last_request: dict[str, float] = field(default_factory=dict)
    session: requests.Session = field(default_factory=requests.Session)

    def __post_init__(self) -> None:
        self.session.headers["User-Agent"] = USER_AGENT

    def _robots_for(self, url: str) -> RobotFileParser:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            parser = RobotFileParser()
            robots_url = origin + "/robots.txt"
            try:
                response = self._get(robots_url, check_robots=False)
            except requests.RequestException as exc:
                raise CollectionBlocked(f"robots.txt unreachable: {type(exc).__name__}") from exc
            if response.status_code >= 500:
                # RFC 9309 §2.3.1.4: server errors mean "unreachable" -> assume complete disallow.
                raise CollectionBlocked(f"robots.txt returned HTTP {response.status_code}")
            # RFC 9309 §2.3.1.3: a 4xx (including S3's 403 for a missing object) means
            # robots.txt is "unavailable" and crawlers MAY access the site. A 403/429 on
            # an actual page is still treated as blocked by get() below.
            parser.parse(response.text.splitlines() if response.status_code < 400 else [])
            self.log.append({"url": robots_url, "decision": "robots_unavailable_4xx_rfc9309" if 400 <= response.status_code < 500 else "robots_parsed", "at_utc": _now()})
            self._robots[origin] = parser
        return self._robots[origin]

    def _get(self, url: str, *, check_robots: bool = True) -> requests.Response:
        host = urlsplit(url).netloc
        if check_robots and not self._robots_for(url).can_fetch(USER_AGENT, url):
            self.log.append({"url": url, "decision": "skipped_robots_disallow", "at_utc": _now()})
            raise CollectionBlocked(f"robots.txt disallows {url}")
        wait = REQUEST_DELAY_SECONDS - (time.monotonic() - self._last_request.get(host, -1e9))
        if wait > 0:
            time.sleep(wait)
        self._last_request[host] = time.monotonic()
        response = self.session.get(url, timeout=TIMEOUT_SECONDS)
        self.log.append({"url": url, "status": response.status_code, "bytes": len(response.content), "at_utc": _now()})
        return response

    def get(self, url: str) -> requests.Response:
        response = self._get(url)
        if response.status_code in (401, 403, 429) or "cf-chl" in response.text[:5000]:
            raise CollectionBlocked(f"HTTP {response.status_code} from {url}")
        return response


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text_from_html(fragment: str) -> str:
    fragment = re.sub(r"(?i)<br\s*/?>", "\n", fragment)
    fragment = re.sub(r"(?i)</p\s*>", "\n\n", fragment)
    text = html.unescape(re.sub(r"<[^>]+>", "", fragment))
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()


# ---------------------------------------------------------------- ConsumerComplaints.in

def parse_complaint_page(page_html: str, url: str) -> dict[str, Any]:
    title_match = re.search(r"<h1[^>]*>(.*?)</h1>", page_html, re.S | re.I)
    date_match = re.search(r'itemprop="datePublished"[^>]*content="([^"]+)"', page_html) or re.search(
        r'content="([^"]+)"[^>]*itemprop="datePublished"', page_html
    )
    # The complaint text sits inside itemprop="reviewBody", after an optional
    # "custom-fields" table (location/address fields — deliberately NOT kept,
    # as they can hold street addresses) and before the site's publisher tag.
    # Author meta tags (which can include an e-mail address) are never read.
    body_match = re.search(r'itemprop="reviewBody"[^>]*>(.*?)<div itemprop="publisher"', page_html, re.S | re.I)
    body_html = body_match.group(1) if body_match else ""
    body_html = re.sub(r'(?is)<table class="custom-fields".*?</table>', "", body_html)
    complaint_id = re.search(r"-c(\d+)(?:$|[/?#])", url + "/")
    return {
        "complaint_id": complaint_id.group(1) if complaint_id else "",
        "url": url,
        "title": _text_from_html(title_match.group(1)) if title_match else "",
        "date_published": date_match.group(1).strip() if date_match else "",
        "text": _text_from_html(body_html),
    }


# Complaint IDs are site-wide and increase over time; c3541752 was published on
# 2026-05-15, comfortably before WINDOW_START. Listings are ordered by activity,
# not strictly by date, so detail pages are fetched for every complaint at or
# above this ID and each record's own datePublished decides window membership.
MIN_CANDIDATE_COMPLAINT_ID = 3541752


def collect_consumercomplaints(fetcher: PoliteFetcher, *, max_pages: int = 60) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    pages_without_candidates = 0
    for page in range(1, max_pages + 1):
        listing_url = CONSUMERCOMPLAINTS_LISTING if page == 1 else f"{CONSUMERCOMPLAINTS_LISTING}/page/{page}"
        response = fetcher.get(listing_url)
        if response.status_code == 404:
            break
        links = [urljoin(listing_url, href) for href in dict.fromkeys(re.findall(r'href="(/urban-company[a-z0-9-]*-c\d+)"', response.text))]
        new_links = [link for link in links if link not in seen]
        if not new_links:
            break
        seen.update(new_links)
        candidates = [link for link in new_links if int(re.search(r"-c(\d+)$", link).group(1)) >= MIN_CANDIDATE_COMPLAINT_ID]
        if not candidates:
            pages_without_candidates += 1
            if pages_without_candidates >= 2:
                break
            continue
        pages_without_candidates = 0
        for link in candidates:
            detail = parse_complaint_page(fetcher.get(link).text, link)
            detail["listing_page"] = page
            detail["collected_at_utc"] = _now()
            rows.append(detail)
    return rows


# ---------------------------------------------------------------- App Store product page

def _walk(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def parse_apple_app_page(page_html: str) -> list[dict[str, Any]]:
    reviews: dict[str, dict[str, Any]] = {}
    for blob in re.findall(r"<script[^>]*>\s*([\[{].*?)\s*</script>", page_html, re.S):
        try:
            data = json.loads(blob)
        except json.JSONDecodeError:
            continue
        for item in _walk(data):
            if item.get("$kind") != "Review":
                continue
            review_id = str(item.get("id") or item.get("reviewId") or "")
            contents = item.get("contents") or item.get("review") or ""
            if not contents:
                continue
            key = review_id or hashlib.sha256(str(contents).encode("utf-8")).hexdigest()[:16]
            reviews[key] = {
                "review_id": review_id,
                "date": str(item.get("date") or ""),
                "rating": item.get("rating"),
                "title": str(item.get("title") or ""),
                "text": str(contents),
                "is_developer_response": False,
            }
    return list(reviews.values())


def collect_apple_app_page(fetcher: PoliteFetcher) -> list[dict[str, Any]]:
    rows = parse_apple_app_page(fetcher.get(APPLE_APP_PAGE).text)
    for row in rows:
        row["url"] = APPLE_APP_PAGE
        row["app_id"] = APPLE_APP_ID
        row["collected_at_utc"] = _now()
    return rows


# ---------------------------------------------------------------- Corporate disclosures

def collect_corporate_documents(fetcher: PoliteFetcher, out_dir: Path) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    documents = []
    for document_type, period, url in CORPORATE_DOCUMENTS:
        response = fetcher.get(url)
        if response.status_code != 200 or not response.content.startswith(b"%PDF"):
            documents.append({"document_type": document_type, "period": period, "url": url, "status": f"HTTP {response.status_code} / not a PDF"})
            continue
        filename = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(urlsplit(url).path).name.replace("%27", "").replace("%20", "_"))
        target = out_dir / filename
        if target.exists():
            raise FileExistsError(f"Refusing to overwrite existing raw file: {target}")
        target.write_bytes(response.content)
        documents.append({
            "document_type": document_type,
            "period": period,
            "url": url,
            "listed_on": IR_SOURCE_PAGE,
            "raw_relative_path": target.relative_to(ROOT).as_posix(),
            "sha256": hashlib.sha256(response.content).hexdigest(),
            "bytes": len(response.content),
            "collected_at_utc": _now(),
            "status": "collected",
        })
    return documents


# ---------------------------------------------------------------- Orchestration

def _write_new_csv(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite existing raw file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


ALL_SOURCES = ("complaints", "apple", "corporate")


def run_collection(run_id: str, sources: tuple[str, ...] = ALL_SOURCES) -> dict[str, Any]:
    fetcher = PoliteFetcher()
    summary: dict[str, Any] = {"run_id": run_id, "started_at_utc": _now(), "user_agent": USER_AGENT,
                               "window": [WINDOW_START, WINDOW_END], "sources_requested": list(sources),
                               "sources": {}, "not_collected": NOT_COLLECTED}

    def attempt(name: str, func, *args):
        try:
            result = func(*args)
            summary["sources"][name] = {"status": "collected", "records": len(result)}
            return result
        except CollectionBlocked as exc:
            summary["sources"][name] = {"status": "blocked", "reason": str(exc)}
            return []

    complaints = attempt("ConsumerComplaints.in", collect_consumercomplaints, fetcher) if "complaints" in sources else []
    if complaints:
        path = RAW_DIR / "customer_feedback" / "complaints_consumercomplaints_in" / f"consumercomplaints_urban_company_{run_id}.csv"
        _write_new_csv(path, complaints, ["complaint_id", "url", "title", "date_published", "text", "listing_page", "collected_at_utc"])
        summary["sources"]["ConsumerComplaints.in"]["raw_relative_path"] = path.relative_to(ROOT).as_posix()

    apple = attempt("App Store product page", collect_apple_app_page, fetcher) if "apple" in sources else []
    if apple:
        path = RAW_DIR / "customer_feedback" / "apple_store_web" / f"apple_app_page_reviews_{run_id}.csv"
        _write_new_csv(path, apple, ["review_id", "date", "rating", "title", "text", "url", "app_id", "collected_at_utc"])
        summary["sources"]["App Store product page"]["raw_relative_path"] = path.relative_to(ROOT).as_posix()

    corporate = attempt("Investor-relations disclosures", collect_corporate_documents, fetcher,
                        RAW_DIR / "company_reports" / f"fy27_collected_{run_id}") if "corporate" in sources else []
    summary["corporate_documents"] = corporate
    summary["finished_at_utc"] = _now()
    summary["request_log"] = fetcher.log
    suffix = "" if tuple(sources) == ALL_SOURCES else "_" + "-".join(sources)
    log_path = RAW_DIR / "collection_logs" / f"public_collection_{run_id}{suffix}.json"
    if log_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing collection log: {log_path}")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect permitted public Urban Company sources (no LLM calls)")
    parser.add_argument("--run-id", required=True, help="Suffix for the new raw files, e.g. 20261128")
    parser.add_argument("--sources", nargs="+", choices=ALL_SOURCES, default=list(ALL_SOURCES))
    args = parser.parse_args()
    summary = run_collection(args.run_id, tuple(args.sources))
    print(json.dumps({k: v for k, v in summary.items() if k not in ("request_log", "corporate_documents")}, indent=2))
    print("corporate documents:", [(d["period"], d["document_type"], d["status"]) for d in summary.get("corporate_documents", [])])
    print("requests made:", len(summary["request_log"]))


if __name__ == "__main__":
    main()

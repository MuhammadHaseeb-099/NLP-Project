#!/usr/bin/env python3
"""
News article scraper (RSS + sitemap discovery, requests/BeautifulSoup first,
Playwright and Selenium only when a site blocks plain requests).

Usage:
    python scraper.py                      # discovery report, then scraping
    python scraper.py --discover-only      # only the discovery / feasibility report
    python scraper.py --categories sports,health --target 5000
    python scraper.py --fresh              # ignore the partial file and the discovery cache
    python scraper.py --config my_config   # use another config module

Settings live in config.py.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import html as html_lib
import importlib
import importlib.util
import json
import queue
import random
import re
import signal
import sys
import threading
import time
from collections import Counter, defaultdict, deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

config = None  # set by load_config()

STOP = threading.Event()
_print_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def log(message: str = "") -> None:
    with _print_lock:
        print(message, flush=True)


def fmt_duration(seconds) -> str:
    if seconds is None or seconds != seconds or seconds == float("inf"):
        return "--:--:--"
    seconds = int(max(0, seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_date(value) -> str:
    """Return an ISO 8601 UTC string when the value can be parsed, else the raw value."""
    if not value:
        return ""
    value = str(value).strip()
    if not value:
        return ""
    parsed = None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            parsed = None
    if parsed is None:
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


_TRACKING_PARAM = re.compile(r"^(utm_|fbclid|gclid|mc_|cmpid|ocid|ito$|ref$|source$)", re.I)


def normalize_url(url: str) -> str:
    parts = urlparse(url.strip())
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING_PARAM.match(k)]
    return urlunparse(("https", host, path, "", urlencode(query), ""))


def domain_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def local_name(tag) -> str:
    return tag.name.split(":")[-1].lower() if getattr(tag, "name", None) else ""


def child_text(element, *names) -> str:
    for child in element.find_all(True, recursive=False):
        if local_name(child) in names:
            text = child.get_text(strip=True)
            if text:
                return text
    return ""


def make_headers(user_agent: str) -> dict:
    return {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Upgrade-Insecure-Requests": "1",
        "Connection": "keep-alive",
    }


# --------------------------------------------------------------------------- #
# Source model
# --------------------------------------------------------------------------- #
class Source:
    def __init__(self, category: str, cfg: dict):
        self.category = category
        self.name = cfg["name"]
        self.key = (category, self.name)
        self.rss = list(cfg.get("rss", []))
        self.sitemaps = list(cfg.get("sitemaps", []))
        self.include = [re.compile(p, re.I) for p in cfg.get("include", [])]
        self.exclude = [re.compile(p, re.I) for p in list(config.GLOBAL_URL_EXCLUDE) + list(cfg.get("exclude", []))]
        self.sitemap_include = [re.compile(p, re.I) for p in cfg.get("sitemap_include", [])]
        self.sitemap_exclude = [
            re.compile(p, re.I) for p in list(config.SITEMAP_EXCLUDE_PATTERNS) + list(cfg.get("sitemap_exclude", []))
        ]
        self.section_include = [s.lower() for s in cfg.get("section_include", [])]
        self.section_exclude = [s.lower() for s in cfg.get("section_exclude", [])]
        self.strict_section = bool(cfg.get("strict_section", False))
        self.rss_category_specific = bool(cfg.get("rss_category_specific", False))
        self.multi_category = bool(cfg.get("multi_category", False))
        first = (self.rss + self.sitemaps + [""])[0]
        self.base = f"{urlparse(first).scheme or 'https'}://{urlparse(first).netloc}" if first else ""

    def url_allowed(self, url: str) -> bool:
        if not url.lower().startswith(("http://", "https://")):
            return False
        if any(p.search(url) for p in self.exclude):
            return False
        if self.include and not any(p.search(url) for p in self.include):
            return False
        return True

    def sitemap_allowed(self, url: str) -> bool:
        if any(p.search(url) for p in self.sitemap_exclude):
            return False
        if self.sitemap_include and not any(p.search(url) for p in self.sitemap_include):
            return False
        return True

    def section_decision(self, sections: list[str], keywords: list[str], trusted: bool) -> str:
        """Return '' when the article is accepted, otherwise a rejection reason."""
        sections_text = " | ".join(s.lower() for s in sections if s)
        all_text = sections_text + " | " + " | ".join(k.lower() for k in keywords if k)
        if self.section_exclude and any(k in sections_text for k in self.section_exclude):
            return "filtered_section"
        if self.section_include and not trusted:
            if any(k in all_text for k in self.section_include):
                return ""
            if sections_text.strip(" |") or keywords:
                return "filtered_section"
            return "no_section_info" if self.strict_section else ""
        return ""


@dataclass
class Candidate:
    url: str
    category: str
    source: str
    lastmod: str = ""
    title: str = ""
    author: str = ""
    description: str = ""
    published: str = ""
    trusted: bool = False
    origin: str = "sitemap"


# --------------------------------------------------------------------------- #
# HTTP layer
# --------------------------------------------------------------------------- #
class Response:
    __slots__ = ("status", "content", "headers", "encoding", "url")

    def __init__(self, status, content, headers, encoding, url):
        self.status = status
        self.content = content
        self.headers = headers
        self.encoding = encoding
        self.url = url

    def text(self) -> str:
        data = self.content
        if data[:2] == b"\x1f\x8b":
            try:
                data = gzip.decompress(data)
            except OSError:
                pass
        for enc in (self.encoding, "utf-8"):
            if not enc:
                continue
            try:
                return data.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return data.decode("utf-8", errors="replace")


class Http:
    def __init__(self):
        self._local = threading.local()

    def _session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            adapter = HTTPAdapter(pool_connections=64, pool_maxsize=64, max_retries=0)
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            self._local.session = session
        return session

    def get(self, url: str, headers: dict, cookies: dict | None = None) -> Response:
        response = self._session().get(
            url, headers=headers, cookies=cookies, timeout=config.REQUEST_TIMEOUT, stream=True, allow_redirects=True
        )
        try:
            chunks, size = [], 0
            for chunk in response.iter_content(65536):
                chunks.append(chunk)
                size += len(chunk)
                if size > config.MAX_RESPONSE_BYTES:
                    break
            content = b"".join(chunks)
        finally:
            response.close()
        match = re.search(r"charset=([\w-]+)", response.headers.get("content-type", ""), re.I)
        return Response(response.status_code, content, response.headers, match.group(1) if match else None, response.url)

    def get_with_retry(self, url: str, headers: dict, cookies: dict | None = None) -> Response | None:
        for attempt in range(config.MAX_RETRIES + 1):
            if STOP.is_set():
                return None
            try:
                response = self.get(url, headers, cookies)
            except requests.RequestException:
                time.sleep(config.RETRY_BACKOFF * (attempt + 1) + random.random() * 0.5)
                continue
            if response.status == 429:
                if attempt < config.MAX_RETRIES:
                    try:
                        wait = int(response.headers.get("Retry-After", ""))
                    except ValueError:
                        wait = 3 * (attempt + 1)
                    time.sleep(min(30, max(1, wait)))
                    continue
                return response
            if response.status >= 500 and response.status != 503 and attempt < config.MAX_RETRIES:
                time.sleep(config.RETRY_BACKOFF * (attempt + 1))
                continue
            return response
        return None


def looks_blocked(status: int, text: str) -> bool:
    if status in config.BLOCK_STATUS_CODES:
        return True
    if len(text) < config.BLOCK_MARKER_MAX_PAGE_CHARS:
        head = text[:20000].lower()
        return any(marker in head for marker in config.BLOCK_MARKERS)
    return False


# --------------------------------------------------------------------------- #
# Browser fallback (Playwright first, Selenium second)
# --------------------------------------------------------------------------- #
class BrowserService:
    """A small pool of browser threads. Each thread owns its own browser instance."""

    def __init__(self, engine: str, workers: int):
        self.engine = engine
        self.workers = workers
        self.tasks: queue.Queue = queue.Queue()
        self.threads: list[threading.Thread] = []
        self.failed = False

    def start(self) -> None:
        for index in range(self.workers):
            thread = threading.Thread(target=self._worker, name=f"{self.engine}-{index}", daemon=True)
            thread.start()
            self.threads.append(thread)

    def fetch(self, url: str):
        if self.failed:
            raise RuntimeError(f"{self.engine} is not available")
        future: Future = Future()
        self.tasks.put((url, future))
        return future.result(timeout=300)

    def close(self) -> None:
        for _ in self.threads:
            self.tasks.put(None)
        for thread in self.threads:
            thread.join(timeout=10)

    # ---- worker ----
    def _worker(self) -> None:
        driver = None
        try:
            driver = self._open()
        except Exception as exc:  # noqa: BLE001
            self.failed = True
            log(f"  [browser] {self.engine} could not start: {exc}")
        try:
            while True:
                item = self.tasks.get()
                if item is None:
                    break
                url, future = item
                if driver is None:
                    future.set_exception(RuntimeError(f"{self.engine} is not available"))
                    continue
                try:
                    future.set_result(self._fetch(driver, url))
                except Exception as exc:  # noqa: BLE001
                    future.set_exception(exc)
        finally:
            self._close(driver)

    def _wait_for_challenge(self, get_html, sleep) -> str:
        deadline = time.monotonic() + config.BROWSER_CHALLENGE_WAIT_SECONDS
        html = get_html()
        while looks_blocked(200, html) and time.monotonic() < deadline:
            sleep()
            html = get_html()
        return html

    def _open(self):
        if self.engine == "playwright":
            from playwright.sync_api import sync_playwright

            playwright = sync_playwright().start()
            browser = playwright.chromium.launch(
                headless=config.BROWSER_HEADLESS, args=["--disable-blink-features=AutomationControlled"]
            )
            context = browser.new_context(
                user_agent=config.BROWSER_USER_AGENT, locale="en-US", viewport={"width": 1366, "height": 850}
            )
            blocked = set(config.BROWSER_BLOCK_RESOURCES)
            context.route(
                "**/*",
                lambda route: route.abort() if route.request.resource_type in blocked else route.continue_(),
            )
            return {"playwright": playwright, "browser": browser, "context": context}
        if self.engine == "selenium":
            from selenium import webdriver
            from selenium.webdriver.chrome.options import Options

            options = Options()
            if config.BROWSER_HEADLESS:
                options.add_argument("--headless=new")
            for arg in ("--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled",
                        f"--user-agent={config.BROWSER_USER_AGENT}"):
                options.add_argument(arg)
            options.page_load_strategy = "eager"
            options.add_experimental_option("prefs", {"profile.managed_default_content_settings.images": 2})
            driver = webdriver.Chrome(options=options)
            driver.set_page_load_timeout(config.BROWSER_NAV_TIMEOUT_MS / 1000)
            return {"driver": driver}
        raise RuntimeError(f"unknown engine {self.engine}")

    def _fetch(self, handle, url: str):
        if self.engine == "playwright":
            page = handle["context"].new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=config.BROWSER_NAV_TIMEOUT_MS)
                html = self._wait_for_challenge(page.content, lambda: page.wait_for_timeout(1000))
                host = domain_of(url)
                cookies = {c["name"]: c["value"] for c in handle["context"].cookies()
                           if host.endswith(c["domain"].lstrip(".").replace("www.", ""))}
            finally:
                page.close()
            return html, cookies
        driver = handle["driver"]
        driver.get(url)
        html = self._wait_for_challenge(lambda: driver.page_source, lambda: time.sleep(1))
        cookies = {c["name"]: c["value"] for c in driver.get_cookies()}
        return html, cookies

    def _close(self, handle) -> None:
        if not handle:
            return
        try:
            if self.engine == "playwright":
                handle["context"].close()
                handle["browser"].close()
                handle["playwright"].stop()
            else:
                handle["driver"].quit()
        except Exception:  # noqa: BLE001
            pass


class DomainState:
    def __init__(self, domain: str):
        self.domain = domain
        self.lock = threading.Lock()
        self.semaphore = threading.Semaphore(config.PER_DOMAIN_CONCURRENCY)
        self.next_slot = 0.0
        self.mode = "requests"        # "requests" or "browser"
        self.user_agent = random.choice(config.USER_AGENTS)
        self.cookies: dict = {}
        self.blocks = 0
        self.blocked_total = 0
        self.browser_ok = 0

    def throttle(self) -> None:
        with self.lock:
            now = time.monotonic()
            slot = max(now, self.next_slot)
            self.next_slot = slot + config.PER_DOMAIN_MIN_INTERVAL
        if slot > now:
            time.sleep(slot - now)


class Fetcher:
    def __init__(self):
        self.http = Http()
        self.domains: dict[str, DomainState] = {}
        self.domains_lock = threading.Lock()
        self.services: dict[str, BrowserService | None] = {}
        self.services_lock = threading.Lock()

    def state(self, url: str) -> DomainState:
        domain = domain_of(url)
        with self.domains_lock:
            state = self.domains.get(domain)
            if state is None:
                state = self.domains[domain] = DomainState(domain)
            return state

    def service(self, engine: str) -> BrowserService | None:
        with self.services_lock:
            if engine in self.services:
                return self.services[engine]
            module = "playwright" if engine == "playwright" else "selenium"
            if importlib.util.find_spec(module) is None:
                log(f"  [browser] {engine} is not installed, skipping it")
                self.services[engine] = None
                return None
            service = BrowserService(engine, config.BROWSER_WORKERS)
            service.start()
            self.services[engine] = service
            return service

    def close(self) -> None:
        for service in self.services.values():
            if service:
                service.close()

    # ---- raw fetch used by discovery (RSS and sitemaps) ----
    def get_raw(self, url: str) -> Response | None:
        state = self.state(url)
        with state.semaphore:
            state.throttle()
            return self.http.get_with_retry(url, make_headers(state.user_agent), dict(state.cookies) or None)

    # ---- article fetch ----
    def fetch_html(self, url: str):
        """Return (html or None, reason, channel)."""
        state = self.state(url)
        with state.semaphore:
            if state.mode == "requests":
                state.throttle()
                response = self.http.get_with_retry(url, make_headers(state.user_agent), dict(state.cookies) or None)
                if response is None:
                    return None, "network_error", "requests"
                text = response.text()
                if not looks_blocked(response.status, text):
                    if response.status in (404, 410):
                        return None, "http_404", "requests"
                    if response.status >= 400:
                        return None, f"http_{response.status}", "requests"
                    with state.lock:
                        state.blocks = 0
                    return text, "ok", "requests"
                self._register_block(state)
            if not config.ENABLE_BROWSER_FALLBACK:
                return None, "blocked", "requests"
            return self._via_browser(state, url)

    def _register_block(self, state: DomainState) -> None:
        with state.lock:
            state.blocks += 1
            state.blocked_total += 1
            state.cookies = {}
            if state.blocks >= config.BLOCKS_BEFORE_BROWSER_MODE and state.mode == "requests":
                state.mode = "browser"
                log(f"  [block] {state.domain} keeps blocking plain requests, switching this domain to browser mode")

    def _via_browser(self, state: DomainState, url: str):
        for engine in config.BROWSER_ENGINE_ORDER:
            service = self.service(engine)
            if service is None or service.failed:
                continue
            try:
                html, cookies = service.fetch(url)
            except Exception:  # noqa: BLE001
                continue
            if html and not looks_blocked(200, html):
                with state.lock:
                    state.browser_ok += 1
                    if cookies:
                        state.cookies = cookies
                        state.user_agent = config.BROWSER_USER_AGENT
                    if state.mode == "browser" and cookies and state.browser_ok % config.BROWSER_RETRY_REQUESTS_EVERY == 0:
                        state.mode = "requests"
                        state.blocks = 0
                return html, "ok", engine
        return None, "blocked", "browser"


# --------------------------------------------------------------------------- #
# Discovery: RSS feeds and sitemaps
# --------------------------------------------------------------------------- #
_RE_SITEMAP_BLOCK = re.compile(r"<sitemap\b.*?</sitemap>", re.S | re.I)
_RE_URL_BLOCK = re.compile(r"<url\b.*?</url>", re.S | re.I)
_RE_LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</loc>", re.S | re.I)
_RE_LASTMOD = re.compile(r"<lastmod>\s*(.*?)\s*</lastmod>", re.S | re.I)
_RE_NEWS_TITLE = re.compile(r"<news:title>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</news:title>", re.S | re.I)
_RE_NEWS_DATE = re.compile(r"<news:publication_date>\s*(.*?)\s*</news:publication_date>", re.S | re.I)
_RE_HTML_XML_LINK = re.compile(r"""href=["']([^"']+?(?:\.xml|\.xml\.gz|sitemap[^"']*))["']""", re.I)


def parse_sitemap(text: str, base_url: str):
    """Return (kind, entries). kind is 'index' or 'urlset'."""
    head = text[:4000].lower()
    if "<sitemapindex" in head or (_RE_SITEMAP_BLOCK.search(text) and "<urlset" not in head):
        entries = []
        for block in _RE_SITEMAP_BLOCK.findall(text):
            loc = _RE_LOC.search(block)
            if loc:
                lastmod = _RE_LASTMOD.search(block)
                entries.append((html_lib.unescape(loc.group(1)), normalize_date(lastmod.group(1)) if lastmod else ""))
        return "index", entries
    entries = []
    for block in _RE_URL_BLOCK.findall(text):
        loc = _RE_LOC.search(block)
        if not loc:
            continue
        lastmod = _RE_LASTMOD.search(block)
        title = _RE_NEWS_TITLE.search(block)
        published = _RE_NEWS_DATE.search(block)
        entries.append({
            "url": html_lib.unescape(loc.group(1)),
            "lastmod": normalize_date(lastmod.group(1)) if lastmod else "",
            "title": html_lib.unescape(title.group(1)) if title else "",
            "published": normalize_date(published.group(1)) if published else "",
        })
    if entries:
        return "urlset", entries
    if "<html" in head:  # an HTML page that lists sitemap files
        links = []
        for href in _RE_HTML_XML_LINK.findall(text):
            href = html_lib.unescape(href)
            if href.startswith("/"):
                parts = urlparse(base_url)
                href = f"{parts.scheme}://{parts.netloc}{href}"
            if href.startswith("http"):
                links.append((href, ""))
        return "index", list(dict.fromkeys(links))
    return "urlset", []


def feed_link(item) -> str:
    for child in item.find_all(True, recursive=False):
        if local_name(child) == "link":
            href = child.get("href")
            rel = child.get("rel")
            rel_values = rel if isinstance(rel, list) else ([rel] if rel else [])
            if href and (not rel_values or "alternate" in rel_values):
                return href.strip()
            text = child.get_text(strip=True)
            if text:
                return text
    guid = child_text(item, "guid", "id")
    return guid if guid.startswith("http") else ""


def clean_html_text(value: str) -> str:
    if "<" in value:
        return " ".join(BeautifulSoup(value, "html.parser").get_text(" ", strip=True).split())
    return " ".join(value.split())


def parse_feed(text: str):
    soup = BeautifulSoup(text, "xml")
    entries = []
    for item in soup.find_all(lambda tag: local_name(tag) in ("item", "entry")):
        link = feed_link(item)
        if not link:
            continue
        categories = []
        for cat in item.find_all(lambda tag: local_name(tag) == "category"):
            value = cat.get_text(strip=True) or cat.get("term", "") or cat.get("label", "")
            if value:
                categories.append(value)
        author = child_text(item, "creator", "author")
        entries.append({
            "url": link,
            "title": clean_html_text(child_text(item, "title")),
            "published": normalize_date(child_text(item, "pubdate", "published", "date", "updated")),
            "author": clean_html_text(author),
            "description": clean_html_text(child_text(item, "description", "summary")),
            "categories": categories,
        })
    return entries


def discover_source(src: Source, fetcher: Fetcher):
    info = {
        "rss_feeds": [],
        "sitemap_roots": list(src.sitemaps),
        "sitemap_files_fetched": 0,
        "sitemap_files_failed": 0,
        "sitemap_errors": [],
        "urls_from_rss": 0,
        "sitemap_urls_seen": 0,
        "sitemap_urls_matched": 0,
        "candidates_unique": 0,
        "used_robots_fallback": False,
    }
    candidates: dict[str, Candidate] = {}

    def add(url, origin, lastmod="", title="", author="", description="", published="", trusted=False):
        url = url.strip()
        norm = normalize_url(url)
        existing = candidates.get(norm)
        if existing:
            existing.title = existing.title or title
            existing.author = existing.author or author
            existing.description = existing.description or description
            existing.published = existing.published or published
            existing.lastmod = max(existing.lastmod, lastmod)
            existing.trusted = existing.trusted or trusted
            return
        candidates[norm] = Candidate(url, src.category, src.name, lastmod or published, title, author,
                                     description, published, trusted, origin)

    # ---- RSS ----
    for feed_url in src.rss:
        entry = {"url": feed_url, "ok": False, "items": 0, "accepted": 0, "error": ""}
        info["rss_feeds"].append(entry)
        response = fetcher.get_raw(feed_url)
        if response is None:
            entry["error"] = "network_error"
            continue
        if response.status >= 400:
            entry["error"] = f"http_{response.status}"
            continue
        try:
            items = parse_feed(response.text())
        except Exception as exc:  # noqa: BLE001
            entry["error"] = f"parse_error: {exc}"
            continue
        entry["ok"] = bool(items)
        entry["items"] = len(items)
        if not items:
            entry["error"] = "no_items"
        for item in items:
            if not src.url_allowed(item["url"]):
                continue
            if src.section_decision(item["categories"], item["categories"], src.rss_category_specific):
                continue
            entry["accepted"] += 1
            add(item["url"], "rss", item["published"], item["title"], item["author"],
                item["description"], item["published"], src.rss_category_specific)
        info["urls_from_rss"] += entry["accepted"]

    # ---- sitemaps ----
    seen_sitemaps: set[str] = set()

    def crawl(roots: list[str]) -> None:
        frontier = [(root, 0) for root in roots if root not in seen_sitemaps]
        pool = ThreadPoolExecutor(config.SITEMAP_FETCH_THREADS)

        def fetch_parse(item):
            url, _depth = item
            response = fetcher.get_raw(url)
            if response is None:
                return None, [], "network_error"
            if response.status >= 400:
                return None, [], f"http_{response.status}"
            try:
                kind, entries = parse_sitemap(response.text(), url)
            except Exception as exc:  # noqa: BLE001
                return None, [], f"parse_error: {exc}"
            return kind, entries, ""

        try:
            while frontier and not STOP.is_set():
                if info["sitemap_files_fetched"] >= config.MAX_SITEMAP_FILES_PER_SOURCE:
                    break
                if info["sitemap_urls_matched"] >= config.MAX_CANDIDATES_PER_SOURCE:
                    break
                room = config.MAX_SITEMAP_FILES_PER_SOURCE - info["sitemap_files_fetched"]
                batch = frontier[: min(room, config.SITEMAP_FETCH_THREADS * 2)]
                frontier = frontier[len(batch):]
                batch = [b for b in batch if b[0] not in seen_sitemaps]
                for url, _ in batch:
                    seen_sitemaps.add(url)
                new_children = []
                for (url, depth), (kind, entries, error) in zip(batch, pool.map(fetch_parse, batch)):
                    info["sitemap_files_fetched"] += 1
                    if error:
                        info["sitemap_files_failed"] += 1
                        if len(info["sitemap_errors"]) < 10:
                            info["sitemap_errors"].append(f"{url} -> {error}")
                        continue
                    if kind == "index":
                        if depth + 1 > config.MAX_SITEMAP_DEPTH:
                            continue
                        children = [(loc, mod) for loc, mod in entries if loc not in seen_sitemaps and src.sitemap_allowed(loc)]
                        if any(mod for _, mod in children):
                            children.sort(key=lambda c: c[1], reverse=True)
                        else:
                            children.reverse()
                        new_children.extend((loc, depth + 1) for loc, _ in children)
                    else:
                        for entry in entries:
                            info["sitemap_urls_seen"] += 1
                            if src.url_allowed(entry["url"]):
                                info["sitemap_urls_matched"] += 1
                                add(entry["url"], "sitemap", entry["lastmod"], entry["title"],
                                    published=entry["published"])
                frontier = new_children + frontier
        finally:
            pool.shutdown(wait=True)

    crawl(src.sitemaps)

    if not info["sitemap_urls_matched"] and config.USE_ROBOTS_SITEMAP_FALLBACK and src.base:
        response = fetcher.get_raw(src.base + "/robots.txt")
        if response is not None and response.status < 400:
            roots = [m.strip() for m in re.findall(r"(?im)^\s*sitemap:\s*(\S+)", response.text())]
            roots = [r for r in roots if r not in seen_sitemaps]
            if roots:
                info["used_robots_fallback"] = True
                info["sitemap_roots"].extend(roots)
                crawl(roots)

    ordered = sorted(candidates.values(), key=lambda c: c.lastmod or "", reverse=True)
    info["candidates_unique"] = len(ordered)
    return ordered, info


def config_signature() -> str:
    return hashlib.md5(json.dumps(config.CATEGORIES, sort_keys=True).encode()).hexdigest()


def discover_all(sources: list[Source], fetcher: Fetcher, use_cache: bool):
    cache_path = config.DISCOVERY_CACHE
    if use_cache and config.USE_DISCOVERY_CACHE and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            age_hours = (time.time() - cached["saved_at"]) / 3600
            if cached.get("signature") == config_signature() and age_hours <= config.DISCOVERY_CACHE_HOURS:
                if all(f"{s.category}||{s.name}" in cached["sources"] for s in sources):
                    log(f"Using cached discovery ({age_hours:.1f} hours old). Use --fresh to rediscover.")
                    result = {}
                    for src in sources:
                        item = cached["sources"][f"{src.category}||{src.name}"]
                        result[src.key] = ([Candidate(**c) for c in item["candidates"]], item["info"])
                    return result
        except (OSError, ValueError, KeyError, TypeError):
            pass

    log(f"Discovering RSS feeds and sitemaps for {len(sources)} sources ...")
    result = {}
    done = [0]
    lock = threading.Lock()

    def work(src: Source):
        try:
            candidates, info = discover_source(src, fetcher)
        except Exception as exc:  # noqa: BLE001
            candidates, info = [], {"error": str(exc), "rss_feeds": [], "sitemap_files_fetched": 0,
                                    "sitemap_files_failed": 0, "urls_from_rss": 0, "sitemap_urls_seen": 0,
                                    "sitemap_urls_matched": 0, "candidates_unique": 0, "sitemap_errors": [],
                                    "sitemap_roots": src.sitemaps, "used_robots_fallback": False}
        with lock:
            done[0] += 1
            log(f"  [{done[0]:>2}/{len(sources)}] {src.category}/{src.name}: {len(candidates):,} candidate URLs")
        return src.key, (candidates, info)

    with ThreadPoolExecutor(config.DISCOVERY_WORKERS) as pool:
        for key, value in pool.map(work, sources):
            result[key] = value

    if config.USE_DISCOVERY_CACHE and not STOP.is_set():
        try:
            config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            payload = {
                "saved_at": time.time(),
                "signature": config_signature(),
                "sources": {f"{k[0]}||{k[1]}": {"candidates": [asdict(c) for c in v[0]], "info": v[1]}
                            for k, v in result.items()},
            }
            cache_path.write_text(json.dumps(payload), encoding="utf-8")
        except OSError:
            pass
    return result


def plan_quota(target: int, available: dict[str, int]):
    """Spread the target over sources as evenly as possible (water filling)."""
    quota = {name: 0 for name in available}
    remaining = target
    active = {name for name, count in available.items() if count > 0}
    while remaining > 0 and active:
        share = max(1, remaining // len(active))
        for name in sorted(active):
            give = min(share, available[name] - quota[name], remaining)
            quota[name] += give
            remaining -= give
            if quota[name] >= available[name]:
                active.discard(name)
            if remaining == 0:
                break
    return quota, remaining


def build_discovery_summary(sources, discovered, targets):
    summary = {}
    for category, target in targets.items():
        cat_sources = [s for s in sources if s.category == category]
        rows = {}
        for src in cat_sources:
            candidates, info = discovered[src.key]
            rows[src.name] = {
                "multi_category": src.multi_category,
                "rss_feeds_configured": len(src.rss),
                "rss_feeds_ok": sum(1 for f in info["rss_feeds"] if f["ok"]),
                "rss_feeds_detail": info["rss_feeds"],
                "sitemap_roots": info["sitemap_roots"],
                "sitemap_files_fetched": info["sitemap_files_fetched"] - info["sitemap_files_failed"],
                "sitemap_files_failed": info["sitemap_files_failed"],
                "sitemap_errors": info["sitemap_errors"],
                "urls_from_rss": info["urls_from_rss"],
                "sitemap_urls_seen": info["sitemap_urls_seen"],
                "sitemap_urls_matched_filters": info["sitemap_urls_matched"],
                "candidate_urls_unique": len(candidates),
                "used_robots_fallback": info["used_robots_fallback"],
            }
        total_candidates = sum(r["candidate_urls_unique"] for r in rows.values())
        required = int(target / config.EXPECTED_SUCCESS_RATE)
        if total_candidates >= required:
            verdict = "POSSIBLE"
        elif total_candidates >= target:
            verdict = "RISKY"
        else:
            verdict = "NOT_ENOUGH"
        quota, unfilled = plan_quota(
            target, {n: int(r["candidate_urls_unique"] * config.EXPECTED_SUCCESS_RATE) for n, r in rows.items()}
        )
        for name, row in rows.items():
            row["planned_articles"] = quota[name]
        summary[category] = {
            "target": target,
            "sources": rows,
            "rss_feeds_configured": sum(r["rss_feeds_configured"] for r in rows.values()),
            "rss_feeds_ok": sum(r["rss_feeds_ok"] for r in rows.values()),
            "sitemap_files_fetched": sum(r["sitemap_files_fetched"] for r in rows.values()),
            "candidate_urls_unique": total_candidates,
            "required_candidates": required,
            "verdict": verdict,
            "planned_shortfall": unfilled,
        }
    return summary


def print_discovery_report(summary):
    log("")
    log("=" * 100)
    log("DISCOVERY REPORT")
    log("=" * 100)
    for category, data in summary.items():
        log("")
        log(f"{category.upper()}  (target {data['target']:,} articles)")
        header = f"  {'Source':<26}{'RSS ok/total':>13}{'Sitemap files':>15}{'RSS URLs':>10}{'Sitemap URLs':>14}{'Candidates':>12}{'Planned':>9}"
        log(header)
        log("  " + "-" * (len(header) - 2))
        for name, row in data["sources"].items():
            flag = "*" if row["multi_category"] else " "
            log(f"  {(name + flag):<26}{str(row['rss_feeds_ok']) + '/' + str(row['rss_feeds_configured']):>13}"
                f"{row['sitemap_files_fetched']:>15,}{row['urls_from_rss']:>10,}{row['sitemap_urls_matched_filters']:>14,}"
                f"{row['candidate_urls_unique']:>12,}{row['planned_articles']:>9,}")
        log("  " + "-" * (len(header) - 2))
        log(f"  {'TOTAL':<26}{str(data['rss_feeds_ok']) + '/' + str(data['rss_feeds_configured']):>13}"
            f"{data['sitemap_files_fetched']:>15,}{'':>10}{'':>14}{data['candidate_urls_unique']:>12,}")
        verdict = data["verdict"]
        if verdict == "POSSIBLE":
            text = (f"POSSIBLE - {data['candidate_urls_unique']:,} candidates found, "
                    f"{data['required_candidates']:,} needed at {config.EXPECTED_SUCCESS_RATE:.0%} expected success")
        elif verdict == "RISKY":
            need = data["target"] / data["candidate_urls_unique"]
            text = (f"RISKY - {data['candidate_urls_unique']:,} candidates; the target is reached only if "
                    f"{need:.0%} or more of them become valid articles")
        else:
            text = (f"NOT ENOUGH - only {data['candidate_urls_unique']:,} candidates for a target of {data['target']:,}; "
                    f"add sources, raise MAX_SITEMAP_FILES_PER_SOURCE or relax the filters")
        log(f"  Verdict: {text}")
        problems = [f"{n}: {r['sitemap_errors'][0]}" for n, r in data["sources"].items()
                    if r["sitemap_errors"] and r["sitemap_files_fetched"] == 0]
        for problem in problems:
            log(f"  Warning: sitemap problem -> {problem}")
        for n, r in data["sources"].items():
            for feed in r["rss_feeds_detail"]:
                if not feed["ok"]:
                    log(f"  Warning: RSS failed for {n}: {feed['url']} ({feed['error']})")
    log("")
    log("  * = multi category source, filtered by URL pattern and section metadata")
    log("")
    log("SUMMARY")
    log(f"  {'Category':<12}{'RSS ok/total':>14}{'Sitemap files':>15}{'Candidates':>12}{'Target':>9}   Verdict")
    for category, data in summary.items():
        log(f"  {category:<12}{str(data['rss_feeds_ok']) + '/' + str(data['rss_feeds_configured']):>14}"
            f"{data['sitemap_files_fetched']:>15,}{data['candidate_urls_unique']:>12,}{data['target']:>9,}   {data['verdict']}")
    log("=" * 100)
    log("")


# --------------------------------------------------------------------------- #
# Article extraction
# --------------------------------------------------------------------------- #
ARTICLE_LD_TYPES = {"article", "newsarticle", "blogposting", "reportage", "analysisnewsarticle",
                    "opinionnewsarticle", "reviewnewsarticle", "techarticle", "scholarlyarticle",
                    "liveblogposting", "report"}
NOISE_TAGS = ("script", "style", "noscript", "nav", "footer", "aside", "form", "iframe", "svg", "button",
              "figure", "figcaption", "template")
CONTENT_SELECTORS = ("[itemprop=articleBody]", "article", "div.article-body", "div.entry-content",
                     "div.post-content", "div.article-content", "div.story-body", "div.body-content",
                     "main", "#content")
BOILERPLATE = re.compile(
    r"^(advertisement|sponsored content|read more|related:|related articles|subscribe|sign up|follow us|"
    r"click here|share this|copyright|all rights reserved|©)", re.I)


def collect_meta(soup) -> dict:
    meta = {}
    for tag in soup.find_all("meta"):
        key = (tag.get("property") or tag.get("name") or tag.get("itemprop") or "").strip().lower()
        value = tag.get("content")
        if key and value and key not in meta:
            meta[key] = value.strip()
    return meta


def collect_jsonld(soup) -> list[dict]:
    objects = []
    for tag in soup.find_all("script", type="application/ld+json"):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw, strict=False)
        except ValueError:
            continue
        stack = [data]
        while stack:
            current = stack.pop()
            if isinstance(current, list):
                stack.extend(current)
            elif isinstance(current, dict):
                objects.append(current)
                if "@graph" in current:
                    stack.append(current["@graph"])
    return objects


def pick_article_ld(objects: list[dict]) -> dict:
    for obj in objects:
        types = obj.get("@type")
        types = types if isinstance(types, list) else [types]
        if any(isinstance(t, str) and t.lower() in ARTICLE_LD_TYPES for t in types):
            return obj
    return {}


def names_from(value) -> list[str]:
    out = []
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        out.extend(names_from(value.get("name", "")))
    elif isinstance(value, list):
        for item in value:
            out.extend(names_from(item))
    return out


def clean_author(names: list[str]) -> str:
    cleaned = []
    for name in names:
        name = " ".join(str(name).split())
        name = re.sub(r"^(by|written by|posted by)\s+", "", name, flags=re.I).strip(" ,|-")
        if name and not name.lower().startswith("http") and len(name) < 120 and name not in cleaned:
            cleaned.append(name)
    return ", ".join(cleaned)


def paragraphs_from(node) -> list[str]:
    paragraphs, seen = [], set()
    for element in node.find_all(["p", "h2", "h3"]):
        text = " ".join(element.get_text(" ", strip=True).split())
        minimum = 25 if element.name == "p" else 15
        if len(text) < minimum or BOILERPLATE.match(text) or text in seen:
            continue
        seen.add(text)
        paragraphs.append(text)
    return paragraphs


def extract_content(soup) -> str:
    best, best_len = [], 0
    for selector in list(CONTENT_SELECTORS) + list(config.EXTRA_CONTENT_SELECTORS):
        try:
            nodes = soup.select(selector)[:6]
        except Exception:  # noqa: BLE001
            continue
        local_best, local_len = [], 0
        for node in nodes:
            paragraphs = paragraphs_from(node)
            total = sum(len(p) for p in paragraphs)
            if total > local_len:
                local_best, local_len = paragraphs, total
        if local_len >= config.MIN_CONTENT_CHARS:
            return config.CONTENT_PARAGRAPH_SEPARATOR.join(local_best)
        if local_len > best_len:
            best, best_len = local_best, local_len
    if best_len < config.MIN_CONTENT_CHARS:
        paragraphs = paragraphs_from(soup)
        if sum(len(p) for p in paragraphs) > best_len:
            best = paragraphs
    return config.CONTENT_PARAGRAPH_SEPARATOR.join(best)


def extract_article(html: str, cand: Candidate, src: Source):
    """Return (article dict, '') or (None, reason)."""
    soup = BeautifulSoup(html, "lxml")
    meta = collect_meta(soup)
    ld = pick_article_ld(collect_jsonld(soup))

    # ---- metadata (read before the noise tags are removed) ----
    title = ""
    for candidate in (ld.get("headline"), meta.get("og:title"), meta.get("twitter:title")):
        if isinstance(candidate, str) and candidate.strip():
            title = candidate.strip()
            break
    if not title and soup.h1:
        title = soup.h1.get_text(" ", strip=True)
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True)
    title = " ".join((title or cand.title).split())[:500]

    published = ""
    for candidate in (meta.get("article:published_time"), meta.get("og:article:published_time"),
                      ld.get("datePublished"), meta.get("date"), meta.get("pubdate"), meta.get("publish-date"),
                      meta.get("parsely-pub-date"), meta.get("sailthru.date"), meta.get("datepublished")):
        if isinstance(candidate, str) and candidate.strip():
            published = candidate
            break
    if not published:
        time_tag = soup.find("time", attrs={"datetime": True})
        if time_tag:
            published = time_tag.get("datetime", "")
    published = normalize_date(published) or cand.published or cand.lastmod

    author = clean_author(names_from(ld.get("author")))
    if not author:
        names = [meta.get("author", ""), meta.get("parsely-author", ""), meta.get("byl", "")]
        names += [meta.get("article:author", "")] if not meta.get("article:author", "").startswith("http") else []
        author = clean_author(names)
    if not author:
        tag = soup.select_one("[rel=author], [itemprop=author], .byline, [class*=byline], [class*=author-name]")
        if tag:
            author = clean_author([tag.get_text(" ", strip=True)])
    author = author or clean_author([cand.author])

    description = ""
    for candidate in (meta.get("og:description"), meta.get("description"), meta.get("twitter:description"),
                      ld.get("description")):
        if isinstance(candidate, str) and candidate.strip():
            description = candidate.strip()
            break
    description = " ".join((description or cand.description).split())

    canonical = ""
    link = soup.find("link", rel="canonical")
    if link and link.get("href", "").startswith("http"):
        canonical = link["href"]
    elif meta.get("og:url", "").startswith("http"):
        canonical = meta["og:url"]

    # ---- section / category check (needed for multi category sources) ----
    sections = [meta.get("article:section", ""), meta.get("section", ""), meta.get("parsely-section", "")]
    sections += names_from(ld.get("articleSection"))
    keywords = [meta.get("keywords", "")] + names_from(ld.get("keywords"))
    reason = src.section_decision([s for s in sections if s], [k for k in keywords if k], cand.trusted)
    if reason:
        return None, reason

    # ---- content ----
    for tag in soup.find_all(NOISE_TAGS):
        tag.decompose()
    content = extract_content(soup)
    if len(content) < config.MIN_CONTENT_CHARS and isinstance(ld.get("articleBody"), str):
        body = clean_html_text(ld["articleBody"])
        if len(body) > len(content):
            content = body
    if len(content) < config.MIN_CONTENT_CHARS or len(content.split()) < config.MIN_CONTENT_WORDS:
        return None, "too_short"
    if not title:
        return None, "no_title"

    return {
        "category": cand.category,
        "source": cand.source,
        "title": title,
        "url": cand.url,
        "published_time": published,
        "author": author,
        "description": description,
        "content": content,
        "canonical": canonical,
    }, ""


def content_fingerprint(content: str) -> str:
    normalized = re.sub(r"\W+", " ", content.lower()).strip()
    return hashlib.sha1(normalized.encode("utf-8", "ignore")).hexdigest()


# --------------------------------------------------------------------------- #
# Scraping state
# --------------------------------------------------------------------------- #
class State:
    def __init__(self, targets: dict[str, int]):
        self.targets = targets
        self.lock = threading.Lock()
        self.claimed: set[str] = set()
        self.seen_urls: set[str] = set()
        self.seen_hashes: set[str] = set()
        self.count: Counter = Counter()
        self.source_count: Counter = Counter()
        self.attempts: Counter = Counter()
        self.failures: dict = defaultdict(Counter)
        self.channels: dict = defaultdict(Counter)
        self.file = None
        self.unflushed = 0

    def open_output(self, resume: bool) -> int:
        config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        loaded = 0
        path = config.PARTIAL_JSONL
        if resume and path.exists():
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    self.seen_urls.add(normalize_url(record["url"]))
                    self.claimed.add(normalize_url(record["url"]))
                    self.seen_hashes.add(content_fingerprint(record["content"]))
                    if record["category"] in self.targets:
                        self.count[record["category"]] += 1
                        self.source_count[(record["category"], record["source"])] += 1
                    loaded += 1
            self.file = path.open("a", encoding="utf-8")
        else:
            self.file = path.open("w", encoding="utf-8")
        return loaded

    def close_output(self) -> None:
        if self.file:
            self.file.flush()
            self.file.close()

    def category_full(self, category: str) -> bool:
        return self.count[category] >= self.targets[category]

    def claim(self, norm_url: str) -> bool:
        with self.lock:
            if norm_url in self.claimed:
                return False
            self.claimed.add(norm_url)
            return True

    def note_attempt(self, key, channel: str) -> None:
        with self.lock:
            self.attempts[key] += 1
            self.channels[key][channel] += 1

    def note_failure(self, key, reason: str) -> None:
        with self.lock:
            self.failures[key][reason] += 1

    def accept(self, cand: Candidate, article: dict) -> str:
        key = (cand.category, cand.source)
        norm = normalize_url(cand.url)
        canonical = normalize_url(article["canonical"]) if article.get("canonical") else ""
        fingerprint = content_fingerprint(article["content"])
        with self.lock:
            if self.category_full(cand.category):
                return "category_full"
            if canonical and canonical != norm and canonical in self.seen_urls:
                return "duplicate_url"
            if fingerprint in self.seen_hashes:
                return "duplicate_content"
            self.seen_hashes.add(fingerprint)
            self.seen_urls.add(norm)
            if canonical:
                self.seen_urls.add(canonical)
            self.count[cand.category] += 1
            self.source_count[key] += 1
            record = {k: v for k, v in article.items() if k != "canonical"}
            record["scraped_at"] = now_iso()
            self.file.write(json.dumps(record, ensure_ascii=False) + "\n")
            self.unflushed += 1
            if self.unflushed >= 50:
                self.file.flush()
                self.unflushed = 0
        return "ok"

    def snapshot(self):
        with self.lock:
            return dict(self.count), sum(sum(c.values()) for c in self.failures.values()), \
                {cat: sum(sum(c.values()) for key, c in self.failures.items() if key[0] == cat) for cat in self.targets}


class Dispatcher:
    """Round-robin over (category, source) queues so every domain gets a steady, polite load."""

    def __init__(self, queues: dict, state: State):
        self.queues = queues
        self.state = state
        self.keys = list(queues.keys())
        self.index = 0
        self.lock = threading.Lock()

    def next(self) -> Candidate | None:
        with self.lock:
            for _ in range(len(self.keys)):
                key = self.keys[self.index]
                self.index = (self.index + 1) % len(self.keys)
                queue_ = self.queues[key]
                if queue_ and not self.state.category_full(key[0]):
                    return queue_.popleft()
        return None


class Scraper:
    def __init__(self, sources: dict, state: State, fetcher: Fetcher, dispatcher: Dispatcher):
        self.sources = sources
        self.state = state
        self.fetcher = fetcher
        self.dispatcher = dispatcher

    def process(self, cand: Candidate) -> None:
        key = (cand.category, cand.source)
        if not self.state.claim(normalize_url(cand.url)):
            self.state.note_failure(key, "duplicate_url")
            return
        html, reason, channel = self.fetcher.fetch_html(cand.url)
        self.state.note_attempt(key, channel)
        if html is None:
            self.state.note_failure(key, reason)
            return
        try:
            article, reason = extract_article(html, cand, self.sources[key])
        except Exception:  # noqa: BLE001
            self.state.note_failure(key, "parse_error")
            return
        if article is None:
            self.state.note_failure(key, reason)
            return
        outcome = self.state.accept(cand, article)
        if outcome != "ok" and outcome != "category_full":
            self.state.note_failure(key, outcome)

    def worker(self) -> None:
        while not STOP.is_set():
            cand = self.dispatcher.next()
            if cand is None:
                return
            try:
                self.process(cand)
            except Exception:  # noqa: BLE001
                self.state.note_failure((cand.category, cand.source), "unexpected_error")


class Reporter(threading.Thread):
    def __init__(self, state: State, started: float, done: threading.Event, start_counts: dict):
        super().__init__(daemon=True)
        self.state = state
        self.started = started
        self.done = done
        self.start_counts = start_counts

    def run(self) -> None:
        samples: deque = deque()
        while not self.done.wait(config.PROGRESS_INTERVAL_SECONDS):
            counts, failed_total, failed_by_cat = self.state.snapshot()
            now = time.monotonic()
            samples.append((now, dict(counts)))
            while len(samples) > 2 and now - samples[0][0] > config.RATE_WINDOW_SECONDS:
                samples.popleft()
            first_time, first_counts = samples[0]
            span = max(1e-9, now - first_time) if len(samples) > 1 else max(1e-9, now - self.started)
            base = first_counts if len(samples) > 1 else self.start_counts
            total = sum(counts.values())
            target_total = sum(self.state.targets.values())
            overall_rate = (total - sum(base.get(c, 0) for c in self.state.targets)) / span
            remaining_total = sum(max(0, self.state.targets[c] - counts.get(c, 0)) for c in self.state.targets)
            lines = [f"[{fmt_duration(now - self.started)}] OVERALL {total:,}/{target_total:,} "
                     f"({total / target_total:.1%}) | {overall_rate:.1f} articles/s | failed {failed_total:,} | "
                     f"time remaining {fmt_duration(remaining_total / overall_rate) if overall_rate > 0 else '--:--:--'}"]
            for category, target in self.state.targets.items():
                done = counts.get(category, 0)
                rate = (done - base.get(category, 0)) / span
                remaining = max(0, target - done)
                eta = "done" if remaining == 0 else (fmt_duration(remaining / rate) if rate > 0 else "--:--:--")
                lines.append(f"    {category:<11}{done:>7,}/{target:<7,} ({done / target:>6.1%}) | "
                             f"failed {failed_by_cat.get(category, 0):>6,} | remaining {eta}")
            log("\n".join(lines))


# --------------------------------------------------------------------------- #
# Output files
# --------------------------------------------------------------------------- #
CSV_FIELDS = ["source", "title", "url", "published_time", "author", "description", "content", "category"]


def write_outputs(targets: dict, sources: list[Source]):
    """Build the CSV from the JSONL file and collect quality statistics."""
    stats = defaultdict(lambda: {"collected": 0, "with_author": 0, "with_published_time": 0,
                                 "with_description": 0, "words": 0, "oldest": "", "newest": ""})
    handles = {}
    writers = {}
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    main_handle = config.OUTPUT_CSV.open("w", encoding=config.CSV_ENCODING, newline="")
    main_writer = csv.DictWriter(main_handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
    main_writer.writeheader()
    try:
        if config.PARTIAL_JSONL.exists():
            with config.PARTIAL_JSONL.open("r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if record["category"] not in targets:
                        continue
                    main_writer.writerow(record)
                    if config.CSV_PER_CATEGORY:
                        category = record["category"]
                        if category not in writers:
                            path = config.OUTPUT_CSV.with_name(f"{config.OUTPUT_CSV.stem}_{category}.csv")
                            handles[category] = path.open("w", encoding=config.CSV_ENCODING, newline="")
                            writers[category] = csv.DictWriter(handles[category], fieldnames=CSV_FIELDS, extrasaction="ignore")
                            writers[category].writeheader()
                        writers[category].writerow(record)
                    entry = stats[(record["category"], record["source"])]
                    entry["collected"] += 1
                    entry["with_author"] += bool(record.get("author"))
                    entry["with_published_time"] += bool(record.get("published_time"))
                    entry["with_description"] += bool(record.get("description"))
                    entry["words"] += len(record["content"].split())
                    published = record.get("published_time", "")
                    if published[:2] == "20":
                        entry["oldest"] = min(entry["oldest"] or published, published)
                        entry["newest"] = max(entry["newest"], published)
    finally:
        main_handle.close()
        for handle in handles.values():
            handle.close()
    return stats


def build_report(args_info, summary, state: State, sources: list[Source], fetcher: Fetcher, stats, started_at,
                 started_mono, interrupted: bool):
    collection = {}
    for category, target in args_info["targets"].items():
        cat_sources = {}
        for src in [s for s in sources if s.category == category]:
            entry = stats.get(src.key, {"collected": 0, "with_author": 0, "with_published_time": 0,
                                        "with_description": 0, "words": 0, "oldest": "", "newest": ""})
            collected = entry["collected"]
            cat_sources[src.name] = {
                "collected": collected,
                "fetch_attempts_this_run": state.attempts[src.key],
                "fetched_via": dict(state.channels[src.key]),
                "failures_this_run": dict(state.failures[src.key]),
                "avg_words": round(entry["words"] / collected, 1) if collected else 0,
                "with_author_pct": round(100 * entry["with_author"] / collected, 1) if collected else 0,
                "with_published_time_pct": round(100 * entry["with_published_time"] / collected, 1) if collected else 0,
                "with_description_pct": round(100 * entry["with_description"] / collected, 1) if collected else 0,
                "oldest_article": entry["oldest"],
                "newest_article": entry["newest"],
                "multi_category_source": src.multi_category,
            }
        collected_total = sum(s["collected"] for s in cat_sources.values())
        collection[category] = {
            "target": target,
            "collected": collected_total,
            "target_met": collected_total >= target,
            "shortfall": max(0, target - collected_total),
            "sources": cat_sources,
        }
    domains = {d: {"mode": s.mode, "blocked_responses": s.blocked_total, "browser_fetches_ok": s.browser_ok}
               for d, s in fetcher.domains.items() if s.blocked_total or s.browser_ok}
    return {
        "run": {
            "started_at": started_at,
            "finished_at": now_iso(),
            "duration_seconds": round(time.monotonic() - started_mono, 1),
            "duration": fmt_duration(time.monotonic() - started_mono),
            "interrupted": interrupted,
            "resumed_articles": args_info["resumed"],
            "max_workers": config.MAX_WORKERS,
            "expected_success_rate": config.EXPECTED_SUCCESS_RATE,
            "total_articles": sum(c["collected"] for c in collection.values()),
        },
        "discovery": summary,
        "collection": collection,
        "block_handling": domains,
        "files": {"csv": str(config.OUTPUT_CSV), "json_report": str(config.OUTPUT_JSON),
                  "partial_jsonl": str(config.PARTIAL_JSONL)},
    }


def print_final_summary(report) -> None:
    log("")
    log("=" * 100)
    log("FINAL SUMMARY")
    log("=" * 100)
    for category, data in report["collection"].items():
        status = "TARGET MET" if data["target_met"] else f"SHORT BY {data['shortfall']:,}"
        log(f"{category.upper()}: {data['collected']:,}/{data['target']:,}  ({status})")
        for name, row in data["sources"].items():
            reasons = ", ".join(f"{k}={v:,}" for k, v in sorted(row["failures_this_run"].items(), key=lambda x: -x[1])[:3])
            log(f"    {name:<28}{row['collected']:>8,} articles   avg {row['avg_words']:>6.0f} words"
                + (f"   | top failures: {reasons}" if reasons else ""))
    run = report["run"]
    log("")
    log(f"Total articles: {run['total_articles']:,} in {run['duration']}")
    log(f"CSV : {report['files']['csv']}")
    log(f"JSON: {report['files']['json_report']}")
    log("=" * 100)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def load_config(name: str) -> None:
    global config
    sys.path.insert(0, ".")
    config = importlib.import_module(name)


def parse_args():
    parser = argparse.ArgumentParser(description="News article scraper")
    parser.add_argument("--config", default="config", help="config module name (default: config)")
    parser.add_argument("--discover-only", action="store_true", help="only run discovery and print the report")
    parser.add_argument("--categories", default="", help="comma separated list of categories to run")
    parser.add_argument("--target", type=int, default=0, help="override the target per category")
    parser.add_argument("--fresh", action="store_true", help="ignore the partial file and the discovery cache")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    load_config(args.config)

    selected = [c.strip() for c in args.categories.split(",") if c.strip()] or list(config.CATEGORIES)
    unknown = [c for c in selected if c not in config.CATEGORIES]
    if unknown:
        log(f"Unknown categories: {', '.join(unknown)}. Available: {', '.join(config.CATEGORIES)}")
        return 2
    targets = {c: (args.target or config.CATEGORY_TARGETS.get(c, config.TARGET_PER_CATEGORY)) for c in selected}
    sources = [Source(category, cfg) for category in selected for cfg in config.CATEGORIES[category]]
    sources_by_key = {s.key: s for s in sources}

    def handle_sigint(signum, frame):  # noqa: ARG001
        if STOP.is_set():
            raise KeyboardInterrupt
        log("\nStopping ... finishing running requests and saving what was collected (press Ctrl+C again to force quit)")
        STOP.set()

    signal.signal(signal.SIGINT, handle_sigint)

    started_at = now_iso()
    started_mono = time.monotonic()
    fetcher = Fetcher()

    try:
        discovered = discover_all(sources, fetcher, use_cache=not args.fresh)
        summary = build_discovery_summary(sources, discovered, targets)
        print_discovery_report(summary)
        if args.discover_only or STOP.is_set():
            config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            (config.OUTPUT_DIR / "discovery_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
            log(f"Discovery report saved to {config.OUTPUT_DIR / 'discovery_report.json'}")
            return 0

        state = State(targets)
        resumed = state.open_output(resume=config.RESUME and not args.fresh)
        if resumed:
            log(f"Resuming: {resumed:,} articles already collected "
                + ", ".join(f"{c}={state.count[c]:,}" for c in targets))

        # Build one queue per (category, source), newest URLs first, skipping URLs already collected.
        queues: dict = {}
        by_index: dict[int, list] = defaultdict(list)
        for category in selected:
            for position, src in enumerate([s for s in sources if s.category == category]):
                candidates = [c for c in discovered[src.key][0] if normalize_url(c.url) not in state.claimed]
                by_index[position].append((category, src.name, deque(candidates)))
        for position in sorted(by_index):  # interleave categories so neighbouring queues are different domains
            for category, name, items in by_index[position]:
                queues[(category, name)] = items

        dispatcher = Dispatcher(queues, state)
        scraper = Scraper(sources_by_key, state, fetcher, dispatcher)
        done = threading.Event()
        start_counts = dict(state.count)
        Reporter(state, time.monotonic(), done, start_counts).start()

        log(f"Scraping with {config.MAX_WORKERS} workers ... (Ctrl+C stops safely and keeps the data)")
        threads = [threading.Thread(target=scraper.worker, daemon=True) for _ in range(config.MAX_WORKERS)]
        for thread in threads:
            thread.start()
        try:
            while any(t.is_alive() for t in threads):
                time.sleep(0.5)
        except KeyboardInterrupt:
            STOP.set()
        done.set()
        for thread in threads:
            thread.join(timeout=30)
        state.close_output()

        log("Writing CSV and JSON files ...")
        stats = write_outputs(targets, sources)
        report = build_report({"targets": targets, "resumed": resumed}, summary, state, sources, fetcher, stats,
                              started_at, started_mono, STOP.is_set())
        config.OUTPUT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        if not config.KEEP_PARTIAL_JSONL and not STOP.is_set():
            config.PARTIAL_JSONL.unlink(missing_ok=True)
        print_final_summary(report)
        return 0
    finally:
        fetcher.close()


if __name__ == "__main__":
    sys.exit(main())

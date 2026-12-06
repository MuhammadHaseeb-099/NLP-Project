"""
Configuration for scraper.py

Everything you may want to tune lives here: targets, speed, anti-block
behaviour, output paths and the list of sources for every category.

Source options (all optional except name):
    name                    display name
    rss                     list of RSS / Atom feed URLs
    sitemaps                list of XML sitemap (or sitemap index) URLs
    include                 regex list: a URL must match at least one (if the list is not empty)
    exclude                 regex list: a URL matching any of these is dropped
    section_include         keywords: the article section/keywords (page metadata or RSS
                            categories) must contain one of them
    section_exclude         keywords: drop the article if its section contains one of them
    strict_section          True = if section_include is set and the page exposes no section
                            information, drop the article (use for multi-category sources
                            where the URL does not reveal the category)
    rss_category_specific   True = the RSS feed only contains this category, so RSS items
                            skip the section check
    multi_category          informational flag, shown in the discovery report
    sitemap_include         regex list for child sitemap URLs (optional)
    sitemap_exclude         regex list for child sitemap URLs (optional)
"""

from pathlib import Path

# --------------------------------------------------------------------------- #
# Targets
# --------------------------------------------------------------------------- #
TARGET_PER_CATEGORY = 2000
CATEGORY_TARGETS = {}

# Share of discovered candidate URLs that is expected to become a valid article
# (paywalls, short pages, duplicates and errors reduce it). Used for the
# feasibility verdict in the discovery report.
EXPECTED_SUCCESS_RATE = 0.70

# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #
OUTPUT_DIR = Path("output")
OUTPUT_CSV = OUTPUT_DIR / "articles.csv"
OUTPUT_JSON = OUTPUT_DIR / "collection_report.json"
PARTIAL_JSONL = OUTPUT_DIR / "articles_partial.jsonl"    # live backup, also used for resume
DISCOVERY_CACHE = OUTPUT_DIR / "discovery_cache.json"
CSV_PER_CATEGORY = False         # True = also write one CSV per category
CSV_ENCODING = "utf-8"
KEEP_PARTIAL_JSONL = True

RESUME = True                    # continue from articles_partial.jsonl if it exists
USE_DISCOVERY_CACHE = True
DISCOVERY_CACHE_HOURS = 12

# --------------------------------------------------------------------------- #
# Speed and politeness
# --------------------------------------------------------------------------- #
MAX_WORKERS = 24                 # total scraping threads
PER_DOMAIN_CONCURRENCY = 4       # parallel requests per domain
PER_DOMAIN_MIN_INTERVAL = 0.2    # seconds between request starts on one domain
REQUEST_TIMEOUT = (8, 20)        # (connect, read) seconds
MAX_RETRIES = 2
RETRY_BACKOFF = 1.5
MAX_RESPONSE_BYTES = 4_000_000
PROGRESS_INTERVAL_SECONDS = 10
RATE_WINDOW_SECONDS = 90         # window used for the speed / ETA estimate

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
]

# --------------------------------------------------------------------------- #
# Discovery (RSS + sitemaps)
# --------------------------------------------------------------------------- #
DISCOVERY_WORKERS = 12                   # sources discovered in parallel
SITEMAP_FETCH_THREADS = 6                # child sitemaps fetched in parallel per source
MAX_SITEMAP_FILES_PER_SOURCE = 150
MAX_SITEMAP_DEPTH = 3
MAX_CANDIDATES_PER_SOURCE = 6000         # stop crawling a source after this many matching URLs
USE_ROBOTS_SITEMAP_FALLBACK = True       # read Sitemap: lines from robots.txt if configured ones give nothing

# Child sitemaps whose URL matches one of these are skipped (not article sitemaps).
SITEMAP_EXCLUDE_PATTERNS = [
    r"(^|[-_/.])(image|images|video|videos|tag|tags|author|authors|category|categories|taxonomy|podcast|podcasts|user|users|page|pages)([-_/.0-9]|$)",
]

# URLs matching these are never articles.
GLOBAL_URL_EXCLUDE = [
    r"\.(jpg|jpeg|png|gif|webp|svg|pdf|mp4|mp3|zip|xml|json|css|js)(\?|$)",
    r"/(tag|tags|author|authors|category|categories|topic|topics|page|search|login|subscribe)/",
    r"/feed/?$",
    r"[?&]amp(=|$)",
]

# --------------------------------------------------------------------------- #
# Block handling: requests -> Playwright -> Selenium
# --------------------------------------------------------------------------- #
ENABLE_BROWSER_FALLBACK = True
BROWSER_ENGINE_ORDER = ["playwright", "selenium"]
BLOCKS_BEFORE_BROWSER_MODE = 3           # consecutive blocks before a domain switches to browser mode
BROWSER_WORKERS = 3                      # browser instances per engine
BROWSER_HEADLESS = True
BROWSER_NAV_TIMEOUT_MS = 30000
BROWSER_CHALLENGE_WAIT_SECONDS = 12      # how long to wait for a bot-check page to resolve
BROWSER_BLOCK_RESOURCES = ["image", "media", "font"]
BROWSER_USER_AGENT = USER_AGENTS[0]
BROWSER_RETRY_REQUESTS_EVERY = 20        # in browser mode, retry plain requests (with cookies) every N browser fetches

BLOCK_STATUS_CODES = {401, 403, 407, 429, 451, 503}
BLOCK_MARKERS = [
    "just a moment...", "cf-browser-verification", "attention required", "access denied",
    "px-captcha", "are you a robot", "unusual traffic", "verify you are human",
    "enable javascript and cookies", "pardon our interruption", "_incapsula_",
    "request unsuccessful", "captcha-delivery", "please verify you are a human",
]
BLOCK_MARKER_MAX_PAGE_CHARS = 30000      # block markers are only checked on small pages

# --------------------------------------------------------------------------- #
# Article quality
# --------------------------------------------------------------------------- #
MIN_CONTENT_CHARS = 500
MIN_CONTENT_WORDS = 80
CONTENT_PARAGRAPH_SEPARATOR = "\n"
EXTRA_CONTENT_SELECTORS = []             # extra CSS selectors tried for the article body

# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #
CATEGORIES = {
    # ------------------------------------------------------------------ #
    "technology": [
        {
            "name": "Ars Technica",
            "rss": ["https://feeds.arstechnica.com/arstechnica/index"],
            "sitemaps": ["https://arstechnica.com/sitemap.xml"],
            "include": [r"arstechnica\.com/(gadgets|information-technology|tech-policy|gaming|security|apple|ai|business|cars)/\d{4}/"],
            "exclude": [r"/(video|gallery)/"],
            "multi_category": True,
        },
        {
            "name": "Tom's Hardware",
            "rss": ["https://www.tomshardware.com/feeds/all"],
            "sitemaps": ["https://www.tomshardware.com/sitemap.xml"],
            "include": [r"tomshardware\.com/(news|reviews|pc-components|laptops|desktops|peripherals|software|tech-industry|networking|raspberry-pi|3d-printing|video-games|how-to)(/|$)"],
            "exclude": [r"/(deals|forum|forums|best-picks)/"],
        },
        {
            "name": "Android Authority",
            "rss": ["https://www.androidauthority.com/feed/"],
            "sitemaps": ["https://www.androidauthority.com/sitemap_index.xml"],
            "exclude": [r"/(deals|giveaways?|forums?)/", r"-deal(s)?-\d+/?$"],
        },
    ],
    # ------------------------------------------------------------------ #
    "sports": [
        {
            "name": "ESPN",
            "rss": ["https://www.espn.com/espn/rss/news"],
            "sitemaps": ["https://www.espn.com/sitemap.xml"],
            "include": [r"espn\.com/.+/(story|blog)/_/id/\d+"],
            "exclude": [r"/video/", r"/watch/", r"/odds", r"/fantasy/", r"/betting/"],
            "rss_category_specific": True,
        },
        {
            "name": "Sporting News",
            "rss": ["https://www.sportingnews.com/us/rss"],
            "sitemaps": ["https://www.sportingnews.com/sitemap.xml"],
            "include": [r"sportingnews\.com/(us|uk|ca|au|in)/[^/]+/news/"],
            "exclude": [r"/(betting|odds|promo|bonus|video)/"],
            "rss_category_specific": True,
        },
        {
            "name": "Sportskeeda",
            "sitemaps": ["https://www.sportskeeda.com/sitemap.xml"],
            "include": [
                r"sportskeeda\.com/(cricket|football|nba|basketball|nfl|mlb|baseball|nhl|hockey|tennis|golf|f1|formula-1|mma|wwe|wrestling|soccer)/"
            ],
            "exclude": [r"/(video|videos|quiz|quizzes|gallery|go)/"],
            "multi_category": True,
        },
    ],
    # ------------------------------------------------------------------ #
    "health": [
        {
            "name": "Medical News Today",
            "sitemaps": ["https://www.medicalnewstoday.com/sitemap.xml"],
            "include": [r"medicalnewstoday\.com/articles/"],
            "exclude": [r"/(quiz|slideshow|video)"],
        },
        {
            "name": "Fierce Healthcare",
            "rss": ["https://www.fiercehealthcare.com/rss/xml"],
            "sitemaps": ["https://www.fiercehealthcare.com/sitemap.xml"],
            "exclude": [r"/(events|webinars|resources|sponsored|white-papers|podcasts|video|videos)(/|$)"],
        },
        {
            "name": "Harvard Health Publishing",
            "rss": ["https://www.health.harvard.edu/blog/feed"],
            "sitemaps": ["https://www.health.harvard.edu/sitemap_index.xml"],
            "exclude": [r"/(newsletters?|topics|a-to-z|ebooks?|special-health-reports|about|search|products|events|cart|store)(/|$)"],
        },
    ],
    # ------------------------------------------------------------------ #
    "politics": [
        {
            "name": "POLITICO",
            "rss": ["https://rss.politico.com/politics-news.xml"],
            "sitemaps": ["https://www.politico.com/sitemap/sitemap-index.xml"],
            "include": [r"politico\.com/(news|story)/\d{4}/"],
            "exclude": [r"/(newsletters?|live-updates|podcasts?|video|interactives?|events|cartoons?)/"],
            "multi_category": True,
            "rss_category_specific": True,
        },
        {
            "name": "National Review",
            "rss": ["https://www.nationalreview.com/feed/"],
            "sitemaps": ["https://www.nationalreview.com/sitemap_index.xml"],
            "include": [r"nationalreview\.com/(\d{4}/\d{2}/|corner/|news/)"],
            "exclude": [r"/(magazine|podcasts?|video|author|books?|arts)/"],
            "multi_category": True,
        },
        {
            "name": "Mother Jones",
            "rss": ["https://www.motherjones.com/feed/"],
            "sitemaps": ["https://www.motherjones.com/sitemap.xml"],
            "include": [r"motherjones\.com/(politics|crime-justice)/\d{4}/"],
            "exclude": [r"/(video|podcasts?|donate|fundraiser)/"],
            "multi_category": True,
        },
    ],
}

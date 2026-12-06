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
TARGET_PER_CATEGORY = 15000
CATEGORY_TARGETS = {}            # optional per-category override, e.g. {"stock": 10000}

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
MAX_WORKERS = 48                 # total scraping threads
PER_DOMAIN_CONCURRENCY = 6       # parallel requests per domain
PER_DOMAIN_MIN_INTERVAL = 0.05   # seconds between request starts on one domain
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
MAX_SITEMAP_FILES_PER_SOURCE = 400
MAX_SITEMAP_DEPTH = 3
MAX_CANDIDATES_PER_SOURCE = 40000        # stop crawling a source after this many matching URLs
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
            "name": "Engadget",
            "rss": ["https://www.engadget.com/rss.xml"],
            "sitemaps": ["https://www.engadget.com/sitemap-index.xml"],
            "exclude": [r"/deals/"],
        },
        {
            "name": "IEEE Spectrum",
            "rss": ["https://spectrum.ieee.org/feeds/feed.rss"],
            "sitemaps": ["https://spectrum.ieee.org/sitemap.xml"],
        },
        {
            "name": "TechSpot",
            "rss": ["https://www.techspot.com/backend.xml"],
            "sitemaps": ["https://www.techspot.com/sitemap.xml"],
            "exclude": [r"/downloads/", r"/drivers/"],
        },
        {
            "name": "TechCrunch",
            "rss": ["https://techcrunch.com/feed/"],
            "sitemaps": ["https://techcrunch.com/sitemap.xml"],
            "exclude": [r"/events/"],
        },
        {
            "name": "9to5Mac",
            "rss": ["https://9to5mac.com/feed/"],
            "sitemaps": ["https://9to5mac.com/sitemap_index.xml"],
        },
        {
            "name": "9to5Google",
            "rss": ["https://9to5google.com/feed/"],
            "sitemaps": ["https://9to5google.com/sitemap_index.xml"],
        },
        {
            "name": "GeekWire",
            "rss": ["https://www.geekwire.com/feed/"],
            "sitemaps": ["https://www.geekwire.com/sitemap_index.xml"],
        },
        {
            "name": "VentureBeat",
            "rss": ["https://venturebeat.com/feed/"],
            "sitemaps": ["https://venturebeat.com/sitemap_index.xml"],
        },
    ],
    # ------------------------------------------------------------------ #
    "sports": [
        {
            "name": "BBC Sport",
            "rss": ["https://feeds.bbci.co.uk/sport/rss.xml"],
            "sitemaps": ["https://www.bbc.co.uk/sitemaps/https/index.xml"],
            "include": [r"/sport/"],
            "exclude": [r"/sport/av/", r"/sport/live/", r"/videos?/"],
            "multi_category": True,
            "rss_category_specific": True,
        },
        {
            "name": "The Guardian (Sport)",
            "rss": ["https://www.theguardian.com/uk/sport/rss"],
            "sitemaps": ["https://www.theguardian.com/sitemaps/news.xml"],
            "include": [
                r"theguardian\.com/(sport|football|football-championship|cricket|rugby-union|rugbyleague|tennis|golf|"
                r"formulaone|cycling|boxing|us-sport|racing|olympics|athletics|swimming|mlb|nfl|nba|nhl|mls|wnba)/"
            ],
            "exclude": [r"/live/", r"/video/", r"/gallery/"],
            "multi_category": True,
            "rss_category_specific": True,
        },
        {
            "name": "FOX Sports",
            "rss": ["https://api.foxsports.com/v2/content/optimized-rss?partnerKey=MB0Wehpmuj2lUhuRhQaafhBjAJqaPU244mlTDK1i&size=50"],
            "sitemaps": ["https://www.foxsports.com/sitemap.xml"],
            "include": [r"/stories/"],
            "exclude": [r"/odds/", r"/watch/", r"/stats", r"/roster"],
            "rss_category_specific": True,
        },
        {
            "name": "EssentiallySports",
            "rss": ["https://www.essentiallysports.com/feed/"],
            "sitemaps": ["https://www.essentiallysports.com/sitemap_index.xml"],
        },
        {
            "name": "FanSided",
            "rss": ["https://fansided.com/feed/"],
            "sitemaps": ["https://fansided.com/sitemap_index.xml"],
            "exclude": [r"/(tv|entertainment|movies?|music|celebrity|lifestyle|culture)/"],
            "section_exclude": ["entertainment", "television", "tv show", "movies", "music", "celebrity"],
            "multi_category": True,
        },
        {
            "name": "Deadspin",
            "rss": ["https://deadspin.com/feed/"],
            "sitemaps": ["https://deadspin.com/sitemap_index.xml"],
        },
        {
            "name": "SB Nation",
            "rss": ["https://www.sbnation.com/rss/index.xml"],
            "sitemaps": ["https://www.sbnation.com/sitemaps"],
        },
        {
            "name": "NBC Sports",
            "rss": ["https://www.nbcsports.com/index.atom"],
            "sitemaps": ["https://www.nbcsports.com/sitemap.xml"],
            "exclude": [r"/watch/", r"/odds/", r"/video/"],
        },
    ],
    # ------------------------------------------------------------------ #
    "health": [
        {
            "name": "KFF Health News",
            "rss": ["https://kffhealthnews.org/feed/"],
            "sitemaps": ["https://kffhealthnews.org/sitemap_index.xml"],
        },
        {
            "name": "ScienceDaily (Health)",
            "rss": ["https://www.sciencedaily.com/rss/top/health.xml"],
            "sitemaps": ["https://www.sciencedaily.com/sitemap.xml"],
            "include": [r"/releases/"],
            "section_include": ["health", "medicine", "medical", "disease", "cancer", "mind & brain", "brain",
                                "nutrition", "diet", "heart", "diabetes", "mental", "virus", "vaccine"],
            "strict_section": True,
            "multi_category": True,
            "rss_category_specific": True,
        },
        {
            "name": "MedicineNet",
            "rss": ["https://www.medicinenet.com/rss/dailyhealth.xml"],
            "sitemaps": ["https://www.medicinenet.com/sitemap.xml"],
            "exclude": [r"/quiz", r"/slideshow", r"/image"],
        },
        {
            "name": "MedCity News",
            "rss": ["https://medcitynews.com/feed/"],
            "sitemaps": ["https://medcitynews.com/sitemap_index.xml"],
        },
        {
            "name": "Medical Daily",
            "rss": ["https://www.medicaldaily.com/rss"],
            "sitemaps": ["https://www.medicaldaily.com/sitemap.xml"],
        },
        {
            "name": "Medical News Bulletin",
            "rss": ["https://medicalnewsbulletin.com/feed/"],
            "sitemaps": ["https://medicalnewsbulletin.com/sitemap_index.xml"],
        },
        {
            "name": "STAT News",
            "rss": ["https://www.statnews.com/feed/"],
            "sitemaps": ["https://www.statnews.com/sitemap_index.xml"],
            "exclude": [r"/stat-plus/"],
        },
        {
            "name": "Healthline (News)",
            "rss": ["https://www.healthline.com/rss/health-news"],
            "sitemaps": ["https://www.healthline.com/sitemap.xml"],
            "include": [r"/health-news/"],
            "multi_category": True,
            "rss_category_specific": True,
        },
    ],
    # ------------------------------------------------------------------ #
    "politics": [
        {
            "name": "The Hill",
            "rss": ["https://thehill.com/feed/"],
            "sitemaps": ["https://thehill.com/sitemap_index.xml"],
            "exclude": [r"/video/"],
        },
        {
            "name": "Roll Call",
            "rss": ["https://rollcall.com/feed/"],
            "sitemaps": ["https://rollcall.com/sitemap_index.xml"],
        },
        {
            "name": "Democracy Docket",
            "rss": ["https://www.democracydocket.com/feed/"],
            "sitemaps": ["https://www.democracydocket.com/sitemap_index.xml"],
            "include": [r"/(news-alerts|analysis|opinion)/"],
        },
        {
            "name": "Political Wire",
            "rss": ["https://politicalwire.com/feed/"],
            "sitemaps": ["https://politicalwire.com/sitemap_index.xml"],
        },
        {
            "name": "The Intercept",
            "rss": ["https://theintercept.com/feed/"],
            "sitemaps": ["https://theintercept.com/sitemap_index.xml"],
            "multi_category": True,
        },
        {
            "name": "New Republic",
            "rss": ["https://newrepublic.com/feed"],
            "sitemaps": ["https://newrepublic.com/sitemap.xml"],
            "section_exclude": ["books", "culture", "arts", "film", "music", "television"],
            "multi_category": True,
        },
        {
            "name": "Washington Examiner",
            "rss": ["https://www.washingtonexaminer.com/feed"],
            "sitemaps": ["https://www.washingtonexaminer.com/sitemap.xml"],
            "section_exclude": ["lifestyle", "entertainment", "sports"],
            "multi_category": True,
        },
        {
            "name": "PBS NewsHour (Politics)",
            "rss": ["https://www.pbs.org/newshour/feeds/rss/politics"],
            "sitemaps": ["https://www.pbs.org/newshour/sitemap.xml"],
            "include": [r"/newshour/politics/"],
            "exclude": [r"/video/", r"/show/"],
            "multi_category": True,
            "rss_category_specific": True,
        },
    ]
   
}

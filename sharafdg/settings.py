import os
from dotenv import load_dotenv
from sharafdg.services.contracts import get_store_id

load_dotenv()

STORE_NAME = "sharafdg"
BOT_NAME = "sharafdg"

SPIDER_MODULES = ["sharafdg.spiders"]
NEWSPIDER_MODULE = "sharafdg.spiders"

ROBOTSTXT_OBEY = False
USER_AGENT = None
DEFAULT_REQUEST_HEADERS = {}

TWISTED_REACTOR = "twisted.internet.asyncioreactor.AsyncioSelectorReactor"

CURL_CFFI_IMPERSONATE = "chrome"
PROXY_ENV_VAR = "MERCORA_PROXY_AE"
PROXY_ROTATE_EVERY = 15
SESSION_WARMUP_ENABLED = False
SESSION_WARMUP_URL = "https://uae.sharafdg.com/"
ENRICH_3P_PDP_HTML = os.getenv("SHARAFDG_ENRICH_3P_PDP_HTML", "false").lower() in ("1", "true", "yes")
DOWNLOAD_TIMEOUT = 30

CONCURRENT_REQUESTS = 4
CONCURRENT_REQUESTS_PER_DOMAIN = 4
DOWNLOAD_DELAY = 0.5
DOWNLOAD_DELAY_JITTER = 0.5

AUTOTHROTTLE_ENABLED = True
AUTOTHROTTLE_START_DELAY = 0.5
AUTOTHROTTLE_MAX_DELAY = 30.0
AUTOTHROTTLE_TARGET_CONCURRENCY = 1.0

RETRY_ENABLED = True
RETRY_TIMES = 3
RETRY_HTTP_CODES = [403, 429, 500, 502, 503, 504]

DOWNLOADER_MIDDLEWARES = {
    "scrapy.downloadermiddlewares.httpcompression.HttpCompressionMiddleware": None,
    "sharafdg.middlewares.CurlCffiDownloaderMiddleware": 543,
}

ITEM_PIPELINES = {
    "sharafdg.pipelines.RedisIngestionPipeline": 400,
}

SAVE_TO_REDIS = True
PUSH_TO_BACKEND_QUEUE = True
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_DB = int(os.getenv("REDIS_DB", "0"))
REDIS_KEY_PREFIX = "mercora"
BACKEND_QUEUE_KEY = "mercora:scraped_listings_queue"

DEFAULT_COUNTRIES = ["ae"]
MAX_PAGES_PER_CATEGORY = int(os.getenv("MAX_PAGES_PER_CATEGORY", "20"))
MAX_CONSECUTIVE_EMPTY_PAGES = 2
CRAWL_SUBCATEGORIES = True
MAX_SUBCATEGORY_DEPTH = int(os.getenv("MAX_SUBCATEGORY_DEPTH", "2"))
QUEUE_IDLE_TIMEOUT = 0.0
DAEMON_MAX_RUNTIME_SECONDS = int(os.getenv("DAEMON_MAX_RUNTIME_SECONDS", "172800"))
DAEMON_POLL_INTERVAL_SECONDS = float(os.getenv("DAEMON_POLL_INTERVAL_SECONDS", "2.0"))
SEEN_RESET_IDLE_SECONDS = int(os.getenv("SEEN_RESET_IDLE_SECONDS", "180"))

COUNTRIES = {
    "ae": {
        "code": "ae",
        "name": "Sharaf DG (AE)",
        "prefix": "ae-en",
        "domain": "uae.sharafdg.com",
        "currency": "AED",
        "store_id": get_store_id("sharafdg", "ae"),
    },
}

ALGOLIA_APP_ID = "9KHJLG93J1"
ALGOLIA_API_KEY = "e81d5b30a712bb28f0f1d2a52fc92dd0"
ALGOLIA_INDEX_NAME = "products_index"
ALGOLIA_HOST = "9khjlg93j1-dsn.algolia.net"

IGNORED_BRANDS = {"generic", "unbranded", "no brand", "oem", "unknown", "other"}
CATEGORIES = {
    "mobiles": {
        "id": "mobiles",
        "name": "Mobiles",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Mobiles & Tablets > Mobiles"],
    },
    "tablets": {
        "id": "tablets",
        "name": "Tablets",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Mobiles & Tablets > Tablets"],
    },
    "laptops": {
        "id": "laptops",
        "name": "Laptops",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Computing > Laptops"],
    },
    "computing_accessories": {
        "id": "computing_accessories",
        "name": "Computing Accessories",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Computing > Computing Accessories"],
    },
    "printers_ink": {
        "id": "printers_ink",
        "name": "Printers & Ink",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Computing > Printers & Ink"],
    },
    "smartwatches": {
        "id": "smartwatches",
        "name": "Smartwatches",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Wearables & Smartwatches > Smartwatches"],
    },
    "tvs": {
        "id": "tvs",
        "name": "TVs",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["TV, Video & Audio > TVs"],
    },
    "audio": {
        "id": "audio",
        "name": "Audio",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["TV, Video & Audio > Audio"],
    },
    "gaming": {
        "id": "gaming",
        "name": "Gaming",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": [
            "Gaming > Gaming Consoles",
            "Gaming > Handheld Gaming Consoles",
            "Gaming > Games",
            "Gaming > Gaming Accessories",
        ],
    },
    "cameras": {
        "id": "cameras",
        "name": "Cameras",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": [
            "Cameras & Camcorders > Digital Cameras",
            "Cameras & Camcorders > Camcorders",
        ],
    },
    "fridges_freezers": {
        "id": "fridges_freezers",
        "name": "Fridges & Freezers",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Home Appliances > Fridges & Freezers"],
    },
    "cooking": {
        "id": "cooking",
        "name": "Cooking",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Home Appliances > Cooking"],
    },
    "dishwashers": {
        "id": "dishwashers",
        "name": "Dishwashers",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Home Appliances > Dishwashers"],
    },
    "laundry": {
        "id": "laundry",
        "name": "Laundry",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Home Appliances > Laundry"],
    },
    "cooling_heating": {
        "id": "cooling_heating",
        "name": "Cooling & Heating",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Home Appliances > Cooling & Heating"],
    },
    "built_in_appliances": {
        "id": "built_in_appliances",
        "name": "Built In Appliances",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Home Appliances > Built In Appliances"],
    },
    "small_appliances": {
        "id": "small_appliances",
        "name": "Small Appliances",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Home Appliances > Small Appliances"],
    },
    "floorcare": {
        "id": "floorcare",
        "name": "Floorcare & Vacuum Cleaners",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Home Appliances > Floorcare"],
    },
    "smart_home_security": {
        "id": "smart_home_security",
        "name": "Smart Home & Security",
        "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
        "facet_values": ["Home Appliances > Smart Home & Security"],
    },
}

LOG_LEVEL = "INFO"
FEED_EXPORT_ENCODING = "utf-8"

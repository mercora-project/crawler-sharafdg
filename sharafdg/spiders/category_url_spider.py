import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode
import scrapy
from scrapy import signals
from scrapy.exceptions import DontCloseSpider

from sharafdg.items import DiscoveredUrlItem
from sharafdg.parsers import parse_algolia_hit_to_discovered
from sharafdg.services.redis_service import RedisService

logger = logging.getLogger("SharafDGCategoryUrlSpider")


def _parse_bool(val: Optional[str]) -> Optional[bool]:
    if val is None:
        return None
    return str(val).lower() in ("true", "1", "yes")


class CategoryUrlSpider(scrapy.Spider):
    name = "category_urls"
    allowed_domains = ["uae.sharafdg.com", "9khjlg93j1-dsn.algolia.net"]

    def __init__(
        self,
        countries: Optional[str] = None,
        categories: Optional[str] = None,
        max_pages: Optional[str] = None,
        save_to_redis: Optional[str] = None,
        daemon: Optional[str] = None,
        one_shot: Optional[str] = None,
        *args,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self._countries_arg = countries
        self._categories_arg = categories
        self._max_pages_arg = int(max_pages) if max_pages is not None else None
        self.save_to_redis = _parse_bool(save_to_redis)
        self._daemon_arg = _parse_bool(daemon)
        self._one_shot_arg = bool(_parse_bool(one_shot)) if one_shot is not None else False
        self.has_initial_seed = bool(self._countries_arg or self._categories_arg)

        self.store_name = "sharafdg"
        self.algolia_app_id = "9KHJLG93J1"
        self.algolia_api_key = "e81d5b30a712bb28f0f1d2a52fc92dd0"
        self.algolia_index_name = "products_index"
        self.algolia_host = "9khjlg93j1-dsn.algolia.net"

        self.max_pages = 20
        self._default_max_pages = 20
        self.daemon_mode = False
        self.daemon_max_runtime = 172800.0
        self.daemon_poll_interval = 2.0
        self.started_at = time.monotonic()
        self.active_job_countries: List[str] = []

        self.redis_host = "localhost"
        self.redis_port = 6379
        self.redis_db = 0
        self.redis_key_prefix = "mercora"
        self.redis_service: Optional[RedisService] = None

        self.countries_map: Dict[str, Dict[str, Any]] = {}
        self.categories_map: Dict[str, Dict[str, Any]] = {}
        self.target_countries: List[Dict[str, Any]] = []
        self.target_categories: List[Dict[str, Any]] = []
        self.discovered_keys = set()
        self.total_discovered = 0

    @classmethod
    def from_crawler(cls, crawler, *args, **kwargs):
        spider = super().from_crawler(crawler, *args, **kwargs)
        spider._init_from_settings(crawler.settings)
        crawler.signals.connect(spider.spider_idle, signal=signals.spider_idle)
        return spider

    def _init_from_settings(self, settings) -> None:
        self.store_name = settings.get("STORE_NAME", "sharafdg")
        self.algolia_app_id = settings.get("ALGOLIA_APP_ID", "9KHJLG93J1")
        self.algolia_api_key = settings.get("ALGOLIA_API_KEY", "e81d5b30a712bb28f0f1d2a52fc92dd0")
        self.algolia_index_name = settings.get("ALGOLIA_INDEX_NAME", "products_index")
        self.algolia_host = settings.get("ALGOLIA_HOST", "9khjlg93j1-dsn.algolia.net")

        self._default_max_pages = settings.getint("MAX_PAGES_PER_CATEGORY", 20)
        self.max_pages = (
            self._max_pages_arg
            if self._max_pages_arg is not None
            else self._default_max_pages
        )
        self.daemon_max_runtime = settings.getfloat("DAEMON_MAX_RUNTIME_SECONDS", 172800.0)
        self.daemon_poll_interval = settings.getfloat("DAEMON_POLL_INTERVAL_SECONDS", 2.0)

        self.redis_host = settings.get("REDIS_HOST", "localhost")
        self.redis_port = settings.getint("REDIS_PORT", 6379)
        self.redis_db = settings.getint("REDIS_DB", 0)
        prefix = settings.get("REDIS_KEY_PREFIX", "mercora")
        self.redis_key_prefix = prefix.split(":")[0] if ":" in prefix else prefix

        self.countries_map = settings.getdict("COUNTRIES")
        self.categories_map = settings.getdict("CATEGORIES")

        default_codes = settings.getlist("DEFAULT_COUNTRIES") or list(self.countries_map.keys())
        if self._countries_arg:
            selected_codes: List[str] = []
            for raw in self._countries_arg.split(","):
                code = raw.strip().lower()
                if code == "all":
                    for k in self.countries_map:
                        if k not in selected_codes:
                            selected_codes.append(k)
                elif code and code not in selected_codes:
                    selected_codes.append(code)
        else:
            selected_codes = list(default_codes)
        self.target_countries = [
            self.countries_map[code] for code in selected_codes if code in self.countries_map
        ]

        if self._categories_arg:
            selected_cats = [c.strip() for c in self._categories_arg.split(",") if c.strip()]
            self.target_categories = [
                self.categories_map[cid] for cid in selected_cats if cid in self.categories_map
            ]
        else:
            self.target_categories = list(self.categories_map.values())

        if self.save_to_redis is not False:
            svc = RedisService(
                host=self.redis_host,
                port=self.redis_port,
                db=self.redis_db,
                key_prefix=self.redis_key_prefix,
            )
            if svc.is_connected():
                self.redis_service = svc

        if self._one_shot_arg:
            self.daemon_mode = False
        elif self._daemon_arg is not None:
            self.daemon_mode = bool(self._daemon_arg)
        elif self.save_to_redis is False:
            self.daemon_mode = False
        else:
            self.daemon_mode = self.redis_service is not None

    def _build_algolia_query_request(
        self,
        country: Dict[str, Any],
        category: Dict[str, Any],
        page: int = 0,
        price_low: Optional[float] = None,
        price_high: Optional[float] = None,
        hits_per_page: int = 1000,
    ) -> scrapy.Request:
        facet_field = category.get("facet_field", "taxonomies.taxonomies_hierarchical.product_cat.lvl1")
        facet_values = category.get("facet_values") or []
        if len(facet_values) == 1:
            facet_filters: Any = [f"{facet_field}:{facet_values[0]}"]
        elif len(facet_values) > 1:
            facet_filters = [[f"{facet_field}:{val}" for val in facet_values]]
        else:
            facet_filters = []

        numeric_filters = ["in_stock=1"]
        if price_low is not None:
            numeric_filters.append(f"price>={price_low}")
        if price_high is not None:
            numeric_filters.append(f"price<{price_high}")

        params_dict: Dict[str, Any] = {
            "query": "",
            "hitsPerPage": hits_per_page,
            "page": page,
            "numericFilters": json.dumps(numeric_filters),
        }
        if facet_filters:
            params_dict["facetFilters"] = json.dumps(facet_filters)

        body = json.dumps({
            "requests": [
                {
                    "indexName": self.algolia_index_name,
                    "params": urlencode(params_dict),
                }
            ]
        })

        return scrapy.Request(
            url=f"https://{self.algolia_host}/1/indexes/*/queries",
            method="POST",
            body=body,
            callback=self.parse_algolia_page,
            errback=self.handle_request_error,
            dont_filter=True,
            meta={
                "is_algolia": True,
                "extra_headers": {
                    "x-algolia-application-id": self.algolia_app_id,
                    "x-algolia-api-key": self.algolia_api_key,
                },
                "country": country,
                "category": category,
                "page": page,
                "price_low": price_low,
                "price_high": price_high,
                "hits_per_page": hits_per_page,
            },
        )

    def _resolve_job(
        self, job: Dict[str, Any]
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Optional[int]]:
        raw_countries = job.get("countries") or ([job["country"]] if job.get("country") else None)
        if raw_countries:
            expanded: List[str] = []
            for raw in raw_countries:
                code = str(raw).strip().lower()
                if code == "all":
                    for k in self.countries_map:
                        if k not in expanded:
                            expanded.append(k)
                elif code in self.countries_map and code not in expanded:
                    expanded.append(code)
            countries = [self.countries_map[c] for c in expanded]
        else:
            countries = list(self.target_countries)

        raw_cats = job.get("categories")
        if raw_cats:
            categories = [self.categories_map[cid] for cid in raw_cats if cid in self.categories_map]
        else:
            categories = list(self.target_categories)

        job_max_pages = int(job["max_pages"]) if job.get("max_pages") is not None else None
        return countries, categories, job_max_pages

    def _build_job_requests(
        self,
        countries: List[Dict[str, Any]],
        categories: List[Dict[str, Any]],
    ) -> List[scrapy.Request]:
        requests: List[scrapy.Request] = []
        for country in countries:
            for cat in categories:
                requests.append(
                    self._build_algolia_query_request(
                        country=country,
                        category=cat,
                        page=0,
                        price_low=None,
                        price_high=None,
                        hits_per_page=1000,
                    )
                )
        return requests

    async def start(self):
        start_key = (
            self.redis_service.get_start_url_key(self.store_name)
            if self.redis_service
            else f"mercora:{self.store_name}:start_url"
        )
        self.logger.info(
            "CategoryUrlSpider started | countries=%s | daemon=%s | Polling start_url key(s): [%s]",
            [c["code"] for c in self.target_countries],
            self.daemon_mode,
            start_key,
        )

        if self.has_initial_seed or not self.daemon_mode:
            if self.daemon_mode:
                self.active_job_countries = [c["code"] for c in self.target_countries]
            for req in self._build_job_requests(self.target_countries, self.target_categories):
                yield req
            return

        job = self.redis_service.pop_start_job(self.store_name) if self.redis_service else None
        if job:
            countries, categories, job_max_pages = self._resolve_job(job)
            if countries and categories:
                if job_max_pages is not None:
                    self.max_pages = job_max_pages
                self.active_job_countries = [c["code"] for c in countries]
                for req in self._build_job_requests(countries, categories):
                    yield req
                return

        self.logger.info("Daemon waiting on %s...", start_key)

    def spider_idle(self, spider=None):
        if not self.daemon_mode:
            return

        if self.active_job_countries:
            self.logger.info(
                "Daemon job finished | Countries: %s | Total discovered: %d",
                self.active_job_countries,
                self.total_discovered,
            )
            self.discovered_keys.clear()
            self.total_discovered = 0
            self.max_pages = self._max_pages_arg if self._max_pages_arg is not None else self._default_max_pages
            if self.redis_service:
                for c_code in self.active_job_countries:
                    self.redis_service.reset_discovered_set(self.store_name, c_code)
            self.active_job_countries = []

        if (time.monotonic() - self.started_at) >= self.daemon_max_runtime:
            self.logger.info("Daemon max runtime (48h) reached. Exiting cleanly.")
            return

        job = self.redis_service.pop_start_job(self.store_name) if self.redis_service else None
        if job:
            countries, categories, job_max_pages = self._resolve_job(job)
            if countries and categories:
                if job_max_pages is not None:
                    self.max_pages = job_max_pages
                self.active_job_countries = [c["code"] for c in countries]
                for req in self._build_job_requests(countries, categories):
                    self.crawler.engine.crawl(req)
                raise DontCloseSpider

        if self.daemon_poll_interval > 0:
            time.sleep(self.daemon_poll_interval)
        raise DontCloseSpider

    def parse_algolia_page(self, response):
        country = response.meta["country"]
        category = response.meta["category"]
        page = response.meta["page"]
        price_low = response.meta.get("price_low")
        price_high = response.meta.get("price_high")
        hits_per_page = response.meta.get("hits_per_page", 1000)
        c_code = country["code"]

        try:
            payload = response.json()
            result = (payload.get("results") or [{}])[0]
        except Exception as exc:
            self.logger.error("Failed to parse Algolia response for %s: %s", category.get("id"), exc)
            return

        nb_hits = int(result.get("nbHits") or 0)
        nb_pages = int(result.get("nbPages") or 0)

        # Recursive price-range slicing when Algolia's 1,000-hit cap is exceeded
        if page == 0 and nb_hits > 1000:
            if price_low is None and price_high is None:
                self.logger.info(
                    "[%s] %d hits (>1000); slicing price ranges [0, 100000) + [100000, inf)",
                    category.get("id"),
                    nb_hits,
                )
                yield self._build_algolia_query_request(country, category, page=0, price_low=0.0, price_high=100000.0, hits_per_page=hits_per_page)
                yield self._build_algolia_query_request(country, category, page=0, price_low=100000.0, price_high=None, hits_per_page=hits_per_page)
                return

            if price_high is not None:
                if (price_high - price_low) > 1.0:
                    mid = round((price_low + price_high) / 2.0, 2)
                    if mid <= price_low or mid >= price_high:
                        mid = (price_low + price_high) / 2.0
                    yield self._build_algolia_query_request(country, category, page=0, price_low=price_low, price_high=mid, hits_per_page=hits_per_page)
                    yield self._build_algolia_query_request(country, category, page=0, price_low=mid, price_high=price_high, hits_per_page=hits_per_page)
                    return
                self.logger.warning(
                    "[%s] Slice [%.2f, %.2f) still has %d hits (<=1.0 AED); capping at 1000",
                    category.get("id"),
                    price_low,
                    price_high,
                    nb_hits,
                )
            elif price_low is not None and price_low < 10_000_000.0:
                next_high = price_low * 2.0 if price_low > 0 else 100000.0
                yield self._build_algolia_query_request(country, category, page=0, price_low=price_low, price_high=next_high, hits_per_page=hits_per_page)
                yield self._build_algolia_query_request(country, category, page=0, price_low=next_high, price_high=None, hits_per_page=hits_per_page)
                return

        for hit in result.get("hits") or []:
            entry = parse_algolia_hit_to_discovered(hit, country=country, category=category)
            sku = entry.get("sku")
            if not sku:
                continue
            dedup_key = f"{c_code}:{sku}"
            if dedup_key in self.discovered_keys:
                continue
            self.discovered_keys.add(dedup_key)
            self.total_discovered += 1
            yield DiscoveredUrlItem(**entry)

        if page + 1 < min(nb_pages, self.max_pages):
            yield self._build_algolia_query_request(
                country=country,
                category=category,
                page=page + 1,
                price_low=price_low,
                price_high=price_high,
                hits_per_page=hits_per_page,
            )

    def handle_request_error(self, failure):
        self.logger.error("Request failed (%s): %s", failure.request.url, failure.value)

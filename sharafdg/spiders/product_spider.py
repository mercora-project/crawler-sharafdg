import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode
import scrapy
from scrapy import signals
from scrapy.exceptions import DontCloseSpider
from scrapy.spidermiddlewares.httperror import HttpError

from sharafdg.items import ProductDetailItem
from sharafdg.parsers import enrich_product_detail_from_pdp_html, parse_algolia_hit_to_product_detail
from sharafdg.services.contracts import get_store_id
from sharafdg.services.redis_service import RedisService

logger = logging.getLogger("SharafDGProductSpider")

REDIS_BATCH_SIZE = 25


def _parse_bool(val: Optional[str]) -> Optional[bool]:
    if val is None:
        return None
    return str(val).lower() in ("true", "1", "yes")


class ProductSpider(scrapy.Spider):
    name = "products"
    allowed_domains = ["uae.sharafdg.com", "9khjlg93j1-dsn.algolia.net"]

    def __init__(
        self,
        countries: Optional[str] = None,
        sku: Optional[str] = None,
        skus: Optional[str] = None,
        url: Optional[str] = None,
        urls: Optional[str] = None,
        limit: Optional[str] = None,
        max_items: Optional[str] = None,
        idle_timeout: Optional[str] = None,
        save_to_redis: Optional[str] = None,
        push_to_backend_queue: Optional[str] = None,
        daemon: Optional[str] = None,
        enrich_3p_pdp: Optional[str] = None,
        *args,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self._countries_arg = countries

        raw_skus: List[str] = []
        for raw_group in (sku, skus):
            if raw_group:
                for token in str(raw_group).split(","):
                    cleaned = token.strip()
                    if cleaned and cleaned not in raw_skus:
                        raw_skus.append(cleaned)
        self.skus_list = raw_skus

        raw_urls: List[str] = []
        for raw_group in (url, urls):
            if raw_group:
                for token in str(raw_group).split(","):
                    cleaned = token.strip()
                    if cleaned and cleaned not in raw_urls:
                        raw_urls.append(cleaned)
        self.urls_list = raw_urls

        effective_limit = limit if limit is not None else max_items
        self.max_items = int(effective_limit) if effective_limit is not None else None
        self._idle_timeout_arg = float(idle_timeout) if idle_timeout is not None else None
        self.save_to_redis = _parse_bool(save_to_redis)
        self.push_to_backend_queue = _parse_bool(push_to_backend_queue)
        self._daemon_arg = _parse_bool(daemon)
        self._enrich_3p_pdp_arg = _parse_bool(enrich_3p_pdp)

        self.store_name = "sharafdg"
        self.algolia_app_id = "9KHJLG93J1"
        self.algolia_api_key = "e81d5b30a712bb28f0f1d2a52fc92dd0"
        self.algolia_index_name = "products_index"
        self.algolia_host = "9khjlg93j1-dsn.algolia.net"

        self.direct_mode = bool(self.skus_list or self.urls_list)
        self.idle_timeout = 0.0
        self.enrich_3p_pdp = False
        self.daemon_mode = False
        self.daemon_max_runtime = 172800.0
        self.daemon_poll_interval = 2.0
        self.seen_reset_idle_seconds = 180.0
        self.started_at = time.monotonic()
        self.seen_reset_done = False

        self.redis_host = "localhost"
        self.redis_port = 6379
        self.redis_db = 0
        self.redis_key_prefix = "mercora"
        self.effective_save_to_redis = True

        self.target_countries: Dict[str, Dict[str, Any]] = {}
        self.default_country: Dict[str, Any] = {
            "code": "ae",
            "name": "Sharaf DG (AE)",
            "domain": "uae.sharafdg.com",
            "currency": "AED",
            "store_id": get_store_id("sharafdg", "ae"),
        }

        self.redis_service: Optional[RedisService] = None
        self.streaming_redis = False
        self.scheduled_count = 0
        self.seen_skus: set[str] = set()
        self.seen_keys: set[tuple[str, str]] = set()
        self.idle_since: Optional[float] = None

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

        self.enrich_3p_pdp = (
            self._enrich_3p_pdp_arg
            if self._enrich_3p_pdp_arg is not None
            else settings.getbool("ENRICH_3P_PDP_HTML", False)
        )
        self.idle_timeout = (
            self._idle_timeout_arg
            if self._idle_timeout_arg is not None
            else settings.getfloat("QUEUE_IDLE_TIMEOUT", 0.0)
        )
        self.daemon_max_runtime = settings.getfloat("DAEMON_MAX_RUNTIME_SECONDS", 172800.0)
        self.daemon_poll_interval = settings.getfloat("DAEMON_POLL_INTERVAL_SECONDS", 2.0)
        self.seen_reset_idle_seconds = settings.getfloat("SEEN_RESET_IDLE_SECONDS", 180.0)

        if self._daemon_arg is not None:
            self.daemon_mode = bool(self._daemon_arg) and (not self.direct_mode)
        else:
            self.daemon_mode = (not self.direct_mode) and (self.max_items is None)

        self.redis_host = settings.get("REDIS_HOST", "localhost")
        self.redis_port = settings.getint("REDIS_PORT", 6379)
        self.redis_db = settings.getint("REDIS_DB", 0)
        self.redis_key_prefix = settings.get("REDIS_KEY_PREFIX", "mercora")
        self.effective_save_to_redis = (
            self.save_to_redis
            if self.save_to_redis is not None
            else settings.getbool("SAVE_TO_REDIS", True)
        )

        countries_map = settings.getdict("COUNTRIES")
        default_codes = settings.getlist("DEFAULT_COUNTRIES") or list(countries_map.keys())
        if self._countries_arg:
            selected_codes: List[str] = []
            for raw in self._countries_arg.split(","):
                code = raw.strip().lower()
                if code == "all":
                    for k in countries_map:
                        if k not in selected_codes:
                            selected_codes.append(k)
                elif code and code not in selected_codes:
                    selected_codes.append(code)
        else:
            selected_codes = list(default_codes)
        self.target_countries = {
            code: countries_map[code] for code in selected_codes if code in countries_map
        }
        if self.target_countries:
            self.default_country = next(iter(self.target_countries.values()))

    def _get_redis_service(self) -> Optional[RedisService]:
        if self.redis_service is None:
            key_root = self.redis_key_prefix.split(":")[0] if ":" in self.redis_key_prefix else self.redis_key_prefix
            svc = RedisService(
                host=self.redis_host,
                port=self.redis_port,
                db=self.redis_db,
                key_prefix=key_root,
            )
            if svc.is_connected():
                self.redis_service = svc
        return self.redis_service

    def _algolia_headers(self) -> Dict[str, str]:
        return {
            "x-algolia-application-id": self.algolia_app_id,
            "x-algolia-api-key": self.algolia_api_key,
        }

    def _build_objects_batch_request(self, targets: List[Dict[str, Any]]) -> Optional[scrapy.Request]:
        obj_reqs = []
        targets_by_oid: Dict[str, Dict[str, Any]] = {}
        for t in targets:
            oid = str(t.get("object_id") or "").strip()
            if not oid:
                continue
            obj_reqs.append({"indexName": self.algolia_index_name, "objectID": oid})
            targets_by_oid[oid] = t

        if not obj_reqs:
            return None

        return scrapy.Request(
            url=f"https://{self.algolia_host}/1/indexes/*/objects",
            method="POST",
            body=json.dumps({"requests": obj_reqs}),
            callback=self.parse_algolia_objects,
            errback=self.handle_request_error,
            dont_filter=True,
            meta={
                "is_algolia": True,
                "extra_headers": self._algolia_headers(),
                "targets_by_oid": targets_by_oid,
            },
        )

    def _build_sku_lookup_request(self, sku: str, target: Optional[Dict[str, Any]] = None) -> scrapy.Request:
        params = urlencode({
            "query": sku,
            "hitsPerPage": 5,
        })
        body = json.dumps({
            "requests": [{"indexName": self.algolia_index_name, "params": params}]
        })
        is_refresh = str((target or {}).get("job_type") or "").strip().lower() == "refresh"
        return scrapy.Request(
            url=f"https://{self.algolia_host}/1/indexes/*/queries",
            method="POST",
            body=body,
            callback=self.parse_algolia_sku_query,
            errback=self.handle_request_error,
            dont_filter=True,
            meta={
                "is_algolia": True,
                "extra_headers": self._algolia_headers(),
                "sku": sku,
                "is_refresh": is_refresh,
                "handle_httpstatus_list": [404, 410],
                "target": target or {"sku": sku, "country_code": self.default_country.get("code", "ae")},
            },
        )

    def _build_pdp_html_request(self, base_detail: Dict[str, Any], target: Optional[Dict[str, Any]] = None) -> scrapy.Request:
        is_refresh = str((target or {}).get("job_type") or "").strip().lower() == "refresh"
        return scrapy.Request(
            url=base_detail["url"],
            callback=self.parse_pdp_html,
            errback=self.handle_pdp_error,
            dont_filter=True,
            meta={
                "base_detail": base_detail,
                "target": target or {},
                "is_refresh": is_refresh,
                "referer": "https://uae.sharafdg.com/",
                "dont_retry": True,
                "handle_httpstatus_list": [403, 404, 410, 429, 503],
            },
        )

    def _schedule_batch_requests(self, targets: List[Dict[str, Any]]) -> List[scrapy.Request]:
        requests: List[scrapy.Request] = []
        with_oid = [t for t in targets if t.get("object_id")]
        without_oid = [t for t in targets if not t.get("object_id")]

        if with_oid:
            req = self._build_objects_batch_request(with_oid)
            if req:
                requests.append(req)
        for t in without_oid:
            sku = str(t.get("sku") or "").strip()
            if sku:
                requests.append(self._build_sku_lookup_request(sku, target=t))
            elif t.get("url"):
                c_code = t.get("country_code", self.default_country.get("code", "ae"))
                country = self.target_countries.get(c_code, self.default_country)
                base_detail = parse_algolia_hit_to_product_detail(
                    {"permalink": t["url"], "main_sku": t["url"]},
                    country=country,
                )
                requests.append(self._build_pdp_html_request(base_detail))
        return requests

    def _pop_redis_batch(self) -> List[Dict[str, Any]]:
        svc = self._get_redis_service()
        if not svc:
            return []

        remaining = (self.max_items - self.scheduled_count) if self.max_items is not None else REDIS_BATCH_SIZE
        if remaining <= 0:
            return []

        batch_limit = min(REDIS_BATCH_SIZE, remaining)
        targets: List[Dict[str, Any]] = []
        max_pops = batch_limit * 4
        pops = 0
        for c_code in self.target_countries:
            while len(targets) < batch_limit and pops < max_pops:
                popped = svc.pop_crawl_targets(self.store_name, c_code, batch_size=batch_limit - len(targets))
                if not popped:
                    break
                pops += len(popped)
                for item in popped:
                    sku = (item.get("sku") or "").strip()
                    item_country = (item.get("country_code") or c_code).strip().lower()
                    is_refresh = str(item.get("job_type") or "").strip().lower() == "refresh"
                    if sku and not is_refresh and (
                        (item_country, sku) in self.seen_keys
                        or svc.is_crawled(self.store_name, item_country, sku)
                    ):
                        continue
                    if sku:
                        self.seen_skus.add(sku)
                        self.seen_keys.add((item_country, sku))
                    targets.append(item)
        return targets

    async def start(self):
        if self.direct_mode:
            for sku in self.skus_list:
                if self.max_items is not None and self.scheduled_count >= self.max_items:
                    break
                self.scheduled_count += 1
                yield self._build_sku_lookup_request(sku)
            for u in self.urls_list:
                if self.max_items is not None and self.scheduled_count >= self.max_items:
                    break
                self.scheduled_count += 1
                base_detail = parse_algolia_hit_to_product_detail(
                    {"permalink": u, "main_sku": u},
                    country=self.default_country,
                )
                yield self._build_pdp_html_request(base_detail)
            return

        svc = self._get_redis_service()
        if not svc:
            self.logger.warning("No direct SKUs/URLs provided and Redis is unavailable. Exiting.")
            return

        self.streaming_redis = True
        batch = self._pop_redis_batch()
        self.scheduled_count += len(batch)
        for req in self._schedule_batch_requests(batch):
            yield req

    def spider_idle(self, spider=None):
        if not self.streaming_redis:
            return
        if self.max_items is not None and self.scheduled_count >= self.max_items:
            return

        batch = self._pop_redis_batch()
        if batch:
            self.idle_since = None
            self.seen_reset_done = False
            self.scheduled_count += len(batch)
            for req in self._schedule_batch_requests(batch):
                self.crawler.engine.crawl(req)
            raise DontCloseSpider

        if self.idle_since is None:
            self.idle_since = time.monotonic()

        if not self.daemon_mode:
            if self.idle_timeout > 0:
                if (time.monotonic() - self.idle_since) < self.idle_timeout:
                    if self.daemon_poll_interval > 0:
                        time.sleep(min(self.daemon_poll_interval, self.idle_timeout))
                    raise DontCloseSpider
            self.logger.info("Queue empty; closing ProductSpider.")
            return

        if not self.seen_reset_done and (time.monotonic() - self.idle_since) >= self.seen_reset_idle_seconds:
            self.seen_skus.clear()
            self.seen_keys.clear()
            svc = self._get_redis_service()
            if svc:
                for c_code in self.target_countries:
                    svc.reset_crawled_set(self.store_name, c_code)
            self.seen_reset_done = True
            self.logger.info(
                "Idle for %ds; reset seen/crawled memory in Redis and RAM.",
                int(self.seen_reset_idle_seconds),
            )

        if (time.monotonic() - self.started_at) >= self.daemon_max_runtime:
            self.logger.info("Daemon max runtime (48h) reached. Exiting cleanly.")
            return

        if self.daemon_poll_interval > 0:
            time.sleep(self.daemon_poll_interval)
        raise DontCloseSpider

    @staticmethod
    def _is_valid_detail(detail: Dict[str, Any]) -> bool:
        if not detail.get("title"):
            return False
        sku_str = str(detail.get("sku") or "").strip()
        return bool(sku_str) and not sku_str.lower().startswith(("http://", "https://"))

    def _emit_or_enrich_hit(self, hit: Dict[str, Any], target: Dict[str, Any]):
        c_code = target.get("country_code", self.default_country.get("code", "ae"))
        country = self.target_countries.get(c_code, self.default_country)
        category = None
        if target.get("category_id") or target.get("category_name"):
            category = {"id": target.get("category_id", ""), "name": target.get("category_name", "")}

        base_detail = parse_algolia_hit_to_product_detail(hit, country=country, category=category)
        if not self._is_valid_detail(base_detail):
            self.logger.warning(
                "Skipping Algolia hit with invalid title/SKU (sku=%r, title=%r)",
                base_detail.get("sku"),
                base_detail.get("title"),
            )
            return

        try:
            attrs = json.loads(base_detail.get("raw_attributes_json") or "{}")
        except Exception:
            attrs = {}

        if self.enrich_3p_pdp and attrs.get("is_marketplace") and base_detail.get("url"):
            yield self._build_pdp_html_request(base_detail)
        else:
            yield ProductDetailItem(**base_detail)

    def parse_algolia_objects(self, response):
        targets_by_oid = response.meta.get("targets_by_oid", {})
        try:
            payload = response.json()
            results = payload.get("results") or []
        except Exception as exc:
            self.logger.error("Failed to parse Algolia objects response: %s", exc)
            return

        for obj in results:
            if not isinstance(obj, dict):
                continue
            oid = str(obj.get("objectID") or "")
            target = targets_by_oid.get(oid, {"country_code": self.default_country.get("code", "ae")})
            yield from self._emit_or_enrich_hit(obj, target)

    def _build_refresh_oos_item(
        self,
        target: Dict[str, Any],
        country: Dict[str, Any],
        reason: str,
        url: Optional[str] = None,
    ) -> ProductDetailItem:
        raw_attrs: Dict[str, Any] = {
            "availability_reason": reason,
            "discount_percent": None,
        }
        if target.get("job_id") is not None:
            raw_attrs["job_id"] = target.get("job_id")
        if target.get("listing_id") is not None:
            raw_attrs["listing_id"] = target.get("listing_id")
        return ProductDetailItem(
            sku=str(target.get("sku") or "").strip(),
            url=url or str(target.get("url") or ""),
            title=str(target.get("title") or target.get("raw_title") or ""),
            current_price=None,
            original_price=None,
            currency=str(country.get("currency") or "AED").upper(),
            country_code=str(country.get("code") or "ae").lower(),
            in_stock=False,
            seller_name=None,
            express_delivery=False,
            images=[],
            specifications={"availability_reason": reason},
            store_id=country.get("store_id"),
            category_id=target.get("category_id"),
            category_name=target.get("category_name"),
            raw_attributes_json=json.dumps(raw_attrs, ensure_ascii=False),
            scraped_at_utc=datetime.now(timezone.utc).isoformat(),
        )

    def parse_algolia_sku_query(self, response):
        sku = response.meta.get("sku", "")
        target = response.meta.get("target") or {"sku": sku, "country_code": self.default_country.get("code", "ae")}
        is_refresh = bool(response.meta.get("is_refresh")) or str(target.get("job_type") or "").strip().lower() == "refresh"
        c_code = target.get("country_code", self.default_country.get("code", "ae"))
        country = self.target_countries.get(c_code, self.default_country)

        if response.status in (404, 410):
            if is_refresh:
                yield self._build_refresh_oos_item(target, country, f"http_{response.status}")
            return

        try:
            payload = response.json()
            hits = ((payload.get("results") or [{}])[0]).get("hits") or []
        except Exception as exc:
            self.logger.error("Failed to parse Algolia SKU query for %s: %s", sku, exc)
            return

        if not hits:
            self.logger.warning("No Algolia hit found for SKU %s (refresh=%s)", sku, is_refresh)
            if is_refresh:
                yield self._build_refresh_oos_item(target, country, "api_not_found")
            return

        exact = next(
            (h for h in hits if str(h.get("main_sku") or "") == sku or str(h.get("sku") or "") == sku),
            None,
        )
        if exact is None:
            self.logger.warning("Algolia query for SKU %s returned %d non-matching hit(s); skipping (refresh=%s)", sku, len(hits), is_refresh)
            if is_refresh:
                yield self._build_refresh_oos_item(target, country, "api_not_found")
            return
        yield from self._emit_or_enrich_hit(exact, target)

    def parse_pdp_html(self, response):
        base_detail = response.meta["base_detail"]
        target = response.meta.get("target") or {}
        is_refresh = bool(response.meta.get("is_refresh")) or str(target.get("job_type") or "").strip().lower() == "refresh"
        c_code = target.get("country_code") or base_detail.get("country_code") or self.default_country.get("code", "ae")
        country = self.target_countries.get(c_code, self.default_country)

        if response.status in (404, 410):
            if self._is_valid_detail(base_detail):
                yield ProductDetailItem(**base_detail)
            elif is_refresh:
                yield self._build_refresh_oos_item(target, country, f"http_{response.status}", url=response.url)
            return

        if response.status != 200:
            self.logger.warning("Non-200 (%d) for 3P PDP %s; falling back to Algolia data", response.status, response.url)
            if self._is_valid_detail(base_detail):
                yield ProductDetailItem(**base_detail)
            return

        if "/product/" not in (response.url or "").lower():
            if self._is_valid_detail(base_detail):
                yield ProductDetailItem(**base_detail)
            elif is_refresh:
                yield self._build_refresh_oos_item(target, country, "soft_404_redirect", url=target.get("url") or response.url)
            return

        enriched = enrich_product_detail_from_pdp_html(response.text, base_detail)
        if not self._is_valid_detail(enriched):
            self.logger.warning(
                "Skipping 3P PDP with invalid title/SKU (sku=%r, url=%s)",
                enriched.get("sku"),
                response.url,
            )
            return
        yield ProductDetailItem(**enriched)

    def handle_pdp_error(self, failure):
        base_detail = failure.request.meta["base_detail"]
        if not self._is_valid_detail(base_detail):
            self.logger.warning(
                "3P PDP fetch failed for invalid target (sku=%r, url=%s); dropping",
                base_detail.get("sku"),
                failure.request.url,
            )
            return
        self.logger.warning("3P PDP fetch failed for %s (%s); falling back to Algolia data", base_detail.get("sku"), failure.value)
        yield ProductDetailItem(**base_detail)

    def handle_request_error(self, failure):
        if failure.check(HttpError):
            response = failure.value.response
            self.logger.error(
                "Request failed (status=%s, url=%s): %s",
                response.status,
                response.url,
                failure.value,
            )
            return
        self.logger.error("Request failed (%s): %s", failure.request.url, failure.value)

import json
import time
from unittest.mock import MagicMock
import pytest
from scrapy.crawler import Crawler
from scrapy.exceptions import DontCloseSpider
from scrapy.http import TextResponse
from scrapy.utils.project import get_project_settings

from sharafdg.items import DiscoveredUrlItem
from sharafdg.parsers import parse_algolia_hit_to_discovered
from sharafdg.services.contracts import get_store_id
from sharafdg.spiders.category_url_spider import CategoryUrlSpider

AE_COUNTRY = {
    "code": "ae",
    "name": "Sharaf DG (AE)",
    "prefix": "ae-en",
    "domain": "uae.sharafdg.com",
    "currency": "AED",
    "store_id": get_store_id("sharafdg", "ae"),
}
MOBILES_CAT = {
    "id": "mobiles",
    "name": "Mobiles",
    "facet_field": "taxonomies.taxonomies_hierarchical.product_cat.lvl1",
    "facet_values": ["Mobiles & Tablets > Mobiles"],
}


def test_parse_algolia_hit_to_discovered_1p_and_3p():
    hit_1p = {
        "objectID": "764313",
        "sku": "1414166",
        "main_sku": "S600992663",
        "post_title": "Apple iPhone 16 Pro 256GB",
        "permalink": "https://uae.sharafdg.com/product/apple-iphone-16-pro-256gb?utm_source=test",
        "price": 4299,
        "regular_price": "4699.00",
        "in_stock": 1,
        "taxonomies": {"product_brand": ["apple"], "mktp": 0, "marketplace_enabled": "No"},
    }
    d1 = parse_algolia_hit_to_discovered(hit_1p, AE_COUNTRY, MOBILES_CAT)
    assert d1["sku"] == "S600992663"
    assert d1["object_id"] == "764313"
    assert d1["url"] == "https://uae.sharafdg.com/product/apple-iphone-16-pro-256gb/"
    assert d1["brand"] == "Apple"
    assert d1["price"] == 4699.0
    assert d1["sale_price"] == 4299.0
    assert d1["is_buyable"] is True
    assert d1["is_marketplace"] is False

    hit_3p = {
        "objectID": "764308",
        "sku": "1414115",
        "main_sku": "S600992545",
        "post_title": "Logitech Signature M650",
        "permalink": "https://uae.sharafdg.com/product/logitech-m650/",
        "price": 109,
        "regular_price": "109.00",
        "in_stock": 1,
        "taxonomies": {"product_brand": ["Logitech"], "mktp": 1, "marketplace_enabled": "Yes"},
    }
    d2 = parse_algolia_hit_to_discovered(hit_3p, AE_COUNTRY, MOBILES_CAT)
    assert d2["is_marketplace"] is True
    assert d2["price"] == 109.0
    assert d2["sale_price"] == 109.0


def test_category_spider_price_slicing_and_1_aed_guard(monkeypatch):
    monkeypatch.setenv("SCRAPY_SETTINGS_MODULE", "sharafdg.settings")
    settings = get_project_settings()
    crawler = Crawler(CategoryUrlSpider, settings)
    spider = CategoryUrlSpider.from_crawler(crawler, countries="ae", categories="mobiles", save_to_redis="false")

    # 1. Unbounded > 1000 -> splits into [0, 100000) and [100000, None)
    req_unbounded = spider._build_algolia_query_request(AE_COUNTRY, MOBILES_CAT, page=0)
    resp_unbounded = TextResponse(
        url=req_unbounded.url,
        request=req_unbounded,
        body=json.dumps({"results": [{"nbHits": 1587, "nbPages": 2, "hits": []}]}),
        encoding="utf-8",
    )
    out1 = list(spider.parse_algolia_page(resp_unbounded))
    assert len(out1) == 2
    assert (out1[0].meta["price_low"], out1[0].meta["price_high"]) == (0.0, 100000.0)
    assert (out1[1].meta["price_low"], out1[1].meta["price_high"]) == (100000.0, None)

    # 2. Bounded [100, 200) > 1000 -> splits into [100, 150) and [150, 200)
    req_bounded = spider._build_algolia_query_request(AE_COUNTRY, MOBILES_CAT, page=0, price_low=100.0, price_high=200.0)
    resp_bounded = TextResponse(
        url=req_bounded.url,
        request=req_bounded,
        body=json.dumps({"results": [{"nbHits": 1200, "nbPages": 2, "hits": []}]}),
        encoding="utf-8",
    )
    out2 = list(spider.parse_algolia_page(resp_bounded))
    assert len(out2) == 2
    assert (out2[0].meta["price_low"], out2[0].meta["price_high"]) == (100.0, 150.0)
    assert (out2[1].meta["price_low"], out2[1].meta["price_high"]) == (150.0, 200.0)

    # 3. Slice <= 1.0 AED stops recursing and emits hits
    req_tiny = spider._build_algolia_query_request(AE_COUNTRY, MOBILES_CAT, page=0, price_low=10.0, price_high=11.0)
    resp_tiny = TextResponse(
        url=req_tiny.url,
        request=req_tiny,
        body=json.dumps({
            "results": [{
                "nbHits": 1050,
                "nbPages": 1,
                "hits": [{
                    "objectID": "999",
                    "main_sku": "S600000999",
                    "post_title": "Tiny Slice Item",
                    "permalink": "https://uae.sharafdg.com/product/tiny/",
                    "price": 10.5,
                    "in_stock": 1,
                    "taxonomies": {},
                }],
            }]
        }),
        encoding="utf-8",
    )
    out3 = list(spider.parse_algolia_page(resp_tiny))
    assert len(out3) == 1
    assert isinstance(out3[0], DiscoveredUrlItem)
    assert out3[0].sku == "S600000999"


def test_category_spider_daemon_reset_and_max_runtime(monkeypatch):
    monkeypatch.setenv("SCRAPY_SETTINGS_MODULE", "sharafdg.settings")
    settings = get_project_settings()
    crawler = Crawler(CategoryUrlSpider, settings)
    spider = CategoryUrlSpider.from_crawler(crawler, daemon="true", save_to_redis="false")
    spider.daemon_poll_interval = 0.0
    assert spider.daemon_mode is True

    mock_svc = MagicMock()
    spider.redis_service = mock_svc
    crawler.engine = MagicMock()

    spider.active_job_countries = ["ae"]
    spider.discovered_keys.add("ae:S600123")
    spider.total_discovered = 25
    mock_svc.pop_start_job.return_value = {"countries": ["ae"], "categories": ["mobiles"], "max_pages": 3}

    with pytest.raises(DontCloseSpider):
        spider.spider_idle(spider)

    mock_svc.reset_discovered_set.assert_called_once_with("sharafdg", "ae")
    assert spider.total_discovered == 0
    assert spider.discovered_keys == set()
    assert spider.max_pages == 3
    assert crawler.engine.crawl.call_count == 1

    spider.active_job_countries = []
    mock_svc.pop_start_job.return_value = None
    spider.started_at = time.monotonic() - spider.daemon_max_runtime - 1.0
    spider.spider_idle(spider)

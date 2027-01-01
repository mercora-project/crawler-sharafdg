import json
import time
from unittest.mock import MagicMock
import pytest
from scrapy.crawler import Crawler
from scrapy.exceptions import DontCloseSpider
from scrapy.http import HtmlResponse, TextResponse
from scrapy.utils.project import get_project_settings
from twisted.python.failure import Failure

from sharafdg.items import ProductDetailItem
from sharafdg.parsers import enrich_product_detail_from_pdp_html, parse_algolia_hit_to_product_detail
from sharafdg.services.contracts import get_store_id
from sharafdg.spiders.product_spider import ProductSpider

AE_COUNTRY = {
    "code": "ae",
    "name": "Sharaf DG (AE)",
    "prefix": "ae-en",
    "domain": "uae.sharafdg.com",
    "currency": "AED",
    "store_id": get_store_id("sharafdg", "ae"),
}


def test_parse_algolia_hit_to_product_detail_1p_unescapes_and_validates():
    hit = {
        "objectID": "764313",
        "sku": "1414166",
        "main_sku": "S600992663",
        "model_number": "MKU14ZE/A",
        "post_title": "Apple AirPods Max 2 - Silver (RED)",
        "permalink": "https://uae.sharafdg.com/product/airpods-max-2-silver-red/",
        "price": 1799,
        "regular_price": "2099.00",
        "in_stock": 1,
        "ee": 1,
        "images": ["https://pimcdn.sharafdg.com/images/S600992663_1.jpg"],
        "specification": {"Audio": {"Bluetooth": "5.3", "Weight": "384g"}},
        "key_specification": {"Color": "Silver Red"},
        "rating_reviews": {"rating": 4.7, "count": 42},
        "taxonomies": {
            "product_brand": ["apple"],
            "product_cat": ["Mobiles &amp; Tablets", "Mobile Accessories", "Airpods"],
            "taxonomies_hierarchical": {
                "product_cat": {
                    "lvl2": "Mobiles &amp; Tablets > Mobile Accessories > Airpods"
                }
            },
            "upc": "195951408675",
            "mktp": 0,
            "is_ED": 1,
        },
    }
    detail = parse_algolia_hit_to_product_detail(hit, AE_COUNTRY)
    assert detail["sku"] == "S600992663"
    assert detail["brand"] == "Apple"
    assert detail["model_number"] == "MKU14ZE/A"
    assert detail["current_price"] == 1799.0
    assert detail["original_price"] == 2099.0
    assert detail["seller_name"] == "Sharaf DG"
    assert detail["express_delivery"] is True
    assert detail["rating"] == 4.7
    assert detail["rating_count"] == 42
    assert detail["specifications"]["Bluetooth"] == "5.3"
    assert detail["specifications"]["Weight"] == "384 g"

    attrs = json.loads(detail["raw_attributes_json"])
    assert attrs["breadcrumbs"] == ["Mobiles & Tablets", "Mobile Accessories", "Airpods"]
    assert attrs["gtin"] == "195951408675"
    assert attrs["ean_or_upc"] == "195951408675"
    assert attrs["price_source"] == "algolia"
    assert attrs["is_marketplace"] is False
    assert attrs["object_id"] == "764313"
    assert attrs["discount_percent"] == 14.29


def test_enrich_product_detail_from_pdp_html_3p_and_gtin_fallback():
    hit_3p = {
        "objectID": "764308",
        "main_sku": "S600992545",
        "model_number": "910-006251",
        "post_title": "Logitech Signature M650",
        "permalink": "https://uae.sharafdg.com/product/logitech-m650/",
        "price": 109,
        "regular_price": "109.00",
        "in_stock": 1,
        "taxonomies": {"product_brand": ["Logitech"], "mktp": 1, "marketplace_enabled": "Yes"},
    }
    base = parse_algolia_hit_to_product_detail(hit_3p, AE_COUNTRY)
    assert base["seller_name"] == "Sharaf DG Marketplace"

    pdp_html = """
    <html><head>
      <script type="application/ld+json">
        {"@type": "Product", "name": "Logitech Signature M650", "gtin13": "5099206097827"}
      </script>
      <script>
        dataLayer.push({"marketplace_offers_count": 3, "seller_name": "Gadget World LLC", "seller_type": "marketplace"});
      </script>
    </head></html>
    """
    enriched = enrich_product_detail_from_pdp_html(pdp_html, base)
    assert enriched["seller_name"] == "Gadget World LLC"
    attrs = json.loads(enriched["raw_attributes_json"])
    assert attrs["price_source"] == "algolia+pdp"
    assert attrs["seller_type"] == "marketplace"
    assert attrs["marketplace_offers_count"] == 3
    assert attrs["gtin"] == "5099206097827"
    assert attrs["ean_or_upc"] == "5099206097827"


def test_1p_vs_3p_sdg_stock_status_classification():
    hit_1p_buybox = {
        "objectID": "10",
        "main_sku": "S60010",
        "post_title": "Phone With 1P Stock",
        "permalink": "https://uae.sharafdg.com/product/1p-buybox/",
        "price": 1000,
        "in_stock": 1,
        "taxonomies": {"mktp": 1, "marketplace_enabled": "Yes", "sdg_stock_status": 1},
    }
    d1 = parse_algolia_hit_to_product_detail(hit_1p_buybox, AE_COUNTRY)
    assert d1["seller_name"] == "Sharaf DG"
    assert json.loads(d1["raw_attributes_json"])["is_marketplace"] is False

    hit_pure_3p = {
        "objectID": "11",
        "main_sku": "S60011",
        "post_title": "Pure 3P Phone",
        "permalink": "https://uae.sharafdg.com/product/pure-3p/",
        "price": 1100,
        "in_stock": 1,
        "taxonomies": {"mktp": 1, "marketplace_enabled": "Yes", "sdg_stock_status": 0},
    }
    d2 = parse_algolia_hit_to_product_detail(hit_pure_3p, AE_COUNTRY)
    assert d2["seller_name"] == "Sharaf DG Marketplace"
    assert json.loads(d2["raw_attributes_json"])["is_marketplace"] is True


def test_product_spider_default_pure_algolia_and_optional_3p_enrichment(monkeypatch):
    monkeypatch.setenv("SCRAPY_SETTINGS_MODULE", "sharafdg.settings")
    settings = get_project_settings()

    targets_by_oid = {
        "1": {"sku": "S6001", "object_id": "1", "country_code": "ae"},
        "2": {"sku": "S6002", "object_id": "2", "country_code": "ae"},
    }
    resp_body = json.dumps({
        "results": [
            {
                "objectID": "1",
                "main_sku": "S6001",
                "post_title": "1P Item",
                "permalink": "https://uae.sharafdg.com/product/1p/",
                "price": 500,
                "in_stock": 1,
                "taxonomies": {"mktp": 0, "sdg_stock_status": 1},
            },
            {
                "objectID": "2",
                "main_sku": "S6002",
                "post_title": "3P Item",
                "permalink": "https://uae.sharafdg.com/product/3p/",
                "price": 600,
                "in_stock": 1,
                "taxonomies": {"mktp": 1, "sdg_stock_status": 0},
            },
        ]
    })

    # 1. Default (enrich_3p_pdp=False): emits both directly from Algolia, zero HTML requests
    crawler_default = Crawler(ProductSpider, settings)
    spider_default = ProductSpider.from_crawler(crawler_default, countries="ae", save_to_redis="false")
    assert spider_default.enrich_3p_pdp is False
    algolia_resp_default = TextResponse(
        url="https://9khjlg93j1-dsn.algolia.net/1/indexes/*/objects",
        body=resp_body,
        encoding="utf-8",
        request=spider_default._build_objects_batch_request(list(targets_by_oid.values())),
    )
    out_default = list(spider_default.parse_algolia_objects(algolia_resp_default))
    assert len(out_default) == 2
    assert all(isinstance(x, ProductDetailItem) for x in out_default)
    assert out_default[0].seller_name == "Sharaf DG"
    assert out_default[1].seller_name == "Sharaf DG Marketplace"

    # 2. Opt-in (enrich_3p_pdp=true): schedules dont_retry=True PDP request for 3P and falls back on 403
    crawler_opt = Crawler(ProductSpider, settings)
    spider_opt = ProductSpider.from_crawler(crawler_opt, countries="ae", save_to_redis="false", enrich_3p_pdp="true")
    assert spider_opt.enrich_3p_pdp is True
    algolia_resp_opt = TextResponse(
        url="https://9khjlg93j1-dsn.algolia.net/1/indexes/*/objects",
        body=resp_body,
        encoding="utf-8",
        request=spider_opt._build_objects_batch_request(list(targets_by_oid.values())),
    )
    outputs = list(spider_opt.parse_algolia_objects(algolia_resp_opt))
    assert len(outputs) == 2
    assert isinstance(outputs[0], ProductDetailItem)

    pdp_req = outputs[1]
    assert pdp_req.url == "https://uae.sharafdg.com/product/3p/"
    assert pdp_req.meta["dont_retry"] is True
    assert pdp_req.meta["handle_httpstatus_list"] == [403, 404, 410, 429, 503]

    # HTTP 403 response in parse_pdp_html falls back cleanly to Algolia item
    resp_403 = HtmlResponse(url=pdp_req.url, status=403, body=b"Access denied", request=pdp_req)
    fallback_403 = list(spider_opt.parse_pdp_html(resp_403))
    assert len(fallback_403) == 1
    assert isinstance(fallback_403[0], ProductDetailItem)
    assert fallback_403[0].sku == "S6002"
    assert fallback_403[0].seller_name == "Sharaf DG Marketplace"

    # Error callback fallback also emits ProductDetailItem
    failure = Failure(RuntimeError("Timeout"), type(RuntimeError("Timeout")))
    failure.request = pdp_req
    fallback_items = list(spider_opt.handle_pdp_error(failure))
    assert len(fallback_items) == 1
    assert fallback_items[0].sku == "S6002"


def test_product_spider_daemon_idle_reset_and_48h_exit(monkeypatch):
    monkeypatch.setenv("SCRAPY_SETTINGS_MODULE", "sharafdg.settings")
    settings = get_project_settings()
    crawler = Crawler(ProductSpider, settings)
    spider = ProductSpider.from_crawler(crawler, countries="ae", daemon="true")
    spider.daemon_poll_interval = 0.0
    spider.streaming_redis = True
    crawler.engine = MagicMock()

    mock_svc = MagicMock()
    spider.redis_service = mock_svc
    mock_svc.pop_crawl_targets.return_value = []

    spider.idle_since = time.monotonic() - 181.0
    with pytest.raises(DontCloseSpider):
        spider.spider_idle(spider)

    mock_svc.reset_crawled_set.assert_called_once_with("sharafdg", "ae")
    assert spider.seen_reset_done is True

    spider.started_at = time.monotonic() - spider.daemon_max_runtime - 1.0
    spider.spider_idle(spider)


def test_sharafdg_audit_fixes_brand_price_model_and_fuzzy_sku(monkeypatch):
    from sharafdg.parsers import parse_algolia_hit_to_discovered, parse_algolia_hit_to_product_detail

    hit = {
        "objectID": "99",
        "main_sku": "S9999",
        "post_title": "Sony WH-1000XM5 Headphones",
        "permalink": "https://uae.sharafdg.com/product/sony-wh-1000xm5/",
        "price": 0,
        "regular_price": -10,
        "sale_price": 0,
        "model_number": "Generic",
        "in_stock": 1,
        "taxonomies": {"product_brand": ["Generic"], "mktp": 0, "sdg_stock_status": 1},
    }
    disc = parse_algolia_hit_to_discovered(hit, country=AE_COUNTRY, category={"id": "c1", "name": "Audio"})
    assert disc["brand"] is None
    assert disc["price"] is None
    assert disc["sale_price"] is None

    detail = parse_algolia_hit_to_product_detail(hit, country=AE_COUNTRY)
    assert detail["brand"] is None
    assert detail["current_price"] is None
    assert detail["original_price"] is None
    assert detail["model_number"] == "WH-1000XM5"

    monkeypatch.setenv("SCRAPY_SETTINGS_MODULE", "sharafdg.settings")
    settings = get_project_settings()
    crawler = Crawler(ProductSpider, settings)
    spider = ProductSpider.from_crawler(crawler, countries="ae", save_to_redis="false")

    # Non-matching SKU hit must not fall back to hits[0]
    req = spider._build_sku_lookup_request("EXPECTED_SKU")
    resp = TextResponse(
        url=req.url,
        body=json.dumps({"results": [{"hits": [{"objectID": "1", "main_sku": "WRONG_SKU", "post_title": "Wrong Item", "price": 100}]}]}),
        encoding="utf-8",
        request=req,
    )
    assert list(spider.parse_algolia_sku_query(resp)) == []

    # Empty title and URL-as-SKU must be skipped
    assert list(spider._emit_or_enrich_hit({"main_sku": "S1", "post_title": ""}, {"country_code": "ae"})) == []
    assert list(spider._emit_or_enrich_hit({"main_sku": "https://uae.sharafdg.com/product/x/", "post_title": "Item"}, {"country_code": "ae"})) == []


def test_handle_pdp_error_drops_invalid_and_yields_valid(monkeypatch):
    monkeypatch.setenv("SCRAPY_SETTINGS_MODULE", "sharafdg.settings")
    settings = get_project_settings()
    crawler = Crawler(ProductSpider, settings)
    spider = ProductSpider.from_crawler(crawler, countries="ae", save_to_redis="false")

    # Invalid URL-as-SKU base_detail must be dropped
    req_url_sku = spider._build_pdp_html_request({"sku": "https://uae.sharafdg.com/product/x/", "title": "Item", "url": "https://uae.sharafdg.com/product/x/"})
    fail_url_sku = Failure(RuntimeError("Timeout"), type(RuntimeError("Timeout")))
    fail_url_sku.request = req_url_sku
    assert list(spider.handle_pdp_error(fail_url_sku)) == []

    # Invalid empty-title base_detail must be dropped
    req_empty_title = spider._build_pdp_html_request({"sku": "S1234", "title": "", "url": "https://uae.sharafdg.com/product/x/"})
    fail_empty_title = Failure(RuntimeError("Timeout"), type(RuntimeError("Timeout")))
    fail_empty_title.request = req_empty_title
    assert list(spider.handle_pdp_error(fail_empty_title)) == []

    # Valid Algolia-backed base_detail must still be yielded on error
    valid_detail = parse_algolia_hit_to_product_detail(
        {"main_sku": "S5555", "post_title": "Valid Item", "price": 199, "in_stock": 1, "permalink": "https://uae.sharafdg.com/product/valid/"},
        country=AE_COUNTRY,
    )
    req_valid = spider._build_pdp_html_request(valid_detail)
    fail_valid = Failure(RuntimeError("Timeout"), type(RuntimeError("Timeout")))
    fail_valid.request = req_valid
    out = list(spider.handle_pdp_error(fail_valid))
    assert len(out) == 1
    assert out[0].sku == "S5555"


def test_sharafdg_refresh_bypass_and_country_scoped_seen_keys(monkeypatch):
    monkeypatch.setenv("SCRAPY_SETTINGS_MODULE", "sharafdg.settings")
    settings = get_project_settings()
    crawler = Crawler(ProductSpider, settings)
    spider = ProductSpider.from_crawler(crawler, countries="all", save_to_redis="false")
    assert "ae" in spider.target_countries

    mock_svc = MagicMock()
    spider.redis_service = mock_svc
    spider.seen_keys = {("ae", "S5555")}
    mock_svc.is_crawled.return_value = True
    mock_svc.pop_crawl_targets.side_effect = [
        [
            {"sku": "S5555", "country_code": "ae"},
            {"sku": "S5555", "country_code": "ae", "job_type": "refresh"},
        ],
        [],
    ]
    batch = spider._pop_redis_batch()
    assert [(b["country_code"], b["sku"], b.get("job_type")) for b in batch] == [
        ("ae", "S5555", "refresh"),
    ]

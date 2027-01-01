import json
from unittest.mock import MagicMock
from scrapy.crawler import Crawler
from scrapy.http import HtmlResponse, TextResponse
from scrapy.utils.project import get_project_settings

from sharafdg.middlewares import is_store_blocked
from sharafdg.pipelines import RedisIngestionPipeline
from sharafdg.services.tools import sanitize_currency_and_prices
from sharafdg.spiders.product_spider import ProductSpider


def _make_spider(monkeypatch):
    monkeypatch.setenv("SCRAPY_SETTINGS_MODULE", "sharafdg.settings")
    settings = get_project_settings()
    crawler = Crawler(ProductSpider, settings)
    spider = ProductSpider.from_crawler(crawler, countries="ae", save_to_redis="false")
    return spider, crawler


def test_middleware_does_not_flag_404_or_410_as_blocked():
    assert is_store_blocked(b"Access Denied", status=404) is False
    assert is_store_blocked(b"Access Denied", status=410) is False
    assert is_store_blocked(b"Access Denied", status=403) is True


def test_refresh_404_410_empty_algolia_and_soft_404_emit_oos(monkeypatch):
    spider, _ = _make_spider(monkeypatch)

    for status in (404, 410):
        req_r = spider._build_sku_lookup_request("S404", target={"sku": "S404", "country_code": "ae", "job_type": "refresh"})
        assert req_r.meta["handle_httpstatus_list"] == [404, 410]
        out_r = list(spider.parse_algolia_sku_query(TextResponse(url=req_r.url, status=status, body="not found", encoding="utf-8", request=req_r)))
        assert len(out_r) == 1
        assert out_r[0].in_stock is False
        assert json.loads(out_r[0].raw_attributes_json)["availability_reason"] == f"http_{status}"

        req_d = spider._build_sku_lookup_request("S404", target={"sku": "S404", "country_code": "ae"})
        assert list(spider.parse_algolia_sku_query(TextResponse(url=req_d.url, status=status, body="not found", encoding="utf-8", request=req_d))) == []

    # Empty Algolia hit list on refresh emits OOS
    req_empty = spider._build_sku_lookup_request("SMISS", target={"sku": "SMISS", "country_code": "ae", "job_type": "refresh"})
    out_empty = list(spider.parse_algolia_sku_query(TextResponse(url=req_empty.url, status=200, body=json.dumps({"results": [{"hits": []}]}), encoding="utf-8", request=req_empty)))
    assert len(out_empty) == 1
    assert out_empty[0].in_stock is False
    assert json.loads(out_empty[0].raw_attributes_json)["availability_reason"] == "api_not_found"

    # HTML PDP redirect off /product/ with invalid base_detail emits soft_404_redirect on refresh
    req_html = spider._build_pdp_html_request({"sku": "", "title": "", "url": "https://uae.sharafdg.com/product/old/", "country_code": "ae"}, target={"sku": "S404", "country_code": "ae", "job_type": "refresh"})
    assert req_html.meta["handle_httpstatus_list"] == [403, 404, 410, 429, 503]
    out_soft = list(spider.parse_pdp_html(HtmlResponse(url="https://uae.sharafdg.com/", status=200, body=b"<html>home</html>", request=req_html)))
    assert len(out_soft) == 1
    assert out_soft[0].in_stock is False
    assert json.loads(out_soft[0].raw_attributes_json)["availability_reason"] == "soft_404_redirect"


def test_pipeline_pushes_refresh_oos_and_drops_currency_mismatch(monkeypatch):
    spider, crawler = _make_spider(monkeypatch)
    crawler.spider = spider
    pipeline = RedisIngestionPipeline.from_crawler(crawler)
    pipeline.save_to_redis = True
    pipeline.push_to_backend_queue = True
    mock_svc = MagicMock()
    pipeline.redis_service = mock_svc

    oos = spider._build_refresh_oos_item({"sku": "S404", "url": "https://uae.sharafdg.com/product/old/", "title": "Old Item"}, spider.target_countries["ae"], "api_not_found")
    pipeline.process_item(oos)
    mock_svc.push_to_ingestion_queue.assert_called_once()
    assert json.loads(mock_svc.push_to_ingestion_queue.call_args.args[0])["InStock"] is False

    mock_svc.reset_mock()
    oos.currency = "SAR"
    pipeline.process_item(oos)
    mock_svc.push_to_ingestion_queue.assert_not_called()
    assert sanitize_currency_and_prices(0, 50, True, "AED", "AED") == (None, None, False)

from unittest.mock import MagicMock
from scrapy.crawler import Crawler
from scrapy.utils.project import get_project_settings

from sharafdg.items import DiscoveredUrlItem, ProductDetailItem
from sharafdg.pipelines import RedisIngestionPipeline
from sharafdg.services.contracts import ProductDetail, ScrapedListingRecord, get_store_id
from sharafdg.services.redis_service import RedisService
from sharafdg.spiders.product_spider import ProductSpider


def test_settings_and_store_id(monkeypatch):
    monkeypatch.setenv("SCRAPY_SETTINGS_MODULE", "sharafdg.settings")
    settings = get_project_settings()

    assert settings.get("STORE_NAME") == "sharafdg"
    assert settings.get("BOT_NAME") == "sharafdg"
    assert settings.get("TWISTED_REACTOR") == "twisted.internet.asyncioreactor.AsyncioSelectorReactor"
    assert settings.get("BACKEND_QUEUE_KEY") == "mercora:scraped_listings_queue"

    countries = settings.getdict("COUNTRIES")
    assert "ae" in countries
    assert countries["ae"]["store_id"] == get_store_id("sharafdg", "ae")
    assert countries["ae"]["currency"] == "AED"


def test_contracts_and_pipeline_wiring(monkeypatch):
    monkeypatch.setenv("SCRAPY_SETTINGS_MODULE", "sharafdg.settings")
    settings = get_project_settings()
    store_id = get_store_id("sharafdg", "ae")

    detail = ProductDetail(
        sku="SKU123",
        url="https://uae.sharafdg.com/product/SKU123/",
        title="Sample Product",
        brand="Sharaf DG",
        current_price=199.0,
        original_price=249.0,
        currency="AED",
        country_code="ae",
        in_stock=True,
        store_id=store_id,
    )
    record = ScrapedListingRecord.from_product_detail(detail).to_backend_dict()
    assert record["StoreId"] == store_id
    assert record["StoreSku"] == "SKU123"
    assert record["Currency"] == "AED"

    crawler = Crawler(ProductSpider, settings)
    crawler.spider = ProductSpider.from_crawler(crawler, sku="SKU123", save_to_redis="false")
    pipeline = RedisIngestionPipeline.from_crawler(crawler)
    pipeline.open_spider()
    assert pipeline.store_name == "sharafdg"
    assert pipeline.save_to_redis is False

    mock_svc = MagicMock()
    pipeline.redis_service = mock_svc
    pipeline.push_to_backend_queue = True

    pipeline.process_item(
        DiscoveredUrlItem(
            sku="SKU123",
            url="https://uae.sharafdg.com/product/SKU123/",
            country_code="ae",
            currency="AED",
            store_id=store_id,
        )
    )
    mock_svc.push_discovered_item.assert_called_once()

    pipeline.process_item(
        ProductDetailItem(
            sku="SKU123",
            url="https://uae.sharafdg.com/product/SKU123/",
            title="Sample Product",
            current_price=199.0,
            original_price=249.0,
            currency="AED",
            country_code="ae",
            in_stock=True,
            specifications={"Color": "Black"},
            store_id=store_id,
        )
    )
    mock_svc.mark_crawled.assert_called_once_with("sharafdg", "ae", "SKU123")
    mock_svc.push_to_ingestion_queue.assert_called_once()


def test_redis_service_keys_and_start_job():
    svc = RedisService(host="127.0.0.1", port=6399, key_prefix="mercora")
    mock_client = MagicMock()
    svc.client = mock_client

    assert svc.get_start_url_key("sharafdg") == "mercora:sharafdg:start_url"
    assert svc.get_discovery_queue_key("sharafdg", "ae") == "mercora:sharafdg:ae:urls_to_crawl"
    assert svc.get_discovered_set_key("sharafdg", "ae") == "mercora:sharafdg:ae:discovered_skus"
    assert svc.get_crawled_set_key("sharafdg", "ae") == "mercora:sharafdg:ae:crawled_skus"

    mock_client.lpop.return_value = '["ae"]'
    assert svc.pop_start_job("sharafdg") == {"countries": ["ae"]}

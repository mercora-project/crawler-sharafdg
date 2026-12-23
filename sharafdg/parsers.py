from datetime import datetime, timezone
import html as html_lib
import json
import re
from typing import Any, Dict, List, Optional
from parsel import Selector

from sharafdg.services.contracts import get_store_id
from sharafdg.services.tools import (
    calculate_discount_percent,
    canonicalize_url,
    clean_title,
    extract_model_and_mpn,
    extract_storage_and_ram,
    normalize_brand,
    normalize_specs,
    parse_price,
    validate_gtin,
)


IGNORED_BRAND_VALUES = {"generic", "unbranded", "no brand", "oem", "unknown", "other", "n/a", "none"}


def _parse_positive_price(value: Any) -> Optional[float]:
    parsed = parse_price(value)
    if parsed is None or parsed <= 0:
        return None
    return parsed


def _is_marketplace_hit(taxonomies: Dict[str, Any]) -> bool:
    if "sdg_stock_status" in taxonomies:
        try:
            if int(taxonomies.get("sdg_stock_status") or 0) == 1:
                return False
        except (TypeError, ValueError):
            pass
    try:
        if int(taxonomies.get("mktp") or 0) == 1:
            return True
    except (TypeError, ValueError):
        pass
    return str(taxonomies.get("marketplace_enabled") or "").strip().lower() == "yes"


def _extract_brand(taxonomies: Dict[str, Any]) -> Optional[str]:
    brands = taxonomies.get("product_brand")
    raw_brand = None
    if isinstance(brands, list) and brands:
        raw_brand = brands[0]
    elif isinstance(brands, str):
        raw_brand = brands
    if not raw_brand and isinstance(taxonomies.get("attr"), dict):
        raw_brand = taxonomies["attr"].get("Brand")
    cleaned = normalize_brand(raw_brand)
    if cleaned and cleaned.lower() in IGNORED_BRAND_VALUES:
        return None
    return cleaned


def _extract_breadcrumbs(taxonomies: Dict[str, Any]) -> List[str]:
    hier = taxonomies.get("taxonomies_hierarchical") or {}
    cat_hier = hier.get("product_cat") if isinstance(hier, dict) else {}
    if isinstance(cat_hier, dict):
        deepest = cat_hier.get("lvl2") or cat_hier.get("lvl1") or cat_hier.get("lvl0")
        if isinstance(deepest, str) and deepest.strip():
            return [html_lib.unescape(p.strip()) for p in deepest.split(">") if p.strip()]

    raw_cats = taxonomies.get("product_cat") or []
    if isinstance(raw_cats, list):
        return [html_lib.unescape(str(c).strip()) for c in raw_cats if str(c).strip()]
    return []


def _flatten_specs(raw_spec: Any) -> Dict[str, Any]:
    flat: Dict[str, Any] = {}
    if not isinstance(raw_spec, dict):
        return flat
    for k, v in raw_spec.items():
        if isinstance(v, dict):
            for sub_k, sub_v in v.items():
                if sub_v is not None and not isinstance(sub_v, (dict, list)):
                    flat[str(sub_k)] = sub_v
        elif v is not None and not isinstance(v, list):
            flat[str(k)] = v
    return flat


def _parse_images_field(value: Any) -> List[str]:
    if not value:
        return []
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("["):
            try:
                value = json.loads(stripped)
            except Exception:
                return [stripped] if stripped.startswith("http") else []
        elif stripped.startswith("http"):
            return [stripped]
        else:
            return []
    if isinstance(value, list):
        out: List[str] = []
        for item in value:
            if isinstance(item, str) and item.strip().startswith("http"):
                out.append(item.strip())
            elif isinstance(item, dict):
                url = item.get("url") or item.get("src")
                if isinstance(url, str) and url.strip().startswith("http"):
                    out.append(url.strip())
        return out
    return []


def _extract_images(hit: Dict[str, Any]) -> List[str]:
    urls: List[str] = []
    seen = set()
    for candidate in (_parse_images_field(hit.get("images")) + _parse_images_field(hit.get("image_gallery"))):
        if candidate not in seen:
            seen.add(candidate)
            urls.append(candidate)
    return urls


def _extract_rating(rating_reviews: Any) -> tuple[Optional[float], Optional[int]]:
    if not isinstance(rating_reviews, dict):
        return None, None
    raw_val = rating_reviews.get("rating") or rating_reviews.get("average") or rating_reviews.get("avg_rating")
    raw_cnt = rating_reviews.get("count") or rating_reviews.get("total") or rating_reviews.get("review_count")
    rating: Optional[float] = None
    count: Optional[int] = None
    try:
        if raw_val is not None:
            rating = float(raw_val)
    except (TypeError, ValueError):
        pass
    try:
        if raw_cnt is not None:
            count = int(raw_cnt)
    except (TypeError, ValueError):
        pass
    return rating, count


def _extract_gtin(taxonomies: Dict[str, Any]) -> Optional[str]:
    for key in ("upc", "ean", "gtin", "gtin13", "barcode"):
        val = taxonomies.get(key)
        if not val:
            continue
        digits = re.sub(r"[^\d]", "", str(val))
        if validate_gtin(digits):
            return digits
    return None


def parse_algolia_hit_to_discovered(
    hit: Dict[str, Any],
    country: Dict[str, Any],
    category: Dict[str, Any],
) -> Dict[str, Any]:
    taxonomies = hit.get("taxonomies") or {}
    c_code = country.get("code", "ae")
    c_prefix = country.get("prefix", "ae-en")
    currency = country.get("currency", "AED")
    store_id = country.get("store_id") or get_store_id("sharafdg", c_code)

    sku = str(hit.get("main_sku") or hit.get("sku") or "").strip()
    object_id = str(hit.get("objectID") or "").strip() or None
    url = canonicalize_url(hit.get("permalink") or "")
    title = clean_title(hit.get("post_title") or "")
    brand = _extract_brand(taxonomies)

    active_price = _parse_positive_price(hit.get("sale_price")) or _parse_positive_price(hit.get("price"))
    reg_price = _parse_positive_price(hit.get("regular_price"))
    if active_price is not None:
        list_price = reg_price if (reg_price is not None and reg_price > active_price) else active_price
    else:
        list_price = reg_price

    return {
        "sku": sku,
        "url": url,
        "title": title,
        "brand": brand,
        "price": list_price,
        "sale_price": active_price,
        "is_buyable": bool(hit.get("in_stock")),
        "category_id": (category or {}).get("id", ""),
        "category_name": (category or {}).get("name", ""),
        "country_code": c_code,
        "country_prefix": c_prefix,
        "currency": currency,
        "store_id": store_id,
        "discovered_at_utc": datetime.now(timezone.utc).isoformat(),
        "object_id": object_id,
        "is_marketplace": _is_marketplace_hit(taxonomies),
    }


def parse_algolia_hit_to_product_detail(
    hit: Dict[str, Any],
    country: Dict[str, Any],
    category: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    taxonomies = hit.get("taxonomies") or {}
    c_code = country.get("code", "ae")
    domain = country.get("domain", "uae.sharafdg.com")
    currency = country.get("currency", "AED")
    store_id = country.get("store_id") or get_store_id("sharafdg", c_code)

    sku = str(hit.get("main_sku") or hit.get("sku") or "").strip()
    object_id = str(hit.get("objectID") or "").strip() or None
    title = clean_title(hit.get("post_title") or "")
    brand = _extract_brand(taxonomies)

    raw_specs: Dict[str, Any] = {}
    raw_specs.update(_flatten_specs(hit.get("specification")))
    raw_specs.update(_flatten_specs(hit.get("key_specification")))
    specs_dict = normalize_specs(raw_specs)

    raw_model = str(hit.get("model_number") or "").strip()
    model_number = None
    if raw_model:
        model_lower = raw_model.lower()
        brand_lower = brand.lower() if brand else ""
        if (
            len(raw_model) >= 3
            and model_lower not in IGNORED_BRAND_VALUES
            and (not brand_lower or model_lower != brand_lower)
            and any(ch.isdigit() for ch in raw_model)
        ):
            model_number = raw_model
    if not model_number:
        model_number = extract_model_and_mpn(title, specs_dict, brand=brand)
    gtin = _extract_gtin(taxonomies)

    current_price = _parse_positive_price(hit.get("sale_price")) or _parse_positive_price(hit.get("price"))
    reg_price = _parse_positive_price(hit.get("regular_price"))
    if current_price is not None:
        original_price = reg_price if (reg_price is not None and reg_price > current_price) else current_price
    else:
        original_price = None

    in_stock = bool(hit.get("in_stock"))
    discount_percent = (
        None if current_price is None else (calculate_discount_percent(current_price, original_price) or 0.0)
    )
    express_delivery = bool(hit.get("ee") or taxonomies.get("is_ED"))
    is_marketplace = _is_marketplace_hit(taxonomies)
    seller_name = "Sharaf DG Marketplace" if is_marketplace else "Sharaf DG"

    images = _extract_images(hit)
    rating, rating_count = _extract_rating(hit.get("rating_reviews"))
    breadcrumbs = _extract_breadcrumbs(taxonomies)
    category_path = " > ".join(breadcrumbs)
    cat_id = (category or {}).get("id", "")
    cat_name = (category or {}).get("name", "") or category_path

    storage, ram = extract_storage_and_ram(specs_dict, title)
    variant_dimensions: Dict[str, str] = {}
    if specs_dict.get("Color"):
        variant_dimensions["color"] = specs_dict["Color"]
    if storage:
        variant_dimensions["storage"] = storage
    if ram:
        variant_dimensions["ram"] = ram
    if specs_dict.get("Screen Size"):
        variant_dimensions["screen_size"] = specs_dict["Screen Size"]

    raw_attributes_envelope = {
        "category_path": category_path,
        "breadcrumbs": breadcrumbs,
        "model_number": model_number,
        "mpn": model_number,
        "gtin": gtin,
        "ean_or_upc": gtin,
        "model_name": specs_dict.get("Model Name"),
        "condition": specs_dict.get("Item Condition") or "New",
        "discount_percent": discount_percent,
        "price_source": "algolia",
        "is_marketplace": is_marketplace,
        "object_id": object_id,
        "variant_dimensions": variant_dimensions,
        "images": images,
        "feature_bullets": [],
        "family_id": None,
        "specs": specs_dict,
    }

    pdp_url = canonicalize_url(hit.get("permalink") or f"https://{domain}/product/{sku}/")

    return {
        "sku": sku,
        "url": pdp_url,
        "title": title,
        "brand": brand,
        "model_number": model_number,
        "current_price": current_price,
        "original_price": original_price,
        "currency": currency,
        "country_code": c_code,
        "in_stock": in_stock,
        "seller_name": seller_name,
        "express_delivery": express_delivery,
        "rating": rating,
        "rating_count": rating_count,
        "images": images,
        "specifications": specs_dict,
        "store_id": store_id,
        "category_id": cat_id,
        "category_name": cat_name,
        "raw_attributes_json": json.dumps(raw_attributes_envelope, ensure_ascii=False),
        "scraped_at_utc": datetime.now(timezone.utc).isoformat(),
    }


def enrich_product_detail_from_pdp_html(html_text: str, base_detail: Dict[str, Any]) -> Dict[str, Any]:
    detail = dict(base_detail)
    try:
        envelope = json.loads(detail.get("raw_attributes_json") or "{}")
    except Exception:
        envelope = {}

    text = html_text or ""
    seller_name: Optional[str] = None
    seller_type: Optional[str] = None
    offers_count: Optional[int] = None
    gtin: Optional[str] = envelope.get("gtin")

    # 1. Inline dataLayer / analytics state
    m_seller = re.search(r'["\']seller_name["\']\s*:\s*["\']([^"\']+)["\']', text)
    if m_seller:
        cand = html_lib.unescape(m_seller.group(1)).strip()
        if cand:
            seller_name = cand

    m_type = re.search(r'["\']seller_type["\']\s*:\s*["\']([^"\']+)["\']', text)
    if m_type:
        seller_type = m_type.group(1).strip()

    m_offers = re.search(r'["\']marketplace_offers_count["\']\s*:\s*(\d+)', text)
    if m_offers:
        try:
            offers_count = int(m_offers.group(1))
        except ValueError:
            pass

    # 2. JSON-LD Product fallback
    sel = Selector(text=text)
    for raw_ld in sel.css('script[type="application/ld+json"]::text').getall():
        try:
            ld = json.loads(raw_ld)
        except Exception:
            continue
        if not isinstance(ld, dict) or ld.get("@type") != "Product":
            continue
        if not gtin:
            for gk in ("gtin13", "gtin14", "gtin12", "gtin8", "gtin"):
                if ld.get(gk):
                    digits = re.sub(r"[^\d]", "", str(ld[gk]))
                    if validate_gtin(digits):
                        gtin = digits
                        break
        offers = ld.get("offers")
        offer_obj = offers[0] if isinstance(offers, list) and offers else offers
        if isinstance(offer_obj, dict) and not seller_name:
            seller = offer_obj.get("seller")
            if isinstance(seller, dict) and seller.get("name"):
                seller_name = str(seller["name"]).strip()

    if seller_name:
        detail["seller_name"] = seller_name

    envelope["price_source"] = "algolia+pdp"
    if seller_type:
        envelope["seller_type"] = seller_type
    if offers_count is not None:
        envelope["marketplace_offers_count"] = offers_count
    if gtin:
        envelope["gtin"] = gtin
        envelope["ean_or_upc"] = gtin

    detail["raw_attributes_json"] = json.dumps(envelope, ensure_ascii=False)
    return detail

"""
E-Commerce Product Extractor for Try On.
Supports Amazon, Flipkart, Myntra, Ajio, Zara, H&M, Meesho, Shopify, and generic stores,
extracting ALL available product gallery angles (front, back, side, flat-lay) so the
user can pick the clearest front/flat-lay angle. Never bypasses CAPTCHAs.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict, field
from typing import Optional
from urllib.parse import urlparse, urljoin

import httpx
from bs4 import BeautifulSoup


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
}

BOT_MARKERS = [
    "enter the characters you see below",
    "sorry, we just need to make sure you're not a robot",
    "type the characters you see in this image",
    "attention required! | cloudflare",
    "cf-turnstile",
    "g-recaptcha",
    "hcaptcha",
    "verify you are human",
    "access denied",
]


@dataclass
class ExtractedProduct:
    url: str
    resolved_url: str
    source_store: str
    title: str
    description: str
    image_url: Optional[str]
    image_urls: list[str] = field(default_factory=list)
    price: Optional[str] = None
    blocked_reason: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


def _detect_store(url: str) -> str:
    host = (urlparse(url).netloc or "").lower()
    for store, label in [
        ("amazon", "Amazon"),
        ("amzn", "Amazon"),
        ("flipkart", "Flipkart"),
        ("fkrt", "Flipkart"),
        ("myntra", "Myntra"),
        ("ajio", "AJIO"),
        ("meesho", "Meesho"),
        ("zara", "Zara"),
        ("hm.com", "H&M"),
        ("nykaafashion", "Nykaa Fashion"),
        ("uniqlo", "UNIQLO"),
        ("asos", "ASOS"),
    ]:
        if store in host:
            return label
    return host.replace("www.", "").split(".")[0].capitalize() or "Store"


def _upgrade_image_url(img_url: str, store: str = "") -> str:
    if not img_url:
        return img_url
    img_url = img_url.replace("\\u002F", "/").replace("\\/", "/")
    if "media-amazon.com" in img_url or "ssl-images-amazon.com" in img_url:
        img_url = re.sub(r"\._[A-Z0-9_,]+_\.(jpg|jpeg|png|webp)", r"._SL1200_.\1", img_url, flags=re.I)
    if "rukminim" in img_url or "flixcart" in img_url:
        img_url = re.sub(r"/image/\d+/\d+/", "/image/1200/1200/", img_url)
    if "assets.myntassets.com" in img_url:
        img_url = (
            img_url.replace("($width)", "1080")
            .replace("($height)", "1440")
            .replace("($qualityPercentage)", "90")
        )
        img_url = re.sub(r"/h_\d+,q_\d+,w_\d+/", "/h_1440,q_90,w_1080/", img_url)
        img_url = re.sub(r"/w_\d+,/", "/w_1080,/", img_url)
    return img_url


def _dedupe_urls(urls: list[str], base_url: str, store: str, limit: int = 10) -> list[str]:
    seen = set()
    clean: list[str] = []
    skip_tokens = ("logo", "icon", "sprite", "badge", "placeholder", "spinner", "1x1", "pixel", "avatar")
    for raw in urls:
        if not raw or not isinstance(raw, str):
            continue
        u = raw.strip()
        if u.startswith("//"):
            u = "https:" + u
        if not u.startswith(("http://", "https://")):
            u = urljoin(base_url, u)
        u = _upgrade_image_url(u, store)
        low = u.lower()
        if any(tok in low for tok in skip_tokens):
            continue
        if low.endswith(".svg") or low.endswith(".gif"):
            continue
        # Canonicalize query params for deduping same image
        canon = u.split("?")[0] if ("myntassets" in low or "rukminim" in low or "media-amazon" in low) else u
        if canon in seen:
            continue
        seen.add(canon)
        clean.append(u)
        if len(clean) >= limit:
            break
    return clean


def _extract_json_ld(soup: BeautifulSoup) -> dict:
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = (script.string or "").strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("@type") in ("Product", ["Product"]) or ("image" in item and "name" in item):
                return item
            if "@graph" in item and isinstance(item["@graph"], list):
                for g in item["@graph"]:
                    if isinstance(g, dict) and g.get("@type") == "Product":
                        return g
    return {}


def _extract_amazon_images(soup: BeautifulSoup, html: str) -> list[str]:
    found: list[str] = []
    # ColorImages gallery JSON contains every angle!
    for m in re.finditer(r'"hiRes"\s*:\s*"(https://[^"]+)"', html):
        found.append(m.group(1))
    for m in re.finditer(r'"large"\s*:\s*"(https://[^"]+)"', html):
        found.append(m.group(1))

    landing = soup.find("img", id="landingImage") or soup.find("img", id="imgBlkFront")
    if landing:
        if landing.get("data-old-hires"):
            found.append(landing["data-old-hires"])
        dyn = landing.get("data-a-dynamic-image")
        if dyn:
            try:
                mapping = json.loads(dyn)
                if isinstance(mapping, dict):
                    found.extend(mapping.keys())
            except Exception:
                pass
        if landing.get("src"):
            found.append(landing["src"])

    # Alternate thumbnail strip images
    for img in soup.select("#altImages img, .imageThumbnail img"):
        src = img.get("src") or img.get("data-src")
        if src:
            found.append(src)
    return found


def _extract_myntra_data(html: str) -> tuple[Optional[str], Optional[str], list[str]]:
    title = None
    desc = None
    imgs: list[str] = []
    m = re.search(r"window\.__myx\s*=\s*(\{.*?\})\s*</script>", html, re.S)
    if m:
        try:
            data = json.loads(m.group(1))
            pdp = data.get("pdpData", {})
            title = pdp.get("name") or title
            descriptors = pdp.get("productDetails", [])
            if isinstance(descriptors, list) and descriptors:
                desc = " ".join(
                    str(d.get("description", "")) for d in descriptors if isinstance(d, dict)
                )[:300]
            albums = pdp.get("media", {}).get("albums", [])
            for album in albums:
                for im in album.get("images", []):
                    src = im.get("imageURL") or im.get("src")
                    if src:
                        imgs.append(src)
        except Exception:
            pass

    # Fallback regex for myntassets CDN URLs in embedded JSON
    if not imgs:
        for match in re.finditer(
            r'https?:\\?/\\?/assets\.myntassets\.com[^"\'\s<>]+\.(?:jpg|jpeg|png|webp)',
            html,
            re.I,
        ):
            imgs.append(match.group(0))
    return title, desc, imgs


def _extract_flipkart_images(soup: BeautifulSoup, html: str) -> list[str]:
    imgs: list[str] = []
    for match in re.finditer(
        r'https?://rukminim[0-9]*\.flixcart\.com/image/[^"\'\s<>\\]+\.(?:jpg|jpeg|png|webp)',
        html,
        re.I,
    ):
        imgs.append(match.group(0))
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        if "rukminim" in src or "flixcart.com/image/" in src:
            imgs.append(src)
    return imgs


def _extract_generic_gallery_images(soup: BeautifulSoup, html: str, resolved: str) -> list[str]:
    imgs: list[str] = []
    for prop in [("property", "og:image"), ("property", "og:image:secure_url"), ("name", "twitter:image")]:
        for tag in soup.find_all("meta", attrs={prop[0]: prop[1]}):
            if tag.get("content"):
                imgs.append(tag["content"])

    # Scan common fashion CDNs in DOM and JSON blobs
    cdn_patterns = [
        r'https?://assets\.ajio\.com/medias/[^"\'\s<>\\]+\.(?:jpg|jpeg|png|webp)',
        r'https?://lp2\.hm\.com/hmgoepprod[^"\'\s<>\\]+',
        r'https?://static\.zara\.net/photos/[^"\'\s<>\\]+\.(?:jpg|jpeg|png|webp)',
        r'https?://images\.meesho\.com/images/products/[^"\'\s<>\\]+\.(?:jpg|jpeg|png|webp)',
    ]
    for pat in cdn_patterns:
        for m in re.finditer(pat, html, re.I):
            imgs.append(m.group(0))

    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or img.get("data-lazy-src") or ""
        if any(
            cdn in src
            for cdn in [
                "rukminim", "media-amazon", "assets.myntassets",
                "assets.ajio", "hm.com", "zara.net", "meesho.com",
                "shopify.com/s/files", "cdn.shopify.com",
            ]
        ):
            imgs.append(src)
    return imgs


async def fetch_image_bytes(image_url: str, referer: Optional[str] = None) -> tuple[Optional[bytes], Optional[str]]:
    headers = dict(DEFAULT_HEADERS)
    headers["Accept"] = "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"
    if referer:
        headers["Referer"] = referer
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=18.0) as client:
            resp = await client.get(image_url, headers=headers)
            if resp.status_code == 200 and resp.content:
                ctype = resp.headers.get("content-type", "").lower()
                if "image" in ctype or len(resp.content) > 1500:
                    return resp.content, ctype or "image/jpeg"
    except Exception:
        pass
    return None, None


async def extract_product_from_url(raw_url: str) -> ExtractedProduct:
    url = raw_url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    store = _detect_store(url)

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=18.0) as client:
            resp = await client.get(url, headers=DEFAULT_HEADERS)
    except Exception as exc:
        return ExtractedProduct(
            url=raw_url,
            resolved_url=url,
            source_store=store,
            title="",
            description="",
            image_url=None,
            image_urls=[],
            price=None,
            blocked_reason=f"Could not reach URL ({exc.__class__.__name__}). Upload the cloth image directly below.",
        )

    resolved = str(resp.url)
    store = _detect_store(resolved)
    ctype = (resp.headers.get("content-type") or "").lower()

    if ctype.startswith("image/"):
        path_name = urlparse(resolved).path.split("/")[-1]
        clean_title = re.sub(r"[-_]+", " ", re.sub(r"\.[a-z0-9]+$", "", path_name, flags=re.I))
        return ExtractedProduct(
            url=raw_url,
            resolved_url=resolved,
            source_store=store,
            title=clean_title or "Garment Image",
            description="",
            image_url=resolved,
            image_urls=[resolved],
            price=None,
        )

    html = resp.text or ""
    lower_html = html.lower()
    soup = BeautifulSoup(html, "html.parser")

    if resp.status_code in (403, 429, 503) or any(marker in lower_html for marker in BOT_MARKERS):
        og_imgs = [t.get("content") for t in soup.find_all("meta", property="og:image") if t.get("content")]
        og_title = soup.find("meta", property="og:title")
        deduped = _dedupe_urls(og_imgs, resolved, store, limit=8)
        if deduped:
            return ExtractedProduct(
                url=raw_url,
                resolved_url=resolved,
                source_store=store,
                title=(og_title.get("content") if og_title else "") or "",
                description="",
                image_url=deduped[0],
                image_urls=deduped,
                price=None,
            )
        return ExtractedProduct(
            url=raw_url,
            resolved_url=resolved,
            source_store=store,
            title="",
            description="",
            image_url=None,
            image_urls=[],
            price=None,
            blocked_reason=(
                f"{store} requested a human verification / anti-bot check (HTTP {resp.status_code}). "
                "Please upload or paste a screenshot/photo of the cloth below!"
            ),
        )

    ld = _extract_json_ld(soup)

    title = ""
    if isinstance(ld.get("name"), str):
        title = ld["name"]
    if not title:
        pt = soup.find(id="productTitle") or soup.find("h1")
        if pt:
            title = pt.get_text(" ", strip=True)
    if not title:
        og_t = soup.find("meta", property="og:title") or soup.find("meta", attrs={"name": "title"})
        if og_t and og_t.get("content"):
            title = og_t["content"]
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True)

    description = ""
    if isinstance(ld.get("description"), str):
        description = ld["description"]
    if not description:
        og_d = soup.find("meta", property="og:description") or soup.find("meta", attrs={"name": "description"})
        if og_d and og_d.get("content"):
            description = og_d["content"]

    price = None
    offers = ld.get("offers")
    if isinstance(offers, list) and offers:
        offers = offers[0]
    if isinstance(offers, dict) and offers.get("price"):
        curr = offers.get("priceCurrency", "")
        price = f"{curr} {offers['price']}".strip()

    raw_images: list[str] = []

    if "amazon" in resolved.lower():
        raw_images.extend(_extract_amazon_images(soup, html))
    elif "myntra" in resolved.lower():
        m_title, m_desc, m_imgs = _extract_myntra_data(html)
        if m_title and (not title or "myntra" in title.lower()):
            title = m_title
        if m_desc and not description:
            description = m_desc
        raw_images.extend(m_imgs)
    elif "flipkart" in resolved.lower():
        raw_images.extend(_extract_flipkart_images(soup, html))

    # JSON-LD images (can be str, list of str, or list of ImageObject)
    ld_img = ld.get("image")
    if isinstance(ld_img, str):
        raw_images.append(ld_img)
    elif isinstance(ld_img, list):
        for item in ld_img:
            if isinstance(item, str):
                raw_images.append(item)
            elif isinstance(item, dict):
                u = item.get("url") or item.get("contentUrl")
                if u:
                    raw_images.append(u)

    raw_images.extend(_extract_generic_gallery_images(soup, html, resolved))

    gallery = _dedupe_urls(raw_images, resolved, store, limit=10)
    title = re.sub(
        r"\s*[-|:]\s*(Buy|Amazon\.in|Amazon\.com|Flipkart\.com|Myntra|AJIO).*$",
        "",
        title or "",
        flags=re.I,
    ).strip()

    blocked_reason = None
    if not gallery:
        blocked_reason = (
            f"Could not auto-locate garment images on {store} (the store may render images via JavaScript). "
            "Upload or paste the garment screenshot below to continue."
        )

    return ExtractedProduct(
        url=raw_url,
        resolved_url=resolved,
        source_store=store,
        title=title,
        description=description[:300],
        image_url=gallery[0] if gallery else None,
        image_urls=gallery,
        price=price,
        blocked_reason=blocked_reason,
    )

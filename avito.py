import re
from datetime import datetime, timezone
from dataclasses import dataclass, field, replace
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, Tag


AVITO_HOSTS = {"avito.ru", "www.avito.ru", "m.avito.ru"}
ITEM = '[data-marker="item"]'
DESCRIPTION = '[data-marker="item-description/text"], [data-marker="item-view/item-description"], [itemprop="description"]'
EMPTY = '[data-marker="catalog-serp/empty"], [data-marker="catalog-empty"]'
DETAIL = f'[data-marker="item-view/title-info"], [data-marker="item-view/item-params"], {DESCRIPTION}'
BLOCKED = (
    "доступ ограничен", "доступ временно ограничен", "слишком много запросов",
    "подтвердите, что вы не робот", "проверяем, что вы не робот", "access denied",
    "подозрительная активность", "проверка безопасности", "доступ с вашего ip",
)
ID_SUFFIX = re.compile(r"_(\d+)/?$")
YEAR = re.compile(r"(?:^|[,·])\s*((?:19|20)\d{2})(?:\s*г\.?)?(?:\s*[,·]|\s*$)")
MILEAGE = re.compile(r"([0-9][0-9\s]*)\s*км\b", re.IGNORECASE)
RUBLES = re.compile(r"([0-9][0-9\s]*)\s*(?:₽|руб\b)", re.IGNORECASE)
CAR_FIELDS = {
    "марка": "brand",
    "модель": "model",
    "поколение": "generation",
    "тип двигателя": "fuel",
    "объём двигателя": "engine_volume",
    "объем двигателя": "engine_volume",
    "мощность": "power",
    "коробка передач": "transmission",
    "привод": "drive",
    "тип кузова": "body",
    "цвет": "color",
    "количество владельцев": "owners",
    "владельцев по птс": "owners",
    "состояние": "condition",
    "модификация": "modification",
    "комплектация": "trim",
    "руль": "steering_wheel",
    "vin или номер кузова": "vin",
    "vin": "vin",
    "птс": "vehicle_passport",
    "обмен": "exchange",
    "растаможен": "customs",
}


class ParseError(Exception):
    pass


class AccessBlocked(ParseError):
    pass


class ArchivedListing(ParseError):
    """The detail page explicitly reports that the listing is closed."""


class UnrecognizedCard(ParseError):
    """The response does not identify the requested listing."""


@dataclass
class Listing:
    id: str
    url: str
    title: str
    price_rub: int | None = None
    year: int | None = None
    mileage_km: int | None = None
    location: str | None = None
    description: str | None = None
    characteristics: dict[str, str] = field(default_factory=dict)
    photo_urls: list[str] = field(default_factory=list)
    parameters: dict[str, str] = field(default_factory=dict)
    equipment: dict[str, list[str]] = field(default_factory=dict)
    seller: dict[str, str] = field(default_factory=dict)
    published_at: str | None = None
    views: int | None = None
    latitude: float | None = None
    longitude: float | None = None
    specification_url: str | None = None
    detail_fetched_at: str | None = None
    observed_at: str | None = None
    source: str = "search"


def is_avito(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and parts.hostname in AVITO_HOSTS
            and parts.username is None
            and parts.port in (None, 443)
        )
    except ValueError:
        return False


def absolute_url(base: str, href: str) -> str:
    try:
        return urljoin(base, href)
    except ValueError:
        return ""


def value(node: Tag | None) -> str:
    return (node.get("content") or node.get_text(" ", strip=True)).strip() if node else ""


def number(raw: str) -> int | None:
    compact = "".join(raw.split())
    return int(compact) if re.fullmatch(r"[0-9]{1,15}", compact) else None


def matched_number(pattern: re.Pattern, raw: str) -> int | None:
    match = pattern.search(raw)
    return number(match[1]) if match else None


def read_price(node: Tag) -> int | None:
    price = node.select_one('[itemprop="price"][content]')
    amount = number(value(price))
    if amount is not None:
        return amount
    amount = number(value(node.select_one('meta[property="product:price:amount"]')))
    if amount is not None:
        return amount
    price = node.select_one('[data-marker="item-price"], [data-marker="item-view/item-price"]')
    return matched_number(RUBLES, value(price))


def checked_page(html: str) -> BeautifulSoup:
    soup = BeautifulSoup(html, "html.parser")
    heading = " ".join(value(node).casefold() for node in soup.select("title, h1, h2"))
    if any(phrase in heading for phrase in BLOCKED) or soup.select_one(
        '[data-marker="captcha"], form[action*="captcha"]'
    ):
        raise AccessBlocked("Авито показал страницу ограничения доступа или CAPTCHA.")
    return soup


def parse_search(html: str, url: str) -> tuple[list[Listing], str | None]:
    soup = checked_page(html)
    listings = {}
    for card in soup.select(ITEM):
        # A selector list follows DOM order, not selector priority. Gallery
        # links can also have itemprop="url" and appear before the title.
        link = card.select_one('a[data-marker="item-title"][href]')
        if link is None:
            link = next((candidate for candidate in card.select('a[itemprop="url"][href]')
                         if candidate.select_one('[itemprop="name"], h2, h3')), None)
        if link is None:
            link = card.select_one('a[itemprop="url"][href]')
        if link is None:
            continue
        target = absolute_url(url, link["href"])
        if not is_avito(target):
            continue
        parts = urlsplit(target)
        suffix = ID_SUFFIX.search(parts.path)
        item_id = str(card.get("data-item-id", ""))
        if not item_id.isascii() or not item_id.isdigit():
            item_id = suffix[1] if suffix else ""
        title = (value(link.select_one('[itemprop="name"], h2, h3'))
                 or value(card.select_one('[itemprop="name"], h2, h3'))
                 or link.get("title", "").strip() or value(link))
        if re.fullmatch(r"(?:ещ[её]\s+)?\+?\s*\d+\s+фото", title, re.IGNORECASE):
            title = ""
        if not item_id or not title or "/avtomobili/" not in parts.path.casefold():
            continue
        snippets = " ".join(value(node) for node in card.select(
            '[data-marker="item-specific-params"], [data-marker="item-params"]'
        ))
        location = value(card.select_one('[data-marker="item-address"], [data-marker="item-location"]'))
        listings.setdefault(item_id, Listing(
            id=item_id,
            url=urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")),
            title=title,
            price_rub=read_price(card),
            year=matched_number(YEAR, title) or matched_number(YEAR, snippets),
            mileage_km=matched_number(MILEAGE, f"{title} · {snippets}"),
            location=location or None,
        ))
    if not listings and not soup.select_one(EMPTY):
        raise ParseError("Карточки автомобилей не найдены. Проверьте ссылку, категорию и разметку выдачи.")

    next_link = soup.select_one(
        'a[data-marker="pagination-button/nextPage"][href], '
        'a[data-marker="pagination-button/next"][href], a[rel~="next"][href]'
    )
    next_url = absolute_url(url, next_link["href"]) if next_link else None
    return list(listings.values()), next_url if next_url and is_avito(next_url) else None


def read_parameters(soup):
    parameters = {}
    for row in soup.select(
        '[data-marker="item-view/item-params"] li, '
        '[data-marker="item-view/item-params-item"], '
        '[data-marker="item-view/item-params"] dt'
    ):
        if row.name == "dt":
            label = value(row).rstrip(": ")
            raw = value(row.find_next_sibling("dd"))
        else:
            label, separator, raw = value(row).partition(":")
            if not separator:
                continue
        label = " ".join(label.split()).rstrip(":")
        raw = " ".join(raw.split())
        if label and raw:
            if label in parameters and raw != parameters[label]:
                parameters[label] += f"; {raw}"
            else:
                parameters[label] = raw
    return parameters


def read_equipment(soup):
    equipment = {}
    for group in soup.select('[data-marker="item-view/item-advanced-params-group"]'):
        title = value(group.select_one('[data-marker="item-view/item-advanced-params-group-title"]'))
        if not title:
            continue
        items = equipment.setdefault(title, [])
        for row in group.select('[data-marker="item-view/item-advanced-params-group-list"] li'):
            text = value(row)
            if text and text not in items:
                items.append(text)
        if not items:
            equipment.pop(title, None)
    return equipment


def read_seller(soup, url):
    block = soup.select_one('[data-marker="item-view/seller-info"]')
    if block is None:
        return {}
    seller = {}
    selectors = {
        "name": '[data-marker="seller-info/name"]',
        "type": '[data-marker="seller-info/label"]',
        "rating": '[itemprop="ratingValue"]',
        "reviews": '[data-marker="rating-caption/rating"], [itemprop="reviewCount"]',
    }
    for key, selector in selectors.items():
        text = value(block.select_one(selector))
        if text:
            seller[key] = text
    contact = block.select_one('[data-marker="seller-info/contact-person"]')
    if contact:
        text = value(contact).removeprefix("Контактное лицо").strip()
        if text:
            seller["contact_person"] = text
    link = block.select_one('a[data-marker="seller-link/link"][href], [data-marker="seller-info/name"] a[href]')
    if link:
        target = absolute_url(url, link["href"])
        if is_avito(target):
            parts = urlsplit(target)
            seller["url"] = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return seller


def read_location(soup):
    address = value(soup.select_one('[data-marker="item-view/item-address"], [itemprop="address"]'))
    if address:
        return address
    # Current Avito address markup has no stable data-marker. Its section heading
    # and the first span after it provide an alternative to hashed CSS classes.
    for heading in soup.select("h2, h3"):
        if value(heading).casefold() == "расположение":
            section = heading.find_next_sibling()
            if section:
                return value(section.select_one("span"))
    return ""


def coordinate(soup, attribute, maximum):
    node = soup.select_one(f"[{attribute}]")
    if node:
        try:
            result = float(node[attribute])
            return result if -maximum <= result <= maximum else None
        except (ValueError, TypeError):
            pass
    return None


def parse_detail(html: str, listing: Listing) -> Listing:
    soup = checked_page(html)
    # Recommendations can contain prices even when the main listing is gone.
    for recommendation in soup.select('[data-marker="item"][data-item-id]'):
        if recommendation.get("data-item-id") == listing.id:
            continue
        recommendation.decompose()
    for node in soup.select('title, h1, h2, [data-marker="item-view/status"], '
                            '[data-marker="item-view/item-status"], [data-marker="item-view/closed-warning"], '
                            '[data-marker="item-view/closed-block"], [data-marker="item-view/archive"]'):
        if re.search(r"\bобъявление (?:снято|закрыто|в архиве|удалено|неактивно|больше не активно)\b",
                     " ".join(value(node).split()), re.IGNORECASE):
            raise ArchivedListing("Объявление снято с публикации.")
    if not soup.select_one(DETAIL) and not soup.select_one('[itemprop="price"]'):
        raise UnrecognizedCard("Разметка карточки объявления не распознана.")

    parameters = read_parameters(soup)
    characteristics = dict(listing.characteristics)
    year = listing.year
    mileage = listing.mileage_km
    for label, raw in parameters.items():
        label = label.casefold()
        if label in CAR_FIELDS:
            characteristics[CAR_FIELDS[label]] = raw
        elif label in {"год выпуска", "год"}:
            year = matched_number(YEAR, raw) or year
        elif label == "пробег":
            parsed = number(raw)
            if parsed is None:
                parsed = matched_number(MILEAGE, raw)
            if parsed is not None:
                mileage = parsed

    photos = []
    for image in soup.select(
        'meta[property="og:image"], [data-marker^="image-frame"] img, '
        '[data-marker^="item-view/gallery"] img, [data-marker="item-view/main-gallery"] img, '
        '[data-marker^="gallery-frame"] img'
    ):
        href = image.get("data-src") or image.get("src") or image.get("content")
        if href:
            target = absolute_url(listing.url, href)
            if target.startswith(("https://", "http://")) and target not in photos:
                photos.append(target)
    price = read_price(soup)
    description_node = soup.select_one(DESCRIPTION)
    description = ((description_node.get("content") or description_node.get_text("\n", strip=True)).strip()
                   if description_node else "")
    publication = soup.select_one('meta[itemprop="datePublished"], time[datetime], [data-marker="item-view/item-date"]')
    published_at = (publication.get("datetime") or value(publication)).strip(" ·\n\r\t") if publication else None
    views_node = soup.select_one(
        '[data-marker="item-view/total-views"], [data-marker="item-view/views"], '
        '[data-marker="item-view/item-views"], [data-marker="item-view/view-count"]'
    )
    views = matched_number(re.compile(r"([0-9][0-9\s]*)"), value(views_node))
    specs = soup.select_one('a[data-marker="item-specification-button"][href]')
    specification_url = absolute_url(listing.url, specs["href"]) if specs else None
    if specification_url and not is_avito(specification_url):
        specification_url = None
    if specification_url:
        parts = urlsplit(specification_url)
        specification_url = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return replace(
        listing,
        title=value(soup.select_one('meta[property="og:title"]')) or value(soup.select_one("h1")) or listing.title,
        price_rub=price if price is not None else listing.price_rub,
        year=year,
        mileage_km=mileage,
        location=read_location(soup) or listing.location,
        description=description or listing.description,
        characteristics=characteristics,
        photo_urls=photos or listing.photo_urls,
        parameters=parameters or listing.parameters,
        equipment=read_equipment(soup) or listing.equipment,
        seller=read_seller(soup, listing.url) or listing.seller,
        published_at=published_at or listing.published_at,
        views=views if views is not None else listing.views,
        latitude=coordinate(soup, "data-map-lat", 90),
        longitude=coordinate(soup, "data-map-lon", 180),
        specification_url=specification_url or listing.specification_url,
        detail_fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )

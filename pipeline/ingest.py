"""Import price observations and their original tender evidence from DNCP.

Run from the repository root: python3 pipeline/ingest.py --cache /tmp/precios-dncp-cache
"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
import time
import unicodedata
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen


BASE = "https://www.contrataciones.gov.py"
API = f"{BASE}/datos/api/v3/doc"
FAMILIES = {
    "14111507-002": "papel",
    "50202310-9997": "agua",
    "50202310-9990": "agua",
    "44103103-001": "toner",
    "15101505-001": "diesel",
}
LAST_HISTORICAL_YEAR = 2025
PLIEGO_PATTERN = re.compile(r"(/documentos/download/pliego/[^/]+)/(\d+)(?:/json)?$")
OCID_PATTERN = re.compile(r"^ocds-03ad3f-(\d+)(?:-\d+)?$")


class Fetcher:
    def __init__(self, cache, rate, offline=False, cached_api=False):
        self.cache = cache
        self.offline = offline
        self.cached_api = cached_api
        self.delay = {"api": 60 / rate, "documents": 0.5}
        self.next_request = {"api": 0.0, "documents": 0.0}
        self.lock = Lock()
        if cache:
            cache.mkdir(parents=True, exist_ok=True)

    def get(self, url, *, html=False):
        if not official_url(url):
            raise ValueError("Source is outside the DNCP portal")
        extension = ".html" if html else ".json"
        filename = self.cache / (sha256(url.encode()).hexdigest() + extension) if self.cache else None
        if filename and filename.exists():
            raw = filename.read_bytes()
            return raw.decode("utf-8") if html else json.loads(raw)
        bucket = "api" if urlparse(url).path.startswith("/datos/api/") else "documents"
        if self.offline or (self.cached_api and bucket == "api"):
            raise OSError("Source is absent from the offline cache")
        for attempt in range(3):
            with self.lock:
                start_at = max(time.monotonic(), self.next_request[bucket])
                self.next_request[bucket] = start_at + self.delay[bucket]
            time.sleep(max(0, start_at - time.monotonic()))
            try:
                accept = "text/html" if html else "application/json"
                request = Request(url, headers={"User-Agent": "precios-py research import/1.0", "Accept": accept})
                with urlopen(request, timeout=10) as response:
                    if not official_url(response.url):
                        raise ValueError("Source redirected outside the DNCP portal")
                    raw = response.read(5_000_001)
                if len(raw) > 5_000_000:
                    raise ValueError("Response exceeded the size limit")
                data = raw.decode("utf-8") if html else json.loads(raw)
                if filename:
                    with NamedTemporaryFile(dir=filename.parent, delete=False) as output:
                        output.write(raw)
                        temporary = Path(output.name)
                    temporary.replace(filename)
                return data
            except HTTPError as error:
                if error.code not in (429, 502, 503, 504) or attempt == 2:
                    raise
                retry = error.headers.get("Retry-After", "")
                pause = int(retry) if retry.isdigit() else 2 ** (attempt + 1)
                with self.lock:
                    self.next_request[bucket] = max(self.next_request[bucket], time.monotonic() + pause)
            except TimeoutError:
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.table_depth = 0
        self.tables = []
        self.rows = None
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.table_depth += 1
            if self.table_depth == 1:
                self.rows = []
        if self.table_depth != 1:
            return
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
        elif tag in ("br", "p", "li") and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if self.table_depth == 1:
            if tag in ("td", "th") and self.cell is not None:
                self.row.append(clean("".join(self.cell)))
                self.cell = None
            elif tag == "tr" and self.row is not None:
                self.rows.append(self.row)
                self.row = None
            elif tag == "table":
                self.tables.append(self.rows)
        if tag == "table":
            self.table_depth = max(0, self.table_depth - 1)

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def official_url(url):
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.netloc == urlparse(BASE).netloc


def clean(value):
    return " ".join(unicodedata.normalize("NFC", value).split()) if isinstance(value, str) else ""


def norm(value):
    return "".join(c for c in unicodedata.normalize("NFKD", clean(value).casefold()) if c.isalnum())


def timestamp(value):
    try:
        result = datetime.fromisoformat(value)
        return result if result.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def positive(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value if math.isfinite(value) and value > 0 else None
    text = clean(value)
    if re.fullmatch(r"\d+(?:,\d{1,2})?", text):
        return float(text.replace(",", ".")) if "," in text else int(text)
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text):
        return int(text.replace(".", ""))
    return None


def number(value):
    match = re.match(r"^\s*(\d+)\s*[.:]?\s*$", clean(value))
    return int(match[1]) if match else None


def unit_id(value):
    return {
        "unidad": "UNI", "unidades": "UNI", "uni": "UNI",
        "litro": "LT", "litros": "LT", "lt": "LT", "lts": "LT",
        "resma": "RESMA", "resmas": "RESMA", "caja": "CAJA", "cajas": "CAJA",
        "paquete": "PAQUETE", "paquetes": "PAQUETE", "bidon": "BIDON",
        "botella": "BOTELLA",
    }.get(norm(value), "")


def pbc_matches(document, url, ocid):
    if str(document.get("pliego_version")) != "1":
        return False
    slug = document.get("convocatoria_slug")
    source = PLIEGO_PATTERN.fullmatch(urlparse(url).path)
    if not isinstance(slug, str) or not source:
        return False
    link_slug = source[1].rsplit("/", 1)[-1]
    if link_slug == slug:
        return True
    # Legacy linked notices can have a later title and reissue suffix than the document slug.
    # They both carry the same numeric procurement reference and the link is record-scoped.
    process = OCID_PATTERN.fullmatch(ocid)
    return bool(process and link_slug.startswith(process[1] + "-") and slug.startswith(process[1] + "-"))


def attributes(item):
    return {norm(a.get("name")): clean(a.get("value")) for a in item.get("attributes", [])}


def column_role(cell):
    key = norm(cell)
    if key in ("n", "no", "nro", "nitem", "noitem", "nroitem", "item", "ndeitem", "nodeitem",
               "nrodeitem", "nrodelitem", "ndearticulo", "nodearticulo", "nroarticulo", "numero"):
        return "order"
    if "codigo" in key and ("catalogo" in key or key == "codigo"):
        return "code"
    if "especificacion" in key or key in ("caracteristicas", "detalletecnico"):
        return "specs"
    if key.startswith(("descripcion", "producto", "bienoservicio")) or key in (
        "articulo", "nombredelbien", "nombredelosbienes", "nombredelosbienesoservicios",
    ):
        return "description"
    if key.startswith(("uom", "unidad", "medida")):
        return "unit"
    if key in ("cant", "cantidad", "cantidadsolicitada", "cantidadmaxima"):
        return "quantity"
    if key.startswith("presentacion"):
        return "presentation"
    if "precio" in key and ("referencial" in key or "estimado" in key) and "total" not in key:
        return "reference"
    return None


def pbc_rows(document):
    rows = []
    for name, clause in document.get("datos", {}).items():
        if not re.match(r"^(?:especificaciones-tecnicas|detalle-de-los-(?:bienes|productos)|plan-de-entrega|lista-de-precios)", name):
            continue
        html = clause.get("valor") if isinstance(clause, dict) else None
        if not isinstance(html, str) or "<table" not in html.lower():
            continue
        parser = TableParser()
        parser.feed(html)
        for table in parser.tables:
            columns = None
            lot = None
            for cells in table:
                heading = " ".join(cell for cell in cells if cell)
                lot_match = re.match(r"^lote\s*(?:n(?:[º°o.]|ro\.?)\s*)?(\d+)\b", heading, re.I)
                if lot_match:
                    lot = int(lot_match[1])
                    continue
                labels = {role: index for index, cell in enumerate(cells) if (role := column_role(cell))}
                if "order" in labels and ("description" in labels or "specs" in labels):
                    columns = labels
                    continue
                if columns is None:
                    continue
                values = {role: cells[index] for role, index in columns.items() if index < len(cells)}
                if number(values.get("order")) is None or not (values.get("description") or values.get("specs")):
                    continue
                values["order"] = number(values["order"])
                values["lot"] = lot
                values["clause"] = name
                rows.append(values)
    return rows


def scoped_description(code, text):
    flat = clean(text).casefold()
    ascii_text = "".join(c for c in unicodedata.normalize("NFKD", flat) if not unicodedata.combining(c))
    if code == "14111507-002":
        return bool(re.search(r"\ba\s*4\b", ascii_text) and re.search(r"\b(?:papel|hojas?|resmas?)\b", ascii_text))
    if code not in ("50202310-9990", "50202310-9997"):
        return False
    if not re.search(r"\bagua\b", ascii_text) or re.search(r"\bcon\s+gas\b", ascii_text):
        return False
    twenty_litres = bool(re.search(r"\b20\s*(?:\(veinte\)\s*)?(?:lts?\b|l\b|litros?\b)", ascii_text))
    half_litre = bool(re.search(r"\b500\s*(?:ml\b|cc\b|mililitros?\b)", ascii_text))
    return twenty_litres and not half_litre if code == "50202310-9990" else half_litre and not twenty_litres


def select_rows(rows, item, lot):
    code = item.get("classification", {}).get("id")
    desc = norm(item.get("description"))
    order = number(attributes(item).get("orden"))
    compatible = [
        row for row in rows if (not row.get("code") or norm(row["code"]) == norm(code))
        and (row["lot"] is None or row["lot"] == lot)
        and (order is None or row["order"] == order)
    ]
    exact = [row for row in compatible if desc and desc in (norm(row.get("description")), norm(row.get("specs")))]
    if exact or order is None:
        return exact, False
    corroborated = [
        row for row in compatible
        if row.get("code") or scoped_description(code, " ".join(row.get(k, "") for k in ("description", "specs", "presentation")))
    ]
    return corroborated, True


def document_url(tender, maximum):
    choices = []
    for doc in tender.get("documents", []):
        url = doc.get("url", "")
        version = PLIEGO_PATTERN.fullmatch(urlparse(url).path)
        date = timestamp(doc.get("datePublished"))
        if official_url(url) and version and int(version[2]) == 1 and date and date <= maximum:
            choices.append((date, f"{BASE}{version[1]}/1/json"))
    return min(choices) if choices else (None, None)


def legacy_opening_document(tender, ocid, published, maximum, fetch):
    process = OCID_PATTERN.fullmatch(ocid)
    if not process:
        return None, None, None
    for doc in tender.get("documents", []):
        linked = doc.get("url", "")
        version = PLIEGO_PATTERN.fullmatch(urlparse(linked).path)
        if not official_url(linked) or not version or int(version[2]) < 2:
            continue
        slug = version[1].rsplit("/", 1)[-1]
        if not slug.startswith(process[1] + "-"):
            continue
        history = f"{BASE}/licitaciones/convocatoria/{slug}/historial-publicaciones.html"
        parser = TableParser()
        try:
            parser.feed(fetch(history, html=True))
        except (ValueError, OSError):
            continue
        dates = []
        for table in parser.tables:
            for cells in table:
                if len(cells) < 2 or norm(cells[0]) != "llamadopublicado":
                    continue
                try:
                    date = datetime.strptime(cells[1], "%d-%m-%Y - %H:%M:%S").replace(tzinfo=published.tzinfo)
                except ValueError:
                    continue
                dates.append(date)
        if len(set(dates)) < 2:
            continue
        first = min(dates)
        if abs(first - published) <= timedelta(seconds=15) and first <= maximum:
            return max(first, published), f"{BASE}{version[1]}/1/json", history
    return None, None, None


def lot_number(tender, item):
    for lot in tender.get("lots", []):
        if lot.get("id") == item.get("relatedLot"):
            match = re.match(r"^(\d+)\s*[-.]\s*", clean(lot.get("title")))
            if match:
                return int(match[1])
    return None


def opening_item(tender, item, rows):
    matched, semantic_match = select_rows(rows, item, lot_number(tender, item))
    if not matched:
        return None
    same_identity = [
        candidate for candidate in tender.get("items", [])
        if (semantic_match or norm(candidate.get("description")) == norm(item.get("description")))
        and attributes(candidate).get("orden") == attributes(item).get("orden")
        and candidate.get("classification", {}).get("id") == item.get("classification", {}).get("id")
    ]
    if len(same_identity) != 1 and any(row["lot"] is None for row in matched):
        matched = [row for row in matched if row["lot"] is not None]
    if not matched:
        return None
    spec_rows = [row for row in matched if not row["clause"].startswith("plan-de-entrega")]
    desc = next((row["description"] for row in matched if row.get("description")), "")
    details = sorted({row["specs"] for row in spec_rows if row.get("specs")})
    quantities = {q for row in matched if (q := positive(row.get("quantity"))) is not None}
    units = {u for row in matched if (u := unit_id(row.get("unit"))) != ""}
    presentations = {row["presentation"] for row in matched if row.get("presentation")}
    # PBCs for amount-based contracts sometimes use 1 as a line placeholder.
    # Exact volume is unknown unless there is a stronger independent basis.
    quantities.discard(1)
    return {
        "description": desc or (details[0] if len(details) == 1 else ""),
        "specs": " | ".join(details),
        "quantity": next(iter(quantities)) if len(quantities) == 1 else None,
        "unit": next(iter(units)) if len(units) == 1 else "",
        "presentation": next(iter(presentations)) if len(presentations) == 1 else "",
        # A table outside a structured release does not guarantee the reference currency.
        "reference": None,
        "opening_join_basis": "pbc_ordinal_and_specification" if semantic_match else "pbc_ordinal_and_exact_description",
    }


def opening_release(tender, releases, fetch):
    published = timestamp(tender.get("datePublished"))
    if not published:
        return None, None, None
    for release in releases[:2]:
        date = timestamp(release.get("date"))
        if not date or not ("tender" in release.get("tag", [])) or date.date() != published.date():
            continue
        url = release.get("url", "")
        try:
            raw = fetch(url)
        except (ValueError, OSError):
            continue
        for version in raw.get("releases", []):
            before = version.get("tender", {})
            if (
                timestamp(version.get("date")) == date and before.get("id") == tender.get("id")
                and before.get("items") and not version.get("awards")
            ):
                return before, max(published, date), url
    return None, None, None


def from_release(item, award_value):
    unit = item.get("unit", {})
    value = unit.get("value", {})
    attrs = attributes(item)
    return {
        "description": clean(item.get("description")),
        "specs": " | ".join(f"{key}: {value}" for key, value in attrs.items() if key not in ("orden", "presentacion")),
        "quantity": positive(item.get("quantity")),
        "unit": clean(unit.get("id")),
        "presentation": attrs.get("presentacion", ""),
        "reference": positive(value.get("amount")) if value.get("currency") == award_value["currency"] else None,
        "opening_join_basis": "opening_ocds_item_id",
    }


def award_items(release):
    for award in release.get("awards", []):
        if not award.get("id") or award.get("status") != "active":
            continue
        for item in award.get("items", []):
            if item.get("id"):
                yield award, item


def award_fingerprint(award, item):
    unit = item.get("unit", {})
    value = unit.get("value", {})
    return award["id"], award.get("date"), item["id"], item.get("classification", {}).get("id"), unit.get("id"), value.get("currency"), value.get("amount")


def publication_evidence(compiled, releases, fetch):
    evidence = {}
    if len(releases) == 1:
        marker = releases[0]
        date = timestamp(marker.get("date"))
        url = marker.get("url", "")
        # An OCDS record with one release has no earlier versions to merge. Require
        # its compiled identity and date to agree with the indexed source release.
        if (
            date and date.year <= LAST_HISTORICAL_YEAR and "award" in marker.get("tag", [])
            and official_url(url) and urlparse(url).path.startswith("/datos/api/v3/doc/ocds/releases/id/")
            and urlparse(url).path.rsplit("/", 1)[-1] == compiled.get("id")
            and date == timestamp(compiled.get("date"))
        ):
            return {
                award_fingerprint(award, item): (date, url, "dated_single_release_record")
                for award, item in award_items(compiled)
            }
    for marker in releases:
        date = timestamp(marker.get("date"))
        if not date or date.year > LAST_HISTORICAL_YEAR or "award" not in marker.get("tag", []):
            continue
        url = marker.get("url", "")
        try:
            payload = fetch(url)
        except (ValueError, OSError):
            continue
        for release in payload.get("releases", []):
            if release.get("ocid") != compiled.get("ocid") or timestamp(release.get("date")) != date:
                continue
            for award, item in award_items(release):
                evidence.setdefault(award_fingerprint(award, item), (date, url, "verified_ocds_release_upper_bound"))
    return evidence


def import_process(ocid, codes, start, end, fetch):
    source = f"{API}/ocds/record/{quote(ocid, safe='-')}"
    payload = fetch(source)
    record = next((record for record in payload.get("records", []) if record.get("ocid") == ocid), {})
    releases = sorted(
        (release for release in record.get("releases", []) if (date := timestamp(release.get("date"))) and date.year <= end),
        key=lambda release: timestamp(release["date"]),
    )
    compiled = record.get("compiledRelease", {})
    snapshot_date = timestamp(compiled.get("date"))
    if not snapshot_date or snapshot_date.year > end:
        return [], Counter(no_historical_record_snapshot=1)
    tender = compiled.get("tender", {})
    published = timestamp(tender.get("datePublished"))
    items = {item["id"]: item for item in tender.get("items", []) if item.get("id")}
    awards = [
        (award, item) for award, item in award_items(compiled)
        if item.get("classification", {}).get("id") in codes
        and (date := timestamp(award.get("date"))) and start <= date.year <= end
        and item.get("unit", {}).get("value", {}).get("currency") == "PYG"
        and positive(item.get("unit", {}).get("value", {}).get("amount"))
    ]
    drops = Counter()
    if not awards:
        return [], Counter(no_active_matching_awards=1)
    if not published or published.year >= LAST_HISTORICAL_YEAR + 1:
        return [], Counter(no_historical_opening=len(awards))
    earliest_award = min(timestamp(award["date"]) for award, _ in awards)
    pbc_date, pbc_url = document_url(tender, earliest_award)
    opening_witness_url = source if pbc_url else None
    if not pbc_url:
        pbc_date, pbc_url, opening_witness_url = legacy_opening_document(tender, ocid, published, earliest_award, fetch)
    release_tender, release_date, release_url = opening_release(tender, releases, fetch)
    first_items = {item["id"]: item for item in (release_tender or {}).get("items", []) if item.get("id")}
    pbc_tables = []
    if pbc_url:
        try:
            document = fetch(pbc_url)
            if pbc_matches(document, pbc_url, ocid):
                pbc_tables = pbc_rows(document)
        except (ValueError, TypeError, OSError):
            drops["unavailable_pbc"] += 1
    if not pbc_tables and not first_items:
        drops["no_verified_opening_evidence"] += len(awards)
        return [], drops

    known = publication_evidence(compiled, releases, fetch)
    result = []
    for award, item in awards:
        award_date = timestamp(award["date"])
        witnessed = known.get(award_fingerprint(award, item))
        if not witnessed or witnessed[0] < award_date:
            drops["no_historical_award_evidence"] += 1
            continue
        features = None
        code = item["classification"]["id"]
        award_unit = item.get("unit", {}).get("id", "")
        award_value = item["unit"]["value"]
        if item["id"] in first_items and first_items[item["id"]].get("classification", {}).get("id") == code:
            opening_date, opening_url = release_date, release_url
            features = from_release(first_items[item["id"]], award_value)
            if pbc_date is not None and pbc_date <= release_date:
                extra = opening_item(tender, items[item["id"]], pbc_tables) if item["id"] in items else None
                if extra and extra["specs"]:
                    features["specs"] = " | ".join(filter(None, (features["specs"], extra["specs"])))
            feature_basis = "opening_ocds_release"
            witness_url = release_url
        elif item["id"] in items and items[item["id"]].get("classification", {}).get("id") == code:
            features = opening_item(tender, items[item["id"]], pbc_tables)
            opening_date, opening_url = max(published, pbc_date) if pbc_date else None, pbc_url
            feature_basis = "dated_original_pbc"
            witness_url = opening_witness_url
        if not features or not features["description"] or opening_date is None or opening_date >= award_date:
            drops["unmatched_opening_item"] += 1
            continue
        container_units = {"RESMA", "CAJA", "PAQUETE", "BIDON", "BOTELLA"}
        units = {features["unit"], award_unit}
        if all(units) and len(units) > 1 and not ("UNI" in units and units & container_units):
            drops["conflicting_unit"] += 1
            continue
        process_id = OCID_PATTERN.fullmatch(ocid)
        public_award = next((
            d["url"] for d in award.get("documents", []) if official_url(d.get("url", ""))
            and urlparse(d["url"]).path.startswith("/licitaciones/adjudicacion/")
        ), witnessed[1])
        buyer = compiled.get("buyer", {})
        result.append({
            "id": f"{ocid}/{award['id']}/{item['id']}",
            "ocid": ocid,
            "procurement_group": f"dncp-{process_id[1]}" if process_id else ocid,
            "family": FAMILIES[code],
            "item_id": item["id"],
            "award_id": award["id"],
            "tender_id": tender.get("id", ""),
            "buyer": buyer.get("id", ""),
            "buyer_name": buyer.get("name", ""),
            "buyer_source": source,
            "tender_title": clean(release_tender.get("title")) if feature_basis == "opening_ocds_release" else "",
            "tender_date": opening_date.isoformat(),
            "award_date": award_date.date().isoformat(),
            "known_date": witnessed[0].isoformat(),
            "known_date_basis": witnessed[2],
            "known_date_url": witnessed[1],
            **features,
            "opening_quantity": features["quantity"],
            "awarded_quantity": positive(item.get("quantity")),
            "award_unit": award_unit,
            "code": code,
            "currency": award_value["currency"],
            "price": award_value["amount"],
            "tax_basis": "",
            "source_url": public_award,
            "tender_url": opening_url,
            "opening_witness_url": witness_url,
            "specs_source_url": pbc_url if features["specs"] and pbc_url else opening_url,
            "feature_basis": feature_basis,
            "record_url": source,
        })
    return result, drops


def discover(year, code, pages, page_size, fetch):
    matches = set()
    notes = []
    for page in range(1, pages + 1):
        url = f"{API}/search/awarded-items/{code}/amount/{year}?page={page}&items_per_page={page_size}"
        try:
            response = fetch(url)
        except (ValueError, OSError) as error:
            notes.append({"url": url, "error": str(error)})
            continue
        package = response.get("list", [])
        meta = response.get("pagination", {})
        count = 0
        for record in package:
            ocid = record.get("ocid", "")
            if OCID_PATTERN.fullmatch(ocid) and any(
                item.get("classification", {}).get("id") == code
                and (date := timestamp(award.get("date"))) and date.year == year
                for award in record.get("awards", []) for item in award.get("items", [])
            ):
                matches.add(ocid)
                count += 1
        notes.append({
            "url": url, "reported_total_processes": meta.get("total_items"),
            "returned_processes": len(package), "exact_matching_processes": count,
        })
        if not package or meta.get("total_pages", pages) <= page:
            break
    return matches, notes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-year", type=int, default=2022)
    parser.add_argument("--end-year", type=int, default=2025)
    parser.add_argument("--pages", type=int, default=1, help="Maximum API pages per year and product code")
    parser.add_argument("--page-size", type=int, default=5)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--rate", type=float, default=15, help="Maximum anonymous DNCP API requests per minute")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--offline", action="store_true", help="Read cached responses without making network requests")
    parser.add_argument("--cached-api", action="store_true", help="Read cached API responses and fetch missing public documents")
    parser.add_argument("--output", type=Path, default=Path("data/api_openings.jsonl"))
    parser.add_argument("--manifest", type=Path, default=Path("data/api_sources.json"))
    args = parser.parse_args()
    if not 2010 <= args.start_year <= args.end_year <= LAST_HISTORICAL_YEAR:
        parser.error("Historical import years must be between 2010 and 2025")
    if not 1 <= args.page_size <= 50 or args.pages < 1 or args.workers < 1 or not 0 < args.rate <= 15:
        parser.error("Use positive pages/workers, page size 1–50, and API rate at most 15 per minute")
    if (args.offline or args.cached_api) and not args.cache:
        parser.error("--offline and --cached-api require --cache")

    get = Fetcher(args.cache, args.rate, offline=args.offline, cached_api=args.cached_api).get
    targets = defaultdict(set)
    searches = []
    errors = []
    outcomes = Counter()
    rows = {}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = {
            pool.submit(discover, year, code, args.pages, args.page_size, get): code
            for year in range(args.start_year, args.end_year + 1) for code in FAMILIES
        }
        for job in as_completed(jobs):
            ocids, notes = job.result()
            searches.extend(notes)
            for ocid in ocids:
                targets[ocid].add(jobs[job])
        print(f"Found {len(targets)} distinct candidate processes", flush=True)
        history = {
            pool.submit(import_process, ocid, codes, args.start_year, args.end_year, get): ocid
            for ocid, codes in sorted(targets.items())
        }
        for number_done, job in enumerate(as_completed(history), 1):
            try:
                entries, drops = job.result()
                outcomes.update(drops)
                for row in entries:
                    rows[row["id"]] = row
            except (ValueError, TypeError, OSError) as error:
                errors.append({"ocid": history[job], "error": str(error)})
            if number_done % 25 == 0:
                print(f"Visited {number_done}/{len(targets)} processes, retained {len(rows)} lines", flush=True)
    if not rows:
        parser.exit(1, "No historical rows met the publication and identity requirements\n")

    ordered = sorted(rows.values(), key=lambda row: (row["award_date"], row["id"]))
    raw = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in ordered).encode()
    manifest = {
        "publisher": "Dirección Nacional de Contrataciones Públicas, Paraguay",
        "portal": f"{BASE}/datos/data",
        "api_documentation": f"{API}/",
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "candidate_processes": len(targets),
        "observations": len(ordered),
        "source_sha256": sha256(raw).hexdigest(),
        "years": [args.start_year, args.end_year],
        "page_limit_per_code_year": args.pages,
        "page_size": args.page_size,
        "offline_cache_only": args.offline,
        "cached_api_only": args.cached_api,
        "max_api_requests_per_minute": args.rate,
        "codes": FAMILIES,
        "lines_by_family": dict(Counter(row["family"] for row in ordered)),
        "lines_by_award_year": dict(Counter(row["award_date"][:4] for row in ordered)),
        "lines_by_opening_source": dict(Counter(row["feature_basis"] for row in ordered)),
        "drops": dict(outcomes),
        "searches": sorted(searches, key=lambda entry: entry["url"]),
        "process_errors": sorted(errors, key=lambda entry: entry["ocid"]),
        "transformations": [
            "Bounded catalog-filtered DNCP award search seeded the process census. It can return unrelated items and duplicates.",
            "Prices come from matching active PYG awards. Publication is conservatively bounded by the matching dated raw release or the dated sole-source release of an OCDS record.",
            "Opening fields are from an original tender release or the version-one bid specification. Dates are witnessed by the dated version-one link or the matching first public notice in the legacy publication history.",
            "Version-one document joins use exact description or an unambiguous numbered line with matching lot and exact catalog code or identifiable A4 paper/water volume. Current item fields are used to establish line identity.",
            "Buyer ID is a record identity attribute; a raw pre-award buyer identity is not independently verified for the PBC path. Tender text, presentation, quantity, and reference price are independently tied to opening evidence.",
            "Publication of follow-up changes can supersede opening fields. Missing or conflicting quantities, terms, and specifications are not inferred from the award.",
            "Coverage is a bounded convenience sample. The source data can change as the live record feed evolves. Use a cache and the digests to retain a reproducible source snapshot.",
            "No 2026 awards or 2026 releases were used as historical price evidence.",
        ],
    }
    for path, contents in ((args.output, raw), (args.manifest, (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode())):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_bytes(contents)
        temporary.replace(path)
    print(f"Wrote {len(ordered)} lines to {args.output}", flush=True)


if __name__ == "__main__":
    main()

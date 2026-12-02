"""Reconstruct historical openings from DNCP's annual downloads and original PBCs.

Run from the repository root with python3 -m pipeline.bulk_openings.
"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlparse
from zipfile import ZipFile

import requests

from pipeline import ingest
from pipeline.peer_history import BASE, CODES, RELEASE, amount, rows

YEARS = range(2021, 2026)
TENDER = RELEASE + "tender/"
DOC = TENDER + "documents/0/"
ITEM = TENDER + "items/0/"
ATTR = ITEM + "attributes/0/"
LOT = TENDER + "lots/0/"
FAMILIES = tuple(dict.fromkeys(CODES.values()))
ARCHIVE_FILES = ("records.csv", "ten_documents.csv", "ten_items.csv", "ten_ite_attributes.csv", "ten_lots.csv")


def archive_path(year, cache, offline):
    source = f"{BASE}/{year}/ten-masivo.zip"
    path = cache / f"tender-{year}.zip"
    if not path.exists():
        if offline:
            raise FileNotFoundError(path)
        with requests.get(source, stream=True, timeout=(10, 120)) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError(f"Incomplete archive response from {source}")
            with NamedTemporaryFile(dir=cache, delete=False) as output:
                temporary = Path(output.name)
                try:
                    for chunk in response.iter_content(1024 * 1024):
                        output.write(chunk)
                    output.close()
                    with ZipFile(temporary) as archive:
                        for filename in ARCHIVE_FILES:
                            archive.getinfo(filename)
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)
    return path, source


def historical_time(value):
    when = ingest.timestamp(value)
    return when if when and when.year <= YEARS[-1] else None


def read_awards(path):
    awards = defaultdict(list)
    with path.open(encoding="utf-8") as source:
        for line in source:
            record = json.loads(line)
            known, awarded = map(historical_time, (record["known_date"], record["award_date"]))
            if (known and awarded and awarded <= known and record["currency"] == "PYG"
                    and record["code"] in CODES and amount(record["price"])):
                awards[record["ocid"]].append(record)
    return awards


def explicit_first_document(row):
    url = row[DOC + "url"]
    parsed = urlparse(url)
    version = ingest.PLIEGO_PATTERN.fullmatch(parsed.path)
    if (ingest.official_url(url) and version and version[2] == "1"
            and parsed.path.endswith("/1/json") and not parsed.query and not parsed.fragment):
        return historical_time(row[DOC + "datePublished"]), url
    return None, None


def tender_metadata(archive, awards):
    tenders = {}
    for row in rows(archive, "records.csv"):
        ocid, release_id = row["Open Contracting ID"], row[RELEASE + "id"]
        if ocid not in awards or not release_id or row.get(RELEASE + "ocid", ocid) != ocid:
            continue
        published = historical_time(row.get(TENDER + "datePublished"))
        version_date = historical_time(row.get(RELEASE + "date"))
        if not published or not version_date or published > version_date or not row[TENDER + "id"]:
            continue
        tenders[release_id] = {
            "ocid": ocid, "id": row[TENDER + "id"], "release_id": release_id,
            "published": published, "version_date": version_date,
            "title": row[TENDER + "title"], "buyer": row[RELEASE + "buyer/id"], "buyer_name": row[RELEASE + "buyer/name"],
        }
    documents = defaultdict(set)
    for doc in rows(archive, "ten_documents.csv"):
        release_id = doc[RELEASE + "id"]
        info = tenders.get(release_id)
        if not info or doc[TENDER + "id"] != info["id"]:
            continue
        published, url = explicit_first_document(doc)
        if published and published <= info["version_date"]:
            documents[release_id].add((published, url))
    for release_id, links in documents.items():
        # Reject conflicting links or publication timestamps for the first version.
        if len(links) == 1:
            tenders[release_id]["document_date"], tenders[release_id]["document_url"] = next(iter(links))
    return tenders


def candidate_documents(tenders, awards, limit):
    choices = defaultdict(lambda: defaultdict(set))
    for info in tenders:
        url = info.get("document_url")
        if not url:
            continue
        opening = info["opening"]
        if opening.year not in YEARS:
            continue
        for award in awards[info["ocid"]]:
            if award["release_id"] == info["release_id"] and opening < historical_time(award["award_date"]):
                choices[opening.year][award["family"]].add(url)
    selected = set()
    breakdown = {}
    for year, by_family in sorted(choices.items()):
        queues = {
            family: iter(sorted(by_family[family], key=lambda url: hashlib.sha256(url.encode()).digest()))
            for family in FAMILIES
        }
        sample = set()
        while queues and len(sample) < limit:
            for family in list(queues):
                url = next(queues[family], None)
                if url is None:
                    del queues[family]
                else:
                    sample.add(url)
                    if len(sample) >= limit:
                        break
        breakdown[year] = {"eligible": len(set().union(*by_family.values())), "selected": len(sample)}
        selected |= sample
    return selected, breakdown


def fetch_document(fetcher, url, prior_cache):
    try:
        name = hashlib.sha256(url.encode()).hexdigest() + ".json"
        if prior_cache and (prior_cache / name).is_file() and not (fetcher.cache / name).exists():
            atomic_write(fetcher.cache / name, (prior_cache / name).read_bytes())
        document = fetcher.get(url)
        return (document, None) if isinstance(document, dict) else (None, "invalid_document")
    except (OSError, ValueError, TypeError) as error:
        return None, f"{type(error).__name__}: {error}"


def archive_items(archive, tenders):
    items, lots = defaultdict(dict), defaultdict(dict)
    duplicate_items = defaultdict(set)
    for row in rows(archive, "ten_items.csv"):
        release_id = row[RELEASE + "id"]
        info = tenders.get(release_id)
        if not info or row[TENDER + "id"] != info["id"]:
            continue
        item_id = row[ITEM + "id"]
        if not item_id:
            continue
        record = {
            "id": item_id, "description": row[ITEM + "description"],
            "classification": {"id": row[ITEM + "classification/id"]},
            "relatedLot": row.get(ITEM + "relatedLot", ""),
            "attributes": [],
        }
        previous = items[release_id].setdefault(item_id, record)
        if previous != record:
            duplicate_items[release_id].add(item_id)
    for row in rows(archive, "ten_ite_attributes.csv"):
        release_id = row[RELEASE + "id"]
        group = items.get(release_id)
        if not group or row[TENDER + "id"] != tenders[release_id]["id"]:
            continue
        item = group.get(row[ITEM + "id"])
        if item and ingest.norm(row[ATTR + "name"]) == "orden":
            order = ingest.number(row[ATTR + "value"])
            if order is not None:
                item["attributes"].append({"name": "Orden", "value": str(order)})
    for row in rows(archive, "ten_lots.csv"):
        release_id = row[RELEASE + "id"]
        if release_id in items and row[TENDER + "id"] == tenders[release_id]["id"]:
            lot_id, title = row[LOT + "id"], row[LOT + "title"]
            if lot_id and lots[release_id].setdefault(lot_id, title) != title:
                lots[release_id][lot_id] = ""
    result = {}
    for release_id, group in items.items():
        conflicted = duplicate_items[release_id]
        for item in group.values():
            if len({a["value"] for a in item["attributes"]}) > 1:
                conflicted.add(item["id"])
        result[release_id] = {
            "items": list(group.values()),
            "lots": [{"id": lot_id, "title": title} for lot_id, title in lots[release_id].items()],
            "by_id": {item_id: item for item_id, item in group.items() if item_id not in conflicted},
        }
    return result


def reconcile_documents(tenders):
    by_tender = defaultdict(list)
    for info in tenders:
        by_tender[info["ocid"], info["id"]].append(info)
    for versions in by_tender.values():
        markers = {(info["document_url"], info["document_date"]) for info in versions if "document_url" in info}
        publications = {info["published"] for info in versions}
        if len(markers) != 1 or len(publications) != 1:
            for info in versions:
                info.pop("document_url", None)
            continue
        for info in versions:
            if "document_url" in info:
                info["opening"] = max(info["published"], info["document_date"])


def opening_currency(document):
    currency = {ingest.norm(v) for v in clause_values(document, "moneda-de-la-oferta-y-pago") if v}
    foreign = {ingest.norm(v) for v in clause_values(document, "moneda-extranjera") if v}
    if not currency or not currency <= {"guaranies", "enguaraniesparatodoslosoferentes", "pyg"}:
        return ""
    return "PYG" if foreign <= {"", "noaplica", "nocorresponde", "no"} else ""


def clause_values(document, key):
    clause = document["datos"].get(key, {})
    value = clause.get("valor") if isinstance(clause, dict) else None
    if isinstance(value, str):
        return [value]
    return [entry for entry in value if isinstance(entry, str)] if isinstance(value, list) else []


def verified_features(tender, item, table_rows, currency):
    lot = ingest.lot_number(tender, item)
    matched, _ = ingest.select_rows(table_rows, item, lot)
    if not matched:
        return None
    ordinal = {row["order"] for row in matched}
    descriptions = {ingest.norm(row.get("description")) for row in matched if row.get("description")}
    if len(ordinal) != 1 or len(descriptions) > 1:
        return None
    # A matching row without a code is ambiguous if it can also describe another
    # archived item at that ordinal. A repeated description in another lot is safe
    # only when the PBC explicitly identifies the relevant lot.
    peers = [other for other in tender["items"] if other["id"] != item["id"]]
    for other in peers:
        overlap, _ = ingest.select_rows(matched, other, ingest.lot_number(tender, other))
        if overlap:
            blocked = {id(row) for row in overlap}
            matched = [row for row in matched if id(row) not in blocked]
            if not matched:
                return None
    features = ingest.opening_item(tender, item, matched)
    if not features or not features["description"]:
        return None
    if features["quantity"] is not None and features["quantity"] <= 0:
        features["quantity"] = None
    references = {value for row in matched if (value := ingest.positive(row.get("reference"))) and value > 0}
    if currency == "PYG" and len(references) == 1 and features["unit"]:
        features["reference"] = references.pop()
    return features


def make_row(info, tender, award, document, table_rows, doc_hash, archive_url):
    opening = info["opening"]
    award_date = historical_time(award["award_date"])
    if opening.year not in YEARS or not award_date or opening >= award_date:
        return None, "opening_not_before_award"
    if info["version_date"] != historical_time(award["known_date"]):
        return None, "archive_release_date_mismatch"
    item = tender["by_id"].get(award["item_id"])
    if not item:
        return None, "item_id_absent_in_archive"
    description = ingest.norm(item["description"])
    if (item["classification"]["id"] != award["code"] or not description
            or description != ingest.norm(award["description"])):
        return None, "archive_item_identity_mismatch"
    currency = opening_currency(document)
    features = verified_features(tender, item, table_rows, currency)
    if not features:
        return None, "unmatched_opening_item"
    award_unit = award["unit"]
    opening_unit = features["unit"]
    container_units = {"RESMA", "CAJA", "PAQUETE", "BIDON", "BOTELLA"}
    if (opening_unit and award_unit and opening_unit != award_unit
            and not (award_unit == "UNI" and opening_unit in container_units)):
        return None, "conflicting_opening_award_unit"
    process_id = ingest.OCID_PATTERN.fullmatch(award["ocid"])
    url = info["document_url"]
    return {
        "id": f"{award['ocid']}/{award['award_id']}/{award['item_id']}",
        "ocid": award["ocid"],
        "procurement_group": f"dncp-{process_id[1]}" if process_id else award["ocid"],
        "family": award["family"],
        "item_id": award["item_id"],
        "award_id": award["award_id"],
        "tender_id": info["id"],
        "buyer": info["buyer"],
        "buyer_name": info["buyer_name"],
        "buyer_source": archive_url,
        "tender_title": info["title"],
        "tender_date": opening.isoformat(),
        "award_date": award_date.date().isoformat(),
        "award_timestamp": award["award_date"],
        "known_date": award["known_date"],
        "known_date_basis": "published_compiled_award_snapshot",
        "known_date_url": award["source_url"],
        **features,
        "opening_quantity": features["quantity"],
        "awarded_quantity": award["quantity"],
        "award_unit": award_unit,
        "opening_currency": currency,
        "code": award["code"],
        "currency": award["currency"],
        "price": award["price"],
        "tax_basis": "",
        "source_url": award["source_url"],
        "tender_url": url,
        "opening_witness_url": archive_url,
        "specs_source_url": url,
        "feature_basis": "dated_original_pbc",
        "record_url": award["record_url"],
        "tender_archive_url": archive_url,
        "tender_archive_release_id": info["release_id"],
        "document_published": info["document_date"].isoformat(),
        "tender_published": info["published"].isoformat(),
        "document_sha256": doc_hash,
        "peer_history_id": award["id"],
    }, None


def import_archive(archive_path, archive_url, tenders, awards, selected, fetched, drops):
    selected_tenders = {
        info["release_id"]: info for info in tenders
        if info.get("document_url") in selected and info["document_url"] in fetched
    }
    with ZipFile(archive_path) as archive:
        item_groups = archive_items(archive, selected_tenders)
    for release_id, info in selected_tenders.items():
        applicable = [award for award in awards[info["ocid"]] if award["release_id"] == release_id]
        if not applicable:
            continue
        document, digest, table_rows = fetched[info["document_url"]]
        if not ingest.pbc_matches(document, info["document_url"], info["ocid"]):
            drops["document_identity_mismatch"] += len(applicable)
            continue
        if not table_rows:
            drops["no_item_tables_in_original_pbc"] += len(applicable)
            continue
        tender = item_groups.get(release_id)
        if not tender:
            drops["no_archive_items"] += len(applicable)
            continue
        for award in applicable:
            line, rejection = make_row(info, tender, award, document, table_rows, digest, archive_url)
            if line:
                yield line
            else:
                drops[rejection] += 1


def atomic_write(path, raw):
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(raw)
            out.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".cache/bulk"))
    parser.add_argument("--prior-cache", type=Path)
    parser.add_argument("--awards", type=Path, default=Path("data/peer_history.jsonl"))
    parser.add_argument("--output", type=Path, default=Path("data"))
    parser.add_argument("--limit-per-opening-year", type=int, default=125)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if args.limit_per_opening_year < 1:
        parser.error("--limit-per-opening-year must be positive")

    args.cache.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=True)
    csv.field_size_limit(16 * 1024 * 1024)
    awards = read_awards(args.awards)
    archives, all_tenders = {}, []
    for year in YEARS:
        path, url = archive_path(year, args.cache, args.offline)
        with ZipFile(path) as archive:
            tenders = list(tender_metadata(archive, awards).values())
        archives[year] = (path, url, tenders)
        all_tenders.extend(tenders)
    reconcile_documents(all_tenders)
    selected, breakdown = candidate_documents(all_tenders, awards, args.limit_per_opening_year)
    print(f"Selected {len(selected)} document URLs by opening year: {breakdown}", flush=True)
    fetcher = ingest.Fetcher(args.cache / "pbc", 15, offline=args.offline)
    errors, fetched = {}, {}
    urls = sorted(selected)
    with ThreadPoolExecutor(max_workers=10) as pool:
        for index, (url, (document, error)) in enumerate(zip(
            urls, pool.map(lambda url: fetch_document(fetcher, url, args.prior_cache), urls)
        ), 1):
            if error:
                errors[url] = error
            elif isinstance(document.get("datos"), dict):
                filename = fetcher.cache / (hashlib.sha256(url.encode()).hexdigest() + ".json")
                try:
                    fetched[url] = (document, hashlib.sha256(filename.read_bytes()).hexdigest(), ingest.pbc_rows(document))
                except (ValueError, TypeError) as error:
                    errors[url] = str(error)
            else:
                errors[url] = "missing_document_clauses"
            if index % 50 == 0:
                print(f"Read {index}/{len(urls)} PBC documents ({len(errors)} unavailable)", flush=True)

    collected, conflicts, drops, inputs = {}, set(), Counter(), []
    for year, (path, url, tenders) in archives.items():
        before = len(collected)
        for row in import_archive(path, url, tenders, awards, selected, fetched, drops):
            previous = collected.setdefault(row["id"], row)
            archive_fields = {"buyer_source", "opening_witness_url", "tender_archive_url"}
            facts = {key: value for key, value in row.items() if key not in archive_fields}
            if any(previous[key] != value for key, value in facts.items()):
                conflicts.add(row["id"])
        with path.open("rb") as archive_file:
            digest = hashlib.file_digest(archive_file, "sha256").hexdigest()
        inputs.append({"archive_year": year, "url": url, "bytes": path.stat().st_size, "sha256": digest})
        print(f"{year}: {len(collected) - before} new rows", flush=True)
    for row_id in conflicts:
        del collected[row_id]
    if conflicts:
        drops["conflicting_archive_duplicate"] = len(conflicts)
    if not collected:
        parser.exit(1, "No archival awards joined to original tender lines\n")
    ordered = sorted(collected.values(), key=lambda row: (row["tender_date"], row["id"]))
    raw = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n" for row in ordered).encode()
    manifest = {
        "publisher": "Dirección Nacional de Contrataciones Públicas, Paraguay",
        "portal": "https://www.contrataciones.gov.py/datos/data",
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "assembled_at": datetime.now(timezone.utc).isoformat(),
        "observations": len(ordered),
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "awards": {"input": args.awards.name, "sha256": hashlib.sha256(args.awards.read_bytes()).hexdigest()},
        "archives": inputs,
        "sampling_by_opening_year": breakdown,
        "document_limit_per_opening_year": args.limit_per_opening_year,
        "documents_selected": len(selected),
        "documents_read": len(fetched),
        "documents_with_matched_lines": len({row["tender_url"] for row in ordered}),
        "lines_by_family": dict(Counter(row["family"] for row in ordered)),
        "lines_by_opening_year": dict(Counter(row["tender_date"][:4] for row in ordered)),
        "lines_by_award_year": dict(Counter(row["award_date"][:4] for row in ordered)),
        "lines_with_opening_quantity": sum(row["opening_quantity"] is not None for row in ordered),
        "lines_with_opening_unit": sum(bool(row["unit"]) for row in ordered),
        "lines_with_pyg_from_pbc": sum(row["opening_currency"] == "PYG" for row in ordered),
        "drops": dict(drops),
        "document_errors": errors,
        "transformations": [
            "Scope is the four target catalog codes in the historical award archive input. The document sampling limit uses an interleaved family scan ordered by a stable URL hash within opening year.",
            "Tender archives supplied explicit DNCP /1/json PBC links and timestamps. The PBC response had to report version 1 and match the archive-linked tender or legacy process. The later of tender publication and PBC publication had to precede the award.",
            "The award and archived tender share OCID, compiled release ID, item ID, catalog code and normalized description. PBC rows require a compatible ordinal and lot, plus exact normalized description or an explicit ordinal with a corroborating printed code or in-scope specification. Ambiguous rows are omitted.",
            "Only matched original PBC rows supply opening description, specifications, unit, quantity, presentation and any explicit per-unit reference. The PBC offer currency clause supplies opening currency. Missing or conflicting values stay empty. A quantity of one can denote an open-contract placeholder and is omitted.",
            "Title and buyer are identity metadata from the tender archive, with no claim of an independently witnessed opening-day release for those fields. Award price, unit and quantity come from the historical compiled award. Price availability is bounded by that snapshot's compiled release timestamp.",
            "All source events used in feature or award evidence predate 2026. The annual archive label is a publication series and may differ from the year of a tender or award.",
        ],
    }
    atomic_write(args.output / "bulk_openings.jsonl", raw)
    atomic_write(args.output / "bulk_sources.json", (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode())


if __name__ == "__main__":
    main()

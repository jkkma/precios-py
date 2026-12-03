"""Extract previously published award prices, exclusively for backward-looking comparisons."""
import csv
import hashlib
import io
import json
import math
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

import requests

from pipeline.source_links import award_page


CODES = {"14111507-002": "papel", "50202310-9997": "agua", "50202310-9990": "agua", "44103103-001": "toner"}
API = "https://www.contrataciones.gov.py/datos/api/v3/doc/ocds"
BASE = "https://www.contrataciones.gov.py/images/opendata-v3/final/ocds"
RELEASE = "compiledRelease/"
AWARD = RELEASE + "awards/0/"
ITEM = AWARD + "items/0/"
ATTR = ITEM + "attributes/0/"
DOCUMENT = AWARD + "documents/0/"


def rows(archive, filename):
    with archive.open(filename) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as text:
        yield from csv.DictReader(text)


def amount(value):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def include_date(value):
    return value and value[:10] < "2026-01-01"


def history_from(archive):
    calls = {}
    for r in rows(archive, "records.csv"):
        when = r.get(RELEASE + "date")
        if include_date(when):
            calls[r[RELEASE + "id"]] = (r["Open Contracting ID"], when,
                r.get(RELEASE + "buyer/name", ""), r.get(RELEASE + "buyer/id", ""))
    awards = {}
    for a in rows(archive, "awards.csv"):
        key = (a[RELEASE + "id"], a[AWARD + "id"])
        when = a[AWARD + "date"]
        if key[0] in calls and a[AWARD + "status"] == "active" and include_date(when):
            if datetime.fromisoformat(when) <= datetime.fromisoformat(calls[key[0]][1]):
                awards[key] = when
    selected = {}
    for item in rows(archive, "awa_items.csv"):
        code = item[ITEM + "classification/id"]
        if code not in CODES:
            continue
        rid, aid = item[RELEASE + "id"], item[AWARD + "id"]
        iid = item[ITEM + "id"]
        when = awards.get((rid, aid))
        price = amount(item[ITEM + "unit/value/amount"])
        if not when or not iid or not price or item[ITEM + "unit/value/currency"] != "PYG":
            continue
        ocid, known, buyer, buyer_id = calls[rid]
        identity = hashlib.sha256(json.dumps([ocid, aid, iid], ensure_ascii=False).encode()).hexdigest()
        selected[rid, aid, iid] = {
            "id": "award-" + identity, "ocid": ocid, "award_id": aid, "item_id": iid,
            "procurement_group": ocid.rsplit("-", 1)[0] if ocid.count("-") == 3 else ocid,
            "family": CODES[code], "code": code, "description": item[ITEM + "description"],
            "specs": "", "presentation": "", "quantity": amount(item[ITEM + "quantity"]),
            "unit": item[ITEM + "unit/id"] or item.get(ITEM + "unit/name", ""), "currency": "PYG",
            "price": price, "award_date": when, "known_date": known,
            "buyer": buyer, "buyer_id": buyer_id, "release_id": rid,
            "source_url": f"{API}/releases/id/{quote(rid, safe='')}",
            "record_url": f"{API}/record/{quote(ocid, safe='')}",
        }
    # Only the facts used for comparability. A brand fulfilled on a previous award
    # becomes observable with its published release; it is never an opening feature.
    for attr in rows(archive, "awa_ite_attributes.csv"):
        row = selected.get((attr[RELEASE + "id"], attr[AWARD + "id"], attr[ITEM + "id"]))
        if row is None:
            continue
        name = (attr.get(ATTR + "name") or "").strip().casefold()
        value = (attr.get(ATTR + "value") or "").strip()
        if not value:
            continue
        if name in {"presentación", "presentacion"}:
            row["presentation"] = value
        elif name in {"descripción", "descripcion", "relación de medida", "relacion de medida",
                      "rendimiento", "modelo", "especificaciones técnicas", "especificaciones tecnicas"}:
            row["specs"] = " ".join([row["specs"], value]).strip()
    # The exact archived award links its own readable summary. Keep the
    # timestamped release as the evidence URL so the quoted price is reproducible.
    if "awa_documents.csv" in archive.namelist():
        awards_with_items = {(rid, aid) for rid, aid, _ in selected}
        pages = {}
        for document in rows(archive, "awa_documents.csv"):
            rid, aid = document[RELEASE + "id"], document[AWARD + "id"]
            if (rid, aid) in awards_with_items:
                url = award_page(document.get(DOCUMENT + "url"), calls[rid][0])
                if url:
                    pages.setdefault((rid, aid), url)
        for (rid, aid, _), item in selected.items():
            if (rid, aid) in pages:
                item["portal_url"] = pages[rid, aid]
    return selected.values()


def archive_path(year, cache):
    url = f"{BASE}/{year}/awa-masivo.zip"
    path = cache / f"{year}.zip"
    if not path.is_file():
        import tempfile
        with requests.get(url, stream=True, timeout=(10, 120)) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError(f"Incomplete archive response from {url}")
            with tempfile.NamedTemporaryFile(dir=cache, suffix=".part", delete=False) as target:
                tmp = Path(target.name)
                try:
                    for chunk in response.iter_content(1024 * 1024):
                        target.write(chunk)
                    target.close()
                    with ZipFile(tmp) as archive:
                        archive.getinfo("awa_items.csv")
                    tmp.replace(path)
                finally:
                    tmp.unlink(missing_ok=True)
    return path, url


def main():
    from argparse import ArgumentParser
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".cache/awards"))
    parser.add_argument("--output", type=Path, default=Path("data"))
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=True)
    csv.field_size_limit(16 * 1024 * 1024)
    unique, inputs = {}, []
    for year in range(2021, 2026):
        path, url = archive_path(year, args.cache)
        with ZipFile(path) as archive:
            selected = history_from(archive)
            count = len(selected)
            for row in selected:
                prior = unique.get(row["id"])
                if prior is None or datetime.fromisoformat(row["known_date"]) < datetime.fromisoformat(prior["known_date"]):
                    unique[row["id"]] = row
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        inputs.append({"archive_year": year, "url": url, "bytes": path.stat().st_size,
                       "sha256": digest, "matching_rows": count})
        print(f"{year}: {count} matching rows", flush=True)
    ordered = sorted(unique.values(), key=lambda r: (r["known_date"], r["id"]))
    award_pages = {}
    with (args.output / "peer_history.jsonl").open("w", encoding="utf-8") as f:
        for row in ordered:
            # Keep the price snapshot stable for the opening pipeline's file
            # digests. Each page is a human-readable view of the same release.
            portal_url = row.pop("portal_url", None)
            if portal_url:
                award_pages.setdefault(row["release_id"], portal_url)
            f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
    (args.output / "peer_sources.json").write_text(json.dumps({
        "role": "retrieval_only", "codes": CODES, "unique_rows": len(ordered), "archives": inputs,
        "version_policy": "Earliest observed active snapshot for each OCID/award/item. Eligibility starts at that version's compiledRelease/date. Later revisions are outside this series.",
        "award_pages": award_pages,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

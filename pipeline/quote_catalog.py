"""Offer-entry presets and their historically available purchase evidence."""

from datetime import date
from urllib.parse import urlsplit

from pipeline.evaluate import DAYS_LOOKBACK, build_records, event_time
from pipeline.normalize import positive, unit_type
from pipeline.source_links import award_page, process_id

CUTOFFS = ("2025-12-31", "2024-12-31")
OPTIONS = (
    {
        "key": "papel-resma", "family": "papel", "label": "Papel A4", "product": "Papel A4 blanco de 75 g/m²",
        "description": "Papel blanco A4 de 75 g/m², resma de 500 hojas",
        "presentation": "Resma", "unit": "Resma", "raw_unit": "resma de 500 hojas", "short": "Resma de 500 hojas",
    },
    {
        "key": "papel-caja", "family": "papel", "label": "Papel A4", "product": "Papel A4 blanco de 75 g/m²",
        "description": "Papel blanco A4 de 75 g/m², caja de 10 resmas de 500 hojas",
        "presentation": "Caja x 10 resmas", "unit": "Caja", "raw_unit": "caja de 10 resmas", "short": "Caja de 10 resmas",
    },
    {
        "key": "agua-botella", "family": "agua", "label": "Agua envasada", "product": "Agua mineral sin gas",
        "description": "Agua mineral sin gas en botella de 500 mL",
        "presentation": "Botella", "unit": "Botella", "raw_unit": "botella de 500 mL", "short": "Botella de 500 mL",
    },
    {
        "key": "agua-paquete", "family": "agua", "label": "Agua envasada", "product": "Agua mineral sin gas",
        "description": "Agua mineral sin gas en botella de 500 mL, paquete de 12 botellas",
        "presentation": "Paquete de 12 botellas", "unit": "Paquete", "raw_unit": "paquete de 12 botellas de 500 mL",
        "short": "Paquete de 12 botellas de 500 mL",
    },
    {
        "key": "toner-ce285a", "family": "toner", "label": "Tóner negro", "product": "Tóner negro HP CE285A",
        "description": "Cartucho de tóner original HP CE285A, negro",
        "presentation": "Cartucho", "unit": "Cartucho", "raw_unit": "cartucho", "short": "Cartucho original",
    },
)


def linked_before(rows, cutoff):
    for row in rows:
        known = event_time(row.get("known_date"), last=True)
        url = urlsplit(row.get("source_url") or "")
        if known and known < cutoff and url.scheme in {"http", "https"} and url.netloc:
            yield row


def evidence_links(source, fallback=None):
    ocid = source.get("ocid")
    readable = award_page(source.get("portal_url"), ocid) or award_page(source.get("source_url") or fallback, ocid)
    return {
        "process_id": process_id(ocid),
        "portal_url": readable,
        "url": source.get("known_date_url") or source.get("source_url") or fallback,
    }


def display_peer(peer, source):
    raw_unit = peer.get("presentation") or source.get("presentation") or source.get("unit")
    quantity = source.get("quantity") if peer.get("source_kind") == "peer_history" else source.get("awarded_quantity")
    return {
        "title": peer.get("description") or source["description"],
        "buyer": source.get("buyer_name") or peer["buyer"],
        "date": peer["known_date"][:10],
        "price": peer["price_normalized"],
        "quantity": positive(quantity),
        "raw_unit": raw_unit.casefold() if unit_type(raw_unit) not in {None, "single"} else None,
        "presentation_url": peer.get("presentation_url"),
        **evidence_links(source, peer["source_url"]),
    }


def catalog_cases(opening_rows, archived_rows, histories):
    """Build selectable historical quote inputs without a tender or award outcome."""
    opening_rows = tuple(opening_rows)
    archived_rows = tuple(archived_rows)
    cases = []
    for cutoff in CUTOFFS:
        freeze = event_time(cutoff)
        publication = list(linked_before(opening_rows, freeze))
        archive = list(linked_before(archived_rows, freeze))
        queries = [
            {
                "id": f"catalog-{cutoff}-{option['key']}",
                "family": option["family"], "description": option["description"],
                "presentation": option["presentation"], "unit": option["unit"],
                "currency": "PYG", "tender_date": cutoff,
            }
            for option in OPTIONS
        ]
        rows, _, _ = build_records([*publication, *queries], archive, opening_evidence=opening_rows)
        for row, option in zip(rows[-len(queries):], OPTIONS):
            local_date = date.fromisoformat(cutoff).strftime("%d/%m/%Y")
            reason = row["reason"] or (
                f"Mediana de {row['peer_count']} compras públicas comparables de {row['peer_buyer_count']} compradores "
                f"en los {DAYS_LOOKBACK} días anteriores al {local_date}."
            )
            cases.append({
                "id": row["id"], "kind": "catalog", "family": option["label"],
                "title": option["description"], "buyer": None, "date": cutoff,
                "source_url": None, "tender_url": None, "unit": row["basis"].removeprefix("PYG por "),
                "product_id": option["family"], "product_label": option["product"],
                "presentation_id": option["key"], "presentation_label": option["short"],
                "process_id": None, "portal_url": None,
                "raw_unit": option["raw_unit"], "divisor": row["denominator"], "reference": None,
                "observed": None, "estimate": row["baseline"], "low": row.get("trailing_low"), "high": row.get("trailing_high"),
                "method": "Mediana histórica" if row["baseline"] is not None else "Sin referencia", "reason": reason,
                "peer_count": row["peer_count"], "peer_buyer_count": row["peer_buyer_count"],
                "peers": [display_peer(peer, histories[peer["id"]]) for peer in row["peers"][:3]],
            })
    # Start with a carton so the guide demonstrates the unit conversion immediately.
    return sorted(cases, key=lambda case: not case["id"].endswith("-papel-caja"))

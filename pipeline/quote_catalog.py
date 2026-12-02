"""Offer-entry presets backed by prices observable at a fixed historical cutoff."""

from datetime import date
from urllib.parse import urlsplit

from pipeline.evaluate import DAYS_LOOKBACK, build_records, event_time

CUTOFFS = ("2025-12-31", "2024-12-31")
OPTIONS = (
    {
        "key": "papel-resma", "family": "papel", "label": "Papel A4",
        "description": "Papel blanco A4 de 75 g/m², resma de 500 hojas",
        "presentation": "Resma", "unit": "Resma", "raw_unit": "resma de 500 hojas",
    },
    {
        "key": "papel-caja", "family": "papel", "label": "Papel A4",
        "description": "Papel blanco A4 de 75 g/m², caja de 10 resmas de 500 hojas",
        "presentation": "Caja x 10 resmas", "unit": "Caja", "raw_unit": "caja de 10 resmas",
    },
    {
        "key": "agua-botella", "family": "agua", "label": "Agua envasada",
        "description": "Agua mineral sin gas en botella de 500 mL",
        "presentation": "Botella", "unit": "Botella", "raw_unit": "botella de 500 mL",
    },
    {
        "key": "agua-paquete", "family": "agua", "label": "Agua envasada",
        "description": "Agua mineral sin gas en botella de 500 mL, paquete de 12 botellas",
        "presentation": "Paquete de 12 botellas", "unit": "Paquete", "raw_unit": "paquete de 12 botellas de 500 mL",
    },
    {
        "key": "toner-ce285a", "family": "toner", "label": "Tóner negro",
        "description": "Cartucho de tóner original HP CE285A, negro",
        "presentation": "Cartucho", "unit": "Cartucho", "raw_unit": "cartucho",
    },
)


def linked_before(rows, cutoff):
    for row in rows:
        known = event_time(row.get("known_date"), last=True)
        url = urlsplit(row.get("source_url") or "")
        if known and known < cutoff and url.scheme in {"http", "https"} and url.netloc:
            yield row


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
        rows, _, _ = build_records([*publication, *queries], archive)
        for row, option in zip(rows[-len(queries):], OPTIONS):
            if row["baseline"] is None:
                continue
            peers = [
                {
                    "title": histories[peer["id"]]["description"],
                    "buyer": histories[peer["id"]].get("buyer_name") or peer["buyer"],
                    "date": peer["known_date"][:10], "price": peer["price_normalized"],
                    "url": peer["source_url"],
                }
                for peer in row["peers"][:3]
            ]
            local_date = date.fromisoformat(cutoff).strftime("%d/%m/%Y")
            reason = (
                f"Mediana de {row['peer_count']} compras públicas comparables de {row['peer_buyer_count']} compradores "
                f"en los {DAYS_LOOKBACK} días anteriores al {local_date}. Los límites son los percentiles 10 y 90 "
                "de precios observados. Se enlazan las tres adjudicaciones comparables de publicación más reciente en la DNCP."
            )
            cases.append({
                "id": row["id"], "kind": "catalog", "family": option["label"],
                "title": option["description"], "buyer": None, "date": cutoff,
                "source_url": None, "tender_url": None, "unit": row["basis"].removeprefix("PYG por "),
                "raw_unit": option["raw_unit"], "divisor": row["denominator"], "reference": None,
                "observed": None, "estimate": row["baseline"], "low": row["trailing_low"], "high": row["trailing_high"],
                "method": "Mediana histórica", "reason": reason, "peers": peers,
            })
    # Start with a carton so the guide demonstrates the unit conversion immediately.
    return sorted(cases, key=lambda case: not case["id"].endswith("-papel-caja"))

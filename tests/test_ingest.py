from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import unittest

from pipeline import ingest


class IngestEvidenceTests(unittest.TestCase):
    def test_legacy_opening_requires_first_notice_to_match(self):
        slug = "438573-adquisicion-de-papel-1"
        version_two = f"{ingest.BASE}/documentos/download/pliego/{slug}/2/json"
        tender = {"documents": [{"url": version_two, "datePublished": "2024-01-11T08:56:54-04:00"}]}
        history = """<table>
        <tr><td>Llamado publicado</td><td>11-01-2024 - 08:56:55</td></tr>
        <tr><td>Llamado publicado</td><td>03-01-2024 - 15:03:51</td></tr>
        </table>"""
        opened = datetime.fromisoformat("2024-01-03T15:03:49-04:00")
        awarded = datetime.fromisoformat("2024-02-13T12:00:00-04:00")

        def fetch(url, *, html):
            self.assertTrue(html)
            self.assertTrue(url.endswith(f"/{slug}/historial-publicaciones.html"))
            return history

        observed, original, witness = ingest.legacy_opening_document(
            tender, "ocds-03ad3f-438573-1", opened, awarded, fetch,
        )
        self.assertEqual(observed.isoformat(), "2024-01-03T15:03:51-04:00")
        self.assertTrue(original.endswith("/1/json"))
        self.assertTrue(witness.endswith("/historial-publicaciones.html"))
        self.assertTrue(ingest.pbc_matches(
            {"pliego_version": 1, "convocatoria_slug": "438573-papel"}, original, "ocds-03ad3f-438573-1",
        ))
        self.assertEqual(
            ingest.legacy_opening_document(
                tender, "ocds-03ad3f-438573-1", opened.replace(day=4), awarded, fetch,
            ),
            (None, None, None),
        )

    def test_water_join_uses_original_package_and_rejects_wrong_volume(self):
        document = {"datos": {"especificaciones-tecnicas": {"valor": """<table>
        <tr><th>Nº item</th><th>Descripción</th><th>Unidad</th><th>Presentación</th><th>Cantidad</th></tr>
        <tr><td>1</td><td>Agua mineral sin gas en bidones de 20 litros</td><td>Unidad</td><td>Bidón</td><td>500</td></tr>
        <tr><td>2</td><td>Agua sin gas, botella de 500 cc</td><td>Unidad</td><td>Paquete de 12 botellas</td><td>1</td></tr>
        </table>"""}}}
        item = {
            "id": "target",
            "classification": {"id": "50202310-9997"},
            "description": "Agua mineral sin gas, en botella de 500 ml",
            "attributes": [{"name": "Orden", "value": "2"}, {"name": "Presentación", "value": "adjudicada"}],
            "quantity": 90,
        }
        rows = ingest.pbc_rows(document)
        features = ingest.opening_item({"items": [item]}, item, rows)
        self.assertEqual(features["presentation"], "Paquete de 12 botellas")
        self.assertIsNone(features["quantity"])
        self.assertEqual(features["opening_join_basis"], "pbc_ordinal_and_specification")
        wrong = {**item, "classification": {"id": "50202310-9990"}}
        self.assertIsNone(ingest.opening_item({"items": [wrong]}, wrong, rows))
        duplicate = {**item, "id": "ambiguous"}
        self.assertIsNone(ingest.opening_item({"items": [item, duplicate]}, item, rows))

    def test_publication_evidence_rejects_an_unwitnessed_price(self):
        item = {
            "id": "item1",
            "classification": {"id": "14111507-002"},
            "unit": {"id": "UNI", "value": {"amount": 32500, "currency": "PYG"}},
        }
        award = {"id": "a1", "date": "2025-01-05T00:00:00-04:00", "status": "active", "items": [item]}
        ocid = "ocds-03ad3f-1-1"
        known = "2025-01-10T10:00:00-04:00"
        compiled = {"id": "computed", "ocid": ocid, "date": known, "awards": [award]}
        url = f"{ingest.API}/ocds/releases/id/historical"
        markers = [{"url": url, "date": known, "tag": ["award"]}]
        published_item = {**item, "unit": {"id": "UNI", "value": {"amount": 32000, "currency": "PYG"}}}
        historical = {**compiled, "id": "historical", "awards": [{**award, "items": [published_item]}]}

        def fetch(request):
            self.assertEqual(request, url)
            return {"releases": [historical]}

        evidence = ingest.publication_evidence(compiled, markers, fetch)
        self.assertNotIn(ingest.award_fingerprint(award, item), evidence)
        observed = evidence[ingest.award_fingerprint(award, published_item)]
        self.assertEqual(observed[0].isoformat(), known)
        self.assertEqual(observed[2], "verified_ocds_release_upper_bound")

    def test_checked_in_api_rows_match_manifest_and_temporal_keys(self):
        root = Path(__file__).resolve().parents[1]
        raw = (root / "data/api_openings.jsonl").read_bytes()
        manifest = json.loads((root / "data/api_sources.json").read_bytes())
        rows = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual(sha256(raw).hexdigest(), manifest["source_sha256"])
        self.assertEqual(len({row["id"] for row in rows}), manifest["observations"])
        self.assertEqual({row["family"] for row in rows}, set(ingest.FAMILIES.values()))
        for row in rows:
            self.assertLessEqual(row["tender_date"][:10], row["award_date"])
            self.assertLessEqual(row["award_date"], row["known_date"][:10])
            self.assertLess(ingest.timestamp(row["known_date"]).year, 2026)
            self.assertEqual(row["quantity"], row["opening_quantity"])
            for key in ("source_url", "tender_url", "opening_witness_url", "known_date_url"):
                self.assertTrue(ingest.official_url(row[key]), key)


if __name__ == "__main__":
    unittest.main()

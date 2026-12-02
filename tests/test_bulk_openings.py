from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import unittest

from pipeline import bulk_openings, ingest


class BulkOpeningTests(unittest.TestCase):
    def test_original_link_requires_explicit_version_one_and_timestamp(self):
        url = f"{ingest.BASE}/documentos/download/pliego/430000-papel-1/1/json"
        date = "2024-03-01T10:00:00-04:00"
        row = {bulk_openings.DOC + "url": url, bulk_openings.DOC + "datePublished": date}
        self.assertEqual(bulk_openings.explicit_first_document(row), (ingest.timestamp(date), url))
        for alternative in (url.replace("/1/json", "/2/json"), url.removesuffix("/json"),
                            url.replace("www.contrataciones.gov.py", "example.com")):
            self.assertEqual(bulk_openings.explicit_first_document({**row, bulk_openings.DOC + "url": alternative}),
                             (None, None))
        self.assertFalse(bulk_openings.explicit_first_document({**row, bulk_openings.DOC + "datePublished": "2024-03-01"})[0])

    def test_preheader_lot_and_common_column_aliases_disambiguate_original_rows(self):
        document = {"datos": {"detalle-de-los-productos": {"valor": """
        <table>
          <tr><td>LOTE Nº 1</td></tr>
          <tr><th>No. de Artículo</th><th>Nombre de los bienes o servicios</th><th>Cant.</th><th>UOM</th></tr>
          <tr><td>1</td><td>Papel A4</td><td>875</td><td>Resmas</td></tr>
        </table><table>
          <tr><td>LOTE Nro. 2</td></tr>
          <tr><th>Nº de Ítem</th><th>Descripción</th><th>Cant.</th><th>UOM</th></tr>
          <tr><td>1</td><td>Papel A4</td><td>225</td><td>Resmas</td></tr>
        </table>"""}}}
        item = {"id": "a", "classification": {"id": "14111507-002"}, "description": "Papel A4",
                "relatedLot": "first", "attributes": [{"name": "Orden", "value": "1"}]}
        other = {**item, "id": "b", "relatedLot": "second"}
        tender = {"items": [item, other], "lots": [{"id": "first", "title": "1 - Oficina"},
                                                   {"id": "second", "title": "2 - Depósito"}]}
        parsed = ingest.pbc_rows(document)
        self.assertEqual([(row["lot"], row["quantity"]) for row in parsed], [(1, "875"), (2, "225")])
        self.assertEqual(bulk_openings.verified_features(tender, item, parsed, "PYG")["quantity"], 875)
        self.assertEqual(bulk_openings.verified_features(tender, other, parsed, "PYG")["quantity"], 225)
        no_lot_context = [{**row, "lot": None} for row in parsed]
        self.assertIsNone(bulk_openings.verified_features(tender, item, no_lot_context, "PYG"))
        wrong_code = [{**row, "code": "14111507-003"} for row in parsed]
        self.assertIsNone(bulk_openings.verified_features(tender, item, wrong_code, "PYG"))

    def test_opening_currency_comes_from_original_clause(self):
        document = {"datos": {"moneda-de-la-oferta-y-pago": {"valor": ["Guaraníes"]}}}
        self.assertEqual(bulk_openings.opening_currency(document), "PYG")
        document["datos"]["moneda-extranjera"] = {"valor": "Dólares americanos"}
        self.assertEqual(bulk_openings.opening_currency(document), "")
        document["datos"]["moneda-de-la-oferta-y-pago"]["valor"].append("Dólares americanos")
        del document["datos"]["moneda-extranjera"]
        self.assertEqual(bulk_openings.opening_currency(document), "")

    def test_checked_in_corpus_reconciles_with_award_input_and_source_manifest(self):
        data = Path(__file__).resolve().parents[1] / "data"
        raw = (data / "bulk_openings.jsonl").read_bytes()
        manifest = json.loads((data / "bulk_sources.json").read_bytes())
        awards_raw = (data / "peer_history.jsonl").read_bytes()
        awards = {award["id"]: award for award in (json.loads(line) for line in awards_raw.splitlines())}
        self.assertEqual(sha256(raw).hexdigest(), manifest["source_sha256"])
        self.assertEqual(sha256(awards_raw).hexdigest(), manifest["awards"]["sha256"])
        lines = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual(len(lines), len({row["id"] for row in lines}))
        self.assertEqual(len(lines), manifest["observations"])
        self.assertEqual(Counter(row["family"] for row in lines), manifest["lines_by_family"])
        self.assertEqual(sum(row["opening_quantity"] is not None for row in lines), manifest["lines_with_opening_quantity"])
        self.assertEqual(sum(bool(row["unit"]) for row in lines), manifest["lines_with_opening_unit"])
        archives = {entry["url"] for entry in manifest["archives"]}
        for row in lines:
            opening = ingest.timestamp(row["tender_date"])
            self.assertEqual(opening, max(ingest.timestamp(row["tender_published"]), ingest.timestamp(row["document_published"])))
            self.assertLess(opening, ingest.timestamp(row["award_timestamp"]))
            self.assertLessEqual(ingest.timestamp(row["award_timestamp"]), ingest.timestamp(row["known_date"]))
            self.assertLess(ingest.timestamp(row["known_date"]).year, 2026)
            self.assertEqual(row["quantity"], row["opening_quantity"])
            self.assertTrue(ingest.official_url(row["tender_url"]))
            self.assertTrue(row["tender_url"].endswith("/1/json"))
            self.assertIn(row["tender_archive_url"], archives)
            self.assertEqual(row["opening_witness_url"], row["tender_archive_url"])
            self.assertRegex(row["document_sha256"], r"^[a-f0-9]{64}$")
            award = awards[row["peer_history_id"]]
            for field in ("ocid", "item_id", "award_id", "code", "currency", "price", "known_date"):
                self.assertEqual(row[field], award[field])
            self.assertEqual(row["award_timestamp"], award["award_date"])
            self.assertEqual(row["tender_archive_release_id"], award["release_id"])


if __name__ == "__main__":
    unittest.main()

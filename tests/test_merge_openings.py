from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pipeline.merge_openings import Observation, merge_observations, read_input


BASE = "https://www.contrataciones.gov.py"


def row(**fields):
    return {
        "id": "original-row-id",
        "ocid": "ocds-03ad3f-123456-1",
        "award_id": "award",
        "item_id": "item/one",
        "family": "papel",
        "code": "14111507-002",
        "currency": "PYG",
        "unit": "UNI",
        "award_unit": "UNI",
        "price": 32000,
        "quantity": 20,
        "opening_quantity": 20,
        "description": "Papel A4",
        "specs": "",
        "tender_date": "2025-01-03T12:00:00-04:00",
        "award_date": "2025-01-07",
        "known_date": "2025-01-10T10:00:00-04:00",
        "known_date_url": f"{BASE}/datos/api/v3/doc/ocds/releases/id/api",
        "source_url": f"{BASE}/licitaciones/adjudicacion/source",
        "tender_url": f"{BASE}/documentos/download/pliego/open/1/json",
        "known_date_basis": "dated_single_release_record",
        "feature_basis": "dated_original_pbc",
        "opening_join_basis": "pbc_ordinal_and_exact_description",
        **fields,
    }


class MergeOpeningsTests(unittest.TestCase):
    def test_selects_opening_and_award_proofs_independently(self):
        api = Observation.read("api", row(reference=35000))
        bulk = Observation.read("bulk", row(
            price=32000.0,
            specs="Resma de 500 hojas",
            award_date="2025-01-07T12:00:00-04:00",
            known_date="2025-01-09T10:00:00-04:00",
            known_date_basis="published_compiled_award_snapshot",
            known_date_url=f"{BASE}/datos/api/v3/doc/ocds/releases/id/bulk",
            source_url=f"{BASE}/datos/api/v3/doc/ocds/releases/id/bulk",
            document_sha256="4" * 64,
            tender_archive_url=f"{BASE}/images/archivo.zip",
        ))
        rows, counts = merge_observations([api, bulk])
        self.assertEqual(merge_observations([bulk, api]), (rows, counts))
        merged = rows[0]
        self.assertEqual(merged["id"], "ocds-03ad3f-123456-1/award/item/one")
        self.assertEqual(counts["overlapping_identities"], 1)
        self.assertEqual(merged["opening_source_kind"], "bulk")
        self.assertEqual(merged["award_source_kind"], "api")
        self.assertEqual(merged["known_date_url"], api.row["known_date_url"])
        self.assertEqual(merged["source_url"], api.row["source_url"])
        self.assertEqual(merged["specs"], "Resma de 500 hojas")
        self.assertNotIn("reference", merged)
        self.assertEqual(merged["award_date"], "2025-01-07")
        self.assertEqual(merged["award_timestamp"], "2025-01-07T12:00:00-04:00")

    def test_quarantines_price_award_date_and_opening_conflicts(self):
        api = Observation.read("api", row())
        bulk = Observation.read("bulk", row(
            price=33000, award_date="2025-01-08T01:00:00-04:00",
            tender_date="2025-01-04T12:00:00-04:00", presentation="Caja",
        ))
        independent = Observation.read("bulk", row(ocid="ocds-03ad3f-123456-2"))
        rows, counts = merge_observations([bulk, api, independent])
        self.assertEqual([kept["ocid"] for kept in rows], ["ocds-03ad3f-123456-2"])
        self.assertEqual(counts["excluded_conflicting_identities"], 1)
        self.assertEqual(counts["conflicts"][0]["fields"], ["award_date", "price", "tender_date"])

    def test_equivalent_offset_timestamps_are_order_independent(self):
        a = Observation.read("api", row(award_date="2025-01-07T13:00:00-03:00"))
        b = Observation.read("bulk", row(award_date="2025-01-07T12:00:00-04:00"))
        forward = merge_observations([a, b])
        self.assertEqual(merge_observations([b, a]), forward)
        self.assertEqual(forward[0][0]["award_timestamp"], "2025-01-07T12:00:00-04:00")

    def test_rejects_2026_and_unwitnessed_post_award_features(self):
        with self.assertRaisesRegex(ValueError, "historical timestamp"):
            Observation.read("api", row(known_date="2026-01-01T02:00:00-04:00"))
        with self.assertRaisesRegex(ValueError, "timestamps are out of order"):
            Observation.read("api", row(
                tender_date="2025-01-07T13:00:00-04:00",
                award_date="2025-01-07T12:00:00-04:00",
            ))
        with self.assertRaisesRegex(ValueError, "quantity disagrees"):
            Observation.read("api", row(opening_quantity=7))

    def test_input_checks_sha_and_count(self):
        with TemporaryDirectory() as directory:
            paths = Path(directory)
            data = paths / "api.jsonl"
            manifest = paths / "api.json"
            payload = (json.dumps(row()) + "\n").encode()
            data.write_bytes(payload)
            digest = sha256(payload).hexdigest()
            manifest.write_text(json.dumps({"source_sha256": digest, "observations": 1}))
            observations, source = read_input("api", data, manifest)
            self.assertEqual(len(observations), 1)
            self.assertEqual(source["sha256"], digest)
            self.assertEqual(source["manifest_sha256"], sha256(manifest.read_bytes()).hexdigest())
            manifest.write_text(json.dumps({"source_sha256": digest, "observations": 2}))
            with self.assertRaisesRegex(ValueError, "count differs"):
                read_input("api", data, manifest)
            data.write_bytes(payload + b"\n")
            with self.assertRaisesRegex(ValueError, "digest differs"):
                read_input("api", data, manifest)


if __name__ == "__main__":
    unittest.main()

"""The two buyer reports must agree on price basis, historical evidence and missingness."""
import unittest

from pipeline.export_report import REPORT_COLUMNS, case_from, featured_cases, powerbi_row


class ReportTests(unittest.TestCase):
    def test_package_basis_and_independent_historical_source(self):
        source = {"reference": 280000, "presentation": "caja"}
        row = {
            "id": "current", "family": "papel", "description": "A4, caja", "buyer": "Comprador",
            "tender_date": "2025-02-01", "source_url": "award", "tender_url": "opening",
            "basis": "PYG por 500 hojas A4", "denominator": 10, "price_normalized": 28000,
            "point": 33000, "low": None, "high": None, "method": "trailing_median",
            "peers": [{"id": "prior", "buyer": "Otra institución", "known_date": "2024-06-10",
                       "price_normalized": 33000, "source_url": "prior-award"}],
        }
        case = case_from(row, source, {"prior": {"description": "Resma de 500 hojas"}})
        flat = powerbi_row(case)
        self.assertEqual(flat["referencia_pyg"] / flat["divisor"], 28000)
        self.assertEqual(flat["unidad"], "500 hojas A4")
        self.assertEqual(flat["par1_url"], case["peers"][0]["url"])
        self.assertEqual(flat["par1_precio"], 33000)
        self.assertIsNone(flat["inferior_pyg"])
        self.assertTrue(set(flat).issubset(REPORT_COLUMNS))
        self.assertNotIn("par2_precio", flat)

    def test_first_case_with_evidence_and_preserve_abstention(self):
        base = {"family": "Agua envasada", "date": "2025-01-01", "peers": [], "reference": None}
        cases = [dict(base, id="no-units", divisor=None, estimate=None),
                 dict(base, id="supported", divisor=0.5, estimate=4500)]
        self.assertEqual([x["id"] for x in featured_cases(cases)], ["supported", "no-units"])

import unittest

from pipeline.quote_catalog import catalog_cases


def award(index, *, known="2025-11-01", **overrides):
    return {
        "id": f"archive-{index}",
        "ocid": f"ocds-03ad3f-{100000 + index}-1",
        "buyer_id": f"buyer-{index % 3}",
        "buyer": f"Entidad {index % 3}",
        "family": "papel",
        "description": "Resma de 500 hojas de papel blanco A4 de 75 g/m²",
        "unit": "Resma", "currency": "PYG",
        "price": (index + 1) * 100,
        "known_date": known,
        "source_url": f"https://www.contrataciones.gov.py/award/{index}",
        **overrides,
    }


def catalog(archive, opening=()):
    histories = {row["id"]: row for row in (*archive, *opening)}
    return catalog_cases(opening, archive, histories)


class CatalogTests(unittest.TestCase):
    def test_guided_reuse_of_historical_counts_and_unit_basis(self):
        prices = [award(n, known=f"2025-11-0{n + 1}") for n in range(5)]
        prices.extend([
            award(8, known="2025-12-20", ocid="ocds-03ad3f-100000-2", price=250),
            award(9, known="2025-12-31T00:00:00-03:00", price=10000),
            award(10, known="2025-12-31", price=10000),
            award(11, known="2026-01-01", price=10000),
            award(12, known="2024-11-11", price=10000),
        ])
        carton, ream = catalog(prices)
        self.assertEqual(carton["raw_unit"], "caja de 10 resmas")
        self.assertEqual(carton["date"], "2025-12-31")
        self.assertEqual(carton["divisor"], 10)
        self.assertEqual(ream["divisor"], 1)
        self.assertEqual(carton["estimate"], ream["estimate"])
        self.assertEqual((carton["estimate"], carton["low"], carton["high"]), (300, 220, 460))
        self.assertIn("5 compras públicas comparables de 3 compradores", carton["reason"])
        self.assertEqual([peer["price"] for peer in carton["peers"]], [250, 500, 400])
        self.assertEqual([peer["url"] for peer in carton["peers"]], [prices[n]["source_url"] for n in (5, 4, 3)])
        for quote in (carton, ream):
            self.assertEqual(quote["kind"], "catalog")
            for field in ("buyer", "reference", "observed", "source_url", "tender_url"):
                self.assertIsNone(quote[field])

    def test_insufficient_independent_sources_are_suppressed(self):
        journals = [award(n, buyer_id="only_one_buyer") for n in range(5)]
        self.assertEqual(catalog(journals), [])
        journals = [award(n) for n in range(5)]
        journals[-1]["source_url"] = ""
        self.assertEqual(catalog(journals), [])

    def test_support_can_include_published_opening_corpus_outcomes(self):
        archive = [award(n, family="agua", description="Agua mineral sin gas en botella de 500 mL",
                         unit="Botella", known=f"2024-09-0{n + 1}", price=1000) for n in range(4)]
        opening = [award(4, family="agua", description="Agua mineral sin gas en botella de 500 mL",
                         unit="Botella", tender_date="2024-10-01", known="2024-11-15",
                         award_date="2024-11-01", price=1200)]
        bottle, dozen = catalog(archive, opening)
        self.assertEqual([bottle["divisor"], dozen["divisor"]], [0.5, 6])
        self.assertEqual([bottle["date"], dozen["date"]], ["2024-12-31"] * 2)
        self.assertEqual([bottle["estimate"], dozen["estimate"]], [2000, 2000])
        self.assertEqual(bottle["peers"][0]["url"], opening[0]["source_url"])


if __name__ == "__main__":
    unittest.main()

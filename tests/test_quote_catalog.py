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
        carton, ream = [row for row in catalog(prices) if row["estimate"] is not None]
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

    def test_options_remain_available_when_results_are_withheld(self):
        journals = [award(n, buyer_id="only_one_buyer") for n in range(5)]
        cases = catalog(journals)
        self.assertEqual(len(cases), 10)
        self.assertTrue(all(row["estimate"] is None for row in cases))
        carton = next(row for row in cases if row["id"] == "catalog-2025-12-31-papel-caja")
        self.assertEqual((carton["peer_count"], carton["peer_buyer_count"], carton["divisor"]), (5, 1, 10))
        journals = [award(n) for n in range(5)]
        journals[-1]["source_url"] = ""
        self.assertTrue(all(row["estimate"] is None for row in catalog(journals)))

    def test_support_can_include_published_opening_corpus_outcomes(self):
        archive = [award(n, family="agua", description="Agua mineral sin gas en botella de 500 mL",
                         unit="Botella", known=f"2024-09-0{n + 1}", price=1000) for n in range(4)]
        opening = [award(4, family="agua", description="Agua mineral sin gas en botella de 500 mL",
                         unit="Botella", tender_date="2024-10-01", known="2024-11-15",
                         award_date="2024-11-01", price=1200)]
        bottle, dozen = [row for row in catalog(archive, opening) if row["estimate"] is not None]
        self.assertEqual([bottle["divisor"], dozen["divisor"]], [0.5, 6])
        self.assertEqual([bottle["date"], dozen["date"]], ["2024-12-31"] * 2)
        self.assertEqual([bottle["estimate"], dozen["estimate"]], [2000, 2000])
        self.assertEqual(bottle["peers"][0]["url"], opening[0]["source_url"])

    def test_exact_published_item_repairs_water_pack_and_rejects_event_and_unknown(self):
        def water(index, **fields):
            return award(index, family="agua", description="Agua mineral sin gas en botella de 500 mL",
                         award_id="award", item_id="item", unit="UNI", **fields)

        archive = [water(n, known=f"2024-09-0{n + 1}", price=1000, presentation="Botella") for n in range(4)]
        record = water(4, known="2024-09-05", price=14000, quantity=2,
                       portal_url="https://www.contrataciones.gov.py/licitaciones/adjudicacion/100004-agua-1/resumen-adjudicacion.html")
        archive += [record, water(5, known="2024-09-06", price=15000), water(6, known="2024-09-07", price=14000)]
        opening = [
            {**record, "id": "pack", "tender_date": "2024-08-01", "opening_currency": "",
             "presentation": "Paquete", "description": record["description"] + ", paquete de 12 unidades",
             "tender_url": "https://www.contrataciones.gov.py/documentos/download/pliego/item/1/json"},
            {**archive[5], "id": "event", "tender_date": "2024-08-01", "presentation": "Evento"},
        ]
        result = next(row for row in catalog(archive, opening) if row["id"] == "catalog-2024-12-31-agua-botella")
        peer = result["peers"][0]
        self.assertEqual((result["peer_count"], result["estimate"]), (5, 2000))
        self.assertAlmostEqual(peer["price"], 14000 / 6)
        self.assertEqual((peer["quantity"], peer["raw_unit"], peer["process_id"]), (2, "paquete", "100004"))
        self.assertEqual(peer["portal_url"], record["portal_url"])
        self.assertEqual(peer["url"], record["source_url"])
        self.assertEqual(peer["presentation_url"], opening[0]["tender_url"])


if __name__ == "__main__":
    unittest.main()

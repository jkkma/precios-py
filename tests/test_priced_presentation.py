import unittest

from pipeline.normalize import normalize


class PricedPresentationTests(unittest.TestCase):
    def test_water_for_event_has_no_proven_single_bottle_price(self):
        item = dict(family="agua", currency="PYG", unit="UNI", presentation="Evento",
                    description="Provisión de agua mineral sin gas en botellas de 500 ml")
        self.assertIsNone(normalize(item).denominator)
        item["presentation"] = "Botella"
        self.assertEqual(normalize(item).denominator, 0.5)

    def test_water_requires_pack_size_or_individual_pricing_evidence(self):
        item = dict(family="agua", currency="PYG", unit="UNI",
                    description="Agua mineral sin gas en botella de 500 ml")
        self.assertIsNone(normalize(item).denominator)
        self.assertIsNone(normalize({**item, "presentation": "Estuche"}).denominator)
        self.assertEqual(normalize({**item, "specs": "Se cobra el precio por botella"}).denominator, 0.5)
        self.assertIsNone(normalize({
            **item, "description": item["description"] + ", paquete de 12 unidades", "presentation": "Botella",
        }).denominator)

    def test_colored_paper_does_not_become_a_white_ream_comparable(self):
        item = dict(family="papel", currency="PYG", unit="RESMA",
                    description="Papel tamaño A4 colores, 75 g/m², 500 hojas por resma")
        self.assertIsNone(normalize(item).denominator)
        item["description"] = "Papel tamaño A4 blanco, 75 g/m², 500 hojas por resma. Para copias a colores."
        self.assertEqual(normalize(item).denominator, 1)

    def test_equipment_and_disposable_cups_are_not_the_water_container(self):
        item = dict(family="agua", currency="PYG", unit="UNI",
                    description="Agua mineral sin gas en bidón de plástico de 20 litros con bebederos y vasos descartables")
        self.assertIsNone(normalize(item).denominator)

    def test_multiple_hp_variants_abstain_even_if_one_matches_a_known_code(self):
        item = dict(family="toner", currency="PYG", unit="UNI",
                    description="HP original negro 44A - 48A, 1000 páginas")
        self.assertIsNone(normalize(item).denominator)

    def test_explicit_aftermarket_prohibition_preserves_the_oem_sku(self):
        item = dict(family="toner", currency="PYG", unit="UNI",
                    description="Lexmark 56F4H00, original - no genérico - no compatible - no remanufacturado, negro 15.000 páginas")
        self.assertEqual(normalize(item).spec_key, "toner|56f4h00|original")

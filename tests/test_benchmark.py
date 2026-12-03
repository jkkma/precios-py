import json
from pathlib import Path
import tempfile
import unittest

from pipeline.evaluate import (
    event_time, input_rows, procurement_groups, build_records, audit_candidates,
    audit_metrics, evaluate, fit_fold,
)
from pipeline.normalize import normalize


def item(family, description, **overrides):
    return {"family": family, "description": description, "unit": "UNI", "currency": "PYG", **overrides}


def paper(**overrides):
    return item("papel", "Papel tamaño A4, gramaje 80 g/m², 500 hojas por resma. Color blanco. Apto para copias a color.", **overrides)


def line(index, **overrides):
    return paper(**{
        "id": str(index), "ocid": f"ocds-03ad3f-{450000 + index}-1",
        "buyer": f"Buyer {index % 3}", "quantity": 4, "price": 25000 + 100 * index,
        "tender_date": "2024-11-01", "award_date": "2024-11-15", "known_date": "2024-11-16",
        **overrides,
    })


class NormalizationTests(unittest.TestCase):
    def test_paper_explicit_ream_size_and_pack(self):
        self.assertEqual(normalize(paper()).denominator, 1)
        self.assertEqual(normalize(paper(presentation="Caja x 10 resmas")).denominator, 10)
        self.assertIsNone(normalize(paper(unit="resma", presentation="Caja x 10 resmas")).denominator)
        uncertain = item(
            "papel", "Caja papel tamaño A4. Con resma de 10 unidades. 80 g/m2.",
            specs="Resmas deberán contener 500 hojas y presentarse en cajas.",
        )
        self.assertIsNone(normalize(uncertain).denominator)
        self.assertIsNone(normalize(item("papel", "Papel A4 75 g/m2 y papel oficio 500 hojas")).denominator)

    def test_explicit_ream_may_ship_in_cartons(self):
        supplied = item(
            "papel", "Papel tamano A4", presentation="RESMA",
            specs="Resma de papel tamaño A4. Color Blanco. Gramaje: 75gr/m2. Las resmas deberán contener 500 hojas, y presentarse en cajas.",
        )
        self.assertEqual(normalize(supplied).spec_key, "papel|a4|75gsm")
        self.assertEqual(normalize(supplied).denominator, 1)
        self.assertIsNone(normalize({**supplied, "presentation": ""}).denominator)
        self.assertIsNone(normalize({**supplied, "description": "Caja papel A4 con resma de 10 unidades"}).denominator)

    def test_water_literal_volume_and_packs(self):
        water = item("agua", "Agua mineral sin gas en botella de plástico de 500 ml", presentation="Pack x 12 botellas")
        norm = normalize(water)
        self.assertEqual(norm.denominator, 6)
        self.assertEqual(norm.spec_key, "agua|mineral|sin_gas|botella|500ml|sin_modalidad|pet")
        self.assertIsNone(normalize({**water, "unit": "LT"}).denominator)
        self.assertIsNone(normalize(item("agua", "Bidón 20 litros de agua mineral sin gas")).denominator)
        twenty = item("agua", "Agua mineral sin gas en bidón de 20 litros, retornable", presentation="Bidón")
        self.assertEqual(normalize(twenty).denominator, 20)
        self.assertIsNone(normalize(item("agua", "Agua mineral con/sin gas en botella de 500 ml")).denominator)
        refill = item("agua", "Recarga de agua mineral sin gas en bidón de 20 (veinte) litros", presentation="Bidón")
        self.assertEqual(normalize(refill).denominator, 20)
        self.assertNotEqual(normalize(refill).spec_key, normalize(twenty).spec_key)

    def test_black_cartridge_model_and_variant(self):
        hp = normalize(item("toner", "Tóner original HP 85A CE285A color negro"))
        self.assertEqual(hp.spec_key, "toner|ce285a|original")
        lexmark = normalize(item("toner", "Tóner original Lexmark 60F4X00, negro"))
        self.assertEqual(lexmark.spec_key, "toner|60f4x00|original")
        licensed = "Toner genuino para impresora Lexmark MX610/611 (60F4X00) capacidad mínima de 20,000 copias, no consumibles recargados o tipo compatible"
        self.assertEqual(normalize(item("toner", licensed)).spec_key, "toner|60f4x00|original")
        conflicting_yield = licensed.replace("60F4X00", "56F4X00").replace("20,000", "21,000")
        self.assertIsNone(normalize(item("toner", conflicting_yield)).denominator)
        alt = normalize(item("toner", "Tóner compatible HP 85A negro, rendimiento 1.600 páginas"))
        self.assertEqual(alt.spec_key, "toner|ce285a|compatible|1600pag")
        self.assertIsNone(normalize(item("toner", "Unidad de imagen Lexmark 56F4X00 negro original")).denominator)
        self.assertIsNone(normalize(item("toner", "Tóner HP 83X CF283A negro original")).denominator)

    def test_diesel_price_requires_litres_or_abstains(self):
        unknown = item("diesel", "Gasoil tipo 3", opening_quantity=None, price=8000000)
        self.assertIsNone(normalize(unknown).denominator)
        self.assertEqual(normalize({**unknown, "unit": "LT"}).denominator, 1)
        row = {**line(1), **unknown, "unit": "LT", "award_unit": "UNI"}
        self.assertIsNone(build_records([row])[0][0]["price_normalized"])


class ReplayTests(unittest.TestCase):
    def test_date_precision_is_conservative_same_day(self):
        opening = event_time("2025-03-01T09:00:00-03:00")
        self.assertGreater(event_time("2025-03-01", last=True), opening)
        self.assertLess(event_time("2025-03-01T08:59:59-03:00", last=True), opening)

    def test_groups_include_repeat_calls_and_documented_related_calls(self):
        siblings = [
            line(10, ocid="ocds-03ad3f-459869-1", tender_title="Original"),
            line(11, ocid="ocds-03ad3f-459869-2", tender_title="Revised"),
            line(12, ocid="ocds-03ad3f-459869-2-3"),
            line(13, related_ocids=["ocds-03ad3f-459869-2-3"]),
            line(14),
        ]
        groups = procurement_groups(siblings)
        self.assertEqual(len({groups[str(number)] for number in range(10, 14)}), 1)
        self.assertNotEqual(groups["14"], groups["10"])

    def test_strictly_prior_prices_and_independent_peers(self):
        old = [line(n) for n in range(6)]
        related = line(7, ocid=old[0]["ocid"].removesuffix("-1") + "-2", known_date="2024-11-20")
        current = line(8, ocid=old[1]["ocid"].removesuffix("-1") + "-3",
                       tender_date="2024-12-01T11:15:00-03:00", award_date="2024-12-12", known_date="2024-12-13")
        same_day = line(9, known_date="2024-12-01")
        incorrect_units = line(10, award_unit="LT")
        future = line(11, known_date="2026-01-02")
        incompatible = line(12, opening_currency="USD")
        records = build_records([*old, related, current, same_day, incorrect_units, future, incompatible])[0]
        result = next(row for row in records if row["id"] == current["id"])
        self.assertEqual({row["id"] for row in result["peers"]}, {"2", "3", "4", "5", "7"})
        self.assertEqual(result["peer_count"], 5)
        self.assertEqual(result["baseline"], 25400)
        self.assertEqual(result["denominator"], 1)

    def test_same_exact_timestamp_is_not_visible(self):
        time = "2025-05-23T11:00:00-03:00"
        peer = line(1, known_date=time)
        current = line(2, tender_date=time, award_date="2025-05-26", known_date="2025-05-27")
        self.assertEqual(build_records([peer, current])[0][1]["peers"], [])

    def test_award_price_is_never_a_feature_of_its_own_case(self):
        old = [line(n) for n in range(6)]
        current = line(8, opening_quantity=None, quantity=10000, tender_date="2025-02-01",
                       award_date="2025-02-14", known_date="2025-02-15")
        first = build_records([*old, current])[0][-1]
        second = build_records([*old, {**current, "price": None, "reference": 1234}])[0][-1]
        self.assertEqual(first["features"], second["features"])
        self.assertEqual(first["baseline"], second["baseline"])
        self.assertIsNone(first["normalized_quantity"])
        self.assertNotEqual(first["price_normalized"], second["price_normalized"])

    def test_audit_checks_spec_and_price_denominator(self):
        lines = [line(1), line(2, presentation="Caja x 10 resmas")]
        samples = audit_candidates(lines)
        self.assertNotIn("price", samples[0])
        audited = audit_metrics({
            "reviewer": "Reviewer",
            "rows": [
                {"id": "1", "spec_key": "papel|a4|80gsm", "denominator": 1, "evidence": "500 sheets"},
                {"id": "2", "spec_key": "papel|a4|80gsm", "denominator": 1, "evidence": "denominator intentionally wrong"},
            ],
        }, build_records(lines)[0])
        self.assertEqual(audited["accepted_precision"], .5)
        self.assertEqual(audited["errors"][0]["actual_denominator"], 10)

    def test_evaluate_small_archive_falls_back_and_does_not_use_2026(self):
        lines = [line(n) for n in range(6)]
        lines.extend([
            line(8, tender_date="2025-02-01", award_date="2025-02-15", known_date="2025-02-16"),
            line(9, tender_date="2026-02-01", award_date="2026-02-15", known_date="2026-02-16"),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            source = output / "input.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in lines), encoding="utf-8")
            self.assertEqual(len(input_rows(source)), len(lines) - 1)
            evaluate(source, None, output)
            result = json.loads((output / "evaluation.json").read_text())
            self.assertEqual(result["model"]["fitted_windows"], [])
            self.assertEqual(result["deployment"]["method"], "trailing_median")
            self.assertEqual(result["windows"][1]["trailing"]["served_rows"], 1)
            self.assertFalse(result["calendar"]["final_2026_used"])
            records = json.loads((output / "benchmarks.json").read_text())
            self.assertEqual(records[-1]["method"], "trailing_median")

    def test_published_peer_only_history_never_becomes_a_target(self):
        historical = [{**line(n), "tender_date": None, "id": f"history-{n}"} for n in range(6)]
        historical[0]["description"] = "Papel A4 blanco 80 g/m². Resma de 500 hojas."
        current = line(8, tender_date="2024-12-01", award_date="2024-12-10", known_date="2024-12-11")
        historical[-1]["known_date"] = current["tender_date"]
        records, proxies, usable_history = build_records([current], historical)
        self.assertEqual(usable_history, 6)
        self.assertEqual(len(records), 1)
        self.assertEqual(len(proxies), 6)
        self.assertEqual(records[0]["peer_history_count"], 5)
        self.assertTrue(all(peer["source_kind"] == "peer_history" for peer in records[0]["peers"]))
        self.assertTrue(all(peer["description"] for peer in records[0]["peers"]))
        self.assertIsNotNone(records[0]["baseline"])

    def test_quantile_candidate_fits_and_calibrates_on_distinct_time_blocks(self):
        from datetime import date, timedelta

        rows = []
        start = date(2023, 1, 1)
        for n in range(180):
            day = start + timedelta(days=4 * n)
            rows.append(line(n, tender_date=day.isoformat(), award_date=(day + timedelta(days=1)).isoformat(),
                             known_date=(day + timedelta(days=2)).isoformat(), price=20000 + 100 * (n % 10) + 15 * n))
        records, _, _ = build_records(rows)
        predictions, fold, artifact = fit_fold(records, "validation_1", "2024-07-01", "2025-01-01", 90)
        self.assertGreaterEqual(fold["train_groups"], 20)
        self.assertGreaterEqual(fold["calibration_groups"], 10)
        self.assertGreaterEqual(len(predictions), 20)
        self.assertTrue(artifact and artifact["models"])
        self.assertTrue(all(0 < pred["low"] <= pred["point"] <= pred["high"] for pred in predictions.values()))

    def test_archive_proxy_features_exclude_current_award_and_quantities(self):
        base = [line(n, tender_date=None, id=f"archive-{n}") for n in range(6)]
        focus = line(12, tender_date=None, id="archive-focus", known_date="2024-12-23")
        original = build_records([], [*base, focus])[1]
        altered = build_records([], [*base, {
            **focus, "price": 4000000, "quantity": 555, "supplier": "Winning company",
            "awarded_brand": "Winning brand", "reference": 1,
        }])[1]
        original_focus = next(row for row in original if row["id"] == focus["id"])
        altered_focus = next(row for row in altered if row["id"] == focus["id"])
        self.assertNotEqual(original_focus["price_normalized"], altered_focus["price_normalized"])
        self.assertEqual(original_focus["features"], altered_focus["features"])
        self.assertNotIn("quantity", original_focus["features"])
        self.assertNotIn("buyer", original_focus["features"])

    def test_archive_candidate_never_fits_on_its_validation_labels(self):
        from datetime import date, timedelta

        start = date(2023, 1, 1)
        historical = [line(n, tender_date=None, id=f"archive-{n}",
                           award_date=(start + timedelta(days=3 * n)).isoformat(),
                           known_date=(start + timedelta(days=3 * n + 2)).isoformat())
                      for n in range(223)]
        _, proxies, _ = build_records([], historical)
        holdout = {row["id"] for row in proxies if row["split"] == "validation_1"}
        outputs, _, artifact = fit_fold(
            proxies, "validation_1", "2024-07-01", "2025-01-01", 180, experimental=True,
        )
        self.assertTrue(outputs)
        self.assertEqual(artifact["target"], "log_price")
        self.assertFalse(holdout.intersection(artifact["train_ids"] + artifact["calibration_ids"]))
        mutated = [{**row, "price_normalized": row["price_normalized"] * 10} if row["id"] in holdout else row
                   for row in proxies]
        rerun, _, _ = fit_fold(mutated, "validation_1", "2024-07-01", "2025-01-01", 180, experimental=True)
        self.assertEqual(outputs, rerun)


if __name__ == "__main__":
    unittest.main()

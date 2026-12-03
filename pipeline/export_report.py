"""Export the same historical replay and evaluation to the browser and Power BI."""
import csv
import json
from datetime import date, timedelta
from pathlib import Path

from pipeline.quote_catalog import catalog_cases, display_peer, evidence_links

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = {"papel": "Papel A4", "agua": "Agua envasada", "toner": "Tóner negro", "diesel": "Diésel"}
METHODS = {"quantile": "Modelo de cuantiles", "trailing_median": "Mediana histórica"}
REPORT_COLUMNS = [
    "id", "familia", "descripcion", "comprador", "fecha", "unidad", "presentacion",
    "divisor", "referencia_pyg", "adjudicado_unitario_pyg", "estimacion_unitaria_pyg",
    "inferior_pyg", "superior_pyg", "metodo", "motivo", "fuente_url", "convocatoria_url",
] + [f"par{i}_{field}" for i in (1, 2, 3) for field in ("precio", "comprador", "fecha", "url")]
METRIC_COLUMNS = ["ventana", "n", "error_modelo", "error_mediana", "mejora_relativa", "estado"]


def case_from(row, source, histories):
    peers = []
    for peer in row["peers"][:3]:
        if peer["id"] not in histories:
            raise ValueError(f"Unknown historical award {peer['id']}")
        peers.append(display_peer(peer, histories[peer["id"]]))
    raw_unit = source.get("presentation") or source.get("unit")
    if not raw_unit or str(raw_unit).strip().upper() in {"UNI", "UNIDAD", "EVENTO"}:
        raw_unit = "unidad de compra publicada"
    reason = row.get("reason") or ""
    if row.get("interval_kind") == "historical_percentiles":
        reason = "El rango muestra los percentiles 10 y 90 de los precios comparables publicados."
    links = evidence_links(source, row["source_url"])
    return {
        "id": row["id"], "family": FAMILIES[row["family"]], "title": row["description"],
        "product_id": row["family"], "product_label": FAMILIES[row["family"]],
        "buyer": source.get("buyer_name") or row["buyer"], "date": row["tender_date"][:10], "source_url": links["url"],
        "process_id": links["process_id"], "portal_url": links["portal_url"],
        "tender_url": row["tender_url"], "unit": (row.get("basis") or "").removeprefix("PYG por "),
        "raw_unit": raw_unit, "divisor": row["denominator"], "reference": source.get("reference"),
        "observed": row["price_normalized"], "estimate": row["point"], "low": row["low"], "high": row["high"],
        "peer_count": row.get("peer_count", len(peers)), "peer_buyer_count": row.get("peer_buyer_count"),
        "method": METHODS.get(row.get("method"), "Sin referencia"), "reason": reason, "peers": peers,
    }


def featured_cases(cases):
    """Include a supported example and an abstention for each family where available."""
    featured = []
    for family in FAMILIES.values():
        family_cases = [case for case in cases if case["family"] == family]
        for subset in (
            [c for c in family_cases if c["estimate"] is not None],
            [c for c in family_cases if c["estimate"] is None and c["divisor"] is not None],
            [c for c in family_cases if c["divisor"] is None],
        ):
            if subset:
                featured.append(max(subset, key=lambda c: (c["reference"] is not None, len(c["peers"]), c["date"], c["id"])))
    return sorted(featured, key=lambda c: (c["estimate"] is None, c["divisor"] is None))


def powerbi_row(case):
    row = dict(zip(REPORT_COLUMNS, (
        case["id"], case["family"], case["title"], case["buyer"], case["date"], case["unit"],
        case["raw_unit"], case["divisor"], case["reference"], case["observed"], case["estimate"],
        case["low"], case["high"], case["method"], case["reason"], case["source_url"], case["tender_url"],
    )))
    for idx, peer in enumerate(case["peers"], 1):
        row.update({f"par{idx}_precio": peer["price"], f"par{idx}_comprador": peer["buyer"],
                    f"par{idx}_fecha": peer["date"], f"par{idx}_url": peer["url"]})
    return row


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def summarize(report, cases):
    deploy = report["deployment"]["candidate_deployed"]
    folds = []
    for w in report["windows"]:
        m = w["candidate"]
        label = f'{w["start"][:7]} – {(date.fromisoformat(w["end_exclusive"]) - timedelta(days=1)).strftime("%Y-%m")}'
        folds.append({
            "label": label, "n": m["matched_rows"], "eligible": m["eligible_rows"],
            "trailing_served": w["trailing"]["served_rows"], "model_error": m["model_median_absolute_log_error"],
            "baseline_error": m["baseline_median_absolute_log_error"], "gain": m["relative_error_improvement"],
        })
    gates = report["gates"]
    gate_names = {
        "normalization_95_percent": "normalización validada",
        "served_50_percent_both_windows": "cobertura mínima del 50 %",
        "error_improvement_10_percent_both_windows": "mejora mínima del 10 % en ambas ventanas",
        "minimum_matched_support_both_windows": "suficientes compras independientes",
    }
    unmet = [gate_names.get(key, key) for key, passed in gates.items() if not passed]
    status = "Modelo de cuantiles habilitado" if deploy else "Mediana histórica como referencia"
    detail = (
        "La cobertura cuenta las líneas de convocatoria con suficiente evidencia. El error logarítmico se compara "
        "en las líneas que ambos métodos pudieron estimar. Un guion indica que no hubo suficientes casos."
    )
    if unmet:
        detail += " Quedaron pendientes estos criterios del piloto: " + ", ".join(unmet) + "."
    experiment = ""
    proxy = report.get("archive_backtest") or {}
    fitted = set(proxy.get("fitted_windows", []))
    for fold in proxy.get("windows", []):
        if fold["window"] in fitted:
            scored = fold["candidate"]["scored_rows"]
            eligible = fold["candidate"]["eligible_rows"]
            experiment = (
                f'El modelo experimental de árboles aprendió cuantiles de precio a partir de la ficha del '
                f'producto, la fecha y las compras anteriores. Se entrenó con {fold["train_rows"]} líneas '
                f'de {fold["train_groups"]} procesos y estimó {scored} de {eligible} precios en la primera '
                'ventana de prueba sobre fichas de adjudicación. Esta prueba se mide por separado de las convocatorias.'
            )
            break
    return {"status": status, "experiment": experiment, "served": sum(c["estimate"] is not None for c in cases),
            "total": len(cases), "detail": detail, "windows": folds}


def export(root=ROOT):
    data = root / "data"
    sources = {}
    with (data / "lines.jsonl").open(encoding="utf-8") as lines:
        for line in lines:
            if line.strip():
                row = json.loads(line)
                sources[row["id"]] = row
    benchmarks = json.loads((data / "benchmarks.json").read_text(encoding="utf-8"))
    evaluation = json.loads((data / "evaluation.json").read_text(encoding="utf-8"))
    histories = dict(sources)
    archive = []
    peer_manifest = data / "peer_sources.json"
    award_pages = json.loads(peer_manifest.read_text(encoding="utf-8")).get("award_pages", {}) if peer_manifest.exists() else {}
    with (data / "peer_history.jsonl").open(encoding="utf-8") as lines:
        for line in lines:
            archived = json.loads(line)
            archived["portal_url"] = award_pages.get(archived.get("release_id"))
            histories[archived["id"]] = archived
            archive.append(archived)
    cases = [
        case_from(row, sources[row["id"]], histories) for row in benchmarks
        if row["split"] in {"validation_1", "validation_2"} and row["family"] in evaluation["in_scope_families"]
    ]
    if not cases:
        raise ValueError("No eligible replay cases in the evaluation windows")
    metrics = summarize(evaluation, cases)
    cutoff = date.fromisoformat(evaluation["calendar"]["outcomes_before_exclusive"]) - timedelta(days=1)
    guided = catalog_cases(list(sources.values()), archive, histories)
    payload = {"as_of": cutoff.isoformat(), "cases": guided + featured_cases(cases), "metrics": metrics}
    (root / "site" / "data.json").write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False,
                                                        indent=2) + "\n", encoding="utf-8")
    write_csv(data / "powerbi.csv", REPORT_COLUMNS, map(powerbi_row, cases))
    write_csv(data / "powerbi_metricas.csv", METRIC_COLUMNS, (
        dict(zip(METRIC_COLUMNS, (w["label"], w["n"], w["model_error"], w["baseline_error"], w["gain"], metrics["status"])))
        for w in metrics["windows"]
    ))
    print(f'{len(cases)} casos exportados para Power BI; {len(payload["cases"])} ejemplos para el navegador.')


if __name__ == "__main__":
    export()

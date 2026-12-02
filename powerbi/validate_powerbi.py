#!/usr/bin/env python3
"""Validate the Spanish Power BI Project (PBIP: TMDL + PBIR) and CSV contract parity."""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

POWERBI_DIR = Path(__file__).resolve().parent
REPO_ROOT = POWERBI_DIR.parent
PROJECT_NAME = "ReferenciaPreciosDNCP"
SM_DIR = POWERBI_DIR / f"{PROJECT_NAME}.SemanticModel"
RPT_DIR = POWERBI_DIR / f"{PROJECT_NAME}.Report"

EXPECTED_POWERBI_COLS = [
    "id", "familia", "descripcion", "comprador", "fecha", "unidad", "presentacion",
    "divisor", "referencia_pyg", "adjudicado_unitario_pyg", "estimacion_unitaria_pyg",
    "inferior_pyg", "superior_pyg", "metodo", "motivo", "fuente_url", "convocatoria_url",
    "par1_precio", "par1_comprador", "par1_fecha", "par1_url",
    "par2_precio", "par2_comprador", "par2_fecha", "par2_url",
    "par3_precio", "par3_comprador", "par3_fecha", "par3_url",
]
EXPECTED_METRICS_COLS = ["ventana", "n", "error_modelo", "error_mediana", "mejora_relativa", "estado"]


def strip_quotes(token: str) -> str:
    token = token.strip()
    if len(token) >= 2 and token[0] == "'" and token[-1] == "'":
        return token[1:-1].replace("''", "'")
    return token


def parse_tmdl_model() -> tuple[dict[str, dict[str, set[str]]], set[str], list[str]]:
    errors: list[str] = []
    def_dir = SM_DIR / "definition"
    tables_dir = def_dir / "tables"

    # 1. Check required files
    for req in ["database.tmdl", "model.tmdl", "expressions.tmdl", "relationships.tmdl"]:
        if not (def_dir / req).is_file():
            errors.append(f"Missing TMDL file: {def_dir / req}")

    # 2. Validate database.tmdl starts with `database` declaration
    db_lines = (def_dir / "database.tmdl").read_text(encoding="utf-8").splitlines()
    if not db_lines or not db_lines[0].startswith("database"):
        errors.append("database.tmdl must start with a `database` object declaration")

    # 3. Parse model.tmdl refs
    model_text = (def_dir / "model.tmdl").read_text(encoding="utf-8")
    if "defaultPowerBIDataSourceVersion: powerBI_V3" not in model_text:
        errors.append("model.tmdl missing `defaultPowerBIDataSourceVersion: powerBI_V3`")
    ref_tables = {strip_quotes(m.group(1)) for m in re.finditer(r"^ref table (.+)$", model_text, re.MULTILINE)}

    # 4. Parse expressions.tmdl and ensure CarpetaDatos parameter exists
    expr_text = (def_dir / "expressions.tmdl").read_text(encoding="utf-8")
    expressions = {strip_quotes(m.group(1)) for m in re.finditer(r"^expression\s+('(?:[^']|'')+'|[^\s=]+)\s*=", expr_text, re.MULTILINE)}
    if "CarpetaDatos" not in expressions:
        errors.append("expressions.tmdl missing required source-folder parameter `CarpetaDatos`")
    if "IsParameterQuery=true" not in expr_text:
        errors.append("CarpetaDatos missing IsParameterQuery=true metadata")

    # 5. Parse tables/*.tmdl
    model_objects: dict[str, dict[str, set[str]]] = {}
    for tmdl_path in sorted(tables_dir.glob("*.tmdl")):
        lines = tmdl_path.read_text(encoding="utf-8").splitlines()
        table_name: str | None = None
        in_fence = False
        prev_was_doc = False
        cols: set[str] = set()
        measures: set[str] = set()
        source_cols: set[str] = set()

        for idx, line in enumerate(lines, 1):
            stripped = line.strip()
            if in_fence:
                if "```" in stripped:
                    in_fence = False
                prev_was_doc = False
                continue
            if line.startswith(" ") and not line.startswith("\t"):
                errors.append(f"{tmdl_path.name}:{idx}: leading spaces used instead of tabs")
            if stripped == "":
                if prev_was_doc:
                    errors.append(f"{tmdl_path.name}:{idx}: blank line immediately after /// description")
                prev_was_doc = False
                continue
            if stripped.startswith("///"):
                prev_was_doc = True
                continue
            prev_was_doc = False

            if line.startswith("table "):
                table_name = strip_quotes(line[len("table "):])
            elif line.startswith("\tcolumn "):
                col_decl = line[len("\tcolumn "):].split("=")[0].strip()
                cols.add(strip_quotes(col_decl))
            elif line.startswith("\tmeasure "):
                meas_decl = line[len("\tmeasure "):].split("=")[0].strip()
                measures.add(strip_quotes(meas_decl))
            elif line.startswith("\t\tsourceColumn: "):
                source_cols.add(line[len("\t\tsourceColumn: "):].strip())
            if stripped.endswith("```"):
                in_fence = True

        if in_fence:
            errors.append(f"{tmdl_path.name}: unclosed triple-backtick code fence")
        if not table_name:
            errors.append(f"{tmdl_path.name}: missing `table` declaration")
            continue
        model_objects[table_name] = {"columns": cols, "measures": measures, "sourceColumns": source_cols}

    # Check namespace collision between expressions and tables
    collisions = expressions & set(model_objects.keys())
    if collisions:
        errors.append(f"TMDL namespace collision between expressions and tables: {sorted(collisions)}")

    # Check ref table parity
    missing_refs = set(model_objects.keys()) - ref_tables
    extra_refs = ref_tables - set(model_objects.keys())
    if missing_refs:
        errors.append(f"model.tmdl missing `ref table` for: {sorted(missing_refs)}")
    if extra_refs:
        errors.append(f"model.tmdl references unknown tables: {sorted(extra_refs)}")

    # Check relationships reference valid tables/columns
    rel_text = (def_dir / "relationships.tmdl").read_text(encoding="utf-8")
    for side in ("fromColumn", "toColumn"):
        for m in re.finditer(rf"^\t{side}:\s*([^.\s]+)\.(.+)$", rel_text, re.MULTILINE):
            t = strip_quotes(m.group(1))
            c = strip_quotes(m.group(2))
            if t not in model_objects or c not in model_objects[t]["columns"]:
                errors.append(f"relationships.tmdl invalid {side}: {t}.{c}")

    # Check Casos contains all 29 contract columns
    if "Casos" in model_objects:
        missing_casos = [c for c in EXPECTED_POWERBI_COLS if c not in model_objects["Casos"]["columns"]]
        if missing_casos:
            errors.append(f"Casos.tmdl missing CSV contract columns: {missing_casos}")

    if "MetricasValidacion" in model_objects:
        missing_metrics = [c for c in EXPECTED_METRICS_COLS if c not in model_objects["MetricasValidacion"]["columns"]]
        if missing_metrics:
            errors.append(f"MetricasValidacion.tmdl missing CSV contract columns: {missing_metrics}")

    if "OfertaIngresada" not in model_objects or "OfertaPYG" not in model_objects["OfertaIngresada"]["columns"]:
        errors.append("Missing disconnected What-If numeric quote table OfertaIngresada[OfertaPYG]")

    return model_objects, expressions, errors


def collect_field_refs(node: object, refs: list[tuple[str, str, str]]) -> None:
    if isinstance(node, dict):
        for kind in ("Column", "Measure"):
            if kind in node and isinstance(node[kind], dict):
                expr = node[kind].get("Expression", {})
                sref = expr.get("SourceRef", {})
                entity = sref.get("Entity")
                prop = node[kind].get("Property")
                if entity and prop:
                    refs.append((kind, entity, prop))
        for val in node.values():
            collect_field_refs(val, refs)
    elif isinstance(node, list):
        for item in node:
            collect_field_refs(item, refs)


def validate_pbir_and_layout(model_objects: dict[str, dict[str, set[str]]]) -> list[str]:
    errors: list[str] = []

    # 1. Validate root PBIP, .platform, definition.pbism, definition.pbir
    pbip_path = POWERBI_DIR / f"{PROJECT_NAME}.pbip"
    pbip = json.loads(pbip_path.read_text(encoding="utf-8"))
    rpt_rel = pbip["artifacts"][0]["report"]["path"]
    if not (POWERBI_DIR / rpt_rel).is_dir():
        errors.append(f".pbip report path does not exist: {rpt_rel}")

    pbir = json.loads((RPT_DIR / "definition.pbir").read_text(encoding="utf-8"))
    sm_rel = pbir["datasetReference"]["byPath"]["path"]
    if not (RPT_DIR / sm_rel).resolve().is_dir():
        errors.append(f"definition.pbir byPath does not exist: {sm_rel}")

    json.loads((SM_DIR / "definition.pbism").read_text(encoding="utf-8"))
    json.loads((SM_DIR / ".platform").read_text(encoding="utf-8"))
    json.loads((RPT_DIR / ".platform").read_text(encoding="utf-8"))

    # 2. Validate report.json and registered theme files
    def_dir = RPT_DIR / "definition"
    json.loads((def_dir / "version.json").read_text(encoding="utf-8"))
    report = json.loads((def_dir / "report.json").read_text(encoding="utf-8"))
    for pkg in report.get("resourcePackages", []):
        pkg_type = pkg["type"]
        for item in pkg.get("items", []):
            res_path = RPT_DIR / "StaticResources" / pkg_type / item["path"]
            if not res_path.is_file():
                errors.append(f"Missing StaticResources file referenced in report.json: {res_path}")
            else:
                json.loads(res_path.read_text(encoding="utf-8"))

    # 3. Validate pages, visuals, field references, and zero overlaps
    pages_meta = json.loads((def_dir / "pages" / "pages.json").read_text(encoding="utf-8"))
    page_order = pages_meta.get("pageOrder", [])
    if not page_order:
        errors.append("pages.json has empty pageOrder")
    if pages_meta.get("activePageName") not in page_order:
        errors.append("pages.json activePageName not in pageOrder")

    for page_id in page_order:
        page_dir = def_dir / "pages" / page_id
        page = json.loads((page_dir / "page.json").read_text(encoding="utf-8"))
        pw, ph = page["width"], page["height"]
        if not isinstance(page.get("displayOption"), str):
            errors.append(f"page {page_id}: displayOption must be a string")

        boxes: list[tuple[str, float, float, float, float]] = []
        visual_files = sorted((page_dir / "visuals").glob("*/visual.json"))
        if not visual_files:
            errors.append(f"page {page_id}: no visuals found")

        for vf in visual_files:
            v = json.loads(vf.read_text(encoding="utf-8"))
            vname = v["name"]
            pos = v["position"]
            x1, y1 = pos["x"], pos["y"]
            x2, y2 = x1 + pos["width"], y1 + pos["height"]
            if x1 < 0 or y1 < 0 or x2 > pw or y2 > ph:
                errors.append(f"page {page_id} visual {vname}: out of canvas bounds ({x1},{y1})-({x2},{y2}) vs {pw}x{ph}")
            boxes.append((vname, x1, y1, x2, y2))

            # Verify every Column/Measure binding exists in TMDL
            refs: list[tuple[str, str, str]] = []
            collect_field_refs(v, refs)
            for kind, entity, prop in refs:
                if entity not in model_objects:
                    errors.append(f"{page_id}/{vname}: unknown table `{entity}`")
                elif kind == "Column" and prop not in model_objects[entity]["columns"]:
                    errors.append(f"{page_id}/{vname}: unknown column `{entity}[{prop}]`")
                elif kind == "Measure" and prop not in model_objects[entity]["measures"]:
                    errors.append(f"{page_id}/{vname}: unknown measure `{entity}[{prop}]`")

        # Check pairwise visual overlaps
        for i in range(len(boxes)):
            n1, ax1, ay1, ax2, ay2 = boxes[i]
            for j in range(i + 1, len(boxes)):
                n2, bx1, by1, bx2, by2 = boxes[j]
                if ax1 < bx2 and ax2 > bx1 and ay1 < by2 and ay2 > by1:
                    errors.append(f"page {page_id}: visual overlap between {n1} and {n2}")

    return errors


def validate_csv_contracts() -> tuple[list[str], str]:
    errors: list[str] = []
    notes: list[str] = []
    pbi_csv = REPO_ROOT / "data" / "powerbi.csv"
    met_csv = REPO_ROOT / "data" / "powerbi_metricas.csv"

    if pbi_csv.is_file():
        with pbi_csv.open(encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != EXPECTED_POWERBI_COLS:
                errors.append(f"data/powerbi.csv headers mismatch: {reader.fieldnames}")
            rows = list(reader)
            notes.append(f"data/powerbi.csv verified ({len(rows)} rows, 29 exact columns)")
    else:
        notes.append("data/powerbi.csv not present yet (contract verified against TMDL)")

    if met_csv.is_file():
        with met_csv.open(encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != EXPECTED_METRICS_COLS:
                errors.append(f"data/powerbi_metricas.csv headers mismatch: {reader.fieldnames}")
            rows = list(reader)
            notes.append(f"data/powerbi_metricas.csv verified ({len(rows)} rows, 6 exact columns)")
    else:
        notes.append("data/powerbi_metricas.csv not present yet (contract verified against TMDL)")

    return errors, "; ".join(notes)


def main() -> int:
    model_objects, expressions, tmdl_errors = parse_tmdl_model()
    pbir_errors = validate_pbir_and_layout(model_objects)
    csv_errors, csv_note = validate_csv_contracts()

    all_errors = tmdl_errors + pbir_errors + csv_errors
    if all_errors:
        print("VALIDATION FAILED:")
        for err in all_errors:
            print(f"  - {err}")
        return 1

    total_measures = sum(len(v["measures"]) for v in model_objects.values())
    total_columns = sum(len(v["columns"]) for v in model_objects.values())
    print(f"OK: PBIP validated ({len(model_objects)} tables, {total_columns} columns, {total_measures} measures, {len(expressions)} expressions)")
    print(f"OK: {csv_note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

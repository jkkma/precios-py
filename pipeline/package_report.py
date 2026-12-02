"""Create an offline buyer demo and a portable Power BI project with its source CSVs."""
from pathlib import Path
import json
import re
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

ROOT = Path(__file__).resolve().parents[1]


def portable_html(root):
    site = root / "site"
    template = (site / "index.html").read_text(encoding="utf-8")
    css = (site / "styles.css").read_text(encoding="utf-8")
    script = (site / "app.js").read_text(encoding="utf-8")
    data = json.loads((site / "data.json").read_text(encoding="utf-8"))
    # A source description may contain HTML, including a literal script closing tag.
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    template, linked_styles = re.subn(r'<link rel="stylesheet" href="styles\.css"\s*/?>',
                                      lambda _: f"<style>\n{css}</style>", template)
    template, linked_scripts = re.subn(r'<script src="app\.js" defer></script>', "", template)
    if (linked_styles, linked_scripts) != (1, 1):
        raise ValueError("Expected one stylesheet and application script in the HTML template")
    inline = f'<script id="report-data" type="application/json">{encoded}</script>\n<script>\n{script}</script>'
    return template.replace("</body>", inline + "\n</body>")


def package(root=ROOT):
    destination = root / "dist"
    destination.mkdir(exist_ok=True)
    (destination / "Referencia-de-precios.html").write_text(portable_html(root), encoding="utf-8")
    project = root / "powerbi"
    if not list(project.glob("*.pbip")):
        raise ValueError("No Power BI project entry point in powerbi/")
    files = sorted(p for p in project.rglob("*") if p.is_file() and ".pbi" not in p.parts)
    files += [root / "data/powerbi.csv", root / "data/powerbi_metricas.csv"]
    with ZipFile(destination / "Precios-PY-Power-BI.zip", "w", compression=ZIP_DEFLATED) as archive:
        for path in files:
            member = ZipInfo(path.relative_to(root).as_posix(), (2026, 1, 1, 0, 0, 0))
            member.compress_type = ZIP_DEFLATED
            archive.writestr(member, path.read_bytes())


if __name__ == "__main__":
    package()

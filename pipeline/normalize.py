"""Normalize prices and quantities using the opening item and its priced unit."""

from dataclasses import dataclass
import math
import re
import unicodedata


@dataclass(frozen=True)
class Normalization:
    spec_key: str | None
    denominator: float | None
    basis: str | None
    reason: str | None = None


def canon(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def specification_text(value):
    if isinstance(value, dict):
        return ". ".join(f"{key}: {specification_text(part)}" for key, part in value.items())
    if isinstance(value, (tuple, list)):
        return ". ".join(map(specification_text, value))
    return str(value or "")


def positive(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def specification_number(value):
    # Specification fields are Spanish prose and use decimal commas. The files
    # provide price/quantity JSON numbers, parsed separately by positive().
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", value):
        return float(re.sub(r"[.,]", "", value))
    return float(value.replace(",", "."))


def captures(pattern, value):
    return {specification_number(number) for number in re.findall(pattern, value)}


def unsupported(reason):
    return Normalization(None, None, None, reason)


def unit_type(value):
    unit = canon(value).strip(".")
    for unit_kind, tokens in {
        "single": {"unidad", "unidades", "unidad de medida", "uni", "und", "un", "u", "ea", "c62", "piece", "pza", "pieza"},
        "bottle": {"botella", "botellas", "bidon", "bidones", "botellon", "botellones", "envase", "envases", "garrafa"},
        "ream": {"resma", "resmas", "rma", "rm"},
        "sheet": {"hoja", "hojas", "sheet", "sheets", "pliego"},
        "pack": {"caja", "cajas", "cja", "cx", "box", "paquete", "paquetes", "paq", "pack", "bulto", "fardo", "estuche"},
        "cartridge": {"cartucho", "cartuchos"},
        "liter": {"l", "lt", "lts", "ltr", "litro", "litros"},
    }.items():
        if unit in tokens:
            return unit_kind
    if re.match(r"^(?:cajas?|cjas?|paquetes?|packs?|fardos?|bultos?)\s*(?:de|x|por|\d)", unit):
        return "pack"
    return None


PACK_WORD = r"(?:cajas?|cjas?|paquetes?|packs?|fardos?|bultos?)"
COUNT = r"([1-9]\d{0,3})"
NUMBER = r"(\d+(?:[.,]\d+)?)"
NON_ITEM_PRESENTATIONS = {"evento", "por evento", "global", "lote", "servicio"}


def pack_counts(text, noun):
    return captures(
        rf"\b{PACK_WORD}\s*(?:de|x|por|con|c/|contiene|:)??\s*{COUNT}\s*(?:{noun})\b",
        text,
    ) | captures(rf"\b{COUNT}\s*(?:{noun})\s+(?:por|en cada)\s+{PACK_WORD}\b", text)


def normalize_paper(text, unit, description, presentation):
    if not re.search(r"\ba\s*[- ]?\s*4\b|\b210\s*[x×]\s*297\s*mm\b", text):
        return unsupported("Falta identificar el tamaño A4.")
    if re.search(r"\bfotografic|\badhesiv|\bsatinad|\btermic|\bautocopi|\bcoloread[ao]s?\b|\bcolor\s*:?\s*(?:amarillo|rojo|rosado|azul|verde|negro|variado|surtido)\b|\bcartulina|\breciclad|\bbristol|\b(?:oficio|legal|carta)\b|\b(?:a3|a5)\b", text) or re.search(
        r"\b(?:papel|resmas?|a\s*[- ]?\s*4)\s+(?:de\s+)?colores\b|\bcolores\s+(?:variados|surtidos)\b", text,
    ):
        return unsupported("El papel reúne otros tamaños o una terminación distinta de papel blanco estándar.")
    weights = captures(r"\b(\d{2,3})(?:[.,]0+)?\s*(?:g\s*/\s*m(?:\s*\^?\s*2)?|g\s*m2|gsm|gms|grs?\.?\s*(?:/\s*m(?:2)?|por\s+m(?:2)?|\b)|gramos?\b)", text)
    if len(weights) != 1 or not 60 <= min(weights, default=0) <= 120:
        return unsupported("Falta un gramaje único y verificable para el papel A4.")
    gsm = int(weights.pop())

    ream_presentation = (
        unit == "ream" or unit == "single" and unit_type(presentation) == "ream"
    ) and not re.search(rf"\b{PACK_WORD}\b", description)
    package_text = text
    if ream_presentation:
        # An explicit priced ream can still be shipped in a larger carton.
        package_text = re.sub(
            rf"\b(?:presentarse|embalarse|empacarse|entregarse|enviarse)\s+en\s+{PACK_WORD}"
            rf"(?:\s+(?:con|de|x)\s*{COUNT}\s*resmas?)?\b", "", text,
        )
    reams = pack_counts(package_text, r"resmas?")
    sheets = captures(rf"\b{NUMBER}\s*(?:hojas?|folios?)\b", text)
    ream_product = re.search(r"\bresmas?\b", text)
    if unit == "sheet":
        if reams or ream_product or any(n != 1 for n in sheets):
            return unsupported("La unidad dice hoja y la presentación indica un paquete.")
        denominator = 1 / 500
    elif len(sheets) != 1 or not 1 <= min(sheets, default=0) <= 10000 or len(reams) > 1:
        return unsupported("Falta un número único de hojas o un desglose claro por resma.")
    else:
        sheet_count = sheets.pop()
        if unit == "ream" and reams:
            return unsupported("La unidad dice resma y la presentación indica varias resmas por caja.")
        if not reams and ream_product and (unit == "pack" or re.search(rf"\b{PACK_WORD}\b", package_text)):
            return unsupported("Falta la cantidad de resmas por caja.")
        if unit not in {"single", "ream", "pack"}:
            return unsupported("Falta identificar la unidad de compra del papel.")
        denominator = sheet_count * (next(iter(reams)) if reams else 1) / 500
    return Normalization(f"papel|a4|{gsm}gsm", denominator, "PYG por 500 hojas A4")


def normalize_water(text, unit, presentation):
    if re.search(r"\bsaborizad|\bsabor\b|\bdestilad|\bdesminerali|\bdispensador|\bbebederos?\b", text):
        return unsupported("El ítem incluye un tipo de agua o un equipo fuera de la comparación.")
    carbonation_free = bool(re.search(r"\bsin\s+gas\b|\bno\s+gasificad", text))
    carbonation_text = re.sub(r"\b(?:sin\s+gas|no\s+gasificad[ao])\b", "", text)
    carbonation = bool(re.search(r"\bcon\s+gas\b|\bgasificad", carbonation_text))
    if re.search(r"\bcon\s*[/o-]\s*sin\s+gas\b|\bsin\s*[/o-]\s*con\s+gas\b", text):
        carbonation_free = carbonation = True
    if carbonation_free == carbonation:
        return unsupported("Falta confirmar si el agua es con gas o sin gas.")
    water_type = "mineral" if re.search(r"\bmineral(?:es)?\b", text) else "potable"
    if water_type == "potable" and not re.search(r"\bagua\s+(?:potable|purificada|tratada|de\s+mesa)\b", text):
        return unsupported("Falta confirmar si el agua es mineral, potable o purificada.")
    bottles = bool(re.search(r"\bbotell(?:a|as|ita|itas)\b", text))
    jugs = bool(re.search(r"\b(?:bidon(?:es)?|botellon(?:es)?|garrafas?)\b", text))
    containers = bool(re.search(r"\b(?:envases?|pet)\b", text))
    if bottles and jugs or not (bottles or jugs or containers or unit == "bottle"):
        return unsupported("Falta distinguir el tipo de envase del agua.")
    written_number = r"(?:\s*\([a-z ]+\))?"
    volume_ml = captures(rf"\b{NUMBER}{written_number}\s*(?:ml|cc|cm3|mililitros?)\b", text)
    volume_ml |= {
        1000 * specification_number(volume)
        for volume in re.findall(rf"\b{NUMBER}{written_number}\s*(?:l|lt|lts|ltr|litros?)\b", text)
    }
    if len(volume_ml) != 1 or not 100 <= min(volume_ml, default=0) <= 25000:
        return unsupported("Falta un volumen único por envase.")
    ml = volume_ml.pop()
    container = "bidon" if jugs else "botella" if bottles else "envase"
    disposable = bool(re.search(r"\b(?:descartables?|desechables?|no\s+retornables?|un\s+solo\s+uso)\b", text))
    returnables = re.sub(r"\bno\s+retornables?\b", "", text)
    recharge = bool(re.search(r"\brecargas?\b|\bintercambio\s+(?:de\s+)?(?:bidon|envase)", returnables))
    includes_container = bool(re.search(r"\b(?:bidon(?:es)?|envase(?:s)?)\s+nuevos?\b|\bincluye\s+(?:el\s+)?(?:bidon|envase)", returnables))
    returnable = bool(re.search(r"\bretornables?\b", returnables))
    if (disposable and (returnable or recharge) or recharge and includes_container
            or (container == "bidon" or ml >= 10000) and not (disposable or returnable or recharge or includes_container)):
        return unsupported("Falta confirmar si el precio incluye un envase nuevo o una recarga retornable.")
    packaging = (
        "recarga" if recharge else "descartable" if disposable else "con_envase" if includes_container
        else "retornable" if returnable else "sin_modalidad"
    )
    material = "vidrio" if re.search(r"\bvidrio\b|\bcristal\b", text) else "pet" if re.search(r"\bpet\b|\bplastic[oa]", text) else "sin_material"
    counts = pack_counts(text, r"botellas?|botellitas?|botellon(?:es)?|bidon(?:es)?|unidades?|envases?|u\.?|und|uni")
    counts |= captures(rf"\b(?:presentacion|{PACK_WORD})\s*(?:de|x|por|con|c/|:)??\s*{COUNT}\s*[x×]\s*\d+(?:[.,]\d+)?\s*(?:ml|cc|l|lt|lts|litros?)\b", text)
    presentation_unit = unit_type(presentation)
    if len(counts) > 1 or counts and {unit, presentation_unit} & {"bottle", "liter"}:
        return unsupported("La cantidad de envases por unidad de compra es ambigua.")
    if (unit == "pack" or presentation_unit == "pack") and not counts:
        return unsupported("Falta la cantidad de botellas por paquete.")
    if unit not in {"single", "bottle", "pack", "liter"}:
        return unsupported("Falta identificar la unidad de compra del agua.")
    count = next(iter(counts), 1)
    if unit == "single" and not counts:
        if re.search(rf"\b{PACK_WORD}\b", text):
            return unsupported("Falta la cantidad de envases del paquete.")
        if presentation_unit != "bottle" and not re.search(
            r"\b(?:botellas?|botellitas?|bidon(?:es)?|garrafas?|envases?)\s+individual(?:es)?\b"
            r"|\b(?:precio|unidad de compra)\s+por\s+(?:botella|botellita|bidon|garrafa|envase)\b", text,
        ):
            return unsupported("Falta confirmar si el precio corresponde a un envase individual o a un paquete.")
    denominator = 1 if unit == "liter" else count * ml / 1000
    gas = "con_gas" if carbonation else "sin_gas"
    return Normalization(
        f"agua|{water_type}|{gas}|{container}|{ml:g}ml|{packaging}|{material}",
        denominator,
        "PYG por litro",
    )


# Manufacturer cartridge codes. Map sufficiently identifying legacy aliases
# without collapsing high-yield, region-specific, or distinct printer models.
TONER_ALIASES = {
    "12a": "q2612a", "35a": "cb435a", "36a": "cb436a", "48a": "cf248a",
    "49a": "q5949a", "53a": "q7553a", "55a": "ce255a", "55x": "ce255x",
    "62a": "c8061a", "78a": "ce278a", "79a": "cf279a", "80a": "cf280a", "80x": "cf280x",
    "83a": "cf283a", "83x": "cf283x", "85a": "ce285a",
    "87a": "cf287a", "87x": "cf287x", "90a": "ce390a", "90x": "ce390x",
    "05a": "ce505a", "05x": "ce505x", "17a": "cf217a", "26a": "cf226a", "26x": "cf226x",
    "30a": "cf230a", "30x": "cf230x", "58a": "cf258a", "58x": "cf258x",
    "59a": "cf259a", "59x": "cf259x", "76a": "cf276a", "76x": "cf276x",
    "105a": "w1105a", "106a": "w1106a", "107a": "w1107a",
    "134a": "w1340a", "134x": "w1340x", "135a": "w1350a", "135x": "w1350x",
    "136a": "w1360a", "136x": "w1360x", "151a": "w1510a", "151x": "w1510x",
}
TONER_CODES = re.compile(
    r"\b(?:[a-z]{1,2}\s*[- ]?\s*\d{3,4}[a-z]{1,2}|(?:tn|tk|mlt|d)\s*[- ]?\s*[dt]?\s*\d{3,4}[a-z]?|\d{2}f\d[a-z0-9]\d{2}|106r\d{4,5}|006r\d{4,5}|(?:crg|cartridge|canon)\s*[- ]?\s*\d{3}(?:h|ii)?)\b",
)
HP_PRODUCT_CODE = re.compile(r"^(?:c|q|w|cb|cc|ce|cf|cz)\d{3,4}[a-z]$")


def toner_models(text):
    models = set()
    for match in TONER_CODES.finditer(text):
        model = re.sub(r"[-\s]", "", match.group())
        if HP_PRODUCT_CODE.fullmatch(model) or re.fullmatch(r"\d{2}f\d[a-z0-9]\d{2}", model) or model.startswith(("tn", "tk", "mlt", "d", "106r", "006r")) or re.fullmatch(r"c(?:rg|artridge|anon)\d{3}(?:h|ii)?", model):
            model = re.sub(r"^(?:cartridge|canon)", "crg", model)
            models.add(model)
    if re.search(r"\bhp\b|\bhewlett", text) or any(HP_PRODUCT_CODE.fullmatch(model) for model in models):
        models.update(TONER_ALIASES[alias] for alias in re.findall(r"\b\d{2,3}[ax]\b", text) if alias in TONER_ALIASES)
    return models


# Product specifications verify both exact SKUs are monochrome and rated at 20,000 pages.
# https://www.lexmark.com/en_xc/printers/supply/7651/604X-Extra-High-Yield-Return-Program-Toner-Cartridge
# https://www.lexmark.com/en_xc/printers/supply/11862/Lexmark-56F4X00-Black-Extra-High-Yield-Return-Program-Toner-
LEXMARK_BLACK_YIELD = {"60f4x00": 20000, "56f4x00": 20000}


def normalize_toner(text, unit):
    if re.search(r"\b(?:unidad de imagen|imaging unit|tambor|drum|fusor|recarga|polvo|chip|tinta|magenta|amarill[oa]|cyan|cian|tricolor|multicolor|colores)\b", text):
        return unsupported("La descripción incluye consumibles distintos de un cartucho negro.")
    # Multiple HP capacity/region variants in one line leave the priced cartridge unresolved.
    variants = set(re.findall(r"\b\d{2,3}[ax]\b", text))
    if len(variants) > 1 and re.search(r"\bhp\b|\bhewlett", text):
        return unsupported("La ficha menciona más de una variante del cartucho HP.")
    models = toner_models(text)
    if len(models) != 1:
        return unsupported("Falta un código único del cartucho y su variante.")
    model = models.pop()

    if model not in LEXMARK_BLACK_YIELD and not re.search(r"\b(?:negro|black|monocrom(?:o|atico|atica))\b", text):
        return unsupported("Falta confirmar que el cartucho de tóner es negro.")
    # “No se admiten consumibles recargados o compatibles” excludes aftermarket types.
    restrictions = re.sub(
        r"\b(?:no\s+(?:se\s+admiten\s+|se\s+aceptan\s+)?(?:consumibles?\s+)?|sin\s+)"
        r"(?:recargados?|remanufacturados?|reciclados?|compatibles?)"
        r"(?:\s+(?:o|ni|y)\s+(?:tipo\s+)?(?:recargados?|remanufacturados?|reciclados?|compatibles?))*\b",
        "", text,
    )
    # Prohibitions may be repeated individually, e.g. "original - no genérico - no compatible".
    restrictions = re.sub(
        r"\bno\s+(?:son\s+|seran\s+)?(?:aceptad[oa]s?\s+)?(?:productos?\s+)?"
        r"(?:generic[oa]s?|alternativ[oa]s?|compatibles?|remanufacturad[oa]s?|remanofacturad[oa]s?|"
        r"recargad[oa]s?|reciclad[oa]s?|reacondicionad[oa]s?)"
        r"(?:\s*[,/]?\s*(?:y/o\s+|ni\s+|o\s+|y\s+)?"
        r"(?:generic[oa]s?|alternativ[oa]s?|compatibles?|remanufacturad[oa]s?|recargad[oa]s?))*\b",
        "", restrictions,
    )
    remanufactured = bool(re.search(r"\b(?:remanufacturad|reciclad|reacondicionad)", restrictions))
    compatible = bool(re.search(r"\b(?:no\s+original|generico|alternativo|compatibles?)\b", restrictions))
    oem = bool(re.search(r"\b(?:original(?:es)?|genuinos?|oem)\b", text))
    if re.search(r"\boriginal\s+(?:o|y)\s+compatible\b|\bcompatible\s+(?:u|o|y)\s+original\b", text):
        return unsupported("La especificación permite cartuchos originales y compatibles.")
    if remanufactured:
        kind = "remanufacturado"
    elif compatible:
        kind = "compatible"
    elif oem:
        kind = "original"
    else:
        return unsupported("Falta confirmar si el tóner es original, compatible o remanufacturado.")
    yield_pages = captures(rf"\b{NUMBER}\s*(?:paginas?|pags?\.?|impresiones?|copias?)\b", text)
    if kind == "original" and model in LEXMARK_BLACK_YIELD:
        if (yield_pages and max(yield_pages) > LEXMARK_BLACK_YIELD[model]
                and re.search(r"\bminim[oa]\b|\bal\s+menos\b", text)):
            return unsupported("El rendimiento mínimo del pliego supera la ficha del cartucho original indicado.")
    if len(yield_pages) > 1 or kind != "original" and (not yield_pages or min(yield_pages) < 100):
        return unsupported("Falta un rendimiento único en páginas para el cartucho compatible o remanufacturado.")
    yield_key = f"|{next(iter(yield_pages)):g}pag" if kind != "original" else ""

    counts = pack_counts(text, r"cartuchos?|toners?|unidades?|und|uni")
    if len(counts) > 1 or unit == "cartridge" and counts:
        return unsupported("La cantidad de cartuchos por unidad de compra es ambigua.")
    if unit == "pack" and not counts:
        return unsupported("Falta la cantidad de cartuchos por caja.")
    if unit not in {"single", "cartridge", "pack"}:
        return unsupported("Falta identificar la unidad de compra del tóner.")
    if unit == "single" and not counts and re.search(rf"\b(?:{PACK_WORD}|kit|juego)\b", text):
        return unsupported("Falta la cantidad de cartuchos por paquete.")
    count = next(iter(counts), 1)
    return Normalization(f"toner|{model}|{kind}{yield_key}", count, "PYG por cartucho negro")


def normalize(row):
    raw_unit = row.get("opening_unit", row.get("unit"))
    evidence = canon(" . ".join(specification_text(row.get(key)) for key in ("description", "presentation", "specs")))
    if not evidence.replace(".", "").strip():
        return unsupported("Falta la descripción pública inicial del ítem.")
    # A bottle mentioned in an event description does not establish the priced unit.
    if canon(row.get("presentation")) in NON_ITEM_PRESENTATIONS:
        return unsupported("La presentación incluye un evento, lote o servicio sin precio individual verificable.")
    unit = unit_type(raw_unit)
    text = f"{evidence} . {canon(raw_unit)}"
    currency = canon(row.get("opening_currency", row.get("currency")))
    if currency not in {"pyg", "gs", "gs.", "guarani", "guaranies"}:
        return unsupported("La moneda de apertura no es guaraní paraguayo verificable.")
    match row.get("family"):
        case "papel":
            return normalize_paper(text, unit, canon(row.get("description")), canon(row.get("presentation")))
        case "agua":
            return normalize_water(text, unit, canon(row.get("presentation")))
        case "toner":
            return normalize_toner(text, unit)
        case "diesel":
            if unit != "liter":
                return unsupported("La unidad no permite verificar el volumen de diésel por precio publicado.")
            grade = re.findall(r"\b(?:gasoil|diesel)\s*[-–:]?\s*(?:tipo\s+|grado\s+)?(iii|ii|i|\d{1,2})\b", text)
            grades = {{"i": "1", "ii": "2", "iii": "3"}.get(value, value) for value in grade}
            if len(grades) != 1:
                return unsupported("Falta identificar un grado único de diésel.")
            return Normalization(f"diesel|grado_{grades.pop()}", 1, "PYG por litro")
    return unsupported("La familia no se encuentra en el alcance del piloto.")

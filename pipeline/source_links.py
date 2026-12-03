"""Validate readable DNCP links against the source procurement identifier."""

import re
from urllib.parse import urlsplit


def process_id(ocid):
    match = re.fullmatch(r"ocds-[a-z0-9]+-(\d+)(?:-\d+)*", ocid or "", flags=re.IGNORECASE)
    return match[1] if match else None


def award_page(url, ocid):
    if not url:
        return None
    parsed = urlsplit(url)
    procurement = process_id(ocid)
    if (procurement and parsed.scheme == "https" and parsed.netloc == "www.contrataciones.gov.py"
            and re.fullmatch(rf"/licitaciones/adjudicacion/{procurement}(?:-[^/]+)?/resumen-adjudicacion\.html", parsed.path)):
        return url
    return None

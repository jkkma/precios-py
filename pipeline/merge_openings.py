"""Combine DNCP API and archive openings into a deterministic, auditable corpus."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import unicodedata
from urllib.parse import urlparse


DNCP_HOST = "www.contrataciones.gov.py"
CUTOFF_YEAR = 2026
AWARD_PROOF = {
    "verified_ocds_release_upper_bound": 3,
    "dated_single_release_record": 2,
    "published_compiled_award_snapshot": 1,
}
OPENING_VALUE_FIELDS = (
    "description", "specs", "presentation", "unit", "opening_currency",
    "quantity", "reference", "tax_basis",
)
OUTCOME_VALUE_FIELDS = ("family", "code", "currency", "price", "award_unit", "awarded_quantity")
AWARD_OUTPUT_FIELDS = (
    "award_unit", "awarded_quantity", "currency", "price", "known_date",
    "known_date_basis", "known_date_url", "record_url", "peer_history_id",
)


def required_timestamp(value):
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None or result.year >= CUTOFF_YEAR:
        raise ValueError("Expected an offset-aware historical timestamp")
    return result


def official_link(value):
    url = urlparse(value)
    return url.scheme == "https" and url.netloc == DNCP_HOST


@dataclass(frozen=True)
class Observation:
    source: str
    row: dict
    identity: tuple[str, str, str]
    opened: datetime
    award_day: date
    award_timestamp: datetime | None
    known: datetime

    @classmethod
    def read(cls, source, row):
        identity = tuple(row[field] for field in ("ocid", "award_id", "item_id"))
        if not all(isinstance(value, str) and value.strip() for value in identity):
            raise ValueError("Missing OCID, award ID, or item ID")
        opened = required_timestamp(row["tender_date"])
        known = required_timestamp(row["known_date"])
        award_value = row["award_date"]
        award_timestamp = required_timestamp(award_value) if len(award_value) > 10 else None
        award_day = award_timestamp.date() if award_timestamp else date.fromisoformat(award_value)
        if not opened.date() <= award_day <= known.date() or opened >= known:
            raise ValueError("Opening, award, and publication dates are out of order")
        if award_timestamp and not opened < award_timestamp <= known:
            raise ValueError("Opening, award, and publication timestamps are out of order")
        if not isinstance(row["price"], (int, float)) or isinstance(row["price"], bool):
            raise ValueError("Expected a numeric award price")
        price = Decimal(str(row["price"]))
        if not price.is_finite() or price <= 0:
            raise ValueError("Expected a positive finite award price")
        for field in ("family", "code", "currency", "award_unit"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"Missing award field {field}")
        if "opening_quantity" in row and row["opening_quantity"] != row.get("quantity"):
            raise ValueError("Opening quantity disagrees with its alias")
        if not all(official_link(row[field]) for field in ("tender_url", "source_url", "known_date_url")):
            raise ValueError("Opening and award evidence must link to official DNCP sources")
        if row.get("known_date_basis") not in AWARD_PROOF or row.get("feature_basis") not in {
            "opening_ocds_release", "dated_original_pbc",
        }:
            raise ValueError("Missing recognized opening or award evidence")
        return cls(source, row, identity, opened, award_day, award_timestamp, known)


def read_input(name, rows_path, manifest_path):
    payload = rows_path.read_bytes()
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    digest = sha256(payload).hexdigest()
    if manifest.get("source_sha256") != digest:
        raise ValueError(f"{name} row digest differs from the source manifest")
    observations = []
    for line_number, line in enumerate(payload.splitlines(), 1):
        if not line.strip():
            continue
        try:
            observations.append(Observation.read(name, json.loads(line)))
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{rows_path}:{line_number}: {error}") from error
    if len(observations) != manifest.get("observations"):
        raise ValueError(f"{name} input count differs from the source manifest")
    return observations, {
        "file": rows_path.name,
        "sha256": digest,
        "observations": len(observations),
        "manifest": manifest_path.name,
        "manifest_sha256": sha256(manifest_bytes).hexdigest(),
    }


def value_key(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return Decimal(str(value))
    if isinstance(value, str):
        return " ".join(unicodedata.normalize("NFC", value).casefold().split())
    return value


def conflicting_values(observations, field):
    values = {
        key for obs in observations
        if (key := value_key(obs.row.get(field))) not in (None, "")
    }
    return len(values) > 1


def opening_priority(obs):
    row = obs.row
    return (
        row["feature_basis"] == "opening_ocds_release",
        row.get("opening_join_basis") in ("opening_ocds_item_id", "pbc_ordinal_and_exact_description"),
        bool(row.get("document_sha256") and row.get("tender_archive_url")),
        sum(row.get(key) not in (None, "") for key in OPENING_VALUE_FIELDS),
        obs.source,
        json.dumps(row, ensure_ascii=False, sort_keys=True),
    )


def award_priority(obs):
    return (
        -AWARD_PROOF[obs.row["known_date_basis"]],
        obs.known,
        obs.source,
        json.dumps(obs.row, ensure_ascii=False, sort_keys=True),
    )


def merge_identity(observations):
    precise_awards = {obs.award_timestamp for obs in observations if obs.award_timestamp}
    fields = [
        field for field in (*OUTCOME_VALUE_FIELDS, *OPENING_VALUE_FIELDS)
        if conflicting_values(observations, field)
    ]
    if len({obs.opened for obs in observations}) > 1:
        fields.append("tender_date")
    if len({obs.award_day for obs in observations}) > 1 or len(precise_awards) > 1:
        fields.append("award_date")
    if fields:
        return None, sorted(fields)

    opening = max(observations, key=opening_priority)
    award = min(observations, key=award_priority)
    award_timestamp = min(
        (obs.award_timestamp for obs in observations if obs.award_timestamp),
        key=datetime.isoformat,
        default=None,
    )
    if award_timestamp and not opening.opened < award_timestamp <= award.known:
        return None, ["award_evidence_chronology"]

    row = dict(opening.row)
    for field in AWARD_OUTPUT_FIELDS:
        if field in award.row:
            row[field] = award.row[field]
    # The award-view URL is separate from the timestamped evidence URL.
    views = sorted(
        obs.row["source_url"] for obs in observations
        if urlparse(obs.row["source_url"]).path.startswith("/licitaciones/adjudicacion/")
    )
    row["source_url"] = views[0] if views else award.row["source_url"]
    row["id"] = "/".join(opening.identity)
    row["award_date"] = award.award_day.isoformat()
    if award_timestamp:
        row["award_timestamp"] = award_timestamp.isoformat()
    row["opening_source_kind"] = opening.source
    row["award_source_kind"] = award.source
    row["observation_sources"] = sorted({obs.source for obs in observations})
    return row, []


def merge_observations(observations):
    grouped = defaultdict(list)
    for obs in observations:
        grouped[obs.identity].append(obs)
    rows = []
    conflicts = []
    duplicate_identities = 0
    overlapping_identities = 0
    for identity, group in sorted(grouped.items()):
        sources = sorted({obs.source for obs in group})
        duplicate_identities += len(group) > 1
        overlapping_identities += len(sources) > 1
        row, fields = merge_identity(group)
        if fields:
            conflicts.append({
                "ocid": identity[0], "award_id": identity[1], "item_id": identity[2],
                "fields": fields, "observed_in": sources, "observations": len(group),
            })
        else:
            rows.append(row)
    rows.sort(key=lambda row: (required_timestamp(row["tender_date"]), row["id"]))
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("Distinct award identities generated the same public ID")
    counts = {
        "identities": len(grouped),
        "duplicate_identities": duplicate_identities,
        "overlapping_identities": overlapping_identities,
        "excluded_conflicting_identities": len(conflicts),
        "conflict_counts_by_field": dict(Counter(field for conflict in conflicts for field in conflict["fields"])),
        "conflicts": conflicts,
    }
    return rows, counts


def atomic_write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        output.write(payload)
        temporary = Path(output.name)
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", type=Path, default=Path("data/api_openings.jsonl"))
    parser.add_argument("--api-manifest", type=Path, default=Path("data/api_sources.json"))
    parser.add_argument("--bulk", type=Path, default=Path("data/bulk_openings.jsonl"))
    parser.add_argument("--bulk-manifest", type=Path, default=Path("data/bulk_sources.json"))
    parser.add_argument("--output", type=Path, default=Path("data/lines.jsonl"))
    parser.add_argument("--manifest", type=Path, default=Path("data/sources.json"))
    args = parser.parse_args()
    inputs = {path.resolve() for path in (args.api, args.api_manifest, args.bulk, args.bulk_manifest)}
    outputs = {args.output.resolve(), args.manifest.resolve()}
    if inputs & outputs or len(outputs) != 2:
        parser.error("Use separate input and output paths")

    try:
        api, api_source = read_input("api", args.api, args.api_manifest)
        bulk, bulk_source = read_input("bulk", args.bulk, args.bulk_manifest)
        rows, counts = merge_observations([*api, *bulk])
    except (OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    if not rows:
        parser.error("No observations survived the opening merge")

    raw = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n" for row in rows).encode()
    manifest = {
        "schema_version": 1,
        "publisher": "Dirección Nacional de Contrataciones Públicas, Paraguay",
        "portal": f"https://{DNCP_HOST}/datos/data",
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "observations": len(rows),
        "source_sha256": sha256(raw).hexdigest(),
        "inputs": {"api": api_source, "bulk": bulk_source},
        "merge": counts,
        "lines_by_family": dict(Counter(row["family"] for row in rows)),
        "lines_by_opening_year": dict(Counter(row["tender_date"][:4] for row in rows)),
        "lines_by_award_year": dict(Counter(row["award_date"][:4] for row in rows)),
        "lines_by_opening_proof_source": dict(Counter(row["opening_source_kind"] for row in rows)),
        "lines_by_award_proof_source": dict(Counter(row["award_source_kind"] for row in rows)),
        "transformations": [
            "Both input JSONL digests and observation counts must match their source manifests.",
            "Deduplicate by full OCID, award ID, and item ID. Conflicting award prices, units, dates, or nonempty opening values exclude the identity.",
            "Choose opening fields as a unit. Prefer a direct opening release, an exact original specification join, and a document with an archival hash.",
            "Independently choose public award evidence by proof type, then earliest publication within that proof type. Retain the cited evidence date, link, and basis together.",
            "Normalize award_date to the local calendar date and retain the observed offset-aware award timestamp when available.",
        ],
    }
    manifest_raw = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    atomic_write(args.output, raw)
    atomic_write(args.manifest, manifest_raw)
    print(f"Wrote {len(rows)} observations with {len(counts['conflicts'])} conflicts excluded")


if __name__ == "__main__":
    main()

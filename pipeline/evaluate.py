"""Replay a procurement benchmark using only records published before each opening."""

from argparse import ArgumentParser
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from statistics import median, quantiles
from zoneinfo import ZoneInfo
import json
import math
import re

from pipeline.normalize import NON_ITEM_PRESENTATIONS, canon, normalize, positive, unit_type

FAMILIES = ("papel", "agua", "toner")
LOCAL = ZoneInfo("America/Asuncion")
WINDOWS = (
    ("validation_1", "2024-07-01", "2025-01-01", 90),
    ("validation_2", "2025-01-01", "2026-01-01", 120),
)
FREEZE = "2026-01-01"
DAYS_LOOKBACK = 365
MIN_PEERS, MIN_BUYERS = 5, 2
MIN_TRAIN_ROWS, MIN_TRAIN_GROUPS = 40, 20
MIN_CAL_ROWS, MIN_CAL_GROUPS = 20, 10
MIN_EVAL_ROWS, MIN_EVAL_GROUPS = 20, 10
MIN_AUDIT, MIN_AUDIT_PER_FAMILY = 10, 3
NOMINAL_COVERAGE = 0.80
ARCHIVE_CALIBRATION_DAYS = 180


def event_time(value, last=False):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        value = value.strip()
        if len(value) == 10:
            result = datetime.combine(
                date.fromisoformat(value), time.max if last else time.min, LOCAL,
            )
        else:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if result.tzinfo is None:
                result = result.replace(tzinfo=LOCAL)
        return result.astimezone(timezone.utc)
    except ValueError:
        return None


def input_rows(path, peer_history=False):
    freeze = event_time(FREEZE)
    rows = []
    seen = set()
    with path.open(encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            row = json.loads(line)
            relevant_date = event_time(row.get("known_date"), last=True) if peer_history else event_time(row.get("tender_date"))
            if relevant_date is not None and relevant_date >= freeze:
                continue
            rid = row.get("id")
            if not rid or rid in seen:
                raise ValueError(f"Missing or duplicate source ID: {rid!r}")
            seen.add(rid)
            rows.append(row)
    return rows


def procurement_groups(rows):
    """Tie related calls together through supplied identifiers and repeat-title evidence."""
    parent = {}

    def find(key):
        while key in parent:
            key = parent[key]
        return key

    def join(left, right):
        left, right = find(left), find(right)
        if left != right:
            low, high = sorted((left, right))
            parent[high] = low

    def ocid_key(row):
        return str(row.get("ocid") or row["id"])

    titles = defaultdict(dict)
    for row in rows:
        key = ocid_key(row)
        base = re.fullmatch(r"ocds-[a-z0-9]+-(\d+)(?:-\d+)*", key, flags=re.IGNORECASE)
        if base is not None:
            join(key, base[1])
        if row.get("procurement_group"):
            join(key, str(row["procurement_group"]))
        links = row.get("related_ocids") or []
        if isinstance(links, str):
            links = [links]
        for related in links:
            if isinstance(related, str) and related:
                join(key, related)
        title = canon(row.get("tender_title"))
        buyer = canon(row.get("buyer_id") or row.get("buyer"))
        opened = event_time(row.get("tender_date"))
        if buyer and title and opened:
            titles[buyer, title][key] = opened
    # Exact same title and buyer within 120 days is conservatively grouped.
    # Periodic tenders with these same public fields can also be excluded.
    for occurrences in titles.values():
        ordered = sorted((opened, key) for key, opened in occurrences.items())
        for (older, old_key), (newer, new_key) in zip(ordered, ordered[1:]):
            if newer - older <= timedelta(days=120):
                join(old_key, new_key)
    return {row["id"]: find(ocid_key(row)) for row in rows}


def price_for(row, denominator, known, opened, peer_only):
    award_currency = canon(row.get("award_currency", row.get("currency")))
    if denominator is None or known is None or known >= event_time(FREEZE):
        return None
    if award_currency not in {"pyg", "gs", "gs.", "guarani", "guaranies"}:
        return None
    raw_award_unit = row.get("award_unit")
    award_unit = unit_type(raw_award_unit)
    opening_unit = unit_type(row.get("opening_unit", row.get("unit")))
    allows_generic_count = opening_unit in {"ream", "pack", "bottle", "cartridge"}
    if raw_award_unit and award_unit != opening_unit and not (award_unit == "single" and allows_generic_count):
        return None
    award = event_time(row.get("award_date"))
    if (opened is None and not peer_only or opened is not None and known < opened
            or award is not None and known < award):
        return None
    price = positive(row.get("price"))
    if price is not None:
        return positive(price / denominator)
    return None


def select_peers(record, records, dates):
    opened = record["opened"]
    start = bisect_left(dates, opened - timedelta(days=DAYS_LOOKBACK))
    end = bisect_left(dates, opened)
    peers = {}
    for candidate in reversed(records[start:end]):
        group = candidate["procurement_group"]
        if group != record["procurement_group"]:
            peers.setdefault(group, candidate)
    return list(peers.values())


def model_features(record, peers):
    prices = [p["price_normalized"] for p in peers]
    logs = [math.log(price) for price in prices]
    quartiles = quantiles(logs, n=4, method="inclusive") if len(logs) > 1 else [0, 0, 0]
    date_local = record["opened"].astimezone(LOCAL)
    return {
        "family": record["family"],
        "spec_key": record["spec_key"],
        "calendar_year": date_local.year,
        "calendar_month": date_local.month,
        "log_peer_count": math.log1p(len(peers)),
        "log_median_price": math.log(median(prices)) if prices else 0,
        "relative_recent_median": (
            math.log(median(prices[:max(2, len(prices) // 3)])) - math.log(median(prices))
            if prices else 0
        ),
        "log_peer_iqr": quartiles[2] - quartiles[0],
        "median_age_days": (
            median((record["opened"] - peer["known"]).total_seconds() / 86400 for peer in peers)
            if peers else DAYS_LOOKBACK + 1
        ),
    }


def replay_split(opened):
    for label, start, end, _ in WINDOWS:
        if opened and event_time(start) <= opened < event_time(end):
            return label
    return "history"


def peer_lookup(grouped):
    lookup = {}
    for key, members in grouped.items():
        ordered = sorted(members, key=lambda member: (
            member["known"], member["source_kind"] == "opening_corpus", member["id"],
        ))
        lookup[key] = ordered, [member["known"] for member in ordered]
    return lookup


def store_trailing(record, peers):
    buyers = {peer["buyer_key"] for peer in peers} - {""}
    if len(peers) < MIN_PEERS or len(buyers) < MIN_BUYERS:
        return
    values = [peer["price_normalized"] for peer in peers]
    deciles = quantiles(values, n=10, method="inclusive")
    record.update(baseline=median(values), trailing_low=deciles[0], trailing_high=deciles[-1])


def archive_records(archived_by_spec):
    """Archived specifications become quote proxies when their source is published."""
    lookup = peer_lookup(archived_by_spec)
    proxies = []
    for ordered, dates in lookup.values():
        seen_groups = set()
        for row in ordered:
            group = row["procurement_group"]
            if group in seen_groups:
                continue
            seen_groups.add(group)
            proxy = {**row, "opened": row["known"], "split": replay_split(row["known"]),
                     "reference_normalized": None}
            peers = select_peers(proxy, ordered, dates)
            store_trailing(proxy, peers)
            proxy["features"] = model_features(proxy, peers)
            proxies.append(proxy)
    return proxies


def award_identity(row):
    identity = tuple(row.get(key) for key in ("ocid", "award_id", "item_id"))
    return identity if all(identity) else None


def reconcile_water_presentation(archive, opening):
    if not opening or archive["family"] != "agua" or opening.get("family") != "agua":
        return archive
    opened = event_time(opening.get("tender_date"))
    published = event_time(archive.get("known_date"), last=True)
    if opened is None or published is None or opened >= published:
        return archive

    # Use the earlier item description and priced presentation without replacing
    # the archived amount, publication date, or archive document. A generic UNI
    # label in an award does not establish that one bottle was priced.
    description = opening.get("description") or archive.get("description")
    archived_presentation = archive.get("presentation")
    presentation = opening.get("presentation") or archived_presentation
    archived_unit = unit_type(archived_presentation)
    opening_unit = unit_type(presentation)
    physical_units = {"bottle", "pack", "liter"}
    if canon(archived_presentation) in NON_ITEM_PRESENTATIONS:
        return None
    if archived_unit in physical_units and opening_unit in physical_units and archived_unit != opening_unit:
        return None
    if archived_unit in physical_units and opening_unit == "single":
        presentation = archived_presentation
    descriptions = dict.fromkeys(filter(None, (description, archive.get("description"))))
    enriched = archive
    if description != archive.get("description") or presentation != archived_presentation:
        specs = " . ".join(filter(None, (
            archive.get("specs"), archived_presentation if archived_presentation != presentation else None,
        )))
        enriched = {
            **archive, "description": " . ".join(descriptions), "presentation": presentation, "specs": specs,
            "presentation_url": opening.get("specs_source_url") or opening.get("tender_url"),
        }
    canonical = normalize(opening)
    if canonical.denominator is not None and normalize(enriched) != canonical:
        # A matched award must not appear under two conflicting specifications.
        return None
    return enriched


def build_records(rows, historical_rows=(), *, opening_evidence=None):
    opening_by_identity = {
        identity: row for row in (rows if opening_evidence is None else opening_evidence)
        if (identity := award_identity(row)) is not None
    }
    groups = procurement_groups([*rows, *historical_rows])
    by_spec = defaultdict(list)
    records = []
    archived_by_spec = defaultdict(list)
    for row, peer_only in [(row, False) for row in rows] + [(row, True) for row in historical_rows]:
        if peer_only:
            row = reconcile_water_presentation(row, opening_by_identity.get(award_identity(row)))
            if row is None:
                continue
        spec = normalize(row)
        opened = event_time(row.get("tender_date"))
        known = event_time(row.get("known_date"), last=True)
        quantity = positive(row.get("opening_quantity", row.get("quantity")))
        reference = positive(row.get("opening_reference", row.get("reference")))
        normalized_quantity = quantity * spec.denominator if quantity and spec.denominator else None
        if normalized_quantity is not None and not math.isfinite(normalized_quantity):
            normalized_quantity = None
        record = {key: row.get(key) for key in (
            "id", "ocid", "family", "item_id", "buyer", "tender_date", "award_date", "known_date",
            "description", "presentation", "specs", "source_url", "tender_url", "tender_title", "award_id",
            "presentation_url",
        )}
        reference_normalized = positive(reference / spec.denominator) if reference and spec.denominator else None
        record.update({
            "buyer": row.get("buyer_name") or row.get("buyer"),
            "buyer_id": row.get("buyer_id") or row.get("buyer"),
            "opened": opened, "known": known, "buyer_key": canon(row.get("buyer_id") or row.get("buyer")),
            "procurement_group": groups[row["id"]], "quantity": quantity,
            "normalized_quantity": normalized_quantity,
            "unit": row.get("opening_unit", row.get("unit")), "basis": spec.basis,
            "spec_key": spec.spec_key, "denominator": spec.denominator,
            "price_raw": positive(row.get("price")),
            "price_normalized": price_for(row, spec.denominator, known, opened, peer_only),
            "source_kind": "peer_history" if peer_only else "opening_corpus",
            "reference_normalized": reference_normalized, "reason": spec.reason,
            "split": "history", "status": "abstain", "method": None,
            "baseline": None, "point": None, "low": None, "high": None,
            "peer_count": 0, "peer_buyer_count": 0, "peer_history_count": 0, "peers": [], "warnings": [],
            "actual_relative_to_point": None,
        })
        if record["price_normalized"] is not None:
            by_spec[spec.spec_key].append(record)
            if peer_only and row.get("family") in FAMILIES:
                archived_by_spec[spec.spec_key].append(record)
        if not peer_only:
            records.append(record)
    lookup = peer_lookup(by_spec)
    for record in records:
        record["split"] = replay_split(record["opened"])
        if record["reason"]:
            continue
        if record["family"] not in FAMILIES:
            record["reason"] = "Familia fuera de la evaluación de precios del piloto."
            continue
        if record["opened"] is None:
            record["reason"] = "Falta la fecha pública de apertura para congelar la comparación."
            continue
        peers = select_peers(record, *lookup.get(record["spec_key"], ([], [])))
        buyers = {p["buyer_key"] for p in peers} - {""}
        record["peer_count"] = len(peers)
        record["peer_buyer_count"] = len(buyers)
        record["peer_history_count"] = sum(p["source_kind"] == "peer_history" for p in peers)
        for peer in peers[:8]:
            evidence = {key: peer[key] for key in (
                "id", "ocid", "procurement_group", "buyer", "known_date", "price_normalized",
                "quantity", "normalized_quantity", "source_url", "tender_url", "source_kind", "description", "tender_title",
            )}
            if peer["presentation_url"]:
                evidence.update(presentation=peer["presentation"], presentation_url=peer["presentation_url"])
            record["peers"].append(evidence)
        store_trailing(record, peers)
        if record["baseline"] is None:
            record["reason"] = f"Se requieren {MIN_PEERS} procesos comparables de {MIN_BUYERS} compradores en los últimos {DAYS_LOOKBACK} días."
            continue
        record["features"] = model_features(record, peers)
    return records, archive_records(archived_by_spec), sum(map(len, archived_by_spec.values()))


def fit_fold(records, label, start, end, calibration_days, *, experimental=False):
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.feature_extraction import DictVectorizer

    opened, closed = event_time(start), event_time(end)
    boundary = event_time((date.fromisoformat(start) - timedelta(days=calibration_days)).isoformat())
    targets = [r for r in records if r["split"] == label and r.get("features")]
    held_groups = {r["procurement_group"] for r in records if r["split"] == label}
    labeled = [r for r in records if r.get("features") and r["price_normalized"] is not None
               and r["procurement_group"] not in held_groups]
    calibration = [r for r in labeled if boundary <= r["opened"] < opened and r["known"] < opened]
    calibration_groups = {r["procurement_group"] for r in calibration}
    training = [r for r in labeled if r["opened"] < boundary and r["known"] < boundary
                and r["procurement_group"] not in calibration_groups]
    training_groups = {r["procurement_group"] for r in training}

    groups_by_key = defaultdict(set)
    for row in training:
        groups_by_key[row["spec_key"]].add(row["procurement_group"])
    fit_keys = {key for key, groups in groups_by_key.items() if len(groups) >= 3}
    calibration = [row for row in calibration if row["spec_key"] in fit_keys]
    calibration_groups = {row["procurement_group"] for row in calibration}
    fold = {
        "window": label, "start": start, "end_exclusive": end,
        "calibration_start": boundary.astimezone(LOCAL).date().isoformat(),
        "train_rows": len(training), "train_groups": len(training_groups),
        "calibration_rows": len(calibration), "calibration_groups": len(calibration_groups),
        "publication_cutoff": FREEZE,
        "supported_spec_keys": sorted(fit_keys),
    }
    if (len(training) < MIN_TRAIN_ROWS or len(training_groups) < MIN_TRAIN_GROUPS
            or len(calibration) < MIN_CAL_ROWS or len(calibration_groups) < MIN_CAL_GROUPS):
        fold["reason"] = "insufficient_independent_training_or_calibration"
        return {}, fold, None

    def anchor(record):
        return 1.0 if experimental else record["baseline"]

    def transformed_target(record):
        return math.log(record["price_normalized"]) - math.log(anchor(record))

    vectorizer = DictVectorizer(sparse=False)
    train_features = vectorizer.fit_transform([r["features"] for r in training])
    train_target = [transformed_target(row) for row in training]
    group_sizes = Counter(row["procurement_group"] for row in training)
    weights = [1 / group_sizes[row["procurement_group"]] for row in training]
    models = [
        GradientBoostingRegressor(
            loss="quantile", alpha=alpha, n_estimators=100, max_depth=2,
            min_samples_leaf=10, random_state=42,
        ).fit(train_features, train_target, sample_weight=weights)
        for alpha in (0.1, 0.5, 0.9)
    ]

    def predict(rows):
        if not rows:
            return []
        features = vectorizer.transform([row["features"] for row in rows])
        results = []
        for left, point, right in zip(*(model.predict(features) for model in models)):
            low, high = sorted((left, right))
            results.append((min(low, point), point, max(high, point)))
        return results

    group_errors = defaultdict(float)
    for row, (low, _, high) in zip(calibration, predict(calibration)):
        target = transformed_target(row)
        group = row["procurement_group"]
        group_errors[group] = max(group_errors[group], low - target, target - high)
    errors = sorted(group_errors.values())
    rank = math.ceil((len(errors) + 1) * NOMINAL_COVERAGE)
    padding = errors[rank - 1]
    fold["calibration_log_padding"] = padding
    targets = [row for row in targets if row["spec_key"] in fit_keys]
    predictions = {
        row["id"]: {
            "low": anchor(row) * math.exp(low - padding),
            "point": anchor(row) * math.exp(point),
            "high": anchor(row) * math.exp(high + padding),
        }
        for row, (low, point, high) in zip(targets, predict(targets))
    }
    return predictions, fold, {"vectorizer": vectorizer, "models": models, "calibration_log_padding": padding,
                               "fit_spec_keys": sorted(fit_keys), "valid_through": closed.isoformat(),
                               "target": "log_price" if experimental else "log_price_relative_to_trailing",
                               "train_ids": [row["id"] for row in training],
                               "calibration_ids": [row["id"] for row in calibration],
                               "feature_names": vectorizer.feature_names_}


def audit_candidates(rows, development_path=None):
    # The correction sample is public. Keep all of its related procurements out of the last review.
    if development_path and development_path.is_file():
        development = json.loads(development_path.read_text(encoding="utf-8"))
        previous_ids = {r["id"] for r in development["review"]["rows"]}
        groups = procurement_groups(rows)
        excluded = {groups[rid] for rid in previous_ids if rid in groups}
        rows = [r for r in rows if groups[r["id"]] not in excluded]
    sample = []
    for family in (*FAMILIES, "diesel"):
        candidates = [r for r in rows if r.get("family") == family]
        ranked = sorted(candidates, key=lambda r: sha256(f"normalization-audit-v1|{r['id']}".encode()).digest())
        supported = [r for r in ranked if normalize(r).denominator is not None]
        unsupported = [r for r in ranked if normalize(r).denominator is None]
        selected = sorted(supported[:8] + unsupported[:4], key=lambda r: sha256(r["id"].encode()).digest())
        for row in selected:
            sample.append({key: row.get(key) for key in (
                "id", "family", "description", "presentation", "specs", "unit", "currency",
                "opening_unit", "opening_currency", "tender_url",
            )})
    return sample


def audit_metrics(audit, records):
    results = {family: {"accepted": 0, "accepted_correct": 0, "rejected": 0, "rejected_correct": 0}
               for family in (*FAMILIES, "diesel")}
    by_id = {record["id"]: record for record in records}
    audited = set()
    errors = []
    for judgment in audit.get("rows", []):
        rid = judgment.get("id")
        if rid not in by_id or rid in audited or not str(judgment.get("evidence", "")).strip():
            raise ValueError(f"Invalid, repeated, or undocumented manual audit ID: {rid!r}")
        audited.add(rid)
        row = by_id[rid]
        key, expected = judgment["spec_key"], judgment["denominator"]
        actual = row["denominator"]
        if (key is None) != (expected is None) or expected is not None and positive(expected) is None:
            raise ValueError(f"Audit must use a paired key and positive denominator, or two nulls: {rid!r}")
        accepted = actual is not None
        bucket = "accepted" if accepted else "rejected"
        correct = key == row["spec_key"] and (
            expected is None and actual is None
            or expected is not None and actual is not None and math.isclose(actual, float(expected), rel_tol=1e-9)
        )
        counts = results[row["family"]]
        counts[bucket] += 1
        counts[bucket + "_correct"] += correct
        if not correct:
            errors.append({"id": rid, "family": row["family"], "expected_spec_key": key,
                           "actual_spec_key": row["spec_key"], "expected_denominator": expected,
                           "actual_denominator": actual})
    accepted = sum(results[family]["accepted"] for family in FAMILIES)
    correct = sum(results[family]["accepted_correct"] for family in FAMILIES)
    rate = correct / accepted if accepted else None
    return {"reviewer": audit.get("reviewer"), "reviewed": len(audited), "by_family": results,
            "accepted_in_scope": accepted, "accepted_correct_in_scope": correct,
            "accepted_precision": rate, "errors": errors}


def log_error(actual, predicted):
    return abs(math.log(actual) - math.log(predicted))


def performance(records, prediction):
    served = [(row, prediction[row["id"]]) for row in records if row["id"] in prediction]
    scored = [(row, pred) for row, pred in served if row["price_normalized"] is not None]
    paired = [(row, pred) for row, pred in scored if row["baseline"] is not None]
    has_ref = [(row, pred) for row, pred in paired if row["reference_normalized"] is not None]
    model_mae = median(log_error(r["price_normalized"], p["point"]) for r, p in paired) if paired else None
    base_mae = median(log_error(r["price_normalized"], r["baseline"]) for r, _ in paired) if paired else None
    return {
        "eligible_rows": len(records),
        "served_rows": len(served),
        "coverage": len(served) / len(records) if records else None,
        "scored_rows": len(scored),
        "model_error_all_scored_rows": median(log_error(row["price_normalized"], pred["point"]) for row, pred in scored) if scored else None,
        "matched_rows": len(paired),
        "matched_groups": len({row["procurement_group"] for row, _ in paired}),
        "model_median_absolute_log_error": model_mae,
        "baseline_median_absolute_log_error": base_mae,
        "relative_error_improvement": 1 - model_mae / base_mae if base_mae else None,
        "interval_coverage": sum(p["low"] <= r["price_normalized"] <= p["high"] for r, p in scored) / len(scored) if scored else None,
        "median_interval_width_relative_to_point": median((p["high"] - p["low"]) / p["point"] for _, p in scored) if scored else None,
        "reference_matched_rows": len(has_ref),
        "reference_median_absolute_log_error": median(log_error(r["price_normalized"], r["reference_normalized"]) for r, _ in has_ref) if has_ref else None,
        "model_error_on_reference_rows": median(log_error(r["price_normalized"], p["point"]) for r, p in has_ref) if has_ref else None,
        "baseline_error_on_reference_rows": median(log_error(r["price_normalized"], r["baseline"]) for r, _ in has_ref) if has_ref else None,
    }


def trailing_prediction(row):
    return {"point": row["baseline"], "low": row["trailing_low"], "high": row["trailing_high"]}


def write_json(path, value):
    staging = path.with_suffix(path.suffix + ".tmp")
    staging.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    staging.replace(path)


def trained_artifact(path, artifacts):
    import joblib

    if not artifacts:
        path.unlink(missing_ok=True)
        return {"artifact": None, "artifact_sha256": None, "fitted_windows": []}
    staging = path.with_suffix(".tmp")
    joblib.dump(artifacts, staging, compress=3)
    staging.replace(path)
    return {"artifact": path.name, "artifact_sha256": sha256(path.read_bytes()).hexdigest(),
            "fitted_windows": sorted(artifacts)}


def experimental_backtest(records, output_dir):
    windows, artifacts = [], {}
    for label, start, end, _ in WINDOWS:
        cases = [row for row in records if row["split"] == label]
        predictions, fold, artifact = fit_fold(
            records, label, start, end, ARCHIVE_CALIBRATION_DAYS, experimental=True,
        )
        trailing = {row["id"]: trailing_prediction(row) for row in cases if row["baseline"] is not None}
        fold["candidate"] = performance(cases, predictions)
        fold["trailing"] = performance(cases, trailing)
        if artifact:
            artifacts[label] = artifact
        windows.append(fold)
    return {
        "status": "exploratory_archive_replay",
        "case_population": "normalized_earliest_published_award_per_procurement_and_spec",
        "query_timestamp": "archive_publication",
        "coverage_denominator": "normalizable_published_award_proxies_only",
        "target": "awarded_normalized_log_unit_price",
        "selection": "fixed_windows_and_specified_180_day_calibration; never used for deployment",
        "feature_groups": ["specification_key", "family", "calendar", "strictly_prior_peer_aggregates"],
        "covariate_shift": "Published award descriptions may be more specific than opening specifications.",
        "windows": windows,
        **trained_artifact(output_dir / "experimental_quantile.joblib", artifacts),
    }


def evaluate(path, audit_path, output_dir, peer_history_path=None):
    import sklearn

    rows = input_rows(path)
    historical_rows = (input_rows(peer_history_path, peer_history=True)
                       if peer_history_path and peer_history_path.is_file() else [])
    if {row["id"] for row in rows}.intersection(row["id"] for row in historical_rows):
        raise ValueError("Opening and peer-only corpus IDs must be distinct.")
    records, archive_proxies, usable_history_rows = build_records(rows, historical_rows)
    sensitivity = build_records(rows)[0] if historical_rows else records
    audit = json.loads(audit_path.read_text(encoding="utf-8")) if audit_path and audit_path.is_file() else {}
    reviewed = audit_metrics(audit, records)
    expected_ids = {row["id"] for row in audit_candidates(rows, path.parent / "normalization_development.json")}
    audit_coverage = expected_ids == {row["id"] for row in audit.get("rows", [])}
    windows, predictions, artifacts = [], {}, {}
    for label, start, end, calibration_days in WINDOWS:
        cases = [row for row in records if row["split"] == label and row["family"] in FAMILIES]
        prediction, fold, artifact = fit_fold(records, label, start, end, calibration_days)
        trailing = {row["id"]: trailing_prediction(row) for row in cases if row["baseline"] is not None}
        fold["candidate"] = performance(cases, prediction)
        fold["trailing"] = performance(cases, trailing)
        opening_only = [row for row in sensitivity if row["split"] == label and row["family"] in FAMILIES]
        opening_predictions = {row["id"]: trailing_prediction(row) for row in opening_only if row["baseline"] is not None}
        fold["trailing_without_peer_history"] = performance(opening_only, opening_predictions)
        fold["cases_with_archive_peers"] = sum(row.get("peer_history_count", 0) > 0 for row in cases)
        fold["by_family"] = {
            family: {"candidate": performance([row for row in cases if row["family"] == family], prediction),
                     "trailing": performance([row for row in cases if row["family"] == family], trailing)}
            for family in FAMILIES
        }
        fold["abstention_reasons"] = dict(Counter(row["reason"] for row in cases if row["reason"]))
        predictions.update(prediction)
        if artifact:
            artifacts[label] = artifact
        windows.append(fold)
    served_families = {row["family"] for row in records if row["id"] in predictions}
    normalization_pass = (
        bool(reviewed["reviewer"]) and audit_coverage and reviewed["accepted_in_scope"] >= MIN_AUDIT
        and (reviewed["accepted_precision"] or 0) >= .95
        and all(reviewed["by_family"][family]["accepted"] >= MIN_AUDIT_PER_FAMILY
                for family in served_families)
    )
    gates = {
        "normalization_95_percent": normalization_pass,
        "served_50_percent_both_windows": all((w["candidate"]["coverage"] or 0) >= .50 for w in windows),
        "error_improvement_10_percent_both_windows": all(
            (w["candidate"]["relative_error_improvement"] or 0) >= .10 for w in windows
        ),
        "minimum_matched_support_both_windows": all(w["candidate"]["matched_rows"] >= MIN_EVAL_ROWS
                                                   and w["candidate"]["matched_groups"] >= MIN_EVAL_GROUPS for w in windows),
    }
    deploy = all(gates.values())
    for row in records:
        if row["baseline"] is not None:
            if deploy and row["id"] in predictions:
                row.update(predictions[row["id"]], status="served", method="quantile")
                row["interval_kind"] = "calibrated_prediction"
            else:
                row.update(trailing_prediction(row), status="served", method="trailing_median")
                row["interval_kind"] = "historical_percentiles"
            if row["price_normalized"] is not None:
                row["actual_relative_to_point"] = row["price_normalized"] / row["point"] - 1
            if row["normalized_quantity"] is None:
                row["warnings"].append("No consta la cantidad de compra publicada; no se estima un total.")
            if not normalization_pass:
                row["warnings"].append("El piloto todavía no supera la auditoría de normalización exigida para publicar el modelo.")
            if row["price_normalized"] is None:
                row["warnings"].append("El precio publicado no cuenta con fecha, moneda y unidad verificables para medir el error.")
        for key in ("features", "opened", "known", "buyer_key", "trailing_low", "trailing_high", "presentation_url"):
            row.pop(key, None)
    output_dir.mkdir(parents=True, exist_ok=True)
    archived_experiment = experimental_backtest(archive_proxies, output_dir)
    model_artifact = trained_artifact(output_dir / "quantile_candidate.joblib", artifacts)
    write_json(output_dir / "benchmarks.json", records)
    write_json(output_dir / "evaluation.json", {
        "schema_version": 1, "input_sha256": sha256(path.read_bytes()).hexdigest(),
        "input_rows": len(records), "in_scope_families": FAMILIES,
        "peer_history": {"input_rows": len(historical_rows), "usable_comparable_rows": usable_history_rows,
                         "input_sha256": sha256(peer_history_path.read_bytes()).hexdigest() if historical_rows else None,
                         "use": "comparables_and_separate_exploratory_backtest"},
        "archive_backtest": archived_experiment,
        "calendar": {"outcomes_before_exclusive": FREEZE, "final_2026_used": False,
                     "validation_windows": [{"id": r[0], "start": r[1], "end_exclusive": r[2]} for r in WINDOWS]},
        "comparison": {"lookback_days": DAYS_LOOKBACK, "min_independent_processes": MIN_PEERS,
                       "min_buyers": MIN_BUYERS, "displayed_peer_limit": 8,
                       "strictly_prior_publication": True},
        "model": {"name": "gradient_boosted_log_price_residual_quantiles", "nominal_interval_coverage": NOMINAL_COVERAGE,
                  "sklearn_version": sklearn.__version__, **model_artifact},
        "audit": {**reviewed, "planned_review_rows": len(expected_ids), "exact_sample_reviewed": audit_coverage},
        "gates": gates, "deployment": {"method": "quantile" if deploy else "trailing_median",
                                        "candidate_deployed": deploy,
                                        "reasons": [name for name, passed in gates.items() if not passed]},
        "windows": windows,
    })


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("data/lines.jsonl"))
    parser.add_argument("--audit", type=Path, default=Path("data/normalization_audit.json"))
    parser.add_argument("--output-dir", type=Path, default=Path("data"))
    parser.add_argument("--peer-history", type=Path, default=Path("data/peer_history.jsonl"))
    parser.add_argument("--audit-sample", type=Path, help="Write the opening-only review sample and exit.")
    args = parser.parse_args()
    if args.audit_sample:
        args.audit_sample.parent.mkdir(parents=True, exist_ok=True)
        write_json(args.audit_sample, audit_candidates(input_rows(args.input), args.input.parent / "normalization_development.json"))
    else:
        evaluate(args.input, args.audit, args.output_dir, args.peer_history)


if __name__ == "__main__":
    main()

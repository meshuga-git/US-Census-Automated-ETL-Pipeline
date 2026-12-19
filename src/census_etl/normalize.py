"""Normalize Census source cells without discarding statistical qualifications.

Published source scalars and annotations remain beside exact numeric values.
Different products and reporting periods keep distinct observation identities.
The module does not harmonize historical boundaries, combine estimates, adjust
inflation, or manufacture margins of error for Decennial counts.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from decimal import Decimal, DecimalException, InvalidOperation, localcontext
from typing import Any, Iterable

from census_etl.catalog import SUPPORTED_DATASETS, variable_group
from census_etl.errors import ValidationError
from census_etl.http import SECRET_FIELDS, canonical_url
from census_etl.schema import COLUMNS, DECIMAL_PRECISION, DECIMAL_SCALE, record_hash

_QUANTUM = Decimal("0.000000001")
_LIMIT = Decimal(10) ** (DECIMAL_PRECISION - DECIMAL_SCALE)
_GEO = {
    "us": ("010", 1),
    "state": ("040", 2),
    "county": ("050", 3),
    "county subdivision": ("060", 5),
    "place": ("160", 5),
}
_SENTINELS = {
    "-666666666": ("not_computable", {"estimate"}),
    "-999999999": ("suppressed", {"estimate", "moe"}),
    "-888888888": ("not_applicable_or_unavailable", {"estimate", "moe"}),
    "-222222222": ("not_computable", {"moe"}),
    "-333333333": ("open_ended_median", {"moe"}),
    "-555555555": ("controlled", {"moe"}),
}
_ANNOTATIONS = {
    "-": "-666666666",
    "N": "-999999999",
    "(X)": "-888888888",
    "**": "-222222222",
    "***": "-333333333",
    "*****": "-555555555",
}
_BOUNDED = re.compile(r"^\s*\$?([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)([+-])\s*$")
_NUMERIC = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_KNOWN_ACS = {
    "B01003": ("population", "persons"),
    "B11001": ("households", "households"),
    "B19001": ("income", "households"),
    "B19013": ("income", "USD"),
    "B01001": ("age", "persons"),
    "B01002": ("age", "years"),
    "B15002": ("education", "persons"),
    "B15003": ("education", "persons"),
    "B25001": ("housing", "housing_units"),
    "B25002": ("housing", "housing_units"),
    "B25003": ("housing", "occupied_housing_units"),
    "B25064": ("housing", "USD"),
    "B25077": ("housing", "USD"),
}


def _scalar(value: Any, field: str) -> str | None:
    """Require a source string or null and preserve its exact contents."""
    if value is not None and not isinstance(value, str):
        raise ValidationError(f"{field} must be an original string or null.")
    return value


def _number(value: str, field: str) -> Decimal:
    """Parse a finite source number exactly into the published decimal schema.

    Args:
        value: Original numeric string, excluding special values and bounds.
        field: Field label for a controlled error message.

    Returns:
        A finite decimal quantized to nine places without value rounding.

    Raises:
        ValidationError: The value is invalid, nonfinite, out of range, or
            contains more precision than Decimal(38,9) can represent.
    """
    try:
        if not _NUMERIC.fullmatch(value.strip()):
            raise InvalidOperation
        with localcontext() as context:
            context.prec = DECIMAL_PRECISION + DECIMAL_SCALE + 4
            number = Decimal(value.strip())
            if not number.is_finite() or number.copy_abs() >= _LIMIT:
                raise InvalidOperation
            quantized = number.quantize(_QUANTUM)
            if number != quantized:
                raise InvalidOperation
            return abs(quantized) if quantized == 0 else quantized
    except (DecimalException, ValueError):
        raise ValidationError(
            f"{field} is not a finite, exact Decimal(38,9) value. No rounding was applied."
        ) from None


def _special(value: str, role: str) -> str | None:
    """Recognize documented role-specific ACS special values."""
    code = _ANNOTATIONS.get(value, value)
    match = _SENTINELS.get(code)
    if match is None:
        return None
    status, roles = match
    if role not in roles:
        raise ValidationError(
            f"A {role} contains a Census special value reserved for a different field."
        )
    return status


def _value(
    raw: str | None, annotation: str | None, present: bool, role: str, acs: bool
) -> tuple[Decimal | None, str, Decimal | None, str | None, list[str]]:
    """Interpret one source estimate or margin with annotation precedence.

    Args:
        raw: Original value or null.
        annotation: Published annotation or null.
        present: Whether the source field was requested and present.
        role: ``estimate`` or ``moe``.
        acs: Whether documented ACS sentinel semantics apply.

    Returns:
        Numeric value, status, bound value, bound direction, and quality flags.

    Raises:
        ValidationError: A value is malformed or uses an invalid field role.
    """
    if type(present) is not bool:
        raise ValidationError(f"{role}_present must be a Boolean.")
    if not present:
        if raw is not None:
            raise ValidationError(f"An absent {role} cannot contain a source value.")
        if annotation is not None and annotation.strip():
            raise ValidationError(
                f"An absent {role} cannot contain a source annotation."
            )
        return None, "not_provided", None, None, []
    text = "" if raw is None else raw.strip()
    note = "" if annotation is None else annotation.strip()
    flags: list[str] = []
    if note:
        if acs:
            special = _special(note, role)
            if special:
                return None, special, None, None, []
            bound = _BOUNDED.fullmatch(note)
            if bound and role == "estimate":
                number = _number(bound[1].replace(",", ""), "bound_value")
                return (
                    None,
                    "bounded",
                    number,
                    "lower" if bound[2] == "+" else "upper",
                    [],
                )
        flags.append(f"{role}_annotation_uninterpreted")
        return None, "annotated_uninterpreted", None, None, flags
    if not text or text.lower() == "null":
        return None, "missing", None, None, []
    if acs:
        special = _special(text, role)
        if special:
            return None, special, None, None, []
        bound = _BOUNDED.fullmatch(text)
        if bound and role == "estimate":
            number = _number(bound[1].replace(",", ""), "bound_value")
            return None, "bounded", number, "lower" if bound[2] == "+" else "upper", []
    number = _number(text, role)
    if acs:
        special = (
            _special(format(number, "f").split(".")[0], role)
            if number == number.to_integral()
            else None
        )
        if special:
            return None, special, None, None, []
    if role == "moe" and number < 0:
        raise ValidationError("A numeric margin of error cannot be negative.")
    return number, "valid", None, None, []


def _digits(value: Any, width: int, label: str) -> str:
    """Require ASCII geographic digits without guessing missing components."""
    if not isinstance(value, str) or not re.fullmatch(rf"[0-9]{{{width}}}", value):
        raise ValidationError(
            f"{label} must be a {width}-digit string with leading zeroes preserved."
        )
    return value


def _geography(value: Any, year: int) -> dict[str, Any]:
    """Build canonical geographic identifiers from validated source components.

    Args:
        value: Geography dictionary supplied by the raw-source adapter.
        year: Dataset vintage used as a geographic reference label.

    Returns:
        Canonical fields that retain their original components and source GEO_ID.

    Raises:
        ValidationError: The geography, component widths, or source GEO_ID conflict.
    """
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("level"), str)
        or value["level"] not in _GEO
    ):
        raise ValidationError("The observation has an unsupported geographic level.")
    level = value["level"]
    summary, width = _GEO[level]
    code = _digits(value.get("code"), width, "geography.code")
    state = county = place = subdivision = None
    if level == "us":
        if code != "1":
            raise ValidationError("The national geography code must be 1.")
        geoid, suffix = "1", ""
    else:
        state = _digits(value.get("state"), 2, "geography.state")
        if level == "state":
            if state != code:
                raise ValidationError(
                    "The state geography code must match its state component."
                )
            geoid = state
        elif level == "county":
            county = code
            geoid = state + county
        elif level == "place":
            place = code
            geoid = state + place
        else:
            county = _digits(value.get("county"), 3, "geography.county")
            subdivision = code
            geoid = state + county + subdivision
        suffix = geoid
    source_geoid = _scalar(value.get("source_geoid"), "source_geoid")
    if source_geoid:
        matched = re.fullmatch(r"([0-9]{3})(00|0000)US([0-9]*)", source_geoid)
        if not matched or matched[1] != summary or matched[3] != suffix:
            raise ValidationError(
                "The published GEO_ID conflicts with the geographic components or uses an unsupported component."
            )
    return {
        "geography_level": level,
        "summary_level": summary,
        "state_fips": state,
        "county_fips": county,
        "place_fips": place,
        "county_subdivision_fips": subdivision,
        "geoid": geoid,
        "census_geoid": summary + "0000US" + suffix,
        "source_geoid": source_geoid,
        "geography_name": _scalar(value.get("name"), "geography.name"),
        "geography_reference_year": year,
        "boundary_harmonized": False,
    }


def _references(value: Any) -> list[dict[str, Any]]:
    """Validate and canonicalize source references without retaining credentials."""
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(ref, dict) for ref in value)
    ):
        raise ValidationError(
            "Every observation must have at least one source reference."
        )

    def clean(item: Any) -> Any:
        if isinstance(item, dict):
            if any(
                not isinstance(key, str) or key.lower() in SECRET_FIELDS for key in item
            ):
                raise ValidationError(
                    "Source references must not contain authentication fields."
                )
            return {key: clean(part) for key, part in item.items()}
        if isinstance(item, list):
            return [clean(part) for part in item]
        if isinstance(item, str) and item.startswith(("http://", "https://")):
            return canonical_url(item)
        if item is None or type(item) in (str, int, bool):
            return item
        raise ValidationError(
            "Source references must contain plain JSON provenance values."
        )

    serialized = {
        json.dumps(clean(ref), sort_keys=True, separators=(",", ":")) for ref in value
    }
    return [json.loads(ref) for ref in sorted(serialized)]


def _source_methods(refs: list[dict[str, Any]]) -> str:
    """Identify acquisition channels while excluding metadata-only references."""
    methods = set()
    for ref in refs:
        for field in ("kind", "source_method"):
            if (
                field in ref
                and ref[field] is not None
                and not isinstance(ref[field], str)
            ):
                raise ValidationError("A source reference kind must be a string.")
        kind = ref.get("kind") or ref.get("source_method")
        if kind in {"data", "api"}:
            methods.add("api")
        elif kind == "bulk":
            methods.add("bulk")
    return ",".join(sorted(methods)) or "unknown"


def _metadata(value: Any) -> dict[str, Any]:
    """Require scalar metadata labels without copying source instructions."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValidationError("Observation metadata must be an object.")
    for field in ["label", "concept", "universe", "group"]:
        _scalar(value.get(field), f"metadata.{field}")
    return value


def _semantics(
    dataset: str, year: int, variable: str, table: str
) -> tuple[str, str, int | None]:
    """Assign verified representative units and leave unsupported units unknown."""
    if dataset.startswith("acs/"):
        topic, unit = _KNOWN_ACS.get(table, ("other", "unknown"))
        # Home value is not inflation-adjusted across an ACS multiyear period.
        dollar_year = year if table in {"B19013", "B25064"} else None
        return topic, unit, dollar_year
    if variable in {"P001001", "P1_001N", "PL001001"}:
        return "population", "persons", None
    if variable in {"H001001", "H1_001N"}:
        return "housing", "housing_units", None
    return "other", "unknown", None


def normalize_cell(cell: dict[str, Any], evidence_type: str) -> dict[str, Any]:
    """Convert one estimate/count and its companions to the shared schema.

    Args:
        cell: Raw-source cell mapping described in the source adapter contract.
        evidence_type: ``live`` for official source bytes or ``synthetic``.

    Returns:
        A complete typed observation dictionary.

    Raises:
        ValidationError: The identity, geography, provenance, or numeric data is
            invalid. Unsupported annotations remain explicitly unusable rows.
    """
    if not isinstance(cell, dict):
        raise ValidationError("Each source observation must be an object.")
    if not isinstance(evidence_type, str) or evidence_type not in {"live", "synthetic"}:
        raise ValidationError("Observation evidence must be live or synthetic.")
    dataset = cell.get("dataset")
    if dataset not in SUPPORTED_DATASETS:
        raise ValidationError("The source observation has an unsupported product.")
    year = cell.get("release_year")
    if type(year) is not int or not 1990 <= year <= 2100:
        raise ValidationError("The source observation has an invalid release year.")
    variable = cell.get("variable_id")
    if not isinstance(variable, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", variable):
        raise ValidationError(
            "The source observation has an invalid variable identifier."
        )
    acs = dataset.startswith("acs/")
    if acs and not re.fullmatch(r"[BC][0-9]{5}[A-Z]?_[0-9]{3}E", variable):
        raise ValidationError(
            "ACS normalized identities must name detailed-table estimate variables ending in E."
        )
    if not acs and not re.fullmatch(
        r"[PH](?:CT|L)?[0-9]+[A-Z]?_[0-9]{3}N|[PH](?:CT|L)?[0-9]{3}[A-Z]?[0-9]{3}",
        variable,
    ):
        raise ValidationError(
            "Decennial normalized identities must name count variables, not companions."
        )
    metadata = _metadata(cell.get("metadata"))
    table = variable_group(variable, dataset, year)
    raw_estimate = _scalar(cell.get("raw_estimate"), "raw_estimate")
    raw_moe = _scalar(cell.get("raw_moe"), "raw_moe")
    annotation = _scalar(cell.get("estimate_annotation"), "estimate_annotation")
    margin_annotation = _scalar(cell.get("moe_annotation"), "moe_annotation")
    value, status, bound, direction, flags = _value(
        raw_estimate,
        annotation,
        cell.get("estimate_present", "raw_estimate" in cell),
        "estimate",
        acs,
    )
    if acs:
        margin, margin_status, _, _, margin_flags = _value(
            raw_moe,
            margin_annotation,
            cell.get("moe_present", "raw_moe" in cell),
            "moe",
            True,
        )
        flags.extend(margin_flags)
        if margin_status == "open_ended_median" and status == "valid":
            # The MOE identifies an open-ended interval even when a bulk file
            # omits the estimate annotation that would describe its bound.
            value, status = None, "open_ended_median"
            flags.append("estimate_bound_unavailable")
    else:
        if raw_moe is not None or margin_annotation not in {None, ""}:
            raise ValidationError(
                "A Decennial count cannot acquire an ACS sampling margin of error."
            )
        margin, margin_status = None, "not_applicable"
    geography = _geography(cell.get("geography"), year)
    topic, unit, dollar_year = _semantics(dataset, year, variable, table)
    if (
        unit in {"persons", "households", "housing_units", "occupied_housing_units"}
        and value is not None
        and (value < 0 or value != value.to_integral_value())
    ):
        raise ValidationError("A published count must be a nonnegative integer.")
    if unit == "unknown":
        flags.append("unit_unknown")
    refs = _references(cell.get("source_refs"))
    identity = [
        dataset,
        year,
        geography["geography_level"],
        geography["geoid"],
        variable,
    ]
    observation_id = hashlib.sha256(
        json.dumps(identity, separators=(",", ":")).encode()
    ).hexdigest()
    row = {
        "observation_id": observation_id,
        "record_hash": "",
        "dataset": dataset,
        "release_year": year,
        "period_start_year": year - 4 if dataset == "acs/acs5" else year,
        "period_end_year": year,
        "period_kind": "acs_5_year"
        if dataset == "acs/acs5"
        else "acs_1_year"
        if acs
        else "decennial",
        "reference_date": None if acs else f"{year}-04-01",
        **geography,
        "variable_id": variable,
        "table_id": table,
        "label": metadata.get("label"),
        "concept": metadata.get("concept"),
        "universe": metadata.get("universe"),
        "topic": topic,
        "unit": unit,
        "dollar_basis_year": dollar_year,
        "estimate": value,
        "moe": margin,
        "moe_confidence_level": Decimal("0.900000000") if acs else None,
        "estimate_status": status,
        "moe_status": margin_status,
        "raw_estimate": raw_estimate,
        "raw_moe": raw_moe,
        "estimate_annotation": annotation,
        "moe_annotation": margin_annotation,
        "bound_value": bound,
        "bound_direction": direction,
        "quality_flags_json": json.dumps(sorted(set(flags)), separators=(",", ":")),
        "source_refs_json": json.dumps(refs, sort_keys=True, separators=(",", ":")),
        "source_methods": _source_methods(refs),
        "evidence_type": evidence_type,
    }
    row["record_hash"] = record_hash(row)
    return {name: row[name] for name in COLUMNS}


def normalize_cells(
    cells: Iterable[dict[str, Any]], evidence_type: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalize cells, collapse identical duplicates, and summarize data quality.

    Args:
        cells: Raw source observations, potentially from overlapping selections.
        evidence_type: ``live`` or ``synthetic`` for this complete snapshot.

    Returns:
        Unique observations in deterministic order and counts with explicit
        denominators. Original source references of identical duplicates are
        combined. Conflicting duplicate identities are never silently chosen.

    Raises:
        ValidationError: A cell is invalid or two source cells conflict.
    """
    if not isinstance(evidence_type, str) or evidence_type not in {"live", "synthetic"}:
        raise ValidationError("Observation evidence must be live or synthetic.")
    records: dict[str, dict[str, Any]] = {}
    input_count = duplicates = 0
    for cell in cells:
        input_count += 1
        row = normalize_cell(cell, evidence_type)
        identity = row["observation_id"]
        previous = records.get(identity)
        if previous is None:
            records[identity] = row
            continue
        if previous["record_hash"] != row["record_hash"]:
            raise ValidationError(
                "Conflicting duplicate observation for "
                f"{row['dataset']}/{row['release_year']}/{row['geoid']}/{row['variable_id']}."
            )
        refs = _references(
            json.loads(previous["source_refs_json"])
            + json.loads(row["source_refs_json"])
        )
        previous["source_refs_json"] = json.dumps(
            refs, sort_keys=True, separators=(",", ":")
        )
        previous["source_methods"] = _source_methods(refs)
        previous["source_geoid"] = previous["source_geoid"] or row["source_geoid"]
        duplicates += 1
    rows = sorted(
        records.values(),
        key=lambda row: (
            row["dataset"],
            row["release_year"],
            row["geography_level"],
            row["geoid"],
            row["variable_id"],
        ),
    )
    estimate_counts = dict(
        sorted(Counter(row["estimate_status"] for row in rows).items())
    )
    moe_counts = dict(sorted(Counter(row["moe_status"] for row in rows).items()))
    flag_counts = Counter(
        flag for row in rows for flag in json.loads(row["quality_flags_json"])
    )
    quality = {
        "input_cell_count": input_count,
        "observation_count": len(rows),
        "duplicates_collapsed": duplicates,
        "estimate_status_counts": estimate_counts,
        "moe_status_counts": moe_counts,
        "quality_flag_counts": dict(sorted(flag_counts.items())),
        "status_count_denominator": "observation_count (unique observations)",
        "evidence_type": evidence_type,
        "numeric_precision": "DECIMAL(38,9), no value rounding",
    }
    return rows, quality

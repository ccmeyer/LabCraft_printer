"""Parse design and maximum-stock tables without applying or optimizing them."""

import math
import re
from typing import Any, Dict, List, Optional, Set, Tuple

import pandas as pd

from PrintingModes import (
    DROPLET_DEFAULT_EJECTION_VOLUME_NL,
    PRINTING_MODE_CHOICES,
    PRINTING_MODE_DROPLET,
    printing_mode_default_ejection_volume_nl,
)


def find_uploaded_design_well_column(df: "pd.DataFrame") -> Optional[str]:
    for col in getattr(df, "columns", []):
        name = str(col).strip().lower()
        if name in ("well", "well id", "well_id", "wellid", "well position", "well_position"):
            return col
    return None


def extract_uploaded_design_well_ids_from_dataframe(
    df: "pd.DataFrame",
) -> Optional[list[Optional[str]]]:
    well_col = find_uploaded_design_well_column(df)
    if well_col is None:
        return None

    uploaded_well_ids: list[Optional[str]] = []
    for v in df[well_col].tolist():
        if v is None or (isinstance(v, float) and pd.isna(v)):
            uploaded_well_ids.append(None)
        else:
            s = str(v).strip()
            uploaded_well_ids.append(s if s else None)

    return uploaded_well_ids if any(w for w in uploaded_well_ids) else None


def split_design_table(df: "pd.DataFrame"):
    """Return a copy of the reagent columns and optional row-aligned well IDs."""
    df_in = df.copy()
    well_col = find_uploaded_design_well_column(df_in)
    well_ids = extract_uploaded_design_well_ids_from_dataframe(df_in)
    if well_col is not None:
        df_in = df_in.drop(columns=[well_col])
    return df_in, well_ids


def normalize_import_token(value) -> str:
    text = re.sub(r"\([^)]*\)", "", str(value or "")).strip().lower()
    text = text.replace("[", " ").replace("]", " ")
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def import_alias_tokens(value) -> Set[str]:
    token = normalize_import_token(value)
    aliases = {
        "amino_acids": {"aas", "amino_acid_mix", "amino_acids"},
        "amino_acid_mix": {"aas", "amino_acids", "amino_acid_mix"},
        "aas": {"aas", "amino_acids", "amino_acid_mix"},
        "polyp": {"polyp", "polyphosphate"},
        "polyphosphate": {"polyp", "polyphosphate"},
        "trna": {"trna", "t_rna"},
        "rnas_inh": {"rnas_inh", "rnase_inhib", "rnase_inhibitor"},
        "rnase_inhib": {"rnas_inh", "rnase_inhib", "rnase_inhibitor"},
    }
    result = {token}
    result.update(aliases.get(token, set()))
    return {x for x in result if x}


def normalize_import_units(value) -> str:
    text = str(value or "").strip().lower()
    text = text.replace("µ", "u").replace("μ", "u")
    text = re.sub(r"\s+", "", text)
    return text


def parse_import_header(raw_header, units_default: str = "") -> Tuple[str, str]:
    raw = str(raw_header).strip()
    units = units_default
    name = raw

    m = re.match(r"^(.*)\((.+)\)\s*$", raw)
    if m:
        name = m.group(1).strip()
        units = m.group(2).strip()
    else:
        parts = raw.split()
        if len(parts) > 1:
            name = " ".join(parts[:-1]).strip()
            units = parts[-1].strip()

    return (name or raw, units or units_default or "arb")


def parse_import_design_dataframe(
    df: "pd.DataFrame",
    *,
    units_default: str = "",
    droplet_nL_default: float = DROPLET_DEFAULT_EJECTION_VOLUME_NL,
    starting_conc_default: float = 0.0,
) -> Dict[str, Any]:
    df_in, well_ids = split_design_table(df)

    def _row_label(row_index: int) -> str:
        if well_ids and 0 <= row_index < len(well_ids) and well_ids[row_index]:
            return f"well {well_ids[row_index]}"
        return f"row {row_index + 1}"

    reagent_specs: List[Dict[str, Any]] = []
    values_by_name: Dict[str, List[float]] = {}
    issues: List[Dict[str, Any]] = []

    for col in df_in.columns:
        reagent_name, units = parse_import_header(col, units_default=units_default)
        vals: List[float] = []
        for row_index, value in enumerate(df_in[col].tolist()):
            if value is None or (isinstance(value, float) and pd.isna(value)):
                vals.append(0.0)
                continue
            try:
                numeric = float(value)
                if not math.isfinite(numeric):
                    raise ValueError("not finite")
                vals.append(numeric)
            except Exception:
                vals.append(0.0)
                issues.append({
                    "field": "target",
                    "severity": "error",
                    "code": "invalid_target_value",
                    "message": (
                        f"Invalid target value for {reagent_name} in "
                        f"{_row_label(row_index)}; treating it as 0."
                    ),
                    "row_index": int(row_index),
                    "row_label": _row_label(row_index),
                    "reagent": reagent_name,
                    "raw_value": value,
                })

        values_by_name[reagent_name] = vals
        targets = sorted(set(float(v) for v in vals))
        reagent_specs.append({
            "column": col,
            "name": reagent_name,
            "units": units,
            "targets": targets,
            "droplet_nL": float(droplet_nL_default),
            "starting_conc": float(starting_conc_default),
            "tokens": sorted(import_alias_tokens(reagent_name)),
        })

    reactions: List[Dict[Tuple[str, Optional[str]], float]] = []
    n_rows = len(df_in.index)
    for row_index in range(n_rows):
        rxn: Dict[Tuple[str, Optional[str]], float] = {}
        for spec in reagent_specs:
            vals = values_by_name.get(spec["name"], [])
            rxn[(spec["name"], None)] = float(vals[row_index]) if row_index < len(vals) else 0.0
        reactions.append(rxn)

    return {
        "reagent_specs": reagent_specs,
        "reactions": reactions,
        "well_ids": well_ids,
        "issues": issues,
        "row_count": n_rows,
    }


def parse_import_max_stock_dataframe(max_stock_df: Optional["pd.DataFrame"]) -> Dict[str, Any]:
    if max_stock_df is None or getattr(max_stock_df, "empty", True):
        return {"stocks": [], "issues": []}

    def _column_key(value) -> str:
        return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")

    def _is_blank(value) -> bool:
        if value is None:
            return True
        try:
            if pd.isna(value):
                return True
        except Exception:
            pass
        return str(value).strip() == ""

    columns = {_column_key(col): col for col in max_stock_df.columns}
    reagent_col = None
    for candidate in ("reagent", "reagent_name", "name", "stock", "stock_name", "stock_label"):
        if candidate in columns:
            reagent_col = columns[candidate]
            break

    conc_col = None
    for candidate in (
        "stock_conc",
        "max_stock_conc",
        "max_conc",
        "stock_concentration",
        "max_stock_concentration",
        "concentration",
        "conc",
    ):
        if candidate in columns:
            conc_col = columns[candidate]
            break

    units_col = None
    for candidate in ("units", "unit"):
        if candidate in columns:
            units_col = columns[candidate]
            break
    description_col = columns.get("description")
    canonical_col = None
    for candidate in ("reagent_canonical_name", "canonical_name", "canonical_reagent", "display_name"):
        if candidate in columns:
            canonical_col = columns[candidate]
            break
    print_mode_col = None
    for candidate in ("print_mode", "printing_mode", "mode"):
        if candidate in columns:
            print_mode_col = columns[candidate]
            break

    issues: List[Dict[str, Any]] = []
    for column_key in ("droplet_volume_nl", "droplet_nl", "ejection_volume_nl"):
        column = columns.get(column_key)
        if column is not None and any(not _is_blank(value) for value in max_stock_df[column]):
            issues.append({
                "field": "max_stock_csv",
                "severity": "warning",
                "code": "unsupported_ejection_volume_column",
                "message": (
                    f"Stock CSV column '{column}' is not imported. Ejection volume "
                    "uses the selected printing-mode default, shown in the stock table. "
                    "To use another volume, apply the design, edit Ejection Vol (nL) "
                    "in the editor, and recalculate stocks before saving or finalizing."
                ),
            })
    if reagent_col is None or conc_col is None:
        issues.append({
            "field": "max_stock_csv",
            "severity": "error",
            "code": "missing_required_columns",
            "message": "Max stock CSV must include reagent and stock_conc columns.",
        })
        return {"stocks": [], "issues": issues}

    rows: List[Dict[str, Any]] = []
    for row_index, row in max_stock_df.iterrows():
        raw_name = row.get(reagent_col, "")
        if _is_blank(raw_name):
            continue
        name = str(raw_name).strip()
        if not name:
            continue
        raw_conc = row.get(conc_col)
        if _is_blank(raw_conc):
            continue
        try:
            stock_conc = float(raw_conc)
            if not math.isfinite(stock_conc) or stock_conc <= 0:
                raise ValueError("nonpositive")
        except Exception:
            issues.append({
                "field": "max_stock",
                "severity": "warning",
                "code": "invalid_max_stock",
                "message": f"Max stock for {name} is not a positive number.",
                "row_index": int(row_index),
                "reagent": name,
                "raw_value": raw_conc,
            })
            continue

        units = str(row.get(units_col, "") or "").strip() if units_col is not None else ""
        description = (
            str(row.get(description_col, "") or "").strip()
            if description_col is not None and not _is_blank(row.get(description_col, ""))
            else ""
        )
        canonical_name = (
            str(row.get(canonical_col, "") or "").strip()
            if canonical_col is not None and not _is_blank(row.get(canonical_col, ""))
            else ""
        )
        raw_print_mode = row.get(print_mode_col, "") if print_mode_col is not None else ""
        if _is_blank(raw_print_mode):
            printing_mode = PRINTING_MODE_DROPLET
        else:
            raw_mode_text = str(raw_print_mode).strip()
            normalized_mode = raw_mode_text.lower()
            if normalized_mode in PRINTING_MODE_CHOICES:
                printing_mode = normalized_mode
            else:
                printing_mode = PRINTING_MODE_DROPLET
                issues.append({
                    "field": "print_mode",
                    "severity": "warning",
                    "code": "invalid_print_mode",
                    "message": (
                        f"Print mode for {name} must be Droplet or Stream; "
                        "using Droplet."
                    ),
                    "row_index": int(row_index),
                    "reagent": name,
                    "raw_value": raw_print_mode,
                })
        droplet_nL = printing_mode_default_ejection_volume_nl(printing_mode)
        tokens = set(import_alias_tokens(name))
        if description:
            tokens.update(import_alias_tokens(description))
        if canonical_name:
            tokens.update(import_alias_tokens(canonical_name))
        rows.append({
            "name": name,
            "stock_conc": stock_conc,
            "units": units,
            "description": description,
            "canonical_name": canonical_name,
            "printing_mode": printing_mode,
            "droplet_nL": float(droplet_nL),
            "tokens": sorted(tokens),
        })

    return {"stocks": rows, "issues": issues}

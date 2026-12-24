import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

import ExperimentImport
import PrintingModes
from Model import ExperimentModel


def test_import_tables_parse_without_the_qt_application(tmp_path):
    for module in (ExperimentImport, PrintingModes):
        source = Path(module.__file__)
        (tmp_path / source.name).write_bytes(source.read_bytes())

    probe = """
import sys

import pandas as pd

sys.path.insert(0, ".")
import ExperimentImport

design = pd.DataFrame({"Well": ["A1"], "Salt mM": [1]})
stock = pd.DataFrame({"reagent": ["Salt"], "stock_conc": [10]})
parsed = ExperimentImport.parse_import_design_dataframe(design)
assert parsed["well_ids"] == ["A1"]
assert parsed["reagent_specs"][0]["droplet_nL"] == 9.0
assert ExperimentImport.parse_import_max_stock_dataframe(stock)["stocks"][0]["stock_conc"] == 10
assert "PySide6" not in sys.modules
"""
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe],
        cwd=tmp_path,
        check=True,
        timeout=30,
    )


def test_import_targets_keep_well_and_row_context_without_mutating_input():
    frame = pd.DataFrame({
        " Well Position ": [" A1 ", None, "   ", "B3"],
        "Amino acids (mM)": ["bad", "inf", 2, None],
        "Buffer": [2, 1, 2, 0],
    })
    original = frame.copy(deep=True)
    parsed = ExperimentModel()._parse_import_design_dataframe(
        frame, units_default="x", droplet_nL_default=12.5, starting_conc_default=0.5
    )

    pd.testing.assert_frame_equal(frame, original)
    assert parsed["row_count"] == 4
    assert parsed["well_ids"] == ["A1", None, None, "B3"]
    amino, buffer = parsed["reagent_specs"]
    assert amino["name"] == "Amino acids"
    assert amino["units"] == "mM"
    assert amino["tokens"] == ["aas", "amino_acid_mix", "amino_acids"]
    assert amino["targets"] == [0.0, 2.0]
    assert buffer["units"] == "x"
    assert buffer["droplet_nL"] == 12.5
    assert buffer["starting_conc"] == 0.5
    assert parsed["reactions"] == [
        {("Amino acids", None): amino_value, ("Buffer", None): buffer_value}
        for amino_value, buffer_value in [(0, 2), (0, 1), (2, 2), (0, 0)]
    ]
    assert [
        (issue["code"], issue["severity"], issue["row_label"], issue["raw_value"])
        for issue in parsed["issues"]
    ] == [
        ("invalid_target_value", "error", "well A1", "bad"),
        ("invalid_target_value", "error", "row 2", "inf"),
    ]


def test_import_blank_wells_are_automatic_and_header_defaults_agree_on_apply():
    frame = pd.DataFrame({"wellid": ["", None], "Signal uM": [2, 1], "Buffer": [0, 1]})
    model = ExperimentModel()
    parsed = model._parse_import_design_dataframe(frame)
    model.set_uploaded_design_from_dataframe(frame)

    assert parsed["well_ids"] is None
    assert not model.has_explicit_well_assignments()
    assert [(spec["name"], spec["units"]) for spec in parsed["reagent_specs"]] == [
        ("Signal", "uM"), ("Buffer", "arb")
    ]
    assert [(f.name, f.options[0].units) for f in model.factors] == [
        ("Signal", "uM"), ("Buffer", "arb")
    ]


def test_import_stock_aliases_and_defaults_survive_skipped_or_invalid_rows():
    frame = pd.DataFrame({
        "Stock Label": [" ", "PolyP", "bad", "AAs", "water"],
        "Max Stock Concentration": [1, 500, -1, 10, None],
        "Canonical Reagent": ["", "Polyphosphate", "", "Amino acids", ""],
        "Mode": [None, " Stream ", None, None, None],
    })
    parsed = ExperimentModel()._parse_import_max_stock_dataframe(frame)
    poly, amino = parsed["stocks"]
    assert poly["tokens"] == ["polyp", "polyphosphate"]
    assert (poly["printing_mode"], poly["droplet_nL"]) == ("stream", 60.0)
    assert amino["tokens"] == ["aas", "amino_acid_mix", "amino_acids"]
    assert (amino["printing_mode"], amino["droplet_nL"]) == ("droplet", 9.0)
    issue, = parsed["issues"]
    assert (issue["code"], issue["severity"]) == ("invalid_max_stock", "warning")
    assert (issue["row_index"], issue["reagent"]) == (2, "bad")


def test_import_missing_stock_columns_are_distinct_from_absent_optional_table():
    model = ExperimentModel()
    assert model._parse_import_max_stock_dataframe(None) == {"stocks": [], "issues": []}

    parsed = model._parse_import_max_stock_dataframe(pd.DataFrame({"name": ["A"]}))
    assert parsed["stocks"] == []
    issue, = parsed["issues"]
    assert (issue["code"], issue["severity"]) == ("missing_required_columns", "error")


@pytest.mark.parametrize("units", [" \u00b5 M ", "\u03bcM", "uM"])
def test_import_micro_units_match_across_encodings(units):
    assert ExperimentModel._normalize_import_units(units) == "um"

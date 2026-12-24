import pytest

import StockSolutions
from Model import PrinterHead, StockSolution, StockSolutionManager, normalize_printing_mode


def test_model_reexports_the_stock_types_and_mode_normalization():
    assert StockSolution is StockSolutions.StockSolution
    assert StockSolutionManager is StockSolutions.StockSolutionManager
    assert normalize_printing_mode is StockSolutions.normalize_printing_mode


def test_head_shares_stock_identity_and_mode_independently_of_display_rounding():
    manager = StockSolutionManager()
    manager.add_stock_solution("Dye", 99.696, "mM", required_volume=12.5)
    stock = manager.get_stock_by_id("Dye_99.70_mM")
    head = PrinterHead(stock)
    assert isinstance(stock, StockSolution)
    assert head.get_stock_solution() is manager.get_stock_solution("Dye", 99.696, "mM")
    assert stock.required_volume == 12.5
    assert stock.raw_concentration == 99.696
    assert head.get_stock_concentration() == "99.70"
    assert head.get_display_stock_name(new_line=True) == "Dye\n99.7 mM"
    stock.set_printing_mode(" STREAM ")
    assert head.get_printing_mode() == "stream"
    stock.set_printing_mode("unknown")
    assert head.get_printing_mode() == "droplet"
    assert head.get_stock_id() == "Dye_99.70_mM"


def test_stock_identity_and_intended_head_do_not_share_mutable_tags():
    stock = StockSolution("Water_1.00_--", "Water", 1, "--")
    tags = ["original"]
    stock.set_reagent_identity(reagent_id="water", tags=tags)
    stock.set_intended_head_type(head_type_id="fine", tags=tags)
    tags.clear()
    stock.get_reagent_identity()["tags"].append("edited")
    stock.get_intended_head_type()["tags"].clear()

    assert stock.get_reagent_identity()["tags"] == ["original"]
    assert stock.get_intended_head_type()["tags"] == ["original"]
    assert stock.get_reagent_identity()["reagent_id"] == "water"
    assert stock.get_intended_head_type()["head_type_id"] == "fine"
    assert stock.get_stock_name() == "Water"


def test_bulk_duplicate_keeps_the_registered_stock():
    manager = StockSolutionManager()
    manager.add_all_stock_solutions(["Dye_2.00_mM"])
    original = manager.get_stock_by_id("Dye_2.00_mM")
    with pytest.raises(ValueError, match="Duplicate runtime stock ID"):
        manager.add_all_stock_solutions(["Dye_2.00_mM"])
    assert manager.get_stock_solution("Dye", 2, "mM") is original

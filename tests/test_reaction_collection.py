import pytest

import Reactions
from Model import ReactionCollection, ReactionComposition, Reagent, StockSolution, Well


def test_model_reexports_the_reaction_types():
    assert Reagent is Reactions.Reagent
    assert ReactionComposition is Reactions.ReactionComposition
    assert ReactionCollection is Reactions.ReactionCollection


def test_batch_target_changes_preserve_well_references_and_clamp_or_reset_progress():
    stock = StockSolution("Salt_1.00_mM", "Salt", 1.0, "mM")
    collection = ReactionCollection()
    first = ReactionComposition("R2")
    second = ReactionComposition("R1")
    for reaction in (first, second):
        reaction.add_reagent(stock, 5)
        collection.add_reaction(reaction)
    well = Well("A1")
    well.assign_reaction(first)
    well.record_stock_print(stock.stock_id, 3)
    reagent = first.get_reagent_by_id(stock.stock_id)
    assert isinstance(reagent, Reagent)
    assert reagent.stock_solution is stock
    assert second.get_reagent_by_id(stock.stock_id) is not reagent

    targets = [[("Salt", 1.0, "mM", count)] for count in (2, 7)]
    assert collection.reset_from_iterator(iter(targets))
    assert collection.get_reaction("R2") is well.get_assigned_reaction() is first
    assert first.get_reagent_by_id(stock.stock_id) is reagent
    assert reagent.added_droplets == 2
    assert reagent.completed and well.check_all_complete()
    assert second.get_remaining_droplets_for_stock(stock.stock_id) == 7

    assert collection.set_reaction_items_for_index(0, targets[1])
    assert well.get_remaining_droplets(stock.stock_id) == 5
    assert not reagent.completed
    assert collection.replace_all_reaction_items(targets, preserve_progress=False)
    assert well.get_remaining_droplets(stock.stock_id) == 2
    assert reagent.added_droplets == 0
    assert not well.check_all_complete()


def test_collection_rejects_wrong_type_and_skips_absent_reagents():
    collection = ReactionCollection()
    with pytest.raises(ValueError, match="ReactionComposition"):
        collection.add_reaction(object())
    assert collection.is_empty()

    reaction = ReactionComposition("R1")
    collection.add_reaction(reaction)
    items = [("Salt", 1.0, "mM", 4)]
    assert not collection.set_reaction_items_for_index(-1, items)
    assert not collection.set_reaction_items_for_index(1, items)
    assert collection.set_reaction_items_for_index(0, items)
    reaction.record_stock_print("Salt_1.00_mM", 1)
    assert reaction.get_all_reagents() == {}
    assert reaction.check_stock_complete("Salt_1.00_mM")

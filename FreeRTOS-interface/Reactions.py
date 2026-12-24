"""Reaction assignments and per-stock droplet progress."""

from PySide6.QtCore import QObject

from StockIdentity import stock_id_for_parts


class Reagent(QObject):
    '''
    Represents an amount of a stock solution that should be added to a specific reaction
    A reaction composition is comprised of one or more Reagents that when mixed together creates the target composition
    Contains the stock solution, the number of droplets needed and tracks how much of the reagent has been added
    '''
    def __init__(self, stock_solution, droplets):
        super().__init__()
        self.stock_solution = stock_solution
        self.target_droplets = droplets     # Number of droplets to be added to the reaction
        self.added_droplets = 0             # Number of droplets that have already been added
        self.completed = False              # States whether all required droplets have been added

    def get_target_droplets(self):
        return self.target_droplets

    def get_remaining_droplets(self):
        return max(0, self.target_droplets - self.added_droplets)

    def add_droplets(self, droplets):
        self.added_droplets += droplets

    def is_complete(self):
        if self.added_droplets >= self.target_droplets:
            self.completed = True
            return True
        else:
            self.completed = False
            return False

    def set_target_droplets(self, droplets: int, *, preserve_progress: bool = True):
        """Update the target count; optionally clamp or reset progress."""
        new_target = int(max(0, droplets))
        self.target_droplets = new_target
        if preserve_progress:
            # If we've already printed more than the new target, clamp down.
            self.added_droplets = min(self.added_droplets, self.target_droplets)
        else:
            self.added_droplets = 0
        self.completed = self.is_complete()


class ReactionComposition(QObject):
    '''
    Represents a reaction composition which will be assigned to a well
    It is comprised of multiple Reagent objects which represent how many droplets of each stock solution need to be added to the reaction
    Each reaction composition should only have one Reagent instance per stock solution
    '''
    def __init__(self, unique_id):
        super().__init__()
        self.unique_id = unique_id
        self.reagents = {}  # Dictionary to hold Reagent objects with the required number of droplets

    def add_reagent(self, stock_solution,droplets):
        """
        Create an instance of the Reagent class using a StockSolution instance and the target number of droplets.
        Reagents are stored in a dictionary using the stock id to reference them
        """
        self.reagents.update({stock_solution.stock_id:Reagent(stock_solution,droplets)})

    def get_all_reagents(self):
        """Get all reagents and their concentrations in this reaction."""
        return self.reagents

    def get_all_target_droplets(self):
        return {stock_id: reagent.get_target_droplets() for stock_id, reagent in self.reagents.items()}

    def get_target_droplets_for_stock(self, stock_id):
        # If a stock isn’t part of this reaction, required droplets are 0
        r = self.reagents.get(stock_id)
        return r.get_target_droplets() if r is not None else 0

    def get_remaining_droplets_for_stock(self, stock_id):
        r = self.reagents.get(stock_id)
        return r.get_remaining_droplets() if r is not None else 0

    def record_stock_print(self, stock_id, droplets):
        # Ignore prints for stocks not present in this reaction
        r = self.reagents.get(stock_id)
        if r is not None:
            r.add_droplets(droplets)

    def check_stock_complete(self, stock_id):
        # If a stock isn’t part of this reaction, it’s “complete” by definition
        r = self.reagents.get(stock_id)
        return True if r is None else r.is_complete()

    def check_all_complete(self):
        for reagent in self.reagents.values():
            if not reagent.is_complete():
                return False
        else:
            return True

    def reset_all_reagents(self):
        for reagent in self.reagents.values():
            reagent.added_droplets = 0
            reagent.completed = False

    def reset_reagent_by_id(self,stock_id):
        self.reagents[stock_id].added_droplets = 0
        self.reagents[stock_id].completed = False

    def get_reagent_by_id(self,stock_id):
        return self.reagents[stock_id]

    def set_reagent_target_droplets(self, stock_id: str, droplets: int, *, preserve_progress: bool = True) -> bool:
        r = self.reagents.get(stock_id)
        if r is None:
            # We assume the reagent set doesn't change when dv changes; silently ignore.
            return False
        r.set_target_droplets(droplets, preserve_progress=preserve_progress)
        return True


class ReactionCollection(QObject):
    '''
    Represents the collection of all reactions that make up an experiment.
    The reaction collection contains all the specific reaction composition objects.
    It also allows for general information to be extracted from the pool of reactions.
    '''
    def __init__(self):
        super().__init__()
        self.reactions = {}  # Dictionary to hold ReactionComposition objects by name

    def add_reaction(self, reaction):
        """Add a unique reaction to the collection."""
        if not isinstance(reaction, ReactionComposition):
            raise ValueError("Must add a ReactionComposition object.")
        if reaction.unique_id not in self.reactions:
            self.reactions[reaction.unique_id] = reaction
        else:
            raise ValueError(f"Reaction '{reaction.name}' already exists in the collection.")

    def remove_reaction(self, name):
        """Remove a reaction from the collection by its name."""
        if name in self.reactions:
            del self.reactions[name]
        else:
            raise ValueError(f"Reaction '{name}' not found in the collection.")

    def is_empty(self):
        """Check if the collection is empty."""
        return len(self.reactions) == 0

    def get_reaction(self, name):
        """Get a reaction by its name."""
        return self.reactions.get(name, None)

    def get_all_reactions(self):
        """Get all reactions in the collection."""
        return list(self.reactions.values())

    def get_max_droplets(self, stock_id):
        """Get the maximum concentration of a specific reagent across all reactions."""
        max_droplets = None
        for reaction in self.get_all_reactions():
            droplets = reaction.get_target_droplets_for_stock(stock_id)
            if droplets is not None:
                if max_droplets is None or droplets > max_droplets:
                    max_droplets = droplets
        return max_droplets

    def clear_all_reactions(self):
        """Clear all reactions from the collection."""
        self.reactions = {}

    # ---- helpers -------------------------------------------------
    @staticmethod
    def _stock_id_from_tuple(reagent_name: str, concentration: float, units: str) -> str:
        return stock_id_for_parts(reagent_name, concentration, units)

    def _reaction_by_index(self, index: int) -> ReactionComposition | None:
        rxns = list(self.reactions.values())
        if 0 <= index < len(rxns):
            return rxns[index]
        return None

    # ---- APIs ExperimentModel._rebind_runtime_assignments_to_current_plans() tries ----
    def set_reaction_items_for_index(self, index: int, items: list[tuple[str, float, str, int]],
                                     *, preserve_progress: bool = True) -> bool:
        """
        items: [(reagent_name, stock_conc, units, drops), ...] for one reaction.
        Only updates targets for reagents that already exist in the reaction.
        """
        rxn = self._reaction_by_index(index)
        if rxn is None:
            return False

        # Update provided items
        for reagent_name, conc, units, drops in items:
            sid = self._stock_id_from_tuple(reagent_name, conc, units)
            rxn.set_reagent_target_droplets(sid, int(drops), preserve_progress=preserve_progress)

        # Re-validate completion flags for this reaction
        rxn.check_all_complete()
        return True

    def reset_from_iterator(self, iterator, *, preserve_progress: bool = True) -> bool:
        """Batch update: iterator yields items for reaction 0, 1, 2, ..."""
        for idx, items in enumerate(iterator):
            self.set_reaction_items_for_index(idx, items, preserve_progress=preserve_progress)
        return True

    def replace_all_reaction_items(self, items_list: list[list[tuple[str, float, str, int]]],
                                   *, preserve_progress: bool = True) -> bool:
        """Batch update from a materialized list."""
        for idx, items in enumerate(items_list):
            self.set_reaction_items_for_index(idx, items, preserve_progress=preserve_progress)
        return True

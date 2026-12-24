"""Runtime stock solutions and concentration display."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from PySide6.QtCore import QObject

from PrintingModes import (
    PRINTING_MODE_CHOICES,
    PRINTING_MODE_DROPLET,
    PRINTING_MODE_STREAM,
    normalize_printing_mode,
)
from StockIdentity import stock_id_for_parts


def _format_stock_display_sig_figs(value, sig_figs: int = 3) -> str:
    try:
        dec_value = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return str(value)

    if not dec_value.is_finite():
        return str(value)
    if dec_value == 0:
        return "0"

    exponent = dec_value.adjusted() - (int(sig_figs) - 1)
    quantum = Decimal(f"1e{exponent}")
    rounded = dec_value.quantize(quantum, rounding=ROUND_HALF_UP)
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "+0") else text


class StockSolution(QObject):
    '''
    Represents a specific instance of a reagent at a certain concentration
    Each stock solution can be assigned to a printer head.
    '''
    def __init__(self, stock_id, reagent_name,concentration,units, required_volume=None):
        super().__init__()
        self.stock_id = stock_id
        self.reagent_name = reagent_name
        self.raw_concentration = float(concentration)
        self.concentration = f"{self.raw_concentration:.2f}"
        self.units = units
        self.required_volume = required_volume
        self.reagent_id = None
        self.display_name = None
        self.reagent_family = None
        self.glycerol_percent = None
        self.tags = []
        self.notes = ""
        self.intended_head_type_id = None
        self.intended_head_type_display_name = None
        self.intended_nominal_nozzle_diameter_um = None
        self.intended_head_type_tags = []
        self.intended_head_type_notes = ""
        self.printing_mode = PRINTING_MODE_DROPLET

    def get_stock_id(self):
        return self.stock_id

    def get_reagent_name(self):
        return self.reagent_name

    def get_stock_concentration(self):
        return self.concentration

    def get_display_stock_concentration(self, sig_figs: int = 3):
        return _format_stock_display_sig_figs(self.raw_concentration, sig_figs=sig_figs)

    def get_display_stock_name(self, new_line=False, sig_figs: int = 3):
        if self.units == '--':
            return f"{self.reagent_name}"
        display_concentration = self.get_display_stock_concentration(sig_figs=sig_figs)
        if new_line:
            return f"{self.reagent_name}\n{display_concentration} {self.units}"
        return f"{self.reagent_name} - {display_concentration} {self.units}"

    def get_stock_name(self,new_line=False):
        return self.get_display_stock_name(new_line=new_line)

    def set_reagent_identity(
        self,
        *,
        reagent_id=None,
        display_name=None,
        reagent_family=None,
        glycerol_percent=None,
        tags=None,
        notes=None,
    ):
        self.reagent_id = reagent_id
        self.display_name = display_name
        self.reagent_family = reagent_family
        self.glycerol_percent = glycerol_percent
        self.tags = list(tags or [])
        self.notes = "" if notes is None else str(notes)

    def get_reagent_identity(self):
        return {
            "reagent_id": self.reagent_id,
            "display_name": self.display_name,
            "reagent_family": self.reagent_family,
            "glycerol_percent": self.glycerol_percent,
            "tags": list(self.tags or []),
            "notes": self.notes,
        }

    def set_intended_head_type(
        self,
        *,
        head_type_id=None,
        display_name=None,
        nominal_nozzle_diameter_um=None,
        tags=None,
        notes=None,
    ):
        self.intended_head_type_id = head_type_id
        self.intended_head_type_display_name = display_name
        self.intended_nominal_nozzle_diameter_um = nominal_nozzle_diameter_um
        self.intended_head_type_tags = list(tags or [])
        self.intended_head_type_notes = "" if notes is None else str(notes)

    def get_intended_head_type(self):
        return {
            "head_type_id": self.intended_head_type_id,
            "display_name": self.intended_head_type_display_name,
            "nominal_nozzle_diameter_um": self.intended_nominal_nozzle_diameter_um,
            "tags": list(self.intended_head_type_tags or []),
            "notes": self.intended_head_type_notes,
        }

    def set_printing_mode(self, printing_mode=None):
        self.printing_mode = normalize_printing_mode(printing_mode)

    def get_printing_mode(self):
        return normalize_printing_mode(getattr(self, "printing_mode", None))


class StockSolutionManager(QObject):
    '''
    Manages all the stock solutions that are included in the experiment
    When a new stock solution is to be added, it creates a new instance of the StockSolution class and assigns it a unique id
    This class is mostly used to coordinate which stock solutions go to which printer head
    '''
    def __init__(self):
        super().__init__()
        self.stock_solutions = {}

    def add_all_stock_solutions(self,stock_solution_list):
        for stock_id in stock_solution_list:
            reagent_name, concentration_str, units = stock_id.split('_')
            concentration = float(concentration_str[:])  # Remove 'M' and convert to float
            if stock_id in self.stock_solutions.keys():
                raise ValueError(f"Duplicate runtime stock ID {stock_id!r}.")
            self.stock_solutions.update({stock_id:StockSolution(stock_id,reagent_name,concentration,units)})

    def add_stock_solution(self, reagent_name, concentration, units, required_volume=None):
        stock_id = self._make_stock_id(reagent_name, concentration, units)
        if stock_id in self.stock_solutions:
            raise ValueError(f"Duplicate runtime stock ID {stock_id!r}.")
        print('Adding stock solution:',stock_id)
        self.stock_solutions.update({
            stock_id: StockSolution(stock_id, reagent_name, float(concentration), units, required_volume=required_volume)
        })

    def get_stock_solution(self, reagent_name, concentration, units):
        """Retrieve a reagent-concentration pair."""
        stock_id = self._make_stock_id(reagent_name, concentration, units)
        return self.stock_solutions.get(stock_id)

    def get_stock_by_id(self, stock_id):
        return self.stock_solutions[stock_id]

    def get_all_stock_solutions(self):
        return self.stock_solutions.values()

    def get_stock_solution_names(self):
        return list(self.stock_solutions.keys())

    def get_formatted_from_stock_id(self, stock_id, *, distinguish=False):
        stock = self.get_stock_by_id(stock_id)
        label = stock.get_stock_name()
        # Three significant figures can hide the difference between loaded stocks.
        if distinguish and any(
            other is not stock and other.get_stock_name() == label
            for other in self.stock_solutions.values()
        ):
            return f"{stock.get_reagent_name()} - {stock.get_stock_concentration()} {stock.units}"
        return label

    def get_stock_solution_names_formated(self):
        return [stock.get_stock_name() for stock_id,stock in self.stock_solutions.items()]

    def get_stock_id_from_formatted(self,formatted_name):
        for stock_id,stock in self.stock_solutions.items():
            if formatted_name == stock.get_stock_name():
                return stock_id
        return None

    def clear_all_stock_solutions(self):
        self.stock_solutions = {}

    def _make_stock_id(self, reagent_name, concentration, units):
        return stock_id_for_parts(reagent_name, concentration, units)

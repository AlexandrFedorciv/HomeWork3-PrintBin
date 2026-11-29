"""PrintBin MCP server: the maker-shop inventory (filament, screws, magnets, glue ...).

Runs over stdio; the agent starts it as a subprocess. State lives in data/inventory.json.
Quantities are stored in base units: g for filament, ml for liquids, pcs for parts.
"""
import json
import os
import shutil
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError  # its message reaches the model; other exceptions are hidden

DATA = Path(__file__).parent / "data"
SEED = DATA / "inventory_seed.json"
# Tests point this at a temp file so they never touch the real inventory.
STORE = Path(os.getenv("PRINTBIN_INVENTORY", DATA / "inventory.json"))

TO_BASE = {"g": ("g", 1), "kg": ("g", 1000), "ml": ("ml", 1), "l": ("ml", 1000), "pcs": ("pcs", 1), "pc": ("pcs", 1)}

server = MCPServer("printbin-inventory", instructions="Maker-shop inventory. Units: g, kg, ml, l, pcs.")


def _load():
    if not STORE.exists():
        shutil.copy(SEED, STORE)
    return json.loads(STORE.read_text())


def _save(items):
    STORE.write_text(json.dumps(dict(sorted(items.items())), indent=2))


def _key(name):
    key = " ".join(str(name).lower().split())
    if not key:
        raise ToolError("name must not be empty")
    return key


def _num(x):
    x = round(x, 2)
    return int(x) if x == int(x) else x  # 8, not 8.0


def _to_base(quantity, unit):
    if unit not in TO_BASE:
        raise ToolError(f"Unknown unit '{unit}'. Use one of: {', '.join(TO_BASE)}.")
    if not isinstance(quantity, (int, float)) or quantity <= 0:
        raise ToolError(f"quantity must be a positive number, got {quantity!r}")
    base, factor = TO_BASE[unit]
    return _num(quantity * factor), base


@server.tool()
def list_inventory() -> dict:
    """List every item in stock with its quantity and unit (items at 0 are included)."""
    return {"items": _load()}


@server.tool()
def check_quantity(name: str) -> dict:
    """Return how much of one item is in stock. Unknown items return quantity 0."""
    item = _load().get(_key(name))
    return {"name": _key(name), "quantity": item["quantity"] if item else 0, "unit": item["unit"] if item else None,
            "known": item is not None}


@server.tool()
def add_item(name: str, quantity: float, unit: str) -> dict:
    """Add stock (e.g. after shopping). Creates the item if it is new."""
    items, key = _load(), _key(name)
    amount, base = _to_base(quantity, unit)
    current = items.get(key, {"quantity": 0, "unit": base})
    if current["unit"] != base:
        raise ToolError(f"'{key}' is tracked in {current['unit']}, cannot add {unit}.")
    items[key] = {"quantity": _num(current["quantity"] + amount), "unit": base}
    _save(items)
    return {"name": key, **items[key]}


@server.tool()
def deduct_item(name: str, quantity: float, unit: str) -> dict:
    """Use up stock (e.g. a finished print). Fails, changing nothing, if there is not enough."""
    items, key = _load(), _key(name)
    amount, base = _to_base(quantity, unit)
    if key not in items:
        raise ToolError(f"'{key}' is not in the inventory. Add it first (buy it) or check the name with list_inventory.")
    if items[key]["unit"] != base:
        raise ToolError(f"'{key}' is tracked in {items[key]['unit']}, cannot deduct {unit}.")
    if items[key]["quantity"] < amount:
        raise ToolError(f"Only {items[key]['quantity']} {base} of '{key}' in stock, cannot deduct {amount}.")
    items[key]["quantity"] = _num(items[key]["quantity"] - amount)
    _save(items)
    return {"name": key, **items[key]}


if __name__ == "__main__":
    server.run()

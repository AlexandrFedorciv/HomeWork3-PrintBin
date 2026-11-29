"""Offline checks: real MCP server (in-process, temp inventory) + scripted fake model. Run: python test_agent.py"""
import asyncio
import json
import os
import shutil
import tempfile
from pathlib import Path

os.environ["PRINTBIN_INVENTORY"] = str(Path(tempfile.mkdtemp()) / "inventory.json")  # before importing the server

from mcp import Client  # noqa: E402

import inventory_server  # noqa: E402
from agent import run  # noqa: E402


class ScriptedChat:
    """Returns one scripted tool call per turn and records every tool result it gets back."""
    def __init__(self, *calls):
        self.calls, self.seen = list(calls), []

    def turn(self, user_text=None, results=()):
        self.seen += [(out, err) for _, out, err in results]
        name, args = self.calls.pop(0)
        return "", [(f"c{len(self.seen)}", name, args)]


async def main():
    shutil.copy(inventory_server.SEED, inventory_server.STORE)
    async with Client(inventory_server.server) as mcp:
        # Pi case needs 90 g PETG (have 120), 4 inserts (have 2), 4 M3 screws (have 10): only 2 inserts are missing.
        chat = ScriptedChat(
            ("search_projects", {"query": "tech", "allowed_filaments": ["tpu"]}),          # no results -> error
            ("write_shopping_list", {"project_ids": ["pi-case"], "items": [{"name": "m3 screw", "quantity": 4, "unit": "pcs"}]}),  # wrong
            ("write_shopping_list", {"project_ids": ["pi-case"], "items": [{"name": "m3 heat-set insert", "quantity": 2, "unit": "pcs"}]}),
            ("deduct_item", {"name": "m3 heat-set insert", "quantity": 4, "unit": "pcs"}),  # not bought yet -> error
            ("final_answer", {"status": "plan", "summary": "too early"}),                   # inventory mismatch -> error
            ("add_item", {"name": "m3 heat-set insert", "quantity": 2, "unit": "pcs"}),
            ("deduct_item", {"name": "m3 heat-set insert", "quantity": 4, "unit": "pcs"}),
            ("deduct_item", {"name": "petg filament", "quantity": 0.09, "unit": "kg"}),     # unit conversion
            ("deduct_item", {"name": "m3 screw", "quantity": 4, "unit": "pcs"}),
            ("final_answer", {"status": "plan", "summary": "Pi case"}),
        )
        result = await run("plan 1 print", chat, mcp, log=lambda _: None)
        errors = [out for out, err in chat.seen if err]
        assert len(errors) == 4, errors
        assert "No projects match" in errors[0] and "m3 heat-set insert' is missing 2" in errors[1], errors
        assert "Only 2" in errors[2] and "Inventory does not match" in errors[3], errors
        assert result["status"] == "ok", result
        assert result["shopping_list"] == [{"name": "m3 heat-set insert", "quantity": 2, "unit": "pcs"}]
        after = result["inventory_after"]
        assert after["petg filament"]["quantity"] == 30 and after["m3 heat-set insert"]["quantity"] == 0, after

        # Clarification without a user ends cleanly; the step cap stops a model that never finishes.
        chat = ScriptedChat(("final_answer", {"status": "clarification", "question": "How many prints?"}))
        assert (await run("plan some prints", chat, mcp, log=lambda _: None))["status"] == "needs_clarification"
        chat = ScriptedChat(*[("check_quantity", {"name": "pla filament"})] * 3)
        assert (await run("x", chat, mcp, max_steps=3, log=lambda _: None))["status"] == "failed"
    print("all tests passed")


asyncio.run(main())

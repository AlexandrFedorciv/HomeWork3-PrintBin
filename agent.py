"""PrintBin agent: plans N 3D prints from what is in the maker shop, buys only what is missing,
and leaves the inventory as it will be after the prints are done.

Usage: python agent.py "plan 3 prints for my desk, PLA only" [--provider anthropic|groq|openai|ollama|local] [--reset] [--no-input]
"""
import argparse
import asyncio
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from mcp import Client, StdioServerParameters

from catalog import BY_ID, ToolError, required_materials, search_projects
from inventory_server import SEED, STORE, TO_BASE
from llm import LLMError, make_chat

ROOT = Path(__file__).parent
OUT = ROOT / "output"

SYSTEM = """You are PrintBin, a 3D-printing maker-shop agent. You act only through tools.

Goal: plan exactly the number of prints the user asks for, respecting their constraints
(filaments, print time, difficulty, theme). Then shop for what is missing and use up the materials.

Steps, in this order:
1. list_inventory to see what is in stock.
2. search_projects to find projects that fit (retry with fewer filters if nothing matches).
   Prefer projects that use materials already in stock.
3. write_shopping_list with the chosen project ids and ONLY the missing amounts
   (needed minus in stock, from the inventory at the start). It checks your math and tells you what is wrong.
4. add_item for every item on the shopping list (the user buys them).
5. deduct_item for every material each chosen project uses.
6. final_answer with status "plan" and a short summary.

If a tool returns an error, read it, fix the input and retry. Use exact item names from the inventory/catalog
and units g, ml or pcs. If the request is impossible or unclear (too few matching projects, contradictory
constraints, no number of prints), call final_answer with status "clarification" and one concrete question."""

LOCAL_TOOLS = [
    {"name": "search_projects", "description": "Search the print-project catalog. Returns projects with print hours, difficulty and the materials each needs.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Words to match in name or tags, e.g. 'desk tech'. Empty lists everything."},
         "max_hours": {"type": "number", "description": "Maximum print time per project"},
         "allowed_filaments": {"type": "array", "items": {"type": "string", "enum": ["pla", "petg", "tpu"]}},
         "difficulty": {"type": "string", "enum": ["beginner", "intermediate", "advanced"]}}}},
    {"name": "write_shopping_list", "description": "Write the shopping list file. List only items missing for the chosen projects, with the missing amount.",
     "input_schema": {"type": "object", "required": ["project_ids", "items"], "properties": {
         "project_ids": {"type": "array", "items": {"type": "string"}},
         "items": {"type": "array", "items": {"type": "object", "required": ["name", "quantity", "unit"], "properties": {
             "name": {"type": "string"}, "quantity": {"type": "number"}, "unit": {"type": "string"}}}}}}},
    {"name": "final_answer", "description": "End the run. status 'plan' after shopping and deducting; 'clarification' to ask the user one question.",
     "input_schema": {"type": "object", "required": ["status"], "properties": {
         "status": {"type": "string", "enum": ["plan", "clarification"]},
         "summary": {"type": "string"}, "question": {"type": "string"}}}},
]


def _amount(quantity, unit):
    if unit not in TO_BASE:
        raise ToolError(f"Unknown unit '{unit}'. Use g, ml or pcs.")
    base, factor = TO_BASE[unit]
    return round(quantity * factor, 2), base


def check_shopping_list(project_ids, items, start):
    """Return {name: (qty, unit)} to buy, or raise ToolError saying exactly what is wrong."""
    needs = required_materials(project_ids)
    missing = {n: (q - start.get(n, {}).get("quantity", 0), u) for n, (q, u) in needs.items()
               if q > start.get(n, {}).get("quantity", 0)}
    listed, problems = {}, []
    for item in items:
        name = " ".join(item["name"].lower().split())
        qty, unit = _amount(item["quantity"], item["unit"])
        listed[name] = (listed.get(name, (0, unit))[0] + qty, unit)
    for name, (qty, unit) in listed.items():
        if name not in missing:
            problems.append(f"'{name}' is not missing (needed {needs.get(name, (0,))[0]}, in stock "
                            f"{start.get(name, {}).get('quantity', 0)}); remove it.")
        elif unit != missing[name][1] or qty < missing[name][0]:
            problems.append(f"'{name}': need to buy at least {missing[name][0]} {missing[name][1]}, listed {qty} {unit}.")
    problems += [f"'{n}' is missing {q} {u} but not on the list." for n, (q, u) in missing.items() if n not in listed]
    if problems:
        raise ToolError("Shopping list rejected: " + " ".join(problems))
    return listed


def write_list_file(project_ids, bought):
    OUT.mkdir(exist_ok=True)
    path = OUT / "shopping_list.md"
    lines = ["# Shopping list", "", f"For: {', '.join(BY_ID[p]['name'] for p in project_ids)}", ""]
    lines += [f"- [ ] {name}: {qty} {unit}" for name, (qty, unit) in bought.items()] or ["Nothing to buy, everything is in stock."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def tool_text(result):
    return "".join(getattr(c, "text", "") for c in result.content)


async def run(request, chat, mcp, ask=None, max_steps=40, log=print):
    """The agent loop. Always ends with a structured result within max_steps."""
    start = json.loads(tool_text(await mcp.call_tool("list_inventory", {})))["items"]
    log(f"[start] inventory: {json.dumps(start)}")
    state = {"projects": None, "bought": None}
    user_text, results = f"Request: {request}", []

    for step in range(1, max_steps + 1):
        text, calls = chat.turn(user_text, results)
        user_text, results = None, []
        if text.strip():
            log(f"[step {step}] model: {text.strip()}")
        if not calls:
            user_text = "Act only through tool calls. Call final_answer when you are done."
            continue
        for cid, name, args in calls:
            log(f"[step {step}] -> {name}({json.dumps(args, ensure_ascii=False)})")
            is_error = False
            try:
                if args is None:
                    raise ToolError("Tool arguments were not valid JSON.")
                if name == "search_projects":
                    out = search_projects(**args)
                elif name == "write_shopping_list":
                    bought = check_shopping_list(args["project_ids"], args["items"], start)
                    state.update(projects=list(args["project_ids"]), bought=bought)
                    out = {"written": str(write_list_file(args["project_ids"], bought).relative_to(ROOT)),
                           "items": {n: f"{q} {u}" for n, (q, u) in bought.items()}}
                elif name == "final_answer":
                    done = await finish(args, state, start, mcp, ask, step)
                    if done.get("status") in ("ok", "needs_clarification"):
                        return done
                    out = done  # a user answer to a clarifying question
                elif name in MCP_TOOLS:
                    r = await mcp.call_tool(name, args)
                    out, is_error = tool_text(r), r.is_error
                else:
                    raise ToolError(f"Unknown tool '{name}'.")
            except (ToolError, KeyError, TypeError) as e:  # bad input from the model: report it, let it replan
                out, is_error = {"error": str(e)}, True
            out = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
            log(f"[step {step}] <- {'ERROR ' if is_error else ''}{out}")
            results.append((cid, out, is_error))
    return {"status": "failed", "reason": f"No final answer within {max_steps} steps.", "steps": max_steps}


async def finish(args, state, start, mcp, ask, step):
    if args.get("status") == "clarification":
        if not args.get("question"):
            raise ToolError("status 'clarification' needs a question.")
        if ask is None:
            return {"status": "needs_clarification", "question": args["question"], "steps": step}
        return {"user_answer": ask(args["question"])}
    if args.get("status") != "plan":
        raise ToolError("status must be 'plan' or 'clarification'.")
    if not state["projects"]:
        raise ToolError("Call write_shopping_list before final_answer.")

    # Self-check: inventory now must equal start + bought - used, item by item.
    needs = required_materials(state["projects"])
    names = set(start) | set(needs) | set(state["bought"])
    expected = {n: round(start.get(n, {}).get("quantity", 0) + state["bought"].get(n, (0,))[0] - needs.get(n, (0,))[0], 2) for n in names}
    after = json.loads(tool_text(await mcp.call_tool("list_inventory", {})))["items"]
    wrong = [f"'{n}' is {after.get(n, {}).get('quantity', 0)}, expected {q}" for n, q in sorted(expected.items())
             if abs(after.get(n, {}).get("quantity", 0) - q) > 0.01]
    if wrong:
        raise ToolError("Inventory does not match start + bought - used: " + "; ".join(wrong)
                        + ". Add bought items and deduct every material used, then call final_answer again.")
    return {"status": "ok", "summary": args.get("summary", ""), "steps": step,
            "plan": [{k: BY_ID[p][k] for k in ("id", "name", "hours", "difficulty", "needs", "steps")} for p in state["projects"]],
            "shopping_list": [{"name": n, "quantity": q, "unit": u} for n, (q, u) in state["bought"].items()],
            "inventory_before": start, "inventory_after": after}


MCP_TOOLS = {"list_inventory", "check_quantity", "add_item", "deduct_item"}


def render(result):
    if result["status"] != "ok":
        return json.dumps(result, indent=2)
    lines = ["# PrintBin plan", "", result["summary"], ""]
    for i, p in enumerate(result["plan"], 1):
        lines += [f"## {i}. {p['name']} ({p['hours']} h, {p['difficulty']})",
                  "Materials: " + ", ".join(f"{n['quantity']} {n['unit']} {n['name']}" for n in p["needs"]),
                  *[f"{j}. {s}" for j, s in enumerate(p["steps"], 1)], ""]
    lines += ["## Shopping list (missing items only)"]
    lines += [f"- {s['name']}: {s['quantity']} {s['unit']}" for s in result["shopping_list"]] or ["- nothing to buy"]
    lines += ["", "## Inventory after the prints", "| item | before | after |", "|---|---|---|"]
    before = result["inventory_before"]
    lines += [f"| {n} | {before.get(n, {}).get('quantity', 0)} | {v['quantity']} {v['unit']} |" for n, v in result["inventory_after"].items()]
    return "\n".join(lines)


async def main():
    load_dotenv(ROOT / ".env")
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252
    parser = argparse.ArgumentParser()
    parser.add_argument("request", help='e.g. "plan 3 prints for my desk, PLA only"')
    parser.add_argument("--provider", default=os.getenv("LLM_PROVIDER", "anthropic"))
    parser.add_argument("--reset", action="store_true", help="start from data/inventory_seed.json")
    parser.add_argument("--no-input", action="store_true", help="stop instead of asking clarifying questions")
    parser.add_argument("--max-steps", type=int, default=40)
    args = parser.parse_args()
    if args.reset:
        shutil.copy(SEED, STORE)

    (ROOT / "traces").mkdir(exist_ok=True)
    trace_path = ROOT / "traces" / f"{args.provider}-{datetime.now():%Y%m%d-%H%M%S}.log"
    server = StdioServerParameters(command=sys.executable, args=[str(ROOT / "inventory_server.py")], env=dict(os.environ))
    with trace_path.open("w", encoding="utf-8") as trace:
        def log(line):
            print(line)
            trace.write(line + "\n")
            trace.flush()

        async with Client(server) as mcp:
            mcp_tools = (await mcp.list_tools()).tools
            tools = [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in mcp_tools] + LOCAL_TOOLS
            chat = make_chat(args.provider, SYSTEM, tools)
            log(f"provider={args.provider} model={chat.model} mcp_tools={[t.name for t in mcp_tools]}")
            log(f"request: {args.request}")
            ask = None if args.no_input else (lambda q: input(f"\nPrintBin asks: {q}\n> "))
            try:
                result = await run(args.request, chat, mcp, ask=ask, max_steps=args.max_steps, log=log)
            except LLMError as e:
                result = {"status": "failed", "reason": str(e)}
        log("\n=== RESULT (structured) ===\n" + json.dumps(result, indent=2, ensure_ascii=False))
        report = render(result)
        log("\n=== REPORT ===\n" + report)
    if result["status"] == "ok":
        OUT.mkdir(exist_ok=True)
        (OUT / "plan.md").write_text(report + "\n", encoding="utf-8")
    print(f"\nTrace saved to {trace_path.relative_to(ROOT)}")


if __name__ == "__main__":
    asyncio.run(main())

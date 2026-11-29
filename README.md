# PrintBin: a 3D-printing maker-shop agent (MCP)

Tell PrintBin how many prints you want and your limits (filament, print time, difficulty, theme).
It checks what is in your shop through an **MCP inventory server**, picks projects, writes a shopping list of
**only the missing items**, buys them, uses up the materials, and shows the **inventory after the prints**.

It's Homework 3 **Option B** (home inventory + shopping agent with MCP) with a different pantry:
filament, screws, magnets and glue instead of food, and print projects instead of dinners.

```
> python agent.py "plan 4 prints for my workshop and tech corner: a Raspberry Pi case, a filament spool holder, plus two more useful prints. PETG is fine."

Plan:          Raspberry Pi 4 case, Filament spool holder, Magnetic tool holder, Desk cable clips
Shopping list: petg filament 120 g, 608 bearing 2 pcs, m3 heat-set insert 2 pcs, neodymium magnet 10x3 2 pcs
Inventory:     petg filament 120 -> 0 g, pla filament 515 -> 355 g, m3 screw 10 -> 4 pcs ...
```

## Architecture

```
                 ┌──────────────────────────── agent.py ────────────────────────────┐
  request ──────►│  agent loop (max 40 steps)                                         │
 "plan N prints" │   1. ask the LLM for the next tool call(s)                         │
                 │   2. run each tool, send the result (or the error) back            │
                 │   3. stop on final_answer, after checking it                       │
                 │                                                                     │
                 │  local tools                       checks done in code              │
                 │   search_projects  (catalog.py)     · shopping list = exactly the   │
                 │   write_shopping_list ─► output/      missing amounts               │
                 │   final_answer                      · inventory after = before      │
                 │                                       + bought − used               │
                 └───────┬───────────────────────────────────────┬────────────────────┘
                         │ llm.py                                │ MCP over stdio
                         ▼                                       ▼
         anthropic (native SDK)                     inventory_server.py (MCP server)
         groq · openai · ollama · local              list_inventory · check_quantity
         (OpenAI-compatible HTTP)                    add_item · deduct_item
                                                      └─► data/inventory.json
```

| File | What it does |
|---|---|
| `inventory_server.py` | MCP server (official `mcp` SDK, v2 `MCPServer`). Stores quantities in base units (g, ml, pcs) and converts kg/l. Rejects unknown units, non-positive amounts, unit mismatches and deducting more than is in stock. |
| `catalog.py` | Mocked project search (the "recipe search"): 12 print projects, each with print hours, difficulty, steps and the exact materials it needs. |
| `agent.py` | The explicit agent loop, the shopping-list writer, the final checks, the trace log and the report. |
| `llm.py` | One `turn()` interface for every provider. Anthropic uses the official SDK; the others use OpenAI-compatible `chat/completions` over plain HTTP. |
| `test_agent.py` | Offline tests: the real MCP server in-process plus a scripted fake model. No key needed. |

### Tools the agent can call

| Tool | Where | Errors the agent must handle |
|---|---|---|
| `list_inventory()` | MCP | |
| `check_quantity(name)` | MCP | unknown items return 0 |
| `add_item(name, quantity, unit)` | MCP | bad unit, unit mismatch, quantity ≤ 0 |
| `deduct_item(name, quantity, unit)` | MCP | not enough in stock, unknown item, bad unit |
| `search_projects(query, max_hours, allowed_filaments, difficulty)` | agent | no matches (lists the known tags), unknown filament |
| `write_shopping_list(project_ids, items)` | agent | an item that isn't missing, a missing item left out, too small an amount |
| `final_answer(status, summary, question)` | agent | finishing before the shopping list, inventory not matching before + bought − used |

### How the loop works

- **Explicit loop.** `run()` in `agent.py` is a plain `for step in range(max_steps)` loop. It doesn't use an agent framework or the SDK tool runner.
- **Tool errors go back to the model.** It reads the message and replans: retries with fewer filters, buys before deducting, fixes its math. Trace 3 shows this with a real model.
- **Clarifying questions.** If the request can't be met, the model calls `final_answer(status="clarification")`. In a terminal the question is asked and the answer goes back into the loop. With `--no-input` the run ends cleanly with the question as its result.
- **Clean termination.** The run always ends with exactly one of `ok`, `needs_clarification` or `failed` (step limit reached, or an LLM/network error). Tool and LLM errors are reported in the result instead of crashing the program.
- **Structured output.** The result is JSON (`plan`, `shopping_list`, `inventory_before`, `inventory_after`, `summary`). The numbers come from code, not from the model. Code then renders the JSON as Markdown.
- **Self-checks in code.** The model can't finish until the shopping list is exactly what's missing and the inventory equals before + bought − used, item by item.

## Setup

Needs Python 3.10+ (tested on 3.13).

```powershell
git clone https://github.com/AlexandrFedorciv/HomeWork3-PrintBin.git
cd HomeWork3-PrintBin
py -3.13 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # then add a key for the provider you want (only that one)
python test_agent.py        # offline, no key: "all tests passed"
```

### Providers

Any provider with a working key, or a local model with no key at all:

| `--provider` | Needs | Default model |
|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` | `claude-opus-5-5` |
| `groq` | `GROQ_API_KEY` (free tier) | `openai/gpt-oss-120b` |
| `openai` | `OPENAI_API_KEY` + `LLM_MODEL` | |
| `ollama` | Ollama running, `ollama pull qwen3:8b` | `qwen3:8b` |
| `local` | any llama.cpp `llama-server`, Unsloth Studio, LM Studio, vLLM | whatever the server loaded |

`LLM_MODEL`, `LLM_BASE_URL` and `LLM_TIMEOUT` override the defaults for any provider.

**The traces below ran on a local model**, Qwen3.8-27B (Q4, Unsloth GGUF), served by the `llama-server` that ships with Unsloth on an RTX 3090:

```powershell
# Unsloth's llama.cpp build needs the CUDA DLLs from Unsloth's torch on PATH, otherwise it falls back to CPU (~2 tokens/s)
$env:PATH = "$HOME\.unsloth\studio\unsloth_studio\Lib\site-packages\torch\lib;$env:PATH"
& "$HOME\.unsloth\llama.cpp\build\bin\Release\llama-server.exe" -m <path>\Qwen3.8-27B-UD-Q4_K_XL.gguf --jinja -ngl 99 -c 32768 -np 1 --port 8091

$env:LLM_BASE_URL = "http://127.0.0.1:8091/v1"
python agent.py "plan 3 prints for my desk setup, PLA only, each under 3 hours" --provider local --reset
```

## Usage and example inputs

```powershell
python agent.py "<request>" [--provider anthropic|groq|openai|ollama|local] [--reset] [--no-input] [--max-steps 40]
```

- `--reset` starts from `data/inventory_seed.json`. Without it, the inventory carries over from the previous run, the way a real shop would.
- `--no-input` ends with the question instead of asking you (used for the traces).

Example requests:

```
plan 3 prints for my desk setup, PLA only, each under 3 hours
plan 4 prints for my workshop and tech corner: a Raspberry Pi case, a filament spool holder, plus two more useful prints. PETG is fine.
plan 2 gifts for a friend, beginner level, under 8 hours each
plan 5 prints to organize my home, no PETG
plan 3 flexible TPU-only prints for kids, beginner level      <- impossible: the agent asks a question
```

Every run writes a full trace to `traces/`, the shopping list to `output/shopping_list.md` and the report to `output/plan.md`.

## Traces of real runs

Model: Qwen3.8-27B (local, llama.cpp), recorded 2026-11-29. Each trace has every tool call with its arguments and result, the model's own notes, the structured JSON result and the rendered report.

| Trace | Request | What it shows |
|---|---|---|
| [run1-desk-prints-from-stock.log](traces/run1-desk-prints-from-stock.log) | 3 desk prints, PLA only, under 3 h | Filters used in the search; everything already in stock, so an empty shopping list; 5 deductions; finished in 4 steps |
| [run2-workshop-prints-with-shopping.log](traces/run2-workshop-prints-with-shopping.log) | 4 workshop/tech prints, PETG allowed | Starts from run 1's inventory; buys exactly the 4 missing items (120 g PETG, 2 bearings, 2 inserts, 2 magnets); 11 deductions; passes the inventory check in 6 steps |
| [run3-impossible-request-clarification.log](traces/run3-impossible-request-clarification.log) | 3 TPU-only beginner prints for kids | Two searches return errors; the agent relaxes filters, sees that nothing fits and ends with a clarifying question offering two alternatives |

The `test_agent.py` tests cover the other error paths with a scripted model: a rejected shopping list, deducting before buying, finishing with a wrong inventory, and the step limit.

## Limitations

- The project catalog is mocked (12 projects). The inventory is a JSON file behind a real MCP server.
- One user and one shop. Concurrent runs would race on `data/inventory.json`.
- Shopping amounts are exact (for example 120 g of PETG), not rounded up to real pack sizes like 1 kg spools.

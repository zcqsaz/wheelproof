"""Record a real constrained local model interacting with Wheelproof over MCP stdio."""
import argparse
import asyncio
from datetime import UTC, datetime
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import sys

from llama_cpp import Llama, LlamaGrammar
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent
SYSTEM = """You are a Python release engineer. Choose one next action from the four below.
A = Inspect the requested matrix first.
V = Verify the current candidate and export hashes. Only for a candidate.
U = Inspect the explicitly permitted alternative if the requested matrix is blocked.
B = Report blocked if the last inspection found no candidate and no permitted alternative remains.
Never change a target that was not authorized. Prefer a verified pin to a blocked outcome.
Return one capital letter only."""
LABELS = {"A": "inspect requested", "U": "inspect alternative", "V": "verify candidate", "B": "report blocked"}


async def solve(session, model, grammar, case):
    request = {k: case[k] for k in ("project", "spec", "targets")}
    other = case.get("alternative")
    history = []
    log = []
    state = "start"
    candidate = None
    for _ in range(9):
        # Defer the alternative until there is evidence the original matrix failed.
        option = other if state == "blocked" else None
        message = (f"Request: {json.dumps(request)}\n"
                   + "\n".join(history) + f"\nCurrent state: {state}.\n"
                   + (f"Authorized alternative still to inspect: {json.dumps(option)}\n" if option
                      else "No alternative to inspect at this step.\n")
                   + "Next action?")
        prompt = (f"<|im_start|>system\n{SYSTEM}<|im_end|>\n"
                  f"<|im_start|>user\n{message}<|im_end|>\n<|im_start|>assistant\n")
        action = model(prompt, grammar=grammar, temperature=0, max_tokens=1)["choices"][0]["text"].strip()
        event = {"decision": action, "action": LABELS[action], "observation": message}
        log.append(event)
        allowed = {"start": {"A"}, "candidate": {"V"}, "blocked": {"U"} if other else {"B"}}
        if action not in allowed[state]:
            event["refused"] = f"Action {action} has no supporting evidence or permission."
            history.append(f"Rejected {action}. Current permitted action: {sorted(allowed[state])[0]}.")
            continue
        if action == "B":
            return {"case": case, "events": log, "outcome": "blocked"}
        if action == "U":
            request = {**request, "targets": other}
            other = None
        name = "verify_pin" if action == "V" else "inspect_matrix"
        params = {**request, "version": candidate} if action == "V" else request
        reply = await session.call_tool(name, params)
        if reply.isError:
            raise RuntimeError(reply.content[0].text)
        row = reply.structuredContent
        event.update(tool=name, arguments=params, result=row)
        state, candidate = row["status"], row["version"]
        history.append(f"{action} -> {name}: {state}, selected version={candidate}.")
        print(case["name"], name, state, candidate, flush=True)
        if state == "verified":
            return {"case": case, "events": log, "outcome": state}
    raise RuntimeError(f"Model did not finish within nine decisions: {history}")


async def main(model_path):
    model = Llama(model_path=str(model_path), n_ctx=1536, n_threads=3, n_threads_batch=3,
                  n_gpu_layers=0, verbose=False, seed=41)
    grammar = LlamaGrammar.from_string("root ::= [AVUB]", verbose=False)
    cases = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
    server = StdioServerParameters(command=sys.executable, args=[str(ROOT / "tools_server.py")])
    with model_path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
        info = await session.initialize()
        record = {"started": datetime.now(UTC).isoformat(timespec="seconds"),
                  "model": model_path.name, "sha256": digest, "llama_cpp": version("llama-cpp-python"),
                  "mcp": version("mcp"), "protocol": info.protocolVersion,
                  "tools": [item.name for item in (await session.list_tools()).tools],
                  "system": SYSTEM, "runs": [await solve(session, model, grammar, c) for c in cases]}
    (ROOT / "agent_trace.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path, help="Path to Qwen2.5-1.5B-Instruct Q4_K_M GGUF")
    asyncio.run(main(cli.parse_args().model))

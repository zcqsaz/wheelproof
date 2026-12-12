# Wheelproof

Wheelproof finds the newest stable PyPI version with a compatible wheel for every requested runtime. A coding agent can inspect a conflict, check a user-approved alternative and export a single-package requirement with verified file hashes.

[Interactive demo](https://wheelproof.zany-pin-6049.chatgpt.site/) · [Recorded MCP decisions](https://wheelproof.zany-pin-6049.chatgpt.site/agent.html) · [Video](https://wheelproof.zany-pin-6049.chatgpt.site/Wheelproof.mp4) · [Slides](https://wheelproof.zany-pin-6049.chatgpt.site/Wheelproof.pdf)

## Try the checker

Use Python 3.12 in a fresh virtual environment. Run these commands in the repository root.

```sh
python -m pip install -r requirements.txt
python -m unittest -v
python -m uvicorn app:app
```

Open [the checker](http://127.0.0.1:8000/) to try a package or [Agent replay](http://127.0.0.1:8000/agent) to inspect the recorded model decisions. The checker queries PyPI directly through the Python service. The replay reads local evidence and needs no model or API key.

On the hosted demo, the three example buttons show dated responses saved from PyPI. Select **Check wheels** to run a new query. The static site loads [Pyodide](https://pyodide.org/) and the same `resolver.py` in your browser. The [browser adapter](browser_runtime.js) supplies PyPI responses to the Python resolver and checks the integrity of its packaging wheel. The first live lookup requires a runtime download. Package names go to PyPI. The local FastAPI command above skips that runtime download.

The browser compares two targets. The MCP server and POST /api/resolve accept one to four. They support conventional CPython 3.8 through 3.14 on Windows x86-64 and manylinux x86-64 with glibc 2.17. Each target needs a full Python version. The resolver excludes prereleases, yanked files, incompatible wheel tags and versions outside the declared Python requirement. Network or integrity failures produce errors distinct from an empty intersection.

## Connect an MCP client

Run `python tools_server.py` as a stdio server. Set the working directory to this repository, or supply absolute paths to the virtual environment's interpreter and server script. The two tools use the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk/tree/v1.x).

1. Call `inspect_matrix` with the input below. It returns per-target coverage and the latest common version. It withholds exportable hashes.
2. When the status is `candidate`, pass the same inputs and the returned `version` to `verify_pin`. The server looks up the candidate again and checks the file metadata against the PyPI release record. It rejects an outdated selection.
3. When the status is `blocked`, report the conflict. Only try a different runtime if the user has supplied an alternative.

```json
{
  "project": "scipy",
  "spec": ">=1.7,<1.13",
  "targets": [
    {"python": "3.8.18", "platform": "win_amd64"},
    {"python": "3.11.9", "platform": "manylinux_2_17_x86_64"}
  ]
}
```

The [Simple API](https://docs.pypi.org/api/index-api/) and [release JSON](https://docs.pypi.org/api/json/) share a publisher. Agreement checks PyPI metadata. Download verification is a separate step. The output covers a single project and excludes transitive dependencies, builds from source and runtime testing. These tools never install a package or change either environment.

## Reproduce the recorded run

The three [inputs](cases.json) use an old Windows runtime and a newer Linux runtime. The recorded model used four possible action letters at every decision. The host rejected unsupported actions and returned a correction identifying the permitted next step. Inputs and approved alternatives came from the case file. This is a constrained workflow with explicit host guidance.

| SciPy requirement | Windows Python | Linux Python | Result |
| --- | --- | --- | --- |
| `>=1.7,<1.13` | 3.8.18 | 3.11.9 | 1.10.1 with two file hashes |
| `>=1.12,<1.13` | 3.8.18 | 3.11.9 | No common wheel, no export |
| `>=1.12,<1.13` | 3.8.18 with an approved alternative of 3.9.18 | 3.11.9 | 1.12.0 on the alternative, with two file hashes |

The [recorded trace](agent_trace.json) includes 14 model decisions, seven refusals before a call, six MCP tool calls and one supported conflict report. To check its exports, run `python verify_downloads.py`. This uses pip to fetch the four wheels into temporary directories, recomputes each SHA-256 and tests an altered checksum and an unsupported target. The bundled [receipts](download_checks.json) were generated with pip 25.0.1. This check needs network access and downloads about 203 MB including the changed-hash control.

To create a fresh trace, obtain [Qwen2.5-1.5B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/blob/main/qwen2.5-1.5b-instruct-q4_k_m.gguf). The recorded model SHA-256 is `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`. Re-running the following commands replaces both local evidence files. Model decisions and PyPI availability can change.

```sh
python -m pip install llama-cpp-python==0.3.36
python run_agent.py /path/to/qwen2.5-1.5b-instruct-q4_k_m.gguf
python verify_downloads.py
python -m unittest -v
```

## Development

Built for the Tools & Toolkits for AI Agents track of Agent Stack 48. Pre-event exercises explored single-runtime package lookups. The two-target checker, selection engine, MCP tools, local model client and verification workflow were built during the event. OpenAI Codex assisted with implementation, testing and presentation materials. Qwen ran locally for the recorded tool calls.

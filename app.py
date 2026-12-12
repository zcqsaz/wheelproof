"""Interactive, read-only interface to the same resolver as the MCP server."""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from resolver import plan, verify

BASE = Path(__file__).resolve().parent
app = FastAPI(title="Wheelproof", version="1.0")


class Matrix(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: str = Field(max_length=150)
    spec: str = Field(max_length=150)
    targets: list[dict[str, str]] = Field(min_length=1, max_length=4)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(BASE / "index.html")


@app.get("/agent", include_in_schema=False)
def agent():
    return FileResponse(BASE / "agent.html")


@app.get("/agent_trace.json", include_in_schema=False)
def trace():
    return FileResponse(BASE / "agent_trace.json")


@app.get("/download_checks.json", include_in_schema=False)
def checks():
    return FileResponse(BASE / "download_checks.json")


@app.post("/api/resolve")
def resolve(query: Matrix):
    try:
        row = plan(**query.model_dump())
        steps = [{"tool": "inspect_matrix", "detail": row["reason"]}]
        if row["status"] == "candidate":
            row = verify(row)
            unique = len({a["filename"] for a in row["artifacts"]})
            steps.append({"tool": "verify_pin", "detail":
                          f"Compared {unique} distinct file record(s) with PyPI release JSON."})
        return {**row, "trace": steps}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc

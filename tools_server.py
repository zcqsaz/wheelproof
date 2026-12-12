"""The Wheelproof MCP interface. Never accepts a caller-supplied file URL or digest."""
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from resolver import plan, verify

mcp = FastMCP("Wheelproof")
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)


@mcp.tool(annotations=READ, structured_output=True)
def inspect_matrix(project: str, spec: str, targets: list[dict[str, str]]) -> dict[str, Any]:
    """Find the latest common stable PyPI wheel version or diagnose a conflict.
    Each target has python (e.g. 3.8.18) and platform (win_amd64 or manylinux_2_17_x86_64).
    Use a PEP 440 spec such as >=1.7,<1.13. No environment is changed.
    """
    result = plan(project, spec, targets)
    return {k: v for k, v in result.items() if k not in {"artifacts", "requirement"}}


@mcp.tool(annotations=READ, structured_output=True)
def verify_pin(project: str, spec: str, targets: list[dict[str, str]], version: str) -> dict[str, Any]:
    """Recompute the inspected candidate and check every SHA-256 against release JSON.
    Pass the exact inspected version and targets. Returns a single-package pip hash fragment.
    """
    current = plan(project, spec, targets)
    if current["status"] != "candidate" or current["version"] != version:
        raise ValueError("No matching current candidate. Inspect the matrix again.")
    return verify(current)


if __name__ == "__main__":
    mcp.run(transport="stdio")

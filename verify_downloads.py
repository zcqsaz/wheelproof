"""Verify the four demonstration files with pip. Downloads are temporary. No installation."""
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

BASE = Path(__file__).resolve().parent


def check(row, artifact):
    with TemporaryDirectory(prefix="wheelproof-") as folder:
        req = Path(folder) / "pin.txt"
        req.write_text(row["requirement"] + "\n", encoding="ascii")
        python = artifact["python"]
        abi = "cp" + "".join(python.split(".")[:2])
        cmd = [sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check",
               "download", "--no-cache-dir", "--no-deps", "--require-hashes", "--only-binary=:all:",
               "--index-url", "https://pypi.org/simple/", "--platform", artifact["platform"],
               "--implementation", "cp", "--python-version", python, "--abi", abi,
               "--dest", folder, "-r", str(req)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr[-1200:])
        path, = Path(folder).glob("*.whl")
        with path.open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
        if actual != artifact["sha256"] or path.name != artifact["filename"]:
            raise ValueError(f"Different artifact selected for {artifact['platform']}.")
        print("MATCH", path.name, path.stat().st_size, actual, flush=True)
        return {"python": python, "platform": artifact["platform"], "filename": path.name,
                "sha256": actual, "bytes": path.stat().st_size}


def negative_controls(runs):
    row = runs[0]["events"][-1]["result"]
    original = row["artifacts"][0]["sha256"]
    altered = ("1" if original.startswith("0") else "0") + original[1:]
    controls = [
        ("wrong_digest", row["requirement"].replace(original, altered),
         "DO NOT MATCH THE HASHES"),
        ("unsupported_python", runs[2]["events"][-1]["result"]["requirement"],
         "No matching distribution found"),
    ]
    results = []
    for name, content, marker in controls:
        with TemporaryDirectory(prefix="wheelproof-negative-") as folder:
            pin = Path(folder) / "negative.txt"
            pin.write_text(content + "\n", encoding="ascii")
            proc = subprocess.run(
                [sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check",
                 "download", "--no-cache-dir", "--no-deps", "--require-hashes", "--only-binary=:all:",
                 "--index-url", "https://pypi.org/simple/", "--platform", "win_amd64",
                 "--implementation", "cp", "--python-version", "3.8.18", "--abi", "cp38",
                 "--dest", folder, "-r", str(pin)], capture_output=True, text=True)
            if proc.returncode == 0 or marker not in proc.stderr or list(Path(folder).glob("*.whl")):
                raise RuntimeError(f"Inconclusive control: {name}. {proc.stderr[-600:]}")
            print("REFUSED", name, marker, flush=True)
            results.append({"case": name, "target": "CPython 3.8.18 win_amd64",
                            "pin": content.split()[0], "exit_code": proc.returncode, "diagnostic": marker})
    return results


if __name__ == "__main__":
    trace = (BASE / "agent_trace.json").read_bytes()
    runs = json.loads(trace)["runs"]
    checked = []
    for run in runs:
        if run["outcome"] == "verified":
            final = run["events"][-1]["result"]
            checked.extend(check(final, a) for a in final["artifacts"])
    evidence = {"checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "trace_sha256": hashlib.sha256(trace).hexdigest(),
                "pip": subprocess.check_output([sys.executable, "-m", "pip", "--version"], text=True).split()[1],
                "files": checked, "negative_controls": negative_controls(runs)}
    (BASE / "download_checks.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")

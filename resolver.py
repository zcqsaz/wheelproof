"""Select and cross-check PyPI wheels for a small CPython target matrix."""

import re
from datetime import UTC, datetime
from itertools import chain
from urllib.parse import quote

import httpx
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import Tag, compatible_tags, cpython_tags
from packaging.utils import InvalidWheelFilename, canonicalize_name, parse_wheel_filename
from packaging.version import Version


PYPI = "https://pypi.org"
SIMPLE_JSON = "application/vnd.pypi.simple.v1+json"
FILE_HOST = "https://files.pythonhosted.org/"
LINUX = "manylinux_2_17_x86_64"
WINDOWS = "win_amd64"
PYTHON_PATTERN = re.compile(r"3\.(?:[89]|1[0-4])\.(?:0|[1-9][0-9]{0,3})")
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


def _file_index(url: str, key: str, media_type: str = "application/json") -> list[dict]:
    try:
        response = httpx.get(url, headers={"Accept": media_type}, timeout=15.0)
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"PyPI returned HTTP {exc.response.status_code} for {url}.") from exc
    except (httpx.RequestError, ValueError) as exc:
        raise RuntimeError(f"Could not read PyPI metadata from {url}.") from exc

    files = data.get(key) if isinstance(data, dict) else None
    if not isinstance(files, list) or any(
        not isinstance(file, dict) or not isinstance(file.get("filename"), str)
        for file in files
    ):
        raise RuntimeError(f"PyPI returned an invalid file index for {url}.")
    return files


def _requirement_allows(requires_python: str | None, python: Version, filename: str) -> bool:
    if requires_python is None:
        return True
    if not isinstance(requires_python, str):
        raise RuntimeError(f"PyPI returned invalid Requires-Python for {filename}.")
    try:
        return SpecifierSet(requires_python).contains(python)
    except InvalidSpecifier as exc:
        raise RuntimeError(f"PyPI returned invalid Requires-Python for {filename}.") from exc


def _tag_ranks(python: Version, platform: str) -> dict[Tag, int]:
    platforms = [platform]
    if platform == LINUX:
        aliases = {17: "manylinux2014", 12: "manylinux2010", 5: "manylinux1"}
        platforms = []
        for minor in range(17, 4, -1):
            platforms.append(f"manylinux_2_{minor}_x86_64")
            if minor in aliases:
                platforms.append(f"{aliases[minor]}_x86_64")

    major_minor = (python.major, python.minor)
    interpreter = f"cp{python.major}{python.minor}"
    tags = chain(
        cpython_tags(major_minor, abis=[interpreter], platforms=platforms),
        compatible_tags(major_minor, interpreter=interpreter, platforms=platforms),
    )
    return {tag: rank for rank, tag in enumerate(tags)}


def plan(project: str, spec: str, targets: list[dict]) -> dict:
    """Find the latest stable version with a compatible wheel for every target."""
    if not isinstance(project, str) or not 1 <= len(project) <= 214:
        raise ValueError("Enter a PyPI project name of 1 to 214 characters.")
    project = canonicalize_name(project, validate=True)

    if not isinstance(spec, str) or len(spec) > 256:
        raise ValueError("Enter a version specifier of at most 256 characters.")
    spec = spec.strip()
    try:
        versions = SpecifierSet(spec)
    except InvalidSpecifier as exc:
        raise ValueError("Enter a PEP 440 version specifier, such as >=1.7,<1.13.") from exc

    if not isinstance(targets, list) or not 1 <= len(targets) <= 4:
        raise ValueError("Provide one to four targets.")
    for target in targets:
        if not isinstance(target, dict) or target.keys() != {"python", "platform"}:
            raise ValueError("Each target must have a python and a platform.")
        if not isinstance(target["python"], str) or not PYTHON_PATTERN.fullmatch(target["python"]):
            raise ValueError("Use a full CPython version from 3.8 to 3.14, such as 3.11.9.")
        if target["platform"] not in (WINDOWS, LINUX):
            raise ValueError(f"Use platform {WINDOWS} or {LINUX}.")

    targets = [target.copy() for target in targets]
    pythons = [Version(target["python"]) for target in targets]
    ranks = [
        _tag_ranks(python, target["platform"]) for python, target in zip(pythons, targets)
    ]
    by_target = [{} for _ in targets]
    source = f"{PYPI}/simple/{project}/"
    for file in _file_index(source, "files", SIMPLE_JSON):
        filename = file["filename"]
        if not filename.endswith(".whl") or file.get("yanked"):
            continue
        try:
            name, version, build, tags = parse_wheel_filename(filename)
        except InvalidWheelFilename:
            continue
        if name != project or version.is_prerelease or not versions.contains(version):
            continue
        # Preserve release spellings for the release JSON lookup.
        release = str(version)
        for python, tag_ranks, matches in zip(pythons, ranks, by_target):
            rank = min((tag_ranks[tag] for tag in tags if tag in tag_ranks), default=None)
            if rank is None or not _requirement_allows(
                file.get("requires-python"), python, filename
            ):
                continue
            preference = (-rank, build, filename)
            previous = matches.get(release)
            if previous is None or preference > previous[0]:
                matches[release] = (preference, file)

    coverage = [
        {**target, "latest": max(matches, key=Version, default=None), "count": len(matches)}
        for target, matches in zip(targets, by_target)
    ]
    common = set(by_target[0]).intersection(*by_target[1:])
    release = max(common, key=lambda value: (Version(value), value), default=None)
    artifacts = []
    if release is not None:
        for target, matches in zip(targets, by_target):
            file = matches[release][1]
            hashes, url = file.get("hashes"), file.get("url")
            sha256 = hashes.get("sha256") if isinstance(hashes, dict) else None
            if not isinstance(sha256, str) or not SHA256_PATTERN.fullmatch(sha256):
                raise RuntimeError(f"PyPI is missing a valid SHA-256 for {file['filename']}.")
            if not isinstance(url, str) or not url.startswith(FILE_HOST):
                raise RuntimeError(f"PyPI returned an invalid wheel URL for {file['filename']}.")
            artifacts.append({**target, "filename": file["filename"], "sha256": sha256, "url": url})

    return {
        "project": project,
        "spec": spec,
        "targets": targets,
        "status": "candidate" if release is not None else "blocked",
        "version": release,
        "artifacts": artifacts,
        "coverage": coverage,
        "requirement": None,
        "reason": (
            "Found the latest stable version with a non-yanked wheel for every target."
            if release is not None
            else "No stable version in the requested range has a non-yanked wheel for every target."
        ),
        "source": source,
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def verify(candidate: dict) -> dict:
    """Cross-check a server-held candidate against the PyPI release JSON."""
    if candidate["status"] != "candidate" or not candidate["artifacts"]:
        raise RuntimeError("Verification requires a candidate with selected wheels.")
    try:
        project = canonicalize_name(candidate["project"], validate=True)
        version = str(Version(candidate["version"]))
    except (TypeError, ValueError) as exc:
        raise RuntimeError("The candidate has an invalid PyPI release identity.") from exc

    url = f"{PYPI}/pypi/{project}/{quote(version, safe='')}/json"
    files = {file["filename"]: file for file in _file_index(url, "urls")}
    digests = set()
    for artifact in candidate["artifacts"]:
        filename = artifact["filename"]
        file = files.get(filename, {})
        sha256 = artifact["sha256"]
        release_hashes = file.get("digests")
        if (
            not isinstance(release_hashes, dict)
            or not SHA256_PATTERN.fullmatch(sha256)
            or sha256 != release_hashes.get("sha256")
            or artifact["url"] != file.get("url")
            or file.get("yanked")
            or not _requirement_allows(
                file.get("requires_python"), Version(artifact["python"]), filename
            )
        ):
            raise RuntimeError(f"PyPI release metadata no longer matches {filename}.")
        digests.add(sha256)

    hash_lines = [f"--hash=sha256:{digest}" for digest in sorted(digests)]
    requirement = " \\\n    ".join([f"{project}=={version}", *hash_lines])
    return {
        **candidate,
        "status": "verified",
        "requirement": requirement,
        "reason": "Every selected wheel and SHA-256 match PyPI release metadata.",
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }

#!/usr/bin/env python3
"""Spec Flow-Forward: deterministic cross-feature traceability and immutability verifier.

Standard library only (Python 3.9+). Read-only by default; never alters Spec Kit
feature artifacts (spec.md, plan.md, tasks.md) or application code.
"""

from __future__ import annotations

import argparse
import dataclasses
import html as html_lib
import json
import os
import posixpath
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

__version__ = "0.2.0"
SCHEMA_VERSION = "1.0"
TOOL_NAME = "spec-kit-flow-forward"

DEFAULT_SPECS_DIR = "specs"
DEFAULT_LOCK_FILE = ".specify/flow-forward-locks.json"
DEFAULT_CONFIG_REL = ".specify/extensions/flow-forward/flow-forward-config.yml"
DEFAULT_LOCAL_CONFIG_REL = ".specify/extensions/flow-forward/flow-forward-config.local.yml"
DEFAULT_RELATED_HEADINGS = ("Related requirements", "Supersedes", "Extends")
DEFAULT_REQUIREMENT_PATTERN = r"(?:FR|NFR|SC|US)-\d+"

STATUS_LINKED = "linked"
STATUS_RETIRED_TARGET = "retired_target"
STATUS_MISSING_SPEC = "missing_spec"
STATUS_MISSING_REQUIREMENT = "missing_requirement"
STATUS_SELF_REFERENCE = "self_reference"
STATUS_DUPLICATE_REFERENCE = "duplicate_reference"

ALL_REFERENCE_STATUSES = (
    STATUS_LINKED,
    STATUS_RETIRED_TARGET,
    STATUS_MISSING_SPEC,
    STATUS_MISSING_REQUIREMENT,
    STATUS_SELF_REFERENCE,
    STATUS_DUPLICATE_REFERENCE,
)

HARD_ERROR_STATUSES = frozenset(
    {
        STATUS_MISSING_SPEC,
        STATUS_MISSING_REQUIREMENT,
        STATUS_SELF_REFERENCE,
    }
)

_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+(.*?)\s*#*\s*$")
_HEADING_NOTE_RE = re.compile(r"\s*\*?\([^)]*\)\*?\s*$")
_MD_LINK_RE = re.compile(r'\[([^\]]+)\]\(([^)\s]+)(?:\s+"[^"]*")?\)')
_USER_STORY_HEADING_RE = re.compile(r"^\s*#{1,6}\s+User\s+Story\s+(\d+)\b", re.IGNORECASE)
_TASK_CHECKBOX_RE = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s+")

_RETIRED_UPPER_RE = re.compile(r"\b(RETIRED|CANCELLED|CANCELED|SUPERSEDED)\b")
_RETIRED_TAG_RE = re.compile(
    r"(?:\[|\()\s*(retired|cancelled|canceled|superseded)(?:\s+(?:by\b)?[^\]\)]*)?\s*(?:\]|\))",
    re.IGNORECASE,
)
_RETIRED_STATUS_RE = re.compile(
    r"\bstatus\s*:\s*(retired|cancelled|canceled|superseded)\b",
    re.IGNORECASE,
)


class FlowForwardError(Exception):
    """Raised on configuration, repository, or usage errors."""


@dataclass
class FlowForwardConfig:
    """Resolved runtime configuration."""

    specs_dir: str = DEFAULT_SPECS_DIR
    specs_dir_explicit: bool = False
    related_section_headings: list[str] = field(
        default_factory=lambda: list(DEFAULT_RELATED_HEADINGS)
    )
    requirement_id_pattern: str = DEFAULT_REQUIREMENT_PATTERN
    immutable_features: list[str] = field(default_factory=list)
    fail_on_retired: bool = False
    fail_on_duplicate: bool = False
    lock_file: str = DEFAULT_LOCK_FILE


@dataclass(frozen=True)
class RequirementDefinition:
    """A requirement ID defined inside a feature's spec.md."""

    req_id: str
    line: int
    retired_marker: str | None = None


@dataclass(frozen=True)
class RawReference:
    """An unresolved cross-feature reference parsed from a spec.md section."""

    target_feature: str
    target_requirement: str
    style: str
    raw: str
    line: int
    column: int


@dataclass
class ResolvedReference:
    """A resolved cross-feature reference with deterministic verification status."""

    target_feature: str
    target_requirement: str
    reference: str
    status: str
    style: str
    raw: str
    source_file: str
    source_line: int
    target_spec: str | None
    target_line: int | None
    retired_marker: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class FeatureCheckResult:
    """Verification output for a single feature directory."""

    id: str
    dir: str
    spec: str
    defined_requirements: list[str]
    retired_requirements: list[str]
    related_requirements: list[ResolvedReference]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "dir": self.dir,
            "spec": self.spec,
            "defined_requirements": list(self.defined_requirements),
            "retired_requirements": list(self.retired_requirements),
            "related_requirements": [ref.to_dict() for ref in self.related_requirements],
        }


@dataclass
class ImmutabilityFeatureResult:
    """Immutability verification outcome for one locked or watched feature."""

    feature_id: str
    path: str
    status: str
    expected_tree_hash: str | None
    current_tree_hash: str | None
    committed_changes: list[str] = field(default_factory=list)
    working_tree_changes: list[str] = field(default_factory=list)
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


# ---------------------------------------------------------------------------
# Minimal zero-dependency YAML subset parser for flow-forward-config.yml
# ---------------------------------------------------------------------------


def _strip_yaml_comment(line: str) -> str:
    """Remove trailing `# ...` comments while respecting quoted strings."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#" and (idx == 0 or line[idx - 1].isspace()):
                return line[:idx]
    return line


def _parse_yaml_scalar(raw: str) -> Any:
    """Parse a scalar or inline list value from simple YAML."""
    value = raw.strip()
    if value == "":
        return ""
    lowered = value.lower()
    if lowered in ("null", "~"):
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value[1:-1]
    if value.startswith("'") and value.endswith("'") and len(value) >= 2:
        return value[1:-1].replace("''", "'")
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        items: list[Any] = []
        buf: list[str] = []
        in_s = False
        in_d = False
        esc = False
        for ch in inner:
            if esc:
                buf.append(ch)
                esc = False
                continue
            if in_d:
                buf.append(ch)
                if ch == "\\":
                    esc = True
                elif ch == '"':
                    in_d = False
            elif in_s:
                buf.append(ch)
                if ch == "'":
                    in_s = False
            else:
                if ch == '"':
                    in_d = True
                    buf.append(ch)
                elif ch == "'":
                    in_s = True
                    buf.append(ch)
                elif ch == ",":
                    token = "".join(buf).strip()
                    if token:
                        items.append(_parse_yaml_scalar(token))
                    buf = []
                else:
                    buf.append(ch)
        token = "".join(buf).strip()
        if token:
            items.append(_parse_yaml_scalar(token))
        return items
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    return value


def parse_simple_yaml(text: str) -> dict[str, Any]:
    """Parse flat key/value and flat list YAML files without external libraries."""
    result: dict[str, Any] = {}
    current_list_key: str | None = None

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        cleaned = _strip_yaml_comment(raw_line).rstrip()
        if not cleaned.strip():
            continue

        stripped = cleaned.lstrip()
        indent = len(cleaned) - len(stripped)

        if stripped.startswith("- "):
            if current_list_key is None:
                raise FlowForwardError(
                    f"Unexpected list item at config line {line_no}: {raw_line!r}"
                )
            item_val = _parse_yaml_scalar(stripped[2:])
            result[current_list_key].append(item_val)
            continue

        if indent > 0:
            raise FlowForwardError(
                f"Unsupported nested mapping in config at line {line_no}: {raw_line!r}"
            )

        if ":" not in stripped:
            raise FlowForwardError(
                f"Invalid config syntax at line {line_no}: {raw_line!r}"
            )

        key_part, val_part = stripped.split(":", 1)
        key = key_part.strip()
        if not key:
            raise FlowForwardError(f"Empty config key at line {line_no}")

        val_str = val_part.strip()
        if val_str == "":
            result[key] = []
            current_list_key = key
        else:
            result[key] = _parse_yaml_scalar(val_str)
            current_list_key = None

    return result


def _parse_bool_env(val: str) -> bool:
    return val.strip().lower() in ("1", "true", "yes", "on")


def _apply_config_dict(cfg: FlowForwardConfig, data: dict[str, Any]) -> None:
    if "specs_dir" in data and isinstance(data["specs_dir"], str) and data["specs_dir"].strip():
        cfg.specs_dir = data["specs_dir"].strip()
        cfg.specs_dir_explicit = True
    if "related_section_headings" in data:
        headings = data["related_section_headings"]
        if isinstance(headings, list) and all(isinstance(h, str) for h in headings):
            cleaned = [h.strip() for h in headings if h.strip()]
            if cleaned:
                cfg.related_section_headings = cleaned
        else:
            raise FlowForwardError("Config 'related_section_headings' must be a list of strings")
    if "requirement_id_pattern" in data:
        pat = data["requirement_id_pattern"]
        if not isinstance(pat, str) or not pat.strip():
            raise FlowForwardError("Config 'requirement_id_pattern' must be a non-empty string")
        cfg.requirement_id_pattern = pat.strip()
    if "immutable_features" in data:
        feats = data["immutable_features"]
        if isinstance(feats, list) and all(isinstance(f, str) for f in feats):
            cfg.immutable_features = [f.strip() for f in feats if f.strip()]
        else:
            raise FlowForwardError("Config 'immutable_features' must be a list of strings")
    if "fail_on_retired" in data:
        if not isinstance(data["fail_on_retired"], bool):
            raise FlowForwardError("Config 'fail_on_retired' must be a boolean")
        cfg.fail_on_retired = data["fail_on_retired"]
    if "fail_on_duplicate" in data:
        if not isinstance(data["fail_on_duplicate"], bool):
            raise FlowForwardError("Config 'fail_on_duplicate' must be a boolean")
        cfg.fail_on_duplicate = data["fail_on_duplicate"]
    if "lock_file" in data and isinstance(data["lock_file"], str) and data["lock_file"].strip():
        cfg.lock_file = data["lock_file"].strip()


def load_config(
    root: Path,
    config_path: Path | None = None,
    *,
    specs_dir_override: str | None = None,
    lock_file_override: str | None = None,
    fail_on_retired_override: bool | None = None,
    fail_on_duplicate_override: bool | None = None,
) -> FlowForwardConfig:
    """Load layered configuration: defaults -> config YAML -> local YAML -> env -> CLI."""
    cfg = FlowForwardConfig()

    if config_path is not None:
        resolved = config_path if config_path.is_absolute() else root / config_path
        if not resolved.is_file():
            raise FlowForwardError(f"Config file not found: {resolved}")
        _apply_config_dict(cfg, parse_simple_yaml(resolved.read_text(encoding="utf-8")))
    else:
        for rel in (DEFAULT_CONFIG_REL, DEFAULT_LOCAL_CONFIG_REL):
            candidate = root / rel
            if candidate.is_file():
                _apply_config_dict(cfg, parse_simple_yaml(candidate.read_text(encoding="utf-8")))

    env_specs_dir = os.environ.get("SPECKIT_FLOW_FORWARD_SPECS_DIR")
    if env_specs_dir:
        cfg.specs_dir = env_specs_dir.strip()
        cfg.specs_dir_explicit = True
    env_lock = os.environ.get("SPECKIT_FLOW_FORWARD_LOCK_FILE")
    if env_lock:
        cfg.lock_file = env_lock.strip()
    env_pat = os.environ.get("SPECKIT_FLOW_FORWARD_REQUIREMENT_ID_PATTERN")
    if env_pat:
        cfg.requirement_id_pattern = env_pat.strip()
    env_fail_retired = os.environ.get("SPECKIT_FLOW_FORWARD_FAIL_ON_RETIRED")
    if env_fail_retired is not None and env_fail_retired.strip() != "":
        cfg.fail_on_retired = _parse_bool_env(env_fail_retired)

    if specs_dir_override:
        cfg.specs_dir = specs_dir_override
        cfg.specs_dir_explicit = True
    if lock_file_override:
        cfg.lock_file = lock_file_override
    if fail_on_retired_override is not None:
        cfg.fail_on_retired = fail_on_retired_override
    if fail_on_duplicate_override is not None:
        cfg.fail_on_duplicate = fail_on_duplicate_override

    try:
        re.compile(cfg.requirement_id_pattern)
    except re.error as exc:
        raise FlowForwardError(
            f"Invalid requirement_id_pattern {cfg.requirement_id_pattern!r}: {exc}"
        ) from exc

    return cfg


# ---------------------------------------------------------------------------
# Markdown scanning helpers (fenced code block & HTML comment safe)
# ---------------------------------------------------------------------------


def iter_active_lines(text: str) -> Iterator[tuple[int, str]]:
    """Yield (1-based line_no, text) skipping fenced code blocks and HTML comments."""
    fence_char: str | None = None
    fence_len = 0
    in_comment = False

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        if fence_char is not None:
            stripped = raw_line.strip()
            if (
                len(stripped) >= fence_len
                and set(stripped) == {fence_char}
            ):
                fence_char = None
                fence_len = 0
            continue

        if not in_comment:
            fence_match = _FENCE_OPEN_RE.match(raw_line)
            if fence_match:
                marker = fence_match.group(1)
                info = fence_match.group(2)
                if not (marker[0] == "`" and "`" in info):
                    fence_char = marker[0]
                    fence_len = len(marker)
                    continue

        line = raw_line
        out_parts: list[str] = []
        pos = 0
        while pos < len(line):
            if in_comment:
                end_idx = line.find("-->", pos)
                if end_idx == -1:
                    pos = len(line)
                else:
                    in_comment = False
                    pos = end_idx + 3
            else:
                start_idx = line.find("<!--", pos)
                if start_idx == -1:
                    out_parts.append(line[pos:])
                    pos = len(line)
                else:
                    out_parts.append(line[pos:start_idx])
                    in_comment = True
                    pos = start_idx + 4

        cleaned = "".join(out_parts)
        yield line_no, cleaned


def normalize_heading(title: str) -> str:
    """Normalize a Markdown heading for case-insensitive matching."""
    cleaned = _HEADING_NOTE_RE.sub("", title.strip())
    return " ".join(cleaned.lower().split())


def detect_retired_marker(line: str) -> str | None:
    """Return RETIRED, CANCELLED, or SUPERSEDED if the requirement line marks retirement."""
    match = _RETIRED_UPPER_RE.search(line)
    if match:
        token = match.group(1).upper()
        return "CANCELLED" if token == "CANCELED" else token

    match = _RETIRED_TAG_RE.search(line)
    if match:
        token = match.group(1).upper()
        return "CANCELLED" if token == "CANCELED" else token

    match = _RETIRED_STATUS_RE.search(line)
    if match:
        token = match.group(1).upper()
        return "CANCELLED" if token == "CANCELED" else token

    return None


def parse_defined_requirements(
    text: str,
    requirement_id_pattern: str = DEFAULT_REQUIREMENT_PATTERN,
    related_section_headings: Sequence[str] = DEFAULT_RELATED_HEADINGS,
) -> dict[str, RequirementDefinition]:
    """Extract requirement definitions from a spec.md, ignoring related-links sections."""
    req_core = f"(?:{requirement_id_pattern})"
    req_exact = re.compile(rf"^{req_core}$")

    list_wrapped_re = re.compile(
        rf"^\s*(?:[-*+]|\d+\.)\s+(?:~~\s*)?(?P<wrap>\*\*|__|`)(?P<id>{req_core})(?P=wrap)(?:\s*~~)?(?=\s|[:—–\-]|\[|\(|$)"
    )
    list_bare_re = re.compile(
        rf"^\s*(?:[-*+]|\d+\.)\s+(?:~~\s*)?(?P<id>{req_core})(?:\s*~~)?(?=\s*(?:[:—–\-]|\[|\(|$))"
    )
    heading_def_re = re.compile(
        rf"^\s*#{{1,6}}\s+(?:~~\s*)?(?:\*\*|__|`)?(?P<id>{req_core})(?:\*\*|__|`)?(?:\s*~~)?(?=\s|[:—–\-]|\[|\(|$)"
    )
    table_def_re = re.compile(
        rf"^\s*\|\s*(?:~~\s*)?(?:\*\*|__|`)?(?P<id>{req_core})(?:\*\*|__|`)?(?:\s*~~)?\s*\|"
    )

    related_names = {normalize_heading(h) for h in related_section_headings}
    in_related_section = False
    related_level = 0
    definitions: dict[str, RequirementDefinition] = {}

    for line_no, line in iter_active_lines(text):
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            title = normalize_heading(heading_match.group(2))
            if in_related_section and level <= related_level:
                in_related_section = False
            if title in related_names:
                in_related_section = True
                related_level = level
                continue

        if in_related_section:
            continue

        req_id: str | None = None
        for pattern in (list_wrapped_re, list_bare_re, heading_def_re, table_def_re):
            m = pattern.match(line)
            if m:
                req_id = m.group("id")
                break

        if req_id is None:
            story_match = _USER_STORY_HEADING_RE.match(line)
            if story_match:
                candidate = f"US-{story_match.group(1)}"
                if req_exact.match(candidate):
                    req_id = candidate

        if req_id is not None and req_id not in definitions:
            definitions[req_id] = RequirementDefinition(
                req_id=req_id,
                line=line_no,
                retired_marker=detect_retired_marker(line),
            )

    return definitions


def _resolve_link_target_feature(
    href_path: str,
    source_feature: str,
    specs_dir_rel: str,
) -> str | None:
    """Resolve a Markdown href path to a target feature ID if it points at a spec.md."""
    cleaned = href_path.strip().replace("\\", "/")
    if not cleaned:
        return source_feature

    lowered = cleaned.lower()
    if "://" in lowered or lowered.startswith("mailto:"):
        return None

    specs_prefix = specs_dir_rel.strip("/")
    if cleaned.startswith("/") or (specs_prefix and cleaned.startswith(f"{specs_prefix}/")):
        norm = posixpath.normpath(cleaned.lstrip("/"))
    else:
        base = posixpath.join(specs_prefix, source_feature) if specs_prefix else source_feature
        norm = posixpath.normpath(posixpath.join(base, cleaned))

    if posixpath.basename(norm) != "spec.md":
        return None

    parent = posixpath.dirname(norm)
    if not parent or parent == ".":
        return None

    if specs_prefix and parent.startswith(f"{specs_prefix}/"):
        rel_feature = parent[len(specs_prefix) + 1 :]
        if "/" not in rel_feature and rel_feature not in ("", ".", ".."):
            return rel_feature

    feature_name = posixpath.basename(parent)
    if feature_name in ("", ".", ".."):
        return None
    return feature_name


def extract_related_references(
    text: str,
    source_feature: str,
    *,
    specs_dir_rel: str = DEFAULT_SPECS_DIR,
    known_features: Sequence[str] = (),
    requirement_id_pattern: str = DEFAULT_REQUIREMENT_PATTERN,
    related_section_headings: Sequence[str] = DEFAULT_RELATED_HEADINGS,
) -> list[RawReference]:
    """Extract cross-feature references from configured headings in a spec.md."""
    req_core = f"(?:{requirement_id_pattern})"
    req_re = re.compile(rf"\b({req_core})\b")
    req_ci_re = re.compile(rf"(?<![A-Za-z0-9])({req_core})(?![A-Za-z0-9])", re.IGNORECASE)

    # Feature ID alternatives for canonical shorthand:
    # 1. Known feature directory names (longest first, supports custom non-numeric slugs).
    # 2. Standard Spec Kit numbered/dated slugs (e.g. 001-backup-retry, 009-nonexistent).
    # 3. Lowercase hyphenated slug explicitly followed by `#` (e.g. backup-retry#FR-001).
    known_sorted = sorted({f for f in known_features if f}, key=len, reverse=True)
    feature_alts = [re.escape(f) for f in known_sorted]
    feature_alts.append(r"\d+[a-z0-9]*(?:-[a-z0-9]+)+")
    feature_alts.append(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+(?=#)")
    feature_group = "|".join(feature_alts)

    shorthand_re = re.compile(
        rf"(?<![A-Za-z0-9_/.-])"
        rf"(?:`|\*\*|__)?"
        rf"(?P<feature>{feature_group})(?![A-Za-z0-9-])"
        rf"(?:`|\*\*|__)?"
        rf"(?:\s*[:/#|]\s*|\s+)"
        rf"(?:`|\*\*|__)?"
        rf"(?P<reqs>{req_core}(?:(?:`|\*\*|__)?\s*,\s*(?:`|\*\*|__)?{req_core})*)"
        rf"(?:`|\*\*|__)?"
        rf"(?![A-Za-z0-9-])"
    )

    related_names = {normalize_heading(h) for h in related_section_headings}
    in_related_section = False
    related_level = 0
    refs: list[RawReference] = []

    for line_no, line in iter_active_lines(text):
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            title = normalize_heading(heading_match.group(2))
            if in_related_section and level <= related_level:
                in_related_section = False
            if title in related_names:
                in_related_section = True
                related_level = level
            continue

        if not in_related_section or not line.strip():
            continue

        line_refs: list[RawReference] = []
        masked = list(line)

        # Pass 1: Markdown links [FR-001](../001-backup-retry/spec.md#fr-001)
        for match in _MD_LINK_RE.finditer(line):
            label = match.group(1)
            href = match.group(2)
            path_part, _, fragment = href.partition("#")
            target_feature = _resolve_link_target_feature(
                path_part, source_feature, specs_dir_rel
            )
            if target_feature is None:
                continue

            req_ids = [m.group(1) for m in req_re.finditer(label)]
            if not req_ids and fragment:
                req_ids = [m.group(1).upper() for m in req_ci_re.finditer(fragment)]
            if not req_ids:
                continue

            raw_text = match.group(0)
            for req_id in req_ids:
                line_refs.append(
                    RawReference(
                        target_feature=target_feature,
                        target_requirement=req_id,
                        style="markdown_link",
                        raw=raw_text,
                        line=line_no,
                        column=match.start(),
                    )
                )

            for i in range(match.start(), match.end()):
                masked[i] = " "

        # Pass 2: Canonical shorthand `001-backup-retry FR-001`
        remainder = "".join(masked)
        for match in shorthand_re.finditer(remainder):
            target_feature = match.group("feature")
            reqs_blob = match.group("reqs")
            req_ids = [m.group(1) for m in req_re.finditer(reqs_blob)]
            raw_text = match.group(0).strip()
            for req_id in req_ids:
                line_refs.append(
                    RawReference(
                        target_feature=target_feature,
                        target_requirement=req_id,
                        style="shorthand",
                        raw=raw_text,
                        line=line_no,
                        column=match.start(),
                    )
                )

        line_refs.sort(key=lambda item: item.column)
        refs.extend(line_refs)

    return refs


# ---------------------------------------------------------------------------
# Feature discovery & task completion inspection
# ---------------------------------------------------------------------------


def resolve_specs_dir(root: Path, cfg: FlowForwardConfig) -> Path:
    """Resolve the specs directory with .specify/specs fallback when not explicitly set."""
    configured = Path(cfg.specs_dir)
    primary = configured if configured.is_absolute() else root / configured
    if primary.is_dir():
        return primary
    if not cfg.specs_dir_explicit:
        fallback = root / ".specify" / "specs"
        if fallback.is_dir():
            return fallback
    return primary


def rel_posix(path: Path, root: Path) -> str:
    """Return a clean POSIX path relative to root when possible."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def discover_features(specs_dir: Path) -> list[Path]:
    """Return sorted feature directories containing at least one Spec Kit artifact."""
    if not specs_dir.is_dir():
        return []
    found: list[Path] = []
    for entry in sorted(specs_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        if entry.name.startswith(".") or entry.name.startswith("_"):
            continue
        if any((entry / name).is_file() for name in ("spec.md", "plan.md", "tasks.md")):
            found.append(entry)
    return found


def parse_task_completion(tasks_path: Path) -> tuple[int, int]:
    """Return (done_count, total_count) of task checkboxes in tasks.md."""
    if not tasks_path.is_file():
        return 0, 0
    done = 0
    total = 0
    text = tasks_path.read_text(encoding="utf-8")
    for _, line in iter_active_lines(text):
        match = _TASK_CHECKBOX_RE.match(line)
        if match:
            total += 1
            if match.group(1) in ("x", "X"):
                done += 1
    return done, total


def is_feature_complete(feature_dir: Path) -> bool:
    """True when tasks.md exists, has at least one task, and every task is [x]/[X]."""
    done, total = parse_task_completion(feature_dir / "tasks.md")
    return total > 0 and done == total


# ---------------------------------------------------------------------------
# Git helpers & immutability lock / verification
# ---------------------------------------------------------------------------


def _run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise FlowForwardError("git is required for lock and immutability verification") from exc


def find_git_root(path: Path) -> Path | None:
    """Return the enclosing Git repository root, or None if not inside a Git repo."""
    proc = _run_git(path, "rev-parse", "--show-toplevel")
    if proc.returncode != 0:
        return None
    top = proc.stdout.strip()
    return Path(top) if top else None


def git_resolve_commit(git_root: Path, ref: str = "HEAD") -> str | None:
    proc = _run_git(git_root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def git_tree_hash(git_root: Path, ref: str, git_rel_path: str) -> str | None:
    """Return the Git tree hash for `<ref>:<git_rel_path>`, or None if absent."""
    spec = f"{ref}:{git_rel_path}"
    proc = _run_git(git_root, "rev-parse", "--verify", "--quiet", spec)
    if proc.returncode != 0:
        return None
    oid = proc.stdout.strip()
    if not oid:
        return None
    kind = _run_git(git_root, "cat-file", "-t", oid)
    if kind.returncode != 0 or kind.stdout.strip() != "tree":
        return None
    return oid


def git_working_tree_changes(git_root: Path, git_rel_path: str) -> list[str]:
    """Return `git status --porcelain --untracked-files=all` lines for a path."""
    proc = _run_git(
        git_root,
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--",
        git_rel_path,
    )
    if proc.returncode != 0:
        raise FlowForwardError(f"git status failed: {proc.stderr.strip()}")
    return [line for line in proc.stdout.splitlines() if line.strip()]


def git_tree_diff(git_root: Path, expected_tree: str, current_tree: str) -> list[str]:
    """Return file-level diff entries between two Git tree hashes."""
    proc = _run_git(git_root, "diff-tree", "-r", "--name-status", expected_tree, current_tree)
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def load_lock_file(lock_path: Path) -> dict[str, Any]:
    """Read `.specify/flow-forward-locks.json` if present."""
    if not lock_path.is_file():
        return {"schema_version": SCHEMA_VERSION, "specs_dir": DEFAULT_SPECS_DIR, "locks": {}}
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FlowForwardError(f"Invalid lock file {lock_path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("locks"), dict):
        raise FlowForwardError(f"Malformed lock file {lock_path}: expected top-level 'locks' mapping")
    return data


def _git_rel_path_for(target: Path, git_root: Path) -> str:
    try:
        return target.resolve().relative_to(git_root.resolve()).as_posix()
    except ValueError as exc:
        raise FlowForwardError(
            f"Path {target} is outside Git repository {git_root}"
        ) from exc


def run_lock(
    root: Path,
    cfg: FlowForwardConfig,
    feature_ids: Sequence[str],
    *,
    all_complete: bool = False,
    ref: str = "HEAD",
    dry_run: bool = False,
    force: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Record Git tree hashes for delivered feature directories."""
    git_root = find_git_root(root)
    if git_root is None:
        raise FlowForwardError(f"Not inside a Git repository: {root}")

    commit_sha = git_resolve_commit(git_root, ref)
    if commit_sha is None:
        raise FlowForwardError(f"Git ref could not be resolved to a commit: {ref}")

    specs_dir = resolve_specs_dir(root, cfg)
    specs_dir_rel = rel_posix(specs_dir, root)
    lock_path = Path(cfg.lock_file)
    if not lock_path.is_absolute():
        lock_path = root / lock_path
    lock_path_rel = rel_posix(lock_path, root)

    targets: list[str] = list(dict.fromkeys(feature_ids))
    if all_complete:
        for feat_dir in discover_features(specs_dir):
            if is_feature_complete(feat_dir) and feat_dir.name not in targets:
                targets.append(feat_dir.name)

    if not targets:
        return 1, {
            "schema_version": SCHEMA_VERSION,
            "tool": TOOL_NAME,
            "version": __version__,
            "ok": False,
            "dry_run": dry_run,
            "lock_file": lock_path_rel,
            "error": "No features selected to lock (pass feature IDs or --all-complete).",
            "locked": [],
            "unchanged": [],
            "errors": [],
        }

    lock_data = load_lock_file(lock_path)
    locks: dict[str, Any] = dict(lock_data.get("locks", {}))
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    newly_locked: list[dict[str, Any]] = []
    unchanged: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for feat_id in targets:
        feat_dir = specs_dir / feat_id
        feat_rel = posixpath.join(specs_dir_rel, feat_id)
        git_rel = _git_rel_path_for(feat_dir, git_root)

        tree_hash = git_tree_hash(git_root, ref, git_rel)
        if tree_hash is None:
            errors.append(
                {
                    "feature_id": feat_id,
                    "path": feat_rel,
                    "reason": f"Feature directory not found in git ref {ref!r} at '{git_rel}'",
                }
            )
            continue

        if ref == "HEAD":
            dirty = git_working_tree_changes(git_root, git_rel)
            if dirty:
                errors.append(
                    {
                        "feature_id": feat_id,
                        "path": feat_rel,
                        "reason": "Feature directory has uncommitted changes or untracked files; commit before locking",
                        "working_tree_changes": dirty,
                    }
                )
                continue

        existing = locks.get(feat_id)
        if existing and existing.get("tree_hash") == tree_hash:
            unchanged.append(existing)
            continue
        if existing and not force:
            errors.append(
                {
                    "feature_id": feat_id,
                    "path": feat_rel,
                    "reason": (
                        f"Feature is already locked at tree {existing.get('tree_hash')}; "
                        f"current {ref} tree is {tree_hash}. Pass --force only if intentionally re-baselining."
                    ),
                }
            )
            continue

        entry = {
            "feature_id": feat_id,
            "path": feat_rel,
            "tree_hash": tree_hash,
            "commit": commit_sha,
            "locked_at": now_iso,
        }
        locks[feat_id] = entry
        newly_locked.append(entry)

    ok = len(errors) == 0
    if ok and not dry_run and (newly_locked or not lock_path.exists()):
        output_payload = {
            "schema_version": SCHEMA_VERSION,
            "specs_dir": specs_dir_rel,
            "locks": dict(sorted(locks.items())),
        }
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path.write_text(json.dumps(output_payload, indent=2) + "\n", encoding="utf-8")

    return (0 if ok else 1), {
        "schema_version": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "version": __version__,
        "ok": ok,
        "dry_run": dry_run,
        "ref": ref,
        "commit": commit_sha,
        "lock_file": lock_path_rel,
        "locked": newly_locked,
        "unchanged": unchanged,
        "errors": errors,
    }


def run_verify_immutable(
    root: Path,
    cfg: FlowForwardConfig,
    *,
    feature_ids: Sequence[str] = (),
    since_ref: str | None = None,
    require_targets: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Verify locked or explicitly named feature directories are unchanged in Git."""
    specs_dir = resolve_specs_dir(root, cfg)
    specs_dir_rel = rel_posix(specs_dir, root)
    lock_path = Path(cfg.lock_file)
    if not lock_path.is_absolute():
        lock_path = root / lock_path
    lock_path_rel = rel_posix(lock_path, root)

    lock_exists = lock_path.is_file()
    lock_data = load_lock_file(lock_path) if lock_exists else {"locks": {}}
    locks: dict[str, Any] = lock_data.get("locks", {})

    # Determine whether there is anything to verify.
    configured_immutable = list(dict.fromkeys(cfg.immutable_features))
    if since_ref and not feature_ids:
        raise FlowForwardError("--since requires at least one --feature <feature-id>")

    if not feature_ids and not locks and not configured_immutable:
        if require_targets:
            return 0, {
                "schema_version": SCHEMA_VERSION,
                "tool": TOOL_NAME,
                "version": __version__,
                "checked": False,
                "lock_file": lock_path_rel,
                "ok": True,
                "note": "No locked or configured immutable features to verify.",
                "results": [],
            }
        return 0, {
            "checked": False,
            "lock_file": lock_path_rel,
            "ok": True,
            "results": [],
        }

    git_root = find_git_root(root)
    if git_root is None:
        raise FlowForwardError(
            f"Immutability verification requires a Git repository (none found at {root})"
        )

    results: list[ImmutabilityFeatureResult] = []

    if since_ref is not None:
        if git_resolve_commit(git_root, since_ref) is None:
            raise FlowForwardError(f"Git ref could not be resolved: {since_ref}")
        for feat_id in dict.fromkeys(feature_ids):
            feat_dir = specs_dir / feat_id
            feat_rel = posixpath.join(specs_dir_rel, feat_id)
            git_rel = _git_rel_path_for(feat_dir, git_root)
            expected_tree = git_tree_hash(git_root, since_ref, git_rel)
            current_tree = git_tree_hash(git_root, "HEAD", git_rel)
            wt_changes = git_working_tree_changes(git_root, git_rel)

            if expected_tree is None:
                results.append(
                    ImmutabilityFeatureResult(
                        feature_id=feat_id,
                        path=feat_rel,
                        status="missing",
                        expected_tree_hash=None,
                        current_tree_hash=current_tree,
                        working_tree_changes=wt_changes,
                        note=f"Feature directory does not exist in ref {since_ref!r}",
                    )
                )
                continue

            if current_tree is None:
                results.append(
                    ImmutabilityFeatureResult(
                        feature_id=feat_id,
                        path=feat_rel,
                        status="missing",
                        expected_tree_hash=expected_tree,
                        current_tree_hash=None,
                        working_tree_changes=wt_changes,
                        note="Feature directory was removed from HEAD",
                    )
                )
                continue

            committed_diff = (
                git_tree_diff(git_root, expected_tree, current_tree)
                if expected_tree != current_tree
                else []
            )
            status = (
                "unchanged"
                if (expected_tree == current_tree and not wt_changes)
                else "modified"
            )
            results.append(
                ImmutabilityFeatureResult(
                    feature_id=feat_id,
                    path=feat_rel,
                    status=status,
                    expected_tree_hash=expected_tree,
                    current_tree_hash=current_tree,
                    committed_changes=committed_diff,
                    working_tree_changes=wt_changes,
                )
            )
    else:
        target_ids: list[str]
        if feature_ids:
            target_ids = list(dict.fromkeys(feature_ids))
        else:
            target_ids = sorted(set(locks.keys()) | set(configured_immutable))

        for feat_id in target_ids:
            entry = locks.get(feat_id)
            feat_rel = (
                entry.get("path", posixpath.join(specs_dir_rel, feat_id))
                if isinstance(entry, dict)
                else posixpath.join(specs_dir_rel, feat_id)
            )
            feat_dir = root / feat_rel
            git_rel = _git_rel_path_for(feat_dir, git_root)
            wt_changes = git_working_tree_changes(git_root, git_rel)
            current_tree = git_tree_hash(git_root, "HEAD", git_rel)

            if entry is None:
                # Declared via config immutable_features without a lockfile entry.
                if current_tree is None and not feat_dir.is_dir():
                    results.append(
                        ImmutabilityFeatureResult(
                            feature_id=feat_id,
                            path=feat_rel,
                            status="missing",
                            expected_tree_hash=None,
                            current_tree_hash=None,
                            working_tree_changes=wt_changes,
                            note="Configured in immutable_features but directory is missing",
                        )
                    )
                else:
                    status = "modified" if wt_changes else "unchanged"
                    results.append(
                        ImmutabilityFeatureResult(
                            feature_id=feat_id,
                            path=feat_rel,
                            status=status,
                            expected_tree_hash=current_tree,
                            current_tree_hash=current_tree,
                            working_tree_changes=wt_changes,
                            note=(
                                "Verified working tree only (run 'lock' to pin Git tree hash)"
                                if status == "unchanged"
                                else "Uncommitted changes in immutable_features entry"
                            ),
                        )
                    )
                continue

            expected_tree = entry.get("tree_hash")
            if current_tree is None:
                results.append(
                    ImmutabilityFeatureResult(
                        feature_id=feat_id,
                        path=feat_rel,
                        status="missing",
                        expected_tree_hash=expected_tree,
                        current_tree_hash=None,
                        working_tree_changes=wt_changes,
                        note="Locked feature directory was deleted from HEAD",
                    )
                )
                continue

            committed_diff = (
                git_tree_diff(git_root, expected_tree, current_tree)
                if expected_tree != current_tree
                else []
            )
            status = (
                "unchanged"
                if (expected_tree == current_tree and not wt_changes)
                else "modified"
            )
            results.append(
                ImmutabilityFeatureResult(
                    feature_id=feat_id,
                    path=feat_rel,
                    status=status,
                    expected_tree_hash=expected_tree,
                    current_tree_hash=current_tree,
                    committed_changes=committed_diff,
                    working_tree_changes=wt_changes,
                )
            )

    ok = all(r.status == "unchanged" for r in results)
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "version": __version__,
        "checked": True,
        "lock_file": lock_path_rel,
        "ok": ok,
        "results": [r.to_dict() for r in results],
    }
    if since_ref is not None:
        payload["since"] = since_ref
    return (0 if ok else 1), payload


# ---------------------------------------------------------------------------
# Cross-feature reference checker
# ---------------------------------------------------------------------------


def run_check(
    root: Path,
    cfg: FlowForwardConfig,
    *,
    skip_immutability: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Scan all specs for cross-feature references and optional immutability violations."""
    specs_dir = resolve_specs_dir(root, cfg)
    if not specs_dir.is_dir():
        raise FlowForwardError(
            f"Specs directory not found: {rel_posix(specs_dir, root)}"
        )

    specs_dir_rel = rel_posix(specs_dir, root)
    feature_dirs = discover_features(specs_dir)
    known_feature_ids = [d.name for d in feature_dirs]

    # First pass: index defined requirements for every feature with a spec.md.
    spec_texts: dict[str, str] = {}
    spec_paths: dict[str, Path] = {}
    defined_by_feature: dict[str, dict[str, RequirementDefinition]] = {}

    for feat_dir in feature_dirs:
        spec_file = feat_dir / "spec.md"
        if not spec_file.is_file():
            continue
        text = spec_file.read_text(encoding="utf-8")
        spec_texts[feat_dir.name] = text
        spec_paths[feat_dir.name] = spec_file
        defined_by_feature[feat_dir.name] = parse_defined_requirements(
            text,
            requirement_id_pattern=cfg.requirement_id_pattern,
            related_section_headings=cfg.related_section_headings,
        )

    status_counts = {status: 0 for status in ALL_REFERENCE_STATUSES}
    feature_results: list[FeatureCheckResult] = []
    has_ref_failure = False

    # Second pass: extract and resolve references for each feature spec.
    for feat_id in sorted(spec_texts.keys()):
        text = spec_texts[feat_id]
        source_file_rel = rel_posix(spec_paths[feat_id], root)
        raw_refs = extract_related_references(
            text,
            feat_id,
            specs_dir_rel=specs_dir_rel,
            known_features=known_feature_ids,
            requirement_id_pattern=cfg.requirement_id_pattern,
            related_section_headings=cfg.related_section_headings,
        )

        seen_pairs: set[tuple[str, str]] = set()
        resolved_refs: list[ResolvedReference] = []

        for raw_ref in raw_refs:
            key = (raw_ref.target_feature, raw_ref.target_requirement)
            target_spec_path = specs_dir / raw_ref.target_feature / "spec.md"
            target_spec_rel = (
                rel_posix(target_spec_path, root) if target_spec_path.is_file() else None
            )
            target_line: int | None = None
            retired_marker: str | None = None

            if key in seen_pairs:
                status = STATUS_DUPLICATE_REFERENCE
                target_defs = defined_by_feature.get(raw_ref.target_feature, {})
                existing_def = target_defs.get(raw_ref.target_requirement)
                if existing_def is not None:
                    target_line = existing_def.line
                    retired_marker = existing_def.retired_marker
            else:
                seen_pairs.add(key)
                if raw_ref.target_feature == feat_id:
                    status = STATUS_SELF_REFERENCE
                    existing_def = defined_by_feature[feat_id].get(raw_ref.target_requirement)
                    if existing_def is not None:
                        target_line = existing_def.line
                        retired_marker = existing_def.retired_marker
                elif raw_ref.target_feature not in defined_by_feature:
                    status = STATUS_MISSING_SPEC
                else:
                    target_def = defined_by_feature[raw_ref.target_feature].get(
                        raw_ref.target_requirement
                    )
                    if target_def is None:
                        status = STATUS_MISSING_REQUIREMENT
                    elif target_def.retired_marker is not None:
                        status = STATUS_RETIRED_TARGET
                        target_line = target_def.line
                        retired_marker = target_def.retired_marker
                    else:
                        status = STATUS_LINKED
                        target_line = target_def.line

            status_counts[status] += 1
            if status in HARD_ERROR_STATUSES:
                has_ref_failure = True
            elif status == STATUS_RETIRED_TARGET and cfg.fail_on_retired:
                has_ref_failure = True
            elif status == STATUS_DUPLICATE_REFERENCE and cfg.fail_on_duplicate:
                has_ref_failure = True

            resolved_refs.append(
                ResolvedReference(
                    target_feature=raw_ref.target_feature,
                    target_requirement=raw_ref.target_requirement,
                    reference=f"{raw_ref.target_feature} {raw_ref.target_requirement}",
                    status=status,
                    style=raw_ref.style,
                    raw=raw_ref.raw,
                    source_file=source_file_rel,
                    source_line=raw_ref.line,
                    target_spec=target_spec_rel,
                    target_line=target_line,
                    retired_marker=retired_marker,
                )
            )

        defs = defined_by_feature[feat_id]
        feature_results.append(
            FeatureCheckResult(
                id=feat_id,
                dir=rel_posix(specs_dir / feat_id, root),
                spec=source_file_rel,
                defined_requirements=list(defs.keys()),
                retired_requirements=[
                    req_id for req_id, d in defs.items() if d.retired_marker is not None
                ],
                related_requirements=resolved_refs,
            )
        )

    # Optional immutability check when lockfile or immutable_features exist.
    if skip_immutability:
        immutability_section: dict[str, Any] = {
            "checked": False,
            "lock_file": cfg.lock_file,
            "ok": True,
            "results": [],
        }
        immutability_ok = True
    else:
        imm_code, imm_payload = run_verify_immutable(root, cfg, require_targets=False)
        immutability_ok = imm_code == 0
        immutability_section = {
            "checked": imm_payload["checked"],
            "lock_file": imm_payload["lock_file"],
            "ok": imm_payload["ok"],
            "results": imm_payload["results"],
        }

    imm_results = immutability_section["results"]
    imm_violations = sum(1 for item in imm_results if item["status"] != "unchanged")
    overall_ok = (not has_ref_failure) and immutability_ok

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "version": __version__,
        "specs_dir": specs_dir_rel,
        "ok": overall_ok,
        "summary": {
            "features_scanned": len(feature_results),
            "references_total": sum(status_counts.values()),
            "status_counts": status_counts,
            "immutability_checked": len(imm_results),
            "immutability_violations": imm_violations,
        },
        "features": [feat.to_dict() for feat in feature_results],
        "immutability": immutability_section,
    }
    return (0 if overall_ok else 1), report


# ---------------------------------------------------------------------------
# Dependency graph & cycle detection
# ---------------------------------------------------------------------------


def detect_cycles(adjacency: dict[str, list[str]], max_cycles: int = 100) -> list[list[str]]:
    """Find elementary directed cycles in deterministic lexicographic order."""
    nodes = sorted(adjacency.keys())
    cycles: list[list[str]] = []

    for start in nodes:
        if len(cycles) >= max_cycles:
            break
        # Self-loop check
        if start in adjacency.get(start, []):
            cycles.append([start, start])

        # DFS visiting only nodes >= start so each cycle is discovered once at its min node.
        stack: list[tuple[str, list[str], set[str]]] = [(start, [start], {start})]
        while stack and len(cycles) < max_cycles:
            current, path, visited = stack.pop()
            neighbors = sorted(adjacency.get(current, []), reverse=True)
            for nxt in neighbors:
                if nxt == start and len(path) > 1:
                    cycles.append([*path, start])
                    if len(cycles) >= max_cycles:
                        break
                elif nxt > start and nxt not in visited:
                    stack.append((nxt, [*path, nxt], visited | {nxt}))

    cycles.sort()
    return cycles


def run_graph(
    root: Path,
    cfg: FlowForwardConfig,
    *,
    fail_on_cycle: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Build cross-feature dependency graph and detect cycles."""
    _, report = run_check(root, cfg, skip_immutability=True)
    known_nodes = {feat["id"] for feat in report["features"]}
    all_nodes: set[str] = set(known_nodes)

    edge_map: dict[tuple[str, str], dict[str, Any]] = {}
    for feat in report["features"]:
        src = feat["id"]
        for ref in feat["related_requirements"]:
            dst = ref["target_feature"]
            all_nodes.add(dst)
            key = (src, dst)
            if key not in edge_map:
                edge_map[key] = {
                    "from": src,
                    "to": dst,
                    "requirements": [],
                    "statuses": [],
                }
            if ref["target_requirement"] not in edge_map[key]["requirements"]:
                edge_map[key]["requirements"].append(ref["target_requirement"])
            if ref["status"] not in edge_map[key]["statuses"]:
                edge_map[key]["statuses"].append(ref["status"])

    sorted_nodes = sorted(all_nodes)
    adjacency: dict[str, list[str]] = {node: [] for node in sorted_nodes}
    edges: list[dict[str, Any]] = []
    for key in sorted(edge_map.keys()):
        edge = edge_map[key]
        edges.append(edge)
        adjacency[edge["from"]].append(edge["to"])

    cycles = detect_cycles(adjacency)
    missing_nodes = sorted(all_nodes - known_nodes)
    has_cycles = len(cycles) > 0
    exit_code = 1 if (fail_on_cycle and has_cycles) else 0

    return exit_code, {
        "schema_version": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "version": __version__,
        "specs_dir": report["specs_dir"],
        "nodes": sorted_nodes,
        "missing_nodes": missing_nodes,
        "adjacency": adjacency,
        "edges": edges,
        "has_cycles": has_cycles,
        "cycles": cycles,
    }


# ---------------------------------------------------------------------------
# Output formatters (text, markdown, mermaid, json)
# ---------------------------------------------------------------------------


def _format_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    header_line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    sep_line = "  ".join("-" * widths[i] for i in range(len(headers)))
    body_lines = [
        "  ".join(row[i].ljust(widths[i]) for i in range(len(headers)))
        for row in rows
    ]
    return "\n".join([header_line, sep_line, *body_lines])


def format_check_text(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines: list[str] = [
        f"Spec Flow-Forward Check ({report['specs_dir']})",
        f"Features scanned: {summary['features_scanned']} | References: {summary['references_total']}",
        "",
    ]

    ref_rows: list[list[str]] = []
    for feat in report["features"]:
        for ref in feat["related_requirements"]:
            detail = f"{ref['source_file']}:{ref['source_line']}"
            if ref.get("retired_marker"):
                detail += f" ({ref['retired_marker']})"
            ref_rows.append(
                [feat["id"], ref["reference"], ref["status"], detail]
            )

    if ref_rows:
        lines.append(
            _format_table(["Feature", "Reference", "Status", "Location"], ref_rows)
        )
    else:
        lines.append("No cross-feature references found.")

    imm = report["immutability"]
    if imm["checked"]:
        lines.append("")
        lines.append(f"Immutability ({imm['lock_file']}):")
        imm_rows = [
            [
                r["feature_id"],
                r["status"],
                (r["current_tree_hash"] or "-")[:12],
                "; ".join(r["committed_changes"] + r["working_tree_changes"]) or (r["note"] or "clean"),
            ]
            for r in imm["results"]
        ]
        if imm_rows:
            lines.append(_format_table(["Feature", "Status", "Tree", "Details"], imm_rows))

    lines.append("")
    lines.append("Result: PASS" if report["ok"] else "Result: FAIL")
    return "\n".join(lines)


def format_check_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    status_label = "PASS" if report["ok"] else "FAIL"
    lines: list[str] = [
        f"## Spec Flow-Forward Verification ({status_label})",
        "",
        f"- **Specs directory**: `{report['specs_dir']}`",
        f"- **Features scanned**: {summary['features_scanned']}",
        f"- **References checked**: {summary['references_total']}",
        "",
    ]

    ref_rows: list[str] = []
    for feat in report["features"]:
        for ref in feat["related_requirements"]:
            marker = f" ({ref['retired_marker']})" if ref.get("retired_marker") else ""
            ref_rows.append(
                f"| `{feat['id']}` | `{ref['reference']}` | `{ref['status']}`{marker} | `{ref['source_file']}:{ref['source_line']}` |"
            )

    if ref_rows:
        lines.extend(
            [
                "### Cross-Feature Requirement Links",
                "",
                "| Feature | Reference | Status | Location |",
                "| --- | --- | --- | --- |",
                *ref_rows,
                "",
            ]
        )
    else:
        lines.extend(["_No cross-feature references found._", ""])

    imm = report["immutability"]
    if imm["checked"] and imm["results"]:
        lines.extend(
            [
                "### Locked Feature Immutability",
                "",
                "| Feature | Status | Expected Tree | Current Tree | Details |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for r in imm["results"]:
            exp = f"`{r['expected_tree_hash'][:12]}`" if r["expected_tree_hash"] else "—"
            cur = f"`{r['current_tree_hash'][:12]}`" if r["current_tree_hash"] else "—"
            changes = r["committed_changes"] + r["working_tree_changes"]
            detail = ", ".join(f"`{c}`" for c in changes) if changes else (r["note"] or "clean")
            lines.append(f"| `{r['feature_id']}` | `{r['status']}` | {exp} | {cur} | {detail} |")
        lines.append("")

    return "\n".join(lines).rstrip()


def format_lock_text(payload: dict[str, Any]) -> str:
    mode = " (dry run)" if payload.get("dry_run") else ""
    lines = [f"Spec Flow-Forward Lock{mode} -> {payload['lock_file']}"]
    if payload.get("error"):
        lines.append(f"Error: {payload['error']}")
    for entry in payload.get("locked", []):
        lines.append(f"  LOCKED    {entry['feature_id']}  {entry['tree_hash']}")
    for entry in payload.get("unchanged", []):
        lines.append(f"  UNCHANGED {entry['feature_id']}  {entry['tree_hash']}")
    for err in payload.get("errors", []):
        lines.append(f"  ERROR     {err['feature_id']}  {err['reason']}")
        for change in err.get("working_tree_changes", []):
            lines.append(f"            {change}")
    return "\n".join(lines)


def format_verify_immutable_text(payload: dict[str, Any]) -> str:
    if not payload.get("checked"):
        return payload.get("note", "No locked features to verify.")
    header = (
        f"Spec Flow-Forward Immutability (since {payload['since']})"
        if "since" in payload
        else f"Spec Flow-Forward Immutability ({payload['lock_file']})"
    )
    rows = []
    for r in payload["results"]:
        details = "; ".join(r["committed_changes"] + r["working_tree_changes"]) or (r["note"] or "clean")
        rows.append(
            [
                r["feature_id"],
                r["status"],
                (r["expected_tree_hash"] or "-")[:12],
                (r["current_tree_hash"] or "-")[:12],
                details,
            ]
        )
    table = _format_table(["Feature", "Status", "Expected", "Current", "Details"], rows)
    verdict = "Result: PASS" if payload["ok"] else "Result: FAIL"
    return f"{header}\n\n{table}\n\n{verdict}"


def format_verify_immutable_markdown(payload: dict[str, Any]) -> str:
    if not payload.get("checked"):
        return f"## Immutability Verification\n\n_{payload.get('note', 'No locked features to verify.')}_"
    verdict = "PASS" if payload["ok"] else "FAIL"
    lines = [
        f"## Immutability Verification ({verdict})",
        "",
        "| Feature | Status | Expected Tree | Current Tree | Details |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in payload["results"]:
        exp = f"`{r['expected_tree_hash'][:12]}`" if r["expected_tree_hash"] else "—"
        cur = f"`{r['current_tree_hash'][:12]}`" if r["current_tree_hash"] else "—"
        changes = r["committed_changes"] + r["working_tree_changes"]
        detail = ", ".join(f"`{c}`" for c in changes) if changes else (r["note"] or "clean")
        lines.append(f"| `{r['feature_id']}` | `{r['status']}` | {exp} | {cur} | {detail} |")
    return "\n".join(lines)


def _mermaid_node_id(feature_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]", "_", feature_id)
    return f"f_{safe}"


def format_graph_mermaid(payload: dict[str, Any]) -> str:
    lines = ["graph LR"]
    missing = set(payload.get("missing_nodes", []))
    for node in payload["nodes"]:
        nid = _mermaid_node_id(node)
        label = f"{node} (missing)" if node in missing else node
        lines.append(f'    {nid}["{label}"]')
    for edge in payload["edges"]:
        src = _mermaid_node_id(edge["from"])
        dst = _mermaid_node_id(edge["to"])
        reqs = ", ".join(edge["requirements"])
        statuses = edge["statuses"]
        is_broken = any(s != STATUS_LINKED for s in statuses)
        if is_broken:
            status_note = ", ".join(s for s in statuses if s != STATUS_LINKED)
            lines.append(f'    {src} -.->|"{reqs} ({status_note})"| {dst}')
        else:
            lines.append(f'    {src} -->|"{reqs}"| {dst}')
    if payload["has_cycles"]:
        for cycle in payload["cycles"]:
            lines.append(f"    %% CYCLE DETECTED: {' -> '.join(cycle)}")
    return "\n".join(lines)


def _safe_json_for_script(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _render_graph_svg(graph_payload: dict[str, Any]) -> str:
    nodes: list[str] = list(graph_payload.get("nodes", []))
    edges: list[dict[str, Any]] = list(graph_payload.get("edges", []))
    missing = set(graph_payload.get("missing_nodes", []))
    if not nodes:
        return (
            '<div class="empty-graph" data-i18n="emptyGraph">'
            "기능 간 연결 관계가 아직 없습니다."
            "</div>"
        )

    cols = min(4, max(1, len(nodes)))
    col_w = 240
    row_h = 104
    pad_x = 32
    pad_y = 32
    rows = (len(nodes) + cols - 1) // cols
    svg_w = max(540, pad_x * 2 + cols * col_w)
    svg_h = max(170, pad_y * 2 + rows * row_h)

    pos: dict[str, tuple[int, int]] = {}
    for idx, node in enumerate(nodes):
        c = idx % cols
        r = idx // cols
        pos[node] = (pad_x + c * col_w, pad_y + r * row_h)

    parts = [
        f'<svg viewBox="0 0 {svg_w} {svg_h}" role="img" aria-label="Cross-feature traceability graph" class="dep-svg">',
        "<defs>"
        '<marker id="arrow-ok" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#18986c"/></marker>'
        '<marker id="arrow-bad" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#d92d20"/></marker>'
        "</defs>",
    ]

    for edge in edges:
        src = edge["from"]
        dst = edge["to"]
        if src not in pos or dst not in pos:
            continue
        sx, sy = pos[src]
        dx, dy = pos[dst]
        x1, y1 = sx + 100, sy + 28
        x2, y2 = dx + 100, dy + 28
        broken = any(s != STATUS_LINKED for s in edge.get("statuses", []))
        stroke = "#d92d20" if broken else "#18986c"
        dash = ' stroke-dasharray="6 4"' if broken else ""
        marker = "url(#arrow-bad)" if broken else "url(#arrow-ok)"
        mx, my = (x1 + x2) // 2, (y1 + y2) // 2 - 12
        req_label = html_lib.escape(", ".join(edge.get("requirements", []))[:28])
        parts.append(
            f'<path d="M {x1} {y1} Q {mx} {my} {x2} {y2}" fill="none" stroke="{stroke}" '
            f'stroke-width="2.2"{dash} marker-end="{marker}" opacity="0.88"/>'
        )
        parts.append(
            f'<text x="{mx}" y="{max(16, my - 4)}" text-anchor="middle" class="edge-lbl">{req_label}</text>'
        )

    for node in nodes:
        x, y = pos[node]
        is_missing = node in missing
        cls = "node-box missing" if is_missing else "node-box"
        short = html_lib.escape(node[:24] + ("..." if len(node) > 24 else ""))
        sub = "MISSING" if is_missing else "FEATURE"
        parts.append(
            f'<g transform="translate({x},{y})">'
            f'<rect width="200" height="56" rx="12" class="{cls}"/>'
            f'<text x="14" y="24" class="node-title">{short}</text>'
            f'<text x="14" y="42" class="node-sub">{sub}</text>'
            "</g>"
        )

    parts.append("</svg>")
    return "\n".join(parts)


def format_check_html(
    report: dict[str, Any],
    graph_payload: dict[str, Any],
    *,
    lang: str = "ko",
) -> str:
    """Render a self-contained bilingual HTML traceability & immutability board."""
    initial_lang = "en" if lang == "en" else "ko"
    summary = report["summary"]
    counts = summary.get("status_counts", {})
    imm = report.get("immutability", {})
    imm_map = {r["feature_id"]: r for r in imm.get("results", [])}
    cycles = graph_payload.get("cycles", [])

    has_warn = (
        counts.get(STATUS_RETIRED_TARGET, 0) > 0
        or counts.get(STATUS_DUPLICATE_REFERENCE, 0) > 0
        or bool(cycles)
    )
    level = "fail" if not report.get("ok") else ("warn" if has_warn else "pass")
    md_summary = format_check_markdown(report)

    feature_cards: list[str] = []
    for feat in report.get("features", []):
        fid = feat["id"]
        lock_info = imm_map.get(fid)
        if lock_info:
            st = lock_info["status"]
            if st == "unchanged":
                lock_badge = '<span class="pill ok">LOCKED · INTACT</span>'
            else:
                lock_badge = f'<span class="pill bad">LOCKED · {html_lib.escape(st.upper())}</span>'
        else:
            lock_badge = '<span class="pill neutral">UNLOCKED</span>'

        defined = feat.get("defined_requirements", [])
        retired = set(feat.get("retired_requirements", []))
        req_pills = "".join(
            f'<span class="req-pill{" retired" if r in retired else ""}">{html_lib.escape(r)}</span>'
            for r in defined
        ) or '<span class="muted">-</span>'

        refs = feat.get("related_requirements", [])
        ref_items: list[str] = []
        for ref in refs:
            r_status = ref["status"]
            r_cls = "ok" if r_status == STATUS_LINKED else ("warn" if r_status in (STATUS_RETIRED_TARGET, STATUS_DUPLICATE_REFERENCE) else "bad")
            loc = f"{ref['source_file']}:{ref['source_line']}"
            ref_items.append(
                f'<li><span class="pill {r_cls}">{html_lib.escape(r_status)}</span> '
                f'<code>{html_lib.escape(ref["reference"])}</code> '
                f'<span class="muted">({html_lib.escape(loc)})</span></li>'
            )
        refs_html = (
            f'<ul class="ref-list">{"".join(ref_items)}</ul>'
            if ref_items
            else '<p class="muted" style="margin:6px 0 0" data-i18n="noRefs">참조 중인 이전 요구사항 없음</p>'
        )

        lock_detail = ""
        if lock_info and lock_info["status"] != "unchanged":
            changed = lock_info.get("committed_changes", []) + lock_info.get("working_tree_changes", [])
            msg = ", ".join(changed) if changed else (lock_info.get("note") or lock_info["status"])
            lock_detail = f'<p class="err-box">{html_lib.escape(msg)}</p>'

        feature_cards.append(
            f'<article class="card">'
            f'<div class="card-head"><h3>{html_lib.escape(fid)}</h3>{lock_badge}</div>'
            f'<div class="req-row">{req_pills}</div>'
            f"{refs_html}{lock_detail}</article>"
        )

    cards_html = "\n".join(feature_cards) or '<p class="muted" data-i18n="noFeatures">스캔된 기능 폴더가 없습니다.</p>'
    svg_html = _render_graph_svg(graph_payload)
    payload_js = _safe_json_for_script(
        {
            "initialLang": initial_lang,
            "level": level,
            "ok": bool(report.get("ok")),
            "specsDir": report.get("specs_dir", "specs"),
            "markdown": md_summary,
            "cycles": cycles,
            "counts": counts,
            "featuresScanned": summary.get("features_scanned", 0),
            "referencesTotal": summary.get("references_total", 0),
            "lockedCount": len(imm.get("results", [])),
        }
    )

    return f"""<!doctype html>
<html lang="{initial_lang}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>Spec Flow-Forward · Visual Traceability Board</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg-l: #f6f8fb; --bg-d: #09111f;
      --panel-l: #ffffff; --panel-d: #101e34;
      --sub-l: #edf2f9; --sub-d: #0c1729;
      --line-l: #d6e0ec; --line-d: #243b59;
      --text-l: #0f1f36; --text-d: #ecf4ff;
      --muted-l: #4f647f; --muted-d: #93aac7;
      --accent-l: #0f62fe; --accent-d: #6cb6ff;
      --pass-bg-l: #e6f7ef; --pass-bg-d: #0f362b;
      --pass-fg-l: #0d6847; --pass-fg-d: #7de5b6;
      --warn-bg-l: #fff6e0; --warn-bg-d: #382a10;
      --warn-fg-l: #8f5b00; --warn-fg-d: #ffd479;
      --fail-bg-l: #fdecec; --fail-bg-d: #3e191b;
      --fail-fg-l: #b42318; --fail-fg-d: #ff9c94;
      --bg: var(--bg-l); --panel: var(--panel-l); --sub: var(--sub-l);
      --line: var(--line-l); --text: var(--text-l); --muted: var(--muted-l);
      --accent: var(--accent-l);
      --pass-bg: var(--pass-bg-l); --pass-fg: var(--pass-fg-l);
      --warn-bg: var(--warn-bg-l); --warn-fg: var(--warn-fg-l);
      --fail-bg: var(--fail-bg-l); --fail-fg: var(--fail-fg-l);
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: var(--bg-d); --panel: var(--panel-d); --sub: var(--sub-d);
        --line: var(--line-d); --text: var(--text-d); --muted: var(--muted-d);
        --accent: var(--accent-d);
        --pass-bg: var(--pass-bg-d); --pass-fg: var(--pass-fg-d);
        --warn-bg: var(--warn-bg-d); --warn-fg: var(--warn-fg-d);
        --fail-bg: var(--fail-bg-d); --fail-fg: var(--fail-fg-d);
      }}
    }}
    @supports (color: light-dark(white, black)) {{
      :root {{
        --bg: light-dark(var(--bg-l), var(--bg-d));
        --panel: light-dark(var(--panel-l), var(--panel-d));
        --sub: light-dark(var(--sub-l), var(--sub-d));
        --line: light-dark(var(--line-l), var(--line-d));
        --text: light-dark(var(--text-l), var(--text-d));
        --muted: light-dark(var(--muted-l), var(--muted-d));
        --accent: light-dark(var(--accent-l), var(--accent-d));
        --pass-bg: light-dark(var(--pass-bg-l), var(--pass-bg-d));
        --pass-fg: light-dark(var(--pass-fg-l), var(--pass-fg-d));
        --warn-bg: light-dark(var(--warn-bg-l), var(--warn-bg-d));
        --warn-fg: light-dark(var(--warn-fg-l), var(--warn-fg-d));
        --fail-bg: light-dark(var(--fail-bg-l), var(--fail-bg-d));
        --fail-fg: light-dark(var(--fail-fg-l), var(--fail-fg-d));
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: var(--bg); color: var(--text); font: 15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif; }}
    .shell {{ max-width: 1180px; margin: 0 auto; padding: 26px 20px 64px; }}
    .topbar {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 16px; }}
    .brand {{ font-size: 12px; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; color: var(--accent); }}
    .controls {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    button {{ font: inherit; font-weight: 600; border: 1px solid var(--line); background: var(--panel); color: var(--text); border-radius: 10px; padding: 8px 14px; cursor: pointer; }}
    button.primary {{ background: var(--accent); color: #fff; border-color: transparent; }}
    button:focus-visible {{ outline: 3px solid var(--accent); outline-offset: 2px; }}
    .hero {{ background: var(--panel); border: 1px solid var(--line); border-radius: 20px; padding: 24px; box-shadow: 0 10px 30px rgba(0,0,0,.05); }}
    .hero.pass {{ border-top: 6px solid var(--pass-fg); }}
    .hero.warn {{ border-top: 6px solid var(--warn-fg); }}
    .hero.fail {{ border-top: 6px solid var(--fail-fg); }}
    .badge {{ display: inline-flex; padding: 7px 15px; border-radius: 999px; font-weight: 800; font-size: 13px; }}
    .badge.pass {{ background: var(--pass-bg); color: var(--pass-fg); }}
    .badge.warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
    .badge.fail {{ background: var(--fail-bg); color: var(--fail-fg); }}
    h1 {{ margin: 10px 0 6px; font-size: clamp(22px, 3vw, 32px); }}
    h2 {{ margin: 26px 0 10px; font-size: 20px; }}
    .muted {{ color: var(--muted); }}
    .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-top: 16px; }}
    .stat {{ background: var(--sub); border: 1px solid var(--line); border-radius: 14px; padding: 14px; }}
    .stat strong {{ display: block; font-size: 24px; line-height: 1.1; }}
    .stat span {{ font-size: 12px; color: var(--muted); }}
    .graph-box {{ background: var(--panel); border: 1px solid var(--line); border-radius: 18px; padding: 16px; overflow-x: auto; }}
    .dep-svg {{ width: 100%; height: auto; display: block; }}
    .node-box {{ fill: var(--sub); stroke: var(--accent); stroke-width: 1.8; }}
    .node-box.missing {{ fill: var(--fail-bg); stroke: var(--fail-fg); stroke-dasharray: 5 4; }}
    .node-title {{ fill: var(--text); font: 700 13px system-ui, sans-serif; }}
    .node-sub {{ fill: var(--muted); font: 700 10px ui-monospace, monospace; letter-spacing: .08em; }}
    .edge-lbl {{ fill: var(--muted); font: 600 11px ui-monospace, monospace; }}
    .empty-graph {{ padding: 24px; text-align: center; color: var(--muted); }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(310px, 1fr)); gap: 16px; }}
    .card {{ background: var(--panel); border: 1px solid var(--line); border-radius: 16px; padding: 16px; display: flex; flex-direction: column; gap: 10px; }}
    .card-head {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }}
    .card-head h3 {{ margin: 0; font-size: 16px; }}
    .pill {{ font-size: 11px; font-weight: 800; padding: 3px 9px; border-radius: 999px; display: inline-block; }}
    .pill.ok {{ background: var(--pass-bg); color: var(--pass-fg); }}
    .pill.warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
    .pill.bad {{ background: var(--fail-bg); color: var(--fail-fg); }}
    .pill.neutral {{ background: var(--sub); color: var(--muted); }}
    .req-row {{ display: flex; gap: 6px; flex-wrap: wrap; }}
    .req-pill {{ font: 600 12px ui-monospace, monospace; background: var(--sub); border: 1px solid var(--line); padding: 2px 8px; border-radius: 8px; }}
    .req-pill.retired {{ text-decoration: line-through; opacity: .65; }}
    .ref-list {{ list-style: none; padding: 0; margin: 4px 0 0; display: flex; flex-direction: column; gap: 6px; font-size: 13px; }}
    .err-box {{ margin: 0; padding: 8px 10px; border-radius: 10px; background: var(--fail-bg); color: var(--fail-fg); font-size: 13px; }}
    .toast {{ position: fixed; right: 20px; bottom: 20px; background: var(--text); color: var(--bg); padding: 10px 16px; border-radius: 12px; font-weight: 600; font-size: 13px; }}
    footer {{ margin-top: 32px; text-align: center; font-size: 12px; color: var(--muted); }}
    @media print {{ .controls, .toast {{ display: none !important; }} }}
  </style>
</head>
<body>
<main class="shell">
  <div class="topbar">
    <div class="brand">Spec Flow-Forward · Visual Traceability Board</div>
    <div class="controls">
      <button type="button" id="langBtn">Switch to English</button>
      <button type="button" id="copyBtn" class="primary" data-i18n="copyBtn">PR · Slack 요약 복사</button>
      <button type="button" onclick="window.print()" data-i18n="printBtn">PDF 저장 / 인쇄</button>
    </div>
  </div>

  <section class="hero {level}">
    <span class="badge {level}" id="verdictBadge"></span>
    <h1 data-i18n="title">스펙 이어쓰기(Flow-Forward) 추적성 · 잠금 무결성 보드</h1>
    <p class="muted" id="subLine"></p>
    <div class="stats">
      <div class="stat"><strong>{summary.get("features_scanned", 0)}</strong><span data-i18n="stFeatures">스캔된 기능 폴더</span></div>
      <div class="stat"><strong>{counts.get(STATUS_LINKED, 0)} / {summary.get("references_total", 0)}</strong><span data-i18n="stLinks">정상 연결된 참조</span></div>
      <div class="stat"><strong>{counts.get(STATUS_MISSING_SPEC, 0) + counts.get(STATUS_MISSING_REQUIREMENT, 0) + counts.get(STATUS_SELF_REFERENCE, 0)}</strong><span data-i18n="stBroken">깨진 링크 오류</span></div>
      <div class="stat"><strong>{len(imm.get("results", []))}</strong><span data-i18n="stLocked">잠금 검증 기능</span></div>
      <div class="stat"><strong>{len(cycles)}</strong><span data-i18n="stCycles">순환 의존성</span></div>
    </div>
  </section>

  <h2 data-i18n="graphHead">기능 간 요구사항 연결 지도</h2>
  <section class="graph-box">{svg_html}</section>

  <h2 data-i18n="cardsHead">기능별 상세 현황</h2>
  <section class="grid">{cards_html}</section>

  <footer>Spec Flow-Forward v{__version__} · Read-only deterministic verification board</footer>
</main>
<div id="toast" class="toast" hidden></div>
<script>
const BOARD = {payload_js};
const COPY = {{
  ko: {{
    title: "스펙 이어쓰기(Flow-Forward) 추적성 · 잠금 무결성 보드",
    copyBtn: "PR · Slack 요약 복사",
    printBtn: "PDF 저장 / 인쇄",
    stFeatures: "스캔된 기능 폴더",
    stLinks: "정상 연결된 참조",
    stBroken: "깨진 링크 오류",
    stLocked: "잠금 검증 기능",
    stCycles: "순환 의존성",
    graphHead: "기능 간 요구사항 연결 지도",
    cardsHead: "기능별 상세 현황",
    emptyGraph: "기능 간 연결 관계가 아직 없습니다.",
    noRefs: "참조 중인 이전 요구사항 없음",
    noFeatures: "스캔된 기능 폴더가 없습니다.",
    copied: "마크다운 요약을 클립보드에 복사했습니다.",
    badges: {{
      pass: "🟢 통과 · 모든 요구사항 링크와 잠금 기록이 안전합니다",
      warn: "🟡 주의 · 폐기·중복 참조 또는 순환 의존성을 확인하세요",
      fail: "🔴 차단 · 깨진 요구사항 링크 또는 잠금 폴더 변경이 감지되었습니다"
    }}
  }},
  en: {{
    title: "Spec Flow-Forward Traceability & Immutability Board",
    copyBtn: "Copy PR / Slack Summary",
    printBtn: "Save PDF / Print",
    stFeatures: "Features Scanned",
    stLinks: "Linked References",
    stBroken: "Broken Links",
    stLocked: "Locked Features",
    stCycles: "Dependency Cycles",
    graphHead: "Cross-Feature Traceability Map",
    cardsHead: "Feature-by-Feature Status",
    emptyGraph: "No cross-feature links found yet.",
    noRefs: "No cross-feature references in this spec.",
    noFeatures: "No feature directories found.",
    copied: "Copied Markdown summary to clipboard.",
    badges: {{
      pass: "🟢 PASS · All requirement links and locked specs are intact",
      warn: "🟡 WARN · Retired/duplicate references or dependency cycle found",
      fail: "🔴 FAIL · Broken requirement link or locked directory edit detected"
    }}
  }}
}};
let lang = BOARD.initialLang || "ko";
function applyLang() {{
  document.documentElement.lang = lang;
  const t = COPY[lang];
  document.querySelectorAll("[data-i18n]").forEach((el) => {{
    const k = el.getAttribute("data-i18n");
    if (t[k]) el.textContent = t[k];
  }});
  document.getElementById("verdictBadge").textContent = t.badges[BOARD.level] || BOARD.level;
  document.getElementById("subLine").textContent =
    (lang === "ko" ? "스펙 폴더: " : "Specs directory: ") + BOARD.specsDir;
  document.getElementById("langBtn").textContent = lang === "ko" ? "Switch to English" : "한국어로 보기";
}}
document.getElementById("langBtn").addEventListener("click", () => {{
  lang = lang === "ko" ? "en" : "ko";
  applyLang();
}});
document.getElementById("copyBtn").addEventListener("click", async () => {{
  try {{ await navigator.clipboard.writeText(BOARD.markdown); }} catch {{}}
  const toast = document.getElementById("toast");
  toast.textContent = COPY[lang].copied;
  toast.hidden = false;
  setTimeout(() => {{ toast.hidden = true; }}, 2000);
}});
applyLang();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flow_forward.py",
        description="Flow-forward cross-feature requirement traceability and immutability verifier.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--root",
        default=".",
        help="Spec Kit project root directory (default: current directory).",
    )
    common.add_argument(
        "--config",
        default=None,
        help="Optional path to flow-forward-config.yml.",
    )
    common.add_argument(
        "--specs-dir",
        default=None,
        help="Override specs directory path (relative to --root or absolute).",
    )
    common.add_argument(
        "--lock-file",
        default=None,
        help="Override lock file path (default: .specify/flow-forward-locks.json).",
    )

    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # check
    p_check = subparsers.add_parser(
        "check",
        parents=[common],
        help="Verify cross-feature requirement references and locked feature immutability.",
    )
    p_check.add_argument(
        "--format",
        choices=("text", "json", "markdown", "html"),
        default="text",
        help="Output format (default: text).",
    )
    p_check.add_argument(
        "--lang",
        choices=("ko", "en"),
        default="ko",
        help="Initial language for HTML visual board output (default: ko).",
    )
    p_check.add_argument(
        "--out",
        default=None,
        help="Optional output file path (useful with --format html or markdown).",
    )
    p_check.add_argument(
        "--fail-on-retired",
        action="store_true",
        default=None,
        help="Exit 1 when a reference targets a RETIRED, CANCELLED, or SUPERSEDED requirement.",
    )
    p_check.add_argument(
        "--fail-on-duplicate",
        action="store_true",
        default=None,
        help="Exit 1 when duplicate identical references appear in the same spec.",
    )
    p_check.add_argument(
        "--strict",
        action="store_true",
        default=False,
        help="Fail on both retired targets and duplicate references.",
    )
    p_check.add_argument(
        "--skip-immutability",
        action="store_true",
        default=False,
        help="Validate cross-feature requirement links only; skip lockfile immutability checks.",
    )

    # lock
    p_lock = subparsers.add_parser(
        "lock",
        parents=[common],
        help="Record Git tree hashes for delivered feature directories.",
    )
    p_lock.add_argument(
        "features",
        nargs="*",
        help="Feature directory IDs to lock (e.g. 001-backup-retry).",
    )
    p_lock.add_argument(
        "--all-complete",
        action="store_true",
        default=False,
        help="Select all features whose tasks.md has at least one task and all tasks checked [x]/[X].",
    )
    p_lock.add_argument(
        "--ref",
        default="HEAD",
        help="Git ref to snapshot tree hashes from (default: HEAD).",
    )
    p_lock.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Preview lock entries without writing the lock file.",
    )
    p_lock.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="Allow updating an existing lock entry whose tree hash changed.",
    )
    p_lock.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )

    # verify-immutable
    p_verify = subparsers.add_parser(
        "verify-immutable",
        parents=[common],
        help="Verify locked or specified feature directories remain unmodified in Git.",
    )
    p_verify.add_argument(
        "--feature",
        action="append",
        default=[],
        help="Specific feature directory ID to verify (repeatable).",
    )
    p_verify.add_argument(
        "--since",
        default=None,
        help="Compare feature tree hash at this Git ref against HEAD and working tree.",
    )
    p_verify.add_argument(
        "--format",
        choices=("text", "json", "markdown"),
        default="text",
        help="Output format (default: text).",
    )

    # graph
    p_graph = subparsers.add_parser(
        "graph",
        parents=[common],
        help="Emit cross-feature dependency graph (Mermaid or JSON) and detect cycles.",
    )
    p_graph.add_argument(
        "--format",
        choices=("mermaid", "json"),
        default="mermaid",
        help="Output format (default: mermaid).",
    )
    p_graph.add_argument(
        "--fail-on-cycle",
        action="store_true",
        default=False,
        help="Exit 1 if any cross-feature dependency cycle is detected.",
    )

    # report
    p_report = subparsers.add_parser(
        "report",
        parents=[common],
        help="Generate a self-contained visual HTML traceability and immutability board.",
    )
    p_report.add_argument(
        "--out",
        default="flow-forward-report.html",
        help="Output HTML file path, or '-' for stdout (default: flow-forward-report.html).",
    )
    p_report.add_argument(
        "--lang",
        choices=("ko", "en"),
        default="ko",
        help="Initial language for the HTML board (default: ko).",
    )
    p_report.add_argument(
        "--fail-on-retired",
        action="store_true",
        default=None,
        help="Exit 1 when a reference targets a RETIRED, CANCELLED, or SUPERSEDED requirement.",
    )
    p_report.add_argument(
        "--fail-on-duplicate",
        action="store_true",
        default=None,
        help="Exit 1 when duplicate identical references appear in the same spec.",
    )
    p_report.add_argument(
        "--strict",
        action="store_true",
        default=False,
        help="Fail on both retired targets and duplicate references.",
    )
    p_report.add_argument(
        "--skip-immutability",
        action="store_true",
        default=False,
        help="Validate cross-feature requirement links only; skip lockfile immutability checks.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    config_path = Path(args.config) if args.config else None

    try:
        fail_on_retired = getattr(args, "fail_on_retired", None)
        fail_on_duplicate = getattr(args, "fail_on_duplicate", None)
        if getattr(args, "strict", False):
            fail_on_retired = True
            fail_on_duplicate = True

        cfg = load_config(
            root,
            config_path,
            specs_dir_override=args.specs_dir,
            lock_file_override=args.lock_file,
            fail_on_retired_override=fail_on_retired,
            fail_on_duplicate_override=fail_on_duplicate,
        )

        if args.subcommand == "check":
            code, report = run_check(
                root,
                cfg,
                skip_immutability=args.skip_immutability,
            )
            if args.format == "json":
                rendered = json.dumps(report, indent=2)
            elif args.format == "markdown":
                rendered = format_check_markdown(report)
            elif args.format == "html":
                _, graph_payload = run_graph(root, cfg, fail_on_cycle=False)
                rendered = format_check_html(report, graph_payload, lang=args.lang)
            else:
                rendered = format_check_text(report)
            if args.out and args.out != "-":
                out_path = Path(args.out)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(rendered, encoding="utf-8")
                print(f"Wrote {args.format} report to {out_path}")
            else:
                print(rendered)
            return code

        if args.subcommand == "report":
            code, report = run_check(
                root,
                cfg,
                skip_immutability=args.skip_immutability,
            )
            _, graph_payload = run_graph(root, cfg, fail_on_cycle=False)
            rendered = format_check_html(report, graph_payload, lang=args.lang)
            if args.out == "-":
                print(rendered)
            else:
                out_path = Path(args.out)
                if not out_path.is_absolute():
                    out_path = root / out_path
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(rendered, encoding="utf-8")
                verdict = "PASS" if report["ok"] else "FAIL"
                print(f"Spec Flow-Forward visual board ({verdict}): {out_path}")
            return code

        if args.subcommand == "lock":
            code, payload = run_lock(
                root,
                cfg,
                args.features,
                all_complete=args.all_complete,
                ref=args.ref,
                dry_run=args.dry_run,
                force=args.force,
            )
            if args.format == "json":
                print(json.dumps(payload, indent=2))
            else:
                print(format_lock_text(payload))
            return code

        if args.subcommand == "verify-immutable":
            code, payload = run_verify_immutable(
                root,
                cfg,
                feature_ids=args.feature,
                since_ref=args.since,
                require_targets=True,
            )
            if args.format == "json":
                print(json.dumps(payload, indent=2))
            elif args.format == "markdown":
                print(format_verify_immutable_markdown(payload))
            else:
                print(format_verify_immutable_text(payload))
            return code

        if args.subcommand == "graph":
            code, payload = run_graph(
                root,
                cfg,
                fail_on_cycle=args.fail_on_cycle,
            )
            if args.format == "json":
                print(json.dumps(payload, indent=2))
            else:
                print(format_graph_mermaid(payload))
            return code

        raise FlowForwardError(f"Unknown subcommand: {args.subcommand}")

    except FlowForwardError as exc:
        if getattr(args, "format", "text") == "json":
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import yaml

from .errors import FEAError, invalid_request

MAX_CLAIMS_BYTES = 64 * 1024

KNOWN_ACTIONS: tuple[str, ...] = (
    "issue.read",
    "issue.create",
    "issue.update",
    "issue.delete",
    "issue.comment.read",
    "issue.comment.create",
    "issue.comment.update",
    "issue.comment.delete",
    "issue.label.read",
    "issue.label.write",
    "project.read",
    "project.create",
    "project.update",
    "project.delete",
    "project.column.create",
    "project.column.update",
    "project.column.delete",
    "project.column.move",
    "project.column.default",
    "project.issue.list",
    "project.issue.add",
    "project.issue.remove",
    "project.issue.move",
)

_ACTION_SET = set(KNOWN_ACTIONS)
_RIGHT_VALUES = {"r", "w", "rw", "x"}

# Какие режимы поддерживает каждое действие:
# - "read": только чтение (допустим лишь `r`);
# - "write": только запись (допустим лишь `w`).
# Порядок ключей совпадает с KNOWN_ACTIONS и используется web-UI.
ACTION_KINDS: dict[str, str] = {
    "issue.read": "read",
    "issue.create": "write",
    "issue.update": "write",
    "issue.delete": "write",
    "issue.comment.read": "read",
    "issue.comment.create": "write",
    "issue.comment.update": "write",
    "issue.comment.delete": "write",
    "issue.label.read": "read",
    "issue.label.write": "write",
    "project.read": "read",
    "project.create": "write",
    "project.update": "write",
    "project.delete": "write",
    "project.column.create": "write",
    "project.column.update": "write",
    "project.column.delete": "write",
    "project.column.move": "write",
    "project.column.default": "write",
    "project.issue.list": "read",
    "project.issue.add": "write",
    "project.issue.remove": "write",
    "project.issue.move": "write",
}
if set(ACTION_KINDS) != _ACTION_SET:
    raise RuntimeError("ACTION_KINDS must cover exactly KNOWN_ACTIONS")
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
_ISO_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})$"
)


class ClaimsValidationError(FEAError):
    def __init__(self, message: str):
        super().__init__(400, "INVALID_REQUEST", message)


class _StrictLoader(yaml.SafeLoader):
    """Safe YAML loader: no anchors/aliases, no duplicate keys."""

    def compose_node(self, parent, index):  # type: ignore[override]
        if self.check_event(yaml.AliasEvent):
            event = self.peek_event()
            raise yaml.composer.ComposerError(
                None, None, "YAML aliases are not allowed", event.start_mark
            )
        node = super().compose_node(parent, index)
        if isinstance(node, yaml.Node) and getattr(node, "anchor", None):
            raise yaml.composer.ComposerError(
                None, None, "YAML anchors are not allowed", node.start_mark
            )
        return node

    def construct_mapping(self, node, deep=False):  # type: ignore[override]
        if not isinstance(node, yaml.MappingNode):
            raise yaml.constructor.ConstructorError(
                None, None, "expected a mapping node", node.start_mark
            )
        mapping: dict[str, Any] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    "mapping keys must be strings",
                    key_node.start_mark,
                )
            if key in mapping:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"duplicate key: {key}",
                    key_node.start_mark,
                )
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ClaimsValidationError(
                "expiresAt must include a timezone (Z or offset)"
            )
        return value.astimezone(timezone.utc)
    if not isinstance(value, str):
        raise ClaimsValidationError("expiresAt must be an ISO 8601 string")
    text = value.strip()
    m = _ISO_RE.match(text)
    if not m:
        raise ClaimsValidationError(
            "expiresAt must be an ISO 8601 / .NET round-trip datetime (UTC or with offset)"
        )
    date_part, time_part, frac, tz_part = m.groups()
    if frac:
        frac = (frac + "000000")[:6]
        time_part = f"{time_part}.{frac}"
    tz = "+00:00" if tz_part == "Z" else tz_part
    try:
        dt = datetime.fromisoformat(f"{date_part}T{time_part}{tz}")
    except ValueError as exc:
        raise ClaimsValidationError(f"Invalid expiresAt: {exc}") from exc
    if dt.tzinfo is None:
        raise ClaimsValidationError("expiresAt must include a timezone (Z or offset)")
    return dt.astimezone(timezone.utc)


def format_datetime(dt: datetime) -> str:
    dt = dt.astimezone(timezone.utc)
    if dt.microsecond:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Claims:
    expires_at: datetime
    forgejo_api_version: str
    rights: dict[str, str] = field(default_factory=dict)
    repos: list[str] = field(default_factory=list)
    projects: list[str] = field(default_factory=list)
    raw_yaml: str = ""

    def has(self, action: str, mode: str) -> bool:
        if mode not in {"read", "write"}:
            raise ValueError(f"unknown mode: {mode}")
        kind = ACTION_KINDS.get(action)
        if kind == "read" and mode == "write":
            return False
        if kind == "write" and mode == "read":
            return False
        value = self.rights.get(action)
        if not value:
            return False
        if mode == "read":
            return value in {"r", "rw"}
        return value in {"w", "rw"}

    def has_any(self, actions: tuple[str, ...] | list[str], mode: str) -> bool:
        return any(self.has(a, mode) for a in actions)

    def allows_repo(self, owner: str, repo: str) -> bool:
        # repos — явный allowlist вида owner/repo: пустой список не разрешает
        # ни один репозиторий, шаблоны без owner/ не матчатся.
        if not self.repos:
            return False
        full = f"{owner}/{repo}".lower()
        for pattern in self.repos:
            # Keep direct calls safe even if claims were constructed manually.
            if "/" not in pattern:
                continue
            if fnmatch.fnmatchcase(full, pattern.lower()):
                return True
        return False

    def allows_project(
        self,
        owner: str,
        project_id: int | str,
        title: str | None = None,
    ) -> bool:
        # projects — явный allowlist вида owner/id или owner/title: пустой
        # список не разрешает ни один проект; без owner/ шаблоны не матчатся.
        if not self.projects:
            return False
        candidates = {f"{owner}/{project_id}".lower()}
        if title:
            candidates.add(f"{owner}/{title}".lower())
        for pattern in self.projects:
            if "/" not in pattern:
                continue
            p = pattern.lower()
            for cand in candidates:
                if fnmatch.fnmatchcase(cand, p):
                    return True
        return False

    def canonical_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "expiresAt": format_datetime(self.expires_at),
            "forgejoAPIVersion": self.forgejo_api_version,
        }
        if self.repos:
            out["repos"] = list(self.repos)
        if self.projects:
            out["projects"] = list(self.projects)
        for action in KNOWN_ACTIONS:
            if action in self.rights:
                out[action] = self.rights[action]
        return out

    def canonical_yaml(self) -> str:
        return yaml.safe_dump(
            self.canonical_dict(),
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
            width=10**9,
        )


def _validate_resource_list(value: Any, name: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ClaimsValidationError(f"{name} must be a list of non-empty strings")
    if len(value) > 1000:
        raise ClaimsValidationError(f"{name} has too many entries")
    entries: list[str] = []
    for raw in value:
        entry = raw.strip()
        owner_part, sep, rest = entry.partition("/")
        if not sep or not owner_part.strip() or not rest.strip():
            raise ClaimsValidationError(
                f"{name} entries must be explicit owner/name patterns "
                f"(owner/ prefix is required), got: {entry!r}"
            )
        entries.append(entry)
    return entries


def normalize_right_value(action: str, value: str) -> str | None:
    """Канонизирует значение claim с учётом семантики действия.

    Сохраняется только та часть запрошенных прав, которая вообще применима к
    действию:

    - read-only действие: `r` и `rw` -> `r`; `w` не даёт прав -> `None`;
    - write-only действие: `w` и `rw` -> `w`; `r` не даёт прав -> `None`;
    - `x` всегда означает отсутствие права -> `None`.

    Такое отбрасывание не расширяет и не сужает фактически выдаваемые права
    (write-only claim с `r` и read-only claim с `w` и раньше ничего не давали),
    но не позволяет хранить бессмысленные значения.
    """
    if value == "x":
        return None
    kind = ACTION_KINDS[action]
    if kind == "read":
        return "r" if "r" in value else None
    return "w" if "w" in value else None


def _top_level_key_lines(yaml_text: str) -> dict[str, int]:
    """Best-effort line numbers of top-level mapping keys for error messages."""
    try:
        node = yaml.compose(yaml_text, Loader=yaml.SafeLoader)
    except yaml.YAMLError:
        return {}
    if not isinstance(node, yaml.MappingNode):
        return {}
    lines: dict[str, int] = {}
    for key_node, _value_node in node.value:
        if isinstance(key_node, yaml.ScalarNode):
            lines[str(key_node.value)] = key_node.start_mark.line + 1
    return lines


def parse_claims(
    yaml_text: str | bytes,
    *,
    default_forgejo_version: str = "17.0.4",
    now: datetime | None = None,
    require_future: bool = True,
) -> Claims:
    if isinstance(yaml_text, bytes):
        if len(yaml_text) > MAX_CLAIMS_BYTES:
            raise ClaimsValidationError("Claims YAML is too large")
        try:
            yaml_text = yaml_text.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ClaimsValidationError("Claims YAML must be UTF-8") from exc
    if len(yaml_text.encode("utf-8")) > MAX_CLAIMS_BYTES:
        raise ClaimsValidationError("Claims YAML is too large")
    if not yaml_text.strip():
        raise ClaimsValidationError("Claims YAML is empty")

    try:
        data = yaml.load(yaml_text, Loader=_StrictLoader)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as exc:
        raise ClaimsValidationError(f"Invalid claims YAML: {_yaml_error_message(exc)}") from exc
    if not isinstance(data, dict):
        raise ClaimsValidationError("Claims YAML must be a mapping")

    key_lines = _top_level_key_lines(yaml_text)
    allowed_top = {"expiresAt", "forgejoAPIVersion", "repos", "projects", *_ACTION_SET}
    unknown = sorted(set(data.keys()) - allowed_top)
    if unknown:
        rendered = [
            f"{key} (line {key_lines[key]})" if key in key_lines else key
            for key in unknown
        ]
        raise ClaimsValidationError(f"Unknown claims: {', '.join(rendered)}")

    if "expiresAt" not in data:
        raise ClaimsValidationError("expiresAt is required")
    try:
        expires_at = parse_datetime(data["expiresAt"])
    except ClaimsValidationError as exc:
        if "expiresAt" in key_lines:
            raise ClaimsValidationError(
                f"{exc.message} (line {key_lines['expiresAt']})"
            ) from exc
        raise

    current = now or datetime.now(timezone.utc)
    if require_future and expires_at <= current:
        raise ClaimsValidationError("expiresAt must be in the future")

    if "forgejoAPIVersion" in data:
        version = data["forgejoAPIVersion"]
        if not isinstance(version, str) or not _SEMVER_RE.match(version.strip()):
            raise ClaimsValidationError(
                "forgejoAPIVersion must be a semantic version string, e.g. \"17.0.4\""
            )
        version = version.strip()
    else:
        version = default_forgejo_version

    repos = _validate_resource_list(data["repos"], "repos") if "repos" in data else []
    projects = (
        _validate_resource_list(data["projects"], "projects") if "projects" in data else []
    )

    rights: dict[str, str] = {}
    for key, value in data.items():
        if key in {"expiresAt", "forgejoAPIVersion", "repos", "projects"}:
            continue
        if not isinstance(value, str) or value not in _RIGHT_VALUES:
            where = f" (line {key_lines[key]})" if key in key_lines else ""
            raise ClaimsValidationError(
                f"Claim '{key}' must be one of: r, w, rw, x{where}"
            )
        normalized = normalize_right_value(key, value)
        if normalized is not None:
            rights[key] = normalized

    claims = Claims(
        expires_at=expires_at,
        forgejo_api_version=version,
        rights=rights,
        repos=repos,
        projects=projects,
    )
    claims.raw_yaml = claims.canonical_yaml()
    return claims


def _yaml_error_message(exc: yaml.YAMLError) -> str:
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or str(exc)
    if mark is not None:
        return f"{problem} (line {mark.line + 1}, column {mark.column + 1})"
    return str(problem)


def canonicalize_claims_yaml(yaml_text: str, default_forgejo_version: str = "17.0.4") -> str:
    return parse_claims(
        yaml_text, default_forgejo_version=default_forgejo_version
    ).canonical_yaml()


def expiry_from_now(days: int) -> str:
    return format_datetime(datetime.now(timezone.utc) + timedelta(days=days))

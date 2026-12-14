"""First-party Floppy Agent Skill served over SEP-2640.

The canonical instructions live in ``skills/floppy-history/SKILL.md`` inside
this package. This module is a small adapter over the stable ``Extension`` API
in the released MCP SDK: it advertises ``io.modelcontextprotocol/skills``,
answers ``skills/list`` and ``skills/get`` for one static skill, and leaves the
file itself to the ordinary resource machinery. Replace it with the SDK's own
``mcp.server.skills.Skills`` once a release ships it; the wire shape here
mirrors SEP-2640 so that swap is mechanical.

No directory listing is served: the catalog is one file with a fixed URI, so
``resources/directory/read`` and the ``directoryRead`` setting are omitted.
"""

from __future__ import annotations

import hashlib
import re
from functools import cache
from importlib import resources
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.parse import urlsplit

from mcp.server.extension import Extension, MethodBinding
from mcp.shared.exceptions import MCPError
from mcp_types import (
    CacheableResult,
    PaginatedRequestParams,
    PaginatedResult,
    Request,
    RequestParams,
)
from mcp_types.jsonrpc import INVALID_PARAMS
from mcp_types.version import MODERN_PROTOCOL_VERSIONS
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp.server.context import HandlerResult, ServerRequestContext

EXTENSION_ID = "io.modelcontextprotocol/skills"
SKILL_NAME = "floppy-history"
SKILL_URI = f"skill://{SKILL_NAME}/SKILL.md"
_METHOD_LIST = "skills/list"
_METHOD_GET = "skills/get"
_SKILL_PATH = f"skills/{SKILL_NAME}/SKILL.md"
_MAX_DESCRIPTION = 1024
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class _SkillModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


def _check_digest(value: str) -> str:
    if not _DIGEST_RE.fullmatch(value):
        msg = f"invalid SHA-256 digest {value!r}"
        raise ValueError(msg)
    return value


class SkillResource(_SkillModel):
    """One file in a skill's manifest."""

    uri: str
    digest: Annotated[str, AfterValidator(_check_digest)]
    size: Annotated[int, Field(ge=0)]


class Skill(_SkillModel):
    """One entry returned by ``skills/list`` or ``skills/get``."""

    uri: str
    frontmatter: dict[str, Any]
    resources: list[SkillResource] | Literal["dynamic"]

    @model_validator(mode="after")
    def _check_conformance(self) -> Skill:
        name = skill_name_from_uri(self.uri)
        if self.frontmatter.get("name") != name:
            msg = f"skill {self.uri!r} frontmatter name must be {name!r}"
            raise ValueError(msg)
        description = self.frontmatter.get("description")
        too_long = (
            isinstance(description, str) and len(description) > _MAX_DESCRIPTION
        )
        if not isinstance(description, str) or not description or too_long:
            msg = f"skill {self.uri!r} needs a 1-{_MAX_DESCRIPTION} char description"
            raise ValueError(msg)
        if self.resources == "dynamic":
            return self
        uris = [resource.uri for resource in self.resources]
        if len(uris) != len(set(uris)):
            msg = f"skill {self.uri!r} lists a resource more than once"
            raise ValueError(msg)
        if self.uri not in uris:
            msg = f"skill {self.uri!r} manifest must include its own SKILL.md"
            raise ValueError(msg)
        return self


def skill_name_from_uri(uri: str) -> str:
    """Return the skill name encoded in a ``/SKILL.md`` resource URI."""
    parts = urlsplit(uri)
    if not parts.scheme or parts.query or parts.fragment:
        msg = f"skill URI {uri!r} is not a valid absolute resource URI"
        raise ValueError(msg)
    if not parts.path.endswith("/SKILL.md"):
        msg = f"skill URI {uri!r} must end in /SKILL.md"
        raise ValueError(msg)
    directory = parts.path[: -len("/SKILL.md")].strip("/")
    name = directory.rsplit("/", 1)[-1] if directory else (parts.hostname or "")
    if not name:
        msg = f"skill URI {uri!r} has no skill name"
        raise ValueError(msg)
    return name


class ListSkillsParams(PaginatedRequestParams):
    """Parameters for ``skills/list``."""


class ListSkillsResult(PaginatedResult, CacheableResult):
    """Result of ``skills/list``."""

    skills: list[Skill]


class GetSkillParams(RequestParams):
    """Parameters for ``skills/get``."""

    uri: str


class GetSkillResult(CacheableResult):
    """Result of ``skills/get``."""

    skill: Skill


class ListSkillsRequest(Request[ListSkillsParams | None, Literal["skills/list"]]):
    """A ``skills/list`` request, for clients and tests."""

    method: Literal["skills/list"] = "skills/list"
    params: ListSkillsParams | None = None


class GetSkillRequest(Request[GetSkillParams, Literal["skills/get"]]):
    """A ``skills/get`` request, for clients and tests."""

    method: Literal["skills/get"] = "skills/get"
    params: GetSkillParams


def _parse_frontmatter(text: str) -> dict[str, Any]:
    """Parse the simple ``key: value`` frontmatter Floppy's skill ships.

    Descriptions are single-line and free of colons, so a full YAML parser is
    unnecessary weight for one controlled file. Unknown or malformed lines fail
    loudly rather than silently dropping instructions.
    """
    if not text.startswith("---\n"):
        msg = "SKILL.md must start with YAML frontmatter"
        raise ValueError(msg)
    header, separator, _body = text[len("---\n") :].partition("\n---\n")
    if not separator:
        msg = "SKILL.md frontmatter must close with ---"
        raise ValueError(msg)
    fields: dict[str, str] = {}
    for line in header.splitlines():
        if not line.strip():
            continue
        key, colon, value = line.partition(":")
        if not colon or not key.strip():
            msg = f"invalid frontmatter line {line!r}"
            raise ValueError(msg)
        fields[key.strip()] = value.strip()
    return fields


@cache
def _skill() -> tuple[bytes, str, dict[str, Any], Skill]:
    """Load the packaged SKILL.md and derive its manifest from the same bytes."""
    raw = resources.files("floppy_mcp").joinpath(_SKILL_PATH).read_bytes()
    text = raw.decode("utf-8")
    frontmatter = _parse_frontmatter(text)
    entry = Skill(
        uri=SKILL_URI,
        frontmatter=frontmatter,
        resources=[
            SkillResource(
                uri=SKILL_URI,
                digest=f"sha256:{hashlib.sha256(raw).hexdigest()}",
                size=len(raw),
            )
        ],
    )
    return raw, text, frontmatter, entry


def skill_text() -> str:
    """Return the canonical SKILL.md text served as an MCP resource."""
    return _skill()[1]


def skill_entry() -> Skill:
    """Return the advertised entry whose manifest matches :func:`skill_text`."""
    return _skill()[3]


def _finalize(result: CacheableResult, protocol_version: str | None) -> HandlerResult:
    """Drop caching fields a pre-2026-07-28 connection does not declare."""
    if protocol_version in MODERN_PROTOCOL_VERSIONS:
        return result
    dumped = result.model_dump(by_alias=True, mode="json", exclude_none=True)
    dumped.pop("ttlMs", None)
    dumped.pop("cacheScope", None)
    return dumped


class Skills(Extension):
    """SEP-2640 adapter serving Floppy's one first-party skill."""

    identifier = EXTENSION_ID

    def methods(self) -> Sequence[MethodBinding]:
        """Bind ``skills/list`` and ``skills/get``."""
        return (
            MethodBinding(_METHOD_LIST, ListSkillsParams, self._list),
            MethodBinding(_METHOD_GET, GetSkillParams, self._get),
        )

    async def _list(
        self,
        ctx: ServerRequestContext[Any, Any],
        _params: ListSkillsParams,
    ) -> HandlerResult:
        return _finalize(ListSkillsResult(skills=[skill_entry()]), ctx.protocol_version)

    async def _get(
        self,
        ctx: ServerRequestContext[Any, Any],
        params: GetSkillParams,
    ) -> HandlerResult:
        if params.uri != SKILL_URI:
            raise MCPError(code=INVALID_PARAMS, message=f"unknown skill: {params.uri}")
        return _finalize(GetSkillResult(skill=skill_entry()), ctx.protocol_version)

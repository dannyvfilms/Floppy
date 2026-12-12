"""The first-party Agent Skill: canonical bytes, manifest and tool references."""

import hashlib
from pathlib import Path

from floppy_mcp import skill
from floppy_mcp.server import mcp

REPO_SKILL = (
    Path(__file__).resolve().parents[1]
    / "floppy_mcp"
    / "skills"
    / "floppy-history"
    / "SKILL.md"
)
REFERENCED_TOOLS = {
    "resolve_game",
    "get_media_state",
    "track_media",
    "search_media",
    "run_import",
}


def test_manifest_matches_served_bytes():
    raw = skill.skill_text().encode("utf-8")
    entry = skill.skill_entry()

    assert entry.uri == "skill://floppy-history/SKILL.md"
    assert entry.frontmatter["name"] == "floppy-history"
    [resource] = entry.resources
    assert resource.uri == entry.uri
    assert resource.size == len(raw)
    assert resource.digest == f"sha256:{hashlib.sha256(raw).hexdigest()}"


def test_packaged_bytes_match_source_tree():
    assert skill.skill_text().encode("utf-8") == REPO_SKILL.read_bytes()


async def test_referenced_tools_exist():
    tool_names = {tool.name for tool in await mcp.list_tools()}
    assert tool_names >= REFERENCED_TOOLS

    text = skill.skill_text()
    for name in REFERENCED_TOOLS:
        assert f"`{name}`" in text

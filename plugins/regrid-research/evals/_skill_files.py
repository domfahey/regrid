"""Shared stdlib-only traversal and symlink guards for property-research skill sources."""

from __future__ import annotations

from pathlib import Path, PureWindowsPath

SKILL_HELPERS: tuple[str, ...] = ("workflow.py", "map.py", "fields.py", "freshness.py")
FIELD_CATALOG_FILES: frozenset[str] = frozenset(
    {
        "fields.json",
        "zoning_fields.json",
        "building_fields.json",
        "address_fields.json",
        "enhanced_ownership_fields.json",
    }
)


def is_excluded_part(part: str) -> bool:
    """Return True for dotfiles and credential/secret path segments."""
    return part.startswith(".") or part.lower().startswith(("credentials", "secrets"))


def check_no_symlinks_under(
    root: Path,
    relative: str | Path,
    *,
    message_prefix: str = "Symlink not allowed",
) -> Path:
    """Validate root and each component of relative without inspecting root.parents."""
    rel_path = Path(relative)
    win_path = PureWindowsPath(str(relative))
    rel_str = rel_path.as_posix()
    if (
        rel_path.is_absolute()
        or rel_path.anchor
        or win_path.is_absolute()
        or win_path.anchor
        or ".." in rel_path.parts
        or ".." in win_path.parts
    ):
        raise ValueError(f"Path must be relative to root: {rel_str}")
    if root.is_symlink():
        raise ValueError(f"{message_prefix}: {rel_str}" if rel_path.parts else message_prefix)
    current = root
    for component in rel_path.parts:
        current = current / component
        if current.is_symlink():
            raise ValueError(f"{message_prefix}: {rel_str}")
    return current


def iter_skill_reference_files(
    skill_root: Path,
    *,
    error_message: str = "Skill source symlinks are not permitted",
) -> list[Path]:
    """Return sorted .md/.json reference files under skill_root/references, rejecting symlinks."""
    if skill_root.is_symlink():
        raise ValueError(error_message)
    references = skill_root / "references"
    if references.is_symlink():
        raise ValueError(f"{error_message}: references")
    if not references.exists():
        return []
    files: list[Path] = []
    for path in sorted(references.rglob("*")):
        if path.is_symlink():
            relative = path.relative_to(references).as_posix()
            raise ValueError(f"{error_message}: {relative}")
        if not path.is_file() or path.suffix not in {".md", ".json"}:
            continue
        if any(is_excluded_part(part) for part in path.relative_to(references).parts):
            continue
        files.append(path)
    return files

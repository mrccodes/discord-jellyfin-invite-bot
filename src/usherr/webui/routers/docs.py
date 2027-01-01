"""In-app documentation index and content endpoints."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import require_auth

router = APIRouter(tags=["docs"])

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"
_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_TITLE_RE = re.compile(r"^#\s+(.+?)\s*$")

_SECTION_BY_SLUG: dict[str, str] = {
    "index": "Overview",
    "getting-started": "Getting Started",
    "setup-walkthrough": "Getting Started",
    "upgrade": "Getting Started",
    "commands": "Reference",
    "lifecycle": "Reference",
    "roles-and-channels": "Reference",
    "webhooks": "Reference",
    "authentication": "Guides",
    "security": "Guides",
    "troubleshooting": "Guides",
}


def _docs_dir(request: Request) -> Path:
    runtime = request.app.state.runtime
    override = getattr(runtime, "docs_dir", None)
    if override is not None:
        return Path(override)
    return DOCS_DIR


def _parse_doc(path: Path, text: str) -> tuple[str, str]:
    title = ""
    section = ""
    body = text
    match = _FRONTMATTER_RE.match(text)
    if match is not None:
        frontmatter = match.group(1)
        for line in frontmatter.splitlines():
            key, _, value = line.partition(":")
            if key.strip().lower() == "section":
                section = value.strip().strip('"').strip("'")
        body = text[match.end() :]
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        title_match = _TITLE_RE.match(stripped)
        if title_match:
            title = title_match.group(1).strip()
        break
    if not title:
        title = path.stem.replace("-", " ").replace("_", " ").title()
    if not section:
        section = _SECTION_BY_SLUG.get(path.stem, "Documentation")
    return title, section


def _title_for(path: Path, text: str) -> str:
    return _parse_doc(path, text)[0]


@router.get("/docs")
async def list_docs(
    request: Request,
    _sid: str = Depends(require_auth),
) -> list[dict[str, Any]]:
    docs_dir = _docs_dir(request)
    if not docs_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for path in sorted(docs_dir.glob("*.md")):
        if path.name.startswith("."):
            continue
        try:
            text = path.read_text("utf-8")
        except OSError:
            continue
        title, section = _parse_doc(path, text)
        entries.append({"slug": path.stem, "title": title, "section": section})
    entries.sort(key=lambda entry: (entry["slug"] != "index", entry["title"].lower()))
    return entries


@router.get("/docs/{slug}")
async def get_doc(
    slug: str,
    request: Request,
    _sid: str = Depends(require_auth),
) -> dict[str, Any]:
    candidate = slug[:-3] if slug.endswith(".md") else slug
    if not candidate or not _SLUG_RE.match(candidate):
        raise HTTPException(status_code=404, detail="document not found")
    docs_dir = _docs_dir(request).resolve()
    path = (docs_dir / f"{candidate}.md").resolve()
    try:
        path.relative_to(docs_dir)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="document not found") from exc
    if path.parent != docs_dir or not path.is_file():
        raise HTTPException(status_code=404, detail="document not found")
    try:
        markdown = path.read_text("utf-8")
    except OSError as exc:
        raise HTTPException(status_code=404, detail="document not found") from exc
    title = _title_for(path, markdown)
    return {"title": title, "markdown": markdown}

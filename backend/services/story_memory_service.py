"""Obsidian-compatible pure Markdown + YAML Frontmatter Long-Term Career Memory Service.

Every story, post-interview debrief, or capability proof is stored as a standard `.md`
file inside either:
1. A user-bound Obsidian Vault folder (e.g. `D:/Obsidian/MyVault/Career/Stories`), or
2. The default cross-direction BossFlow memory directory (`<BossFlowData>/memories`).

AI extraction (via `bossflow-local` small model or configured extraction LLM) writes
structured STAR & capability metadata strictly into YAML Frontmatter, leaving the user's
freeform Markdown body and `[[wikilinks]]` 100% untouched.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException

from backend.storage.paths import PROJECTS_DIR


MEMORY_SETTINGS_FILENAME = ".memory-settings.json"
MIGRATED_MARKER_FILENAME = ".bossflow-legacy-migrated.json"
ALLOWED_KINDS = {"project_story", "interview_debrief", "capability_proof", "free_note"}
WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
INLINE_TAG_RE = re.compile(r"(?:^|\s)#([A-Za-z0-9_\u4e00-\u9fff/-]{2,32})")


def _settings_file() -> Path:
    root = PROJECTS_DIR.resolve().parent
    root.mkdir(parents=True, exist_ok=True)
    return root / MEMORY_SETTINGS_FILENAME


def _default_memory_dir() -> Path:
    root = PROJECTS_DIR.resolve().parent / "memories"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _detect_obsidian_vault(folder: Path) -> tuple[bool, str, Path | None]:
    """Walk up parents to check if `folder` resides inside an Obsidian Vault (`.obsidian/`)."""
    try:
        resolved = folder.resolve()
    except OSError:
        return False, "", None
    for candidate in (resolved, *resolved.parents):
        if (candidate / ".obsidian").is_dir():
            return True, candidate.name, candidate
    return False, "", None


def _build_obsidian_uri(file_path: Path) -> str:
    try:
        resolved = file_path.resolve()
    except OSError:
        resolved = file_path
    is_vault, vault_name, vault_root = _detect_obsidian_vault(resolved.parent)
    if is_vault and vault_root is not None:
        try:
            rel = resolved.relative_to(vault_root).as_posix()
            if rel.lower().endswith(".md"):
                rel = rel[:-3]
            return f"obsidian://open?vault={quote(vault_name)}&file={quote(rel)}"
        except ValueError:
            pass
    return f"obsidian://open?path={quote(str(resolved))}"


def load_memory_settings() -> dict[str, Any]:
    path = _settings_file()
    vault_dir_raw = ""
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            vault_dir_raw = str(data.get("vaultDir") or "").strip()
        except (OSError, json.JSONDecodeError):
            vault_dir_raw = ""

    default_dir = _default_memory_dir()
    active_dir = default_dir
    using_custom = False
    if vault_dir_raw:
        candidate = Path(vault_dir_raw).expanduser()
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            if candidate.is_dir():
                active_dir = candidate.resolve()
                using_custom = True
        except OSError:
            active_dir = default_dir
            using_custom = False

    is_vault, vault_name, vault_root = _detect_obsidian_vault(active_dir)
    return {
        "ok": True,
        "vaultDir": str(active_dir) if using_custom else "",
        "activeDir": str(active_dir),
        "defaultDir": str(default_dir),
        "usingCustomDir": using_custom,
        "isObsidianVault": is_vault,
        "obsidianVaultName": vault_name,
        "obsidianVaultRoot": str(vault_root) if vault_root else "",
    }


def save_memory_settings(vault_dir: str) -> dict[str, Any]:
    cleaned = str(vault_dir or "").strip().strip('"').strip("'")
    if cleaned:
        candidate = Path(cleaned).expanduser()
        if candidate.exists() and not candidate.is_dir():
            raise HTTPException(status_code=400, detail="指定路径不是有效的文件夹")
        try:
            candidate.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"无法访问或创建目录: {exc}") from exc
        cleaned = str(candidate.resolve())

    _settings_file().write_text(
        json.dumps(
            {
                "vaultDir": cleaned,
                "updatedAt": dt.datetime.now().isoformat(),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return list_memory_notes()


def _yaml_escape(value: str) -> str:
    text = str(value or "").replace("\r\n", " ").replace("\n", " ").strip()
    if not text:
        return '""'
    if any(ch in text for ch in (":", "#", "[", "]", "{", "}", ",", '"', "'", "|", ">", "&", "*")) or text != text.strip():
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return text


def _yaml_unquote(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1]
    return s


def _parse_yaml_list(raw: str) -> list[str]:
    s = raw.strip()
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        parts = [ _yaml_unquote(p) for p in inner.split(",") ]
        return [p.strip() for p in parts if p.strip()]
    val = _yaml_unquote(s).strip()
    return [val] if val else []


def parse_markdown_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse lightweight Obsidian YAML frontmatter without mutating body text."""
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        return {}, normalized
    end_idx = normalized.find("\n---\n", 4)
    if end_idx < 0:
        if normalized.endswith("\n---"):
            end_idx = len(normalized) - 4
            body = ""
        else:
            return {}, normalized
    else:
        body = normalized[end_idx + 5 :]

    header_lines = normalized[4:end_idx].splitlines()
    meta: dict[str, Any] = {}
    current_list_key: str | None = None
    for line in header_lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if current_list_key and re.match(r"^\s*-\s+", line):
            item_val = _yaml_unquote(re.sub(r"^\s*-\s+", "", line))
            if item_val:
                meta.setdefault(current_list_key, []).append(item_val)
            continue
        current_list_key = None
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        key = key.strip()
        raw_val = raw_val.strip()
        if not key:
            continue
        if key in {"tags", "capabilities", "aliases"}:
            if not raw_val:
                meta[key] = []
                current_list_key = key
            else:
                meta[key] = _parse_yaml_list(raw_val)
        else:
            meta[key] = _yaml_unquote(raw_val)
    return meta, body


def serialize_markdown_with_frontmatter(meta: dict[str, Any], body: str) -> str:
    """Serialize Obsidian-friendly YAML frontmatter + untouched Markdown body."""
    ordered_scalars = [
        ("id", meta.get("id") or ""),
        ("title", meta.get("title") or ""),
        ("kind", meta.get("kind") or "project_story"),
        ("company", meta.get("company") or ""),
        ("role", meta.get("role") or ""),
        ("created", meta.get("created") or ""),
        ("updated", meta.get("updated") or dt.datetime.now().strftime("%Y-%m-%d %H:%M")),
    ]
    lines = ["---"]
    for k, v in ordered_scalars:
        if v or k in {"id", "title", "kind", "updated"}:
            lines.append(f"{k}: {_yaml_escape(str(v))}")

    for list_key in ("tags", "capabilities"):
        vals = [str(x).strip() for x in (meta.get(list_key) or []) if str(x).strip()]
        deduped = list(dict.fromkeys(vals))
        inner = ", ".join(_yaml_escape(x) for x in deduped)
        lines.append(f"{list_key}: [{inner}]")

    ai_fields = [
        ("ai_summary", meta.get("ai_summary") or ""),
        ("star_situation", meta.get("star_situation") or ""),
        ("star_task", meta.get("star_task") or ""),
        ("star_action", meta.get("star_action") or ""),
        ("star_result", meta.get("star_result") or ""),
    ]
    for k, v in ai_fields:
        if str(v).strip():
            lines.append(f"{k}: {_yaml_escape(str(v))}")

    # Preserve any custom Obsidian frontmatter keys the user added manually!
    known_keys = {k for k, _ in ordered_scalars} | {"tags", "capabilities"} | {k for k, _ in ai_fields}
    for extra_k, extra_v in meta.items():
        if extra_k in known_keys:
            continue
        if isinstance(extra_v, list):
            inner = ", ".join(_yaml_escape(str(x)) for x in extra_v if str(x).strip())
            lines.append(f"{extra_k}: [{inner}]")
        else:
            lines.append(f"{extra_k}: {_yaml_escape(str(extra_v))}")

    lines.append("---")
    clean_body = str(body or "").replace("\r\n", "\n").replace("\r", "\n")
    if clean_body and not clean_body.endswith("\n"):
        clean_body += "\n"
    return "\n".join(lines) + "\n" + clean_body


def _safe_filename_slug(title: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(title or "").strip())
    cleaned = re.sub(r"\s+", "-", cleaned).strip("-. ")
    return (cleaned[:48] or "未命名记忆").strip("-. ")


def _derive_title(meta: dict[str, Any], body: str, fallback_stem: str) -> str:
    if str(meta.get("title") or "").strip():
        return str(meta["title"]).strip()
    for line in body.splitlines():
        s = line.strip()
        if not s:
            continue
        heading = re.match(r"^#{1,3}\s+(.+)$", s)
        if heading:
            return heading.group(1).strip()[:60]
        plain = re.sub(r"^[-*+>\d.)\s]+", "", s).strip()
        if plain:
            return plain[:36] + ("…" if len(plain) > 36 else "")
    stem_clean = re.sub(r"^\d{4}-\d{2}-\d{2}[-_\s]*", "", fallback_stem).strip()
    return stem_clean or fallback_stem or "未命名案例"


def _stable_note_id(rel_posix: str, meta: dict[str, Any]) -> str:
    existing = str(meta.get("id") or "").strip()
    if existing:
        return existing
    return "mem-" + hashlib.sha1(rel_posix.encode("utf-8")).hexdigest()[:10]


def _iter_markdown_files(base_dir: Path) -> list[Path]:
    files: list[Path] = []
    if not base_dir.is_dir():
        return files
    for p in base_dir.rglob("*.md"):
        try:
            rel = p.relative_to(base_dir)
        except ValueError:
            continue
        if len(rel.parts) > 3:
            continue
        if any(part.startswith(".") for part in rel.parts):
            continue
        if p.is_file():
            files.append(p)
    return files


def _note_dict_from_file(path: Path, base_dir: Path) -> dict[str, Any]:
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    meta, body = parse_markdown_frontmatter(raw_text)
    rel_posix = path.relative_to(base_dir).as_posix()
    note_id = _stable_note_id(rel_posix, meta)
    title = _derive_title(meta, body, path.stem)
    kind = str(meta.get("kind") or "project_story").strip()
    if kind not in ALLOWED_KINDS:
        kind = "free_note"

    inline_tags = INLINE_TAG_RE.findall(body)
    wikilinks = [w.strip() for w in WIKILINK_RE.findall(body) if w.strip()]
    tags = list(dict.fromkeys([*(meta.get("tags") or []), *inline_tags]))
    capabilities = list(dict.fromkeys([str(c).strip() for c in (meta.get("capabilities") or []) if str(c).strip()]))

    stat = path.stat()
    mtime_str = dt.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
    updated = str(meta.get("updated") or mtime_str)
    created = str(meta.get("created") or mtime_str)

    preview_text = re.sub(r"^#{1,6}\s+.*$", "", body, flags=re.MULTILINE).strip()
    preview_text = re.sub(r"\s+", " ", preview_text)[:160]

    return {
        "id": note_id,
        "relPath": rel_posix,
        "filePath": str(path),
        "fileName": path.name,
        "obsidianUri": _build_obsidian_uri(path),
        "title": title,
        "kind": kind,
        "company": str(meta.get("company") or ""),
        "role": str(meta.get("role") or ""),
        "tags": tags,
        "capabilities": capabilities,
        "wikilinks": list(dict.fromkeys(wikilinks))[:16],
        "aiSummary": str(meta.get("ai_summary") or ""),
        "star": {
            "situation": str(meta.get("star_situation") or ""),
            "task": str(meta.get("star_task") or ""),
            "action": str(meta.get("star_action") or ""),
            "result": str(meta.get("star_result") or ""),
        },
        "hasAiIndex": bool(
            meta.get("ai_summary")
            or meta.get("star_situation")
            or meta.get("star_action")
            or capabilities
        ),
        "body": body,
        "preview": preview_text,
        "createdAt": created,
        "updatedAt": updated,
        "mtime": stat.st_mtime,
    }


def _compose_legacy_story_body(entry: dict[str, Any]) -> str:
    parts: list[str] = []
    if str(entry.get("theme") or "").strip():
        parts.append(f"> 主题 / 问题：{str(entry['theme']).strip()}")
    if str(entry.get("rawNote") or "").strip():
        parts.append(str(entry["rawNote"]).strip())
    for label, field in (
        ("场景 (S)", "situation"),
        ("任务 (T)", "task"),
        ("行动 (A)", "action"),
        ("结果 (R)", "result"),
        ("复盘反思", "reflection"),
    ):
        val = str(entry.get(field) or "").strip()
        if val:
            parts.append(f"### {label}\n{val}")
    return "\n\n".join(parts)


def _heal_empty_migrated_notes(base_dir: Path) -> None:
    """Backfill body text if an earlier legacy draft migration created an empty-body .md file."""
    existing_files = _iter_markdown_files(base_dir)
    empty_by_title: dict[str, Path] = {}
    for p in existing_files:
        raw_text = p.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_markdown_frontmatter(raw_text)
        if not body.strip() and str(meta.get("title") or "").strip():
            empty_by_title[str(meta["title"]).strip()] = p
    if not empty_by_title:
        return
    try:
        from backend.services.interview_service import read_story_bank, read_story_drafts

        candidates = [*(read_story_bank().get("stories") or []), *(read_story_drafts().get("drafts") or [])]
        for entry in candidates:
            t = str(entry.get("title") or "").strip()
            if t in empty_by_title:
                recovered_body = _compose_legacy_story_body(entry)
                if recovered_body:
                    target = empty_by_title[t]
                    meta, _ = parse_markdown_frontmatter(target.read_text(encoding="utf-8", errors="replace"))
                    target.write_text(
                        serialize_markdown_with_frontmatter(meta, f"# {t}\n\n{recovered_body}\n"),
                        encoding="utf-8",
                    )
    except Exception:
        pass


def _seed_legacy_stories_if_empty(base_dir: Path) -> None:
    """One-time non-destructive import of existing legacy story-bank/drafts when memory dir is empty."""
    marker = base_dir / MIGRATED_MARKER_FILENAME
    if marker.exists() or _iter_markdown_files(base_dir):
        _heal_empty_migrated_notes(base_dir)
        return
    imported = 0
    try:
        from backend.services.interview_service import read_story_bank, read_story_drafts

        bank = read_story_bank()
        for story in bank.get("stories") or []:
            title = str(story.get("title") or "").strip()
            body = _compose_legacy_story_body(story)
            if not title and not body:
                continue
            create_memory_note({
                "title": title or "历史面试案例",
                "body": body,
                "kind": "project_story",
                "tags": story.get("tags") or [],
            }, _skip_seed=True)
            imported += 1

        drafts = read_story_drafts()
        for draft in drafts.get("drafts") or []:
            if draft.get("status") in {"promoted", "dismissed"}:
                continue
            title = str(draft.get("title") or "").strip()
            body = _compose_legacy_story_body(draft)
            if not title and not body:
                continue
            create_memory_note({
                "title": title or "待整理经历随手记",
                "body": body,
                "kind": "project_story" if any(draft.get(k) for k in ("situation", "action", "result")) else "free_note",
                "tags": draft.get("tags") or [],
            }, _skip_seed=True)
            imported += 1
    except Exception:
        pass
    try:
        marker.write_text(json.dumps({"migratedAt": dt.datetime.now().isoformat(), "imported": imported}), encoding="utf-8")
    except OSError:
        pass


def list_memory_notes() -> dict[str, Any]:
    settings = load_memory_settings()
    base_dir = Path(settings["activeDir"])
    _seed_legacy_stories_if_empty(base_dir)
    notes = [_note_dict_from_file(p, base_dir) for p in _iter_markdown_files(base_dir)]
    notes.sort(key=lambda n: n["mtime"], reverse=True)
    for n in notes:
        n.pop("mtime", None)
    return {
        **settings,
        "notes": notes,
        "count": len(notes),
    }


def _find_note_file(base_dir: Path, note_id_or_rel: str) -> Path:
    target = str(note_id_or_rel or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="Missing memory note identifier")
    for p in _iter_markdown_files(base_dir):
        rel = p.relative_to(base_dir).as_posix()
        if rel == target:
            return p
        raw_text = p.read_text(encoding="utf-8", errors="replace")
        meta, _ = parse_markdown_frontmatter(raw_text)
        if _stable_note_id(rel, meta) == target:
            return p
    raise HTTPException(status_code=404, detail=f"Memory note not found: {target}")


def create_memory_note(payload: dict[str, Any], *, _skip_seed: bool = False) -> dict[str, Any]:
    settings = load_memory_settings()
    base_dir = Path(settings["activeDir"])
    if not _skip_seed:
        _seed_legacy_stories_if_empty(base_dir)

    body = str(payload.get("body") or "").replace("\r\n", "\n").strip()
    raw_title = str(payload.get("title") or "").strip()
    if not body and not raw_title:
        raise HTTPException(status_code=400, detail="笔记内容或标题不能为空")

    kind = str(payload.get("kind") or "project_story").strip()
    if kind not in ALLOWED_KINDS:
        kind = "free_note"

    capabilities = [str(c).strip() for c in (payload.get("capabilities") or []) if str(c).strip()]
    tags = [str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()]
    company = str(payload.get("company") or "").strip()
    role = str(payload.get("role") or "").strip()
    now_dt = dt.datetime.now()
    now_str = now_dt.strftime("%Y-%m-%d %H:%M")

    # If syncing a capability proof and an existing capability_proof note shares this canonicalKey, append cleanly
    if kind == "capability_proof" and capabilities:
        primary_cap = capabilities[0]
        for existing_path in _iter_markdown_files(base_dir):
            existing_note = _note_dict_from_file(existing_path, base_dir)
            if existing_note["kind"] == "capability_proof" and primary_cap in existing_note["capabilities"]:
                if body and body not in existing_note["body"]:
                    raw_existing = existing_path.read_text(encoding="utf-8", errors="replace")
                    meta_existing, body_existing = parse_markdown_frontmatter(raw_existing)
                    meta_existing["updated"] = now_str
                    meta_existing["tags"] = list(dict.fromkeys([*(meta_existing.get("tags") or []), *tags]))
                    meta_existing["capabilities"] = list(dict.fromkeys([*(meta_existing.get("capabilities") or []), *capabilities]))
                    next_body = body_existing.rstrip() + f"\n\n- **{now_str}**（{company or '能力确认'}）：{body}\n"
                    existing_path.write_text(serialize_markdown_with_frontmatter(meta_existing, next_body), encoding="utf-8")
                updated_note = _note_dict_from_file(existing_path, base_dir)
                updated_note.pop("mtime", None)
                return {"ok": True, "note": updated_note, "memory": list_memory_notes()}

    title = raw_title or _derive_title({}, body, "随手记")
    date_prefix = now_dt.strftime("%Y-%m-%d")
    slug = _safe_filename_slug(title)
    candidate_name = f"{date_prefix}-{slug}.md"
    target_path = base_dir / candidate_name
    counter = 2
    while target_path.exists():
        target_path = base_dir / f"{date_prefix}-{slug}-{counter}.md"
        counter += 1

    note_id = "mem-" + hashlib.sha1(f"{now_dt.isoformat()}|{title}".encode("utf-8")).hexdigest()[:10]
    if body and not body.lstrip().startswith("#"):
        formatted_body = f"# {title}\n\n{body}\n"
    else:
        formatted_body = body + "\n"

    meta = {
        "id": note_id,
        "title": title,
        "kind": kind,
        "company": company,
        "role": role,
        "tags": tags,
        "capabilities": capabilities,
        "created": now_str,
        "updated": now_str,
    }
    target_path.write_text(serialize_markdown_with_frontmatter(meta, formatted_body), encoding="utf-8")

    if payload.get("autoExtract"):
        try:
            return extract_memory_index(note_id)
        except Exception:
            pass

    created_note = _note_dict_from_file(target_path, base_dir)
    created_note.pop("mtime", None)
    return {"ok": True, "note": created_note, "memory": list_memory_notes()}


def update_memory_note(note_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    settings = load_memory_settings()
    base_dir = Path(settings["activeDir"])
    path = _find_note_file(base_dir, note_id)
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    meta, existing_body = parse_markdown_frontmatter(raw_text)
    rel_posix = path.relative_to(base_dir).as_posix()

    meta["id"] = _stable_note_id(rel_posix, meta)
    if "title" in payload and str(payload["title"]).strip():
        meta["title"] = str(payload["title"]).strip()
    elif not meta.get("title"):
        meta["title"] = _derive_title(meta, existing_body, path.stem)

    if "kind" in payload and str(payload["kind"]) in ALLOWED_KINDS:
        meta["kind"] = str(payload["kind"])
    if "company" in payload:
        meta["company"] = str(payload.get("company") or "").strip()
    if "role" in payload:
        meta["role"] = str(payload.get("role") or "").strip()
    if "tags" in payload and isinstance(payload["tags"], list):
        meta["tags"] = [str(t).strip() for t in payload["tags"] if str(t).strip()]
    if "capabilities" in payload and isinstance(payload["capabilities"], list):
        meta["capabilities"] = [str(c).strip() for c in payload["capabilities"] if str(c).strip()]

    next_body = str(payload["body"]) if "body" in payload and payload["body"] is not None else existing_body
    meta["updated"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    path.write_text(serialize_markdown_with_frontmatter(meta, next_body), encoding="utf-8")

    updated = _note_dict_from_file(path, base_dir)
    updated.pop("mtime", None)
    return {"ok": True, "note": updated, "memory": list_memory_notes()}


def delete_memory_note(note_id: str) -> dict[str, Any]:
    settings = load_memory_settings()
    base_dir = Path(settings["activeDir"])
    path = _find_note_file(base_dir, note_id)
    resolved_base = base_dir.resolve()
    resolved_path = path.resolve()
    if resolved_base not in resolved_path.parents:
        raise HTTPException(status_code=403, detail="Refusing to delete file outside memory directory")
    resolved_path.unlink(missing_ok=True)
    return {"ok": True, "deletedId": note_id, "memory": list_memory_notes()}


def extract_memory_index(note_id: str) -> dict[str, Any]:
    """Use extraction LLM / local small model to populate frontmatter STAR & capability tags without touching body."""
    from backend.services.evidence_service import read_capability_catalog
    from backend.services.llm_evaluation_service import _call_llm

    settings = load_memory_settings()
    base_dir = Path(settings["activeDir"])
    path = _find_note_file(base_dir, note_id)
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    meta, body = parse_markdown_frontmatter(raw_text)
    rel_posix = path.relative_to(base_dir).as_posix()

    if not body.strip():
        raise HTTPException(status_code=400, detail="笔记正文为空，无法提炼索引")

    catalog = read_capability_catalog(context=body[:2000])[:35]
    system = """你是 BossFlow 的职业经历与面试记忆索引提炼器。
请阅读用户的自由笔记或面后复盘，只提取真实存在的事实，输出紧凑合法 JSON（不要输出解释或 Markdown 代码围栏）。
规则：
1. 绝不编造原文没有的数字、结果或经历；如果原文未提及某项 STAR 要素（如结果），对应字段填 ""。
2. capabilities 填写 1-6 个原子能力 canonicalKey（英文短横线键，若与下方已有能力目录语义相同必须复用其 canonicalKey）。
3. tags 填写 2-5 个简短中文主题标签（如“RAG优化”“面后复盘”“跨团队协同”）。
4. aiSummary 用一句话（<=60字）概括这篇记忆的核心亮点或复盘结论，供后续 Agent 检索。
只输出 JSON：
{"suggestedTitle":"","aiSummary":"","tags":[""],"capabilities":[""],"situation":"","task":"","action":"","result":""}"""
    user = (
        f"已有能力目录（语义相同时复用 canonicalKey）：\n"
        f"{json.dumps(catalog, ensure_ascii=False, separators=(',', ':'))}\n\n"
        f"笔记正文：\n{body[:5000]}"
    )

    raw_resp = _call_llm(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=1200,
        temperature=0.1,
        purpose="extraction",
    )
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(raw_resp or "").strip(), flags=re.IGNORECASE).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        cleaned = cleaned[start : end + 1]
    try:
        extracted = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=502, detail=f"AI 索引提炼返回格式无效: {cleaned[:180]}") from exc

    meta["id"] = _stable_note_id(rel_posix, meta)
    current_title = str(meta.get("title") or "").strip()
    if (not current_title or current_title in {"随手记", "未命名案例"} or current_title.endswith("…")) and extracted.get("suggestedTitle"):
        meta["title"] = str(extracted["suggestedTitle"]).strip()[:60]
    elif not current_title:
        meta["title"] = _derive_title(meta, body, path.stem)

    meta["ai_summary"] = str(extracted.get("aiSummary") or "").strip()[:120]
    meta["star_situation"] = str(extracted.get("situation") or "").strip()
    meta["star_task"] = str(extracted.get("task") or "").strip()
    meta["star_action"] = str(extracted.get("action") or "").strip()
    meta["star_result"] = str(extracted.get("result") or "").strip()
    meta["tags"] = list(dict.fromkeys([
        *(meta.get("tags") or []),
        *[str(t).strip() for t in (extracted.get("tags") or []) if str(t).strip()],
    ]))[:10]
    meta["capabilities"] = list(dict.fromkeys([
        *(meta.get("capabilities") or []),
        *[str(c).strip().lower() for c in (extracted.get("capabilities") or []) if str(c).strip()],
    ]))[:10]
    meta["updated"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M")

    # Write ONLY updated frontmatter; keep user's Markdown `body` 100% untouched!
    path.write_text(serialize_markdown_with_frontmatter(meta, body), encoding="utf-8")
    updated = _note_dict_from_file(path, base_dir)
    updated.pop("mtime", None)
    return {"ok": True, "note": updated, "memory": list_memory_notes()}


def compile_memories_for_context(limit_chars: int = 12000) -> str:
    """Compile Markdown memory notes into a clean context block for Interview Prep & Agents."""
    try:
        data = list_memory_notes()
    except Exception:
        return ""
    blocks: list[str] = []
    total = 0
    for note in data.get("notes") or []:
        header = f"## [{note['id']}] {note['title']} ({note['kind']})"
        meta_bits = []
        if note.get("capabilities"):
            meta_bits.append(f"关联能力: {', '.join(note['capabilities'])}")
        if note.get("tags"):
            meta_bits.append(f"标签: {', '.join(note['tags'])}")
        if note.get("aiSummary"):
            meta_bits.append(f"摘要: {note['aiSummary']}")
        meta_line = " | ".join(meta_bits)
        body_snippet = str(note.get("body") or "").strip()[:2000]
        entry = f"{header}\n{meta_line}\n{body_snippet}\n" if meta_line else f"{header}\n{body_snippet}\n"
        if total + len(entry) > limit_chars:
            break
        blocks.append(entry)
        total += len(entry)
    return "\n---\n".join(blocks)

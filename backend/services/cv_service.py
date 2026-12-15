from pathlib import Path
import re
import shutil
from typing import Any

from fastapi import HTTPException

from backend.storage.paths import RESOURCE_DIR
from backend.services.workspace_service import workspace_path

CV_PATH = workspace_path("cv.md")
CV_EXAMPLE_PATH = RESOURCE_DIR / "cv.example.md"


def _resolve_cv_file(cv_path_obj: Any = None) -> Path:
    target = CV_PATH if cv_path_obj is None else cv_path_obj
    return Path(os.fspath(target)) if hasattr(target, "__fspath__") else Path(str(target))


import os


def find_sibling_cv(cv_path_obj: Any = None) -> tuple[str, str]:
    """Find a non-empty cv.md in a sibling project workspace when a new direction has none yet."""
    current = _resolve_cv_file(cv_path_obj)
    try:
        resolved = current.resolve()
    except OSError:
        return "", ""
    if resolved.parent.name != "workspace" or len(resolved.parents) < 3:
        return "", ""
    current_project_dir = resolved.parents[1]
    projects_root = resolved.parents[2]
    if not projects_root.is_dir():
        return "", ""

    candidates: list[tuple[float, str, Path]] = []
    for child in projects_root.iterdir():
        if not child.is_dir() or child == current_project_dir:
            continue
        if not (child / "config.json").exists():
            continue
        candidate_cv = child / "workspace" / "cv.md"
        if not candidate_cv.is_file():
            continue
        try:
            stat = candidate_cv.stat()
        except OSError:
            continue
        if stat.st_size > 10:
            candidates.append((stat.st_mtime, child.name, candidate_cv))

    if not candidates:
        return "", ""
    candidates.sort(key=lambda item: item[0], reverse=True)
    for _, project_name, path in candidates:
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            return project_name, text
    return "", ""


def read_effective_cv(cv_path_obj: Any = None, limit: int | None = None) -> tuple[str, str]:
    """Read active workspace cv.md, falling back to the latest sibling project cv.md if missing."""
    current = _resolve_cv_file(cv_path_obj)
    if current.is_file():
        try:
            local_text = current.read_text(encoding="utf-8").strip()
        except OSError:
            local_text = ""
        if local_text:
            trimmed = local_text[:limit].rstrip() if limit and len(local_text) > limit else local_text
            return trimmed, ""
    fallback_project, fallback_text = find_sibling_cv(cv_path_obj)
    if fallback_text:
        trimmed = fallback_text[:limit].rstrip() if limit and len(fallback_text) > limit else fallback_text
        return trimmed, fallback_project
    return "", ""


def _read_cv() -> str:
    if not CV_PATH.exists() or not CV_PATH.is_file():
        return ""
    return CV_PATH.read_text(encoding="utf-8").strip()


def _read_cv_source() -> str:
    if not CV_PATH.exists() or not CV_PATH.is_file():
        return ""
    return CV_PATH.read_text(encoding="utf-8")


def _has_years(text: str) -> bool:
    text = re.sub(r"[*_`#>\-]", "", text)
    patterns = [
        r"工作经验\s*[:：]?\s*\d+(?:\.\d+)?\s*年",
        r"工作经验\s*[:：]?\s*[一二两三四五六七八九十]+\s*年",
        r"\d+(?:\.\d+)?\s*年(?:以上)?(?:工作|开发|研发|行业)?经验",
        r"[一二两三四五六七八九十]+\s*年(?:以上)?(?:工作|开发|研发|行业)?经验",
        r"work\s+experience\s*[:：]?\s*\d+(?:\.\d+)?\s*years?",
        r"\d+(?:\.\d+)?\s*years?\s+of\s+(?:work|development|engineering)?\s*experience",
    ]
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)


def _has_education(text: str) -> bool:
    labels = ["中专", "高中", "大专", "专科", "本科", "学士", "硕士", "研究生", "博士", "bachelor", "master", "phd"]
    return any(label.lower() in text.lower() for label in labels)


def _has_heading(text: str, labels: list[str]) -> bool:
    for label in labels:
        if re.search(rf"^#+\s*.*{re.escape(label)}", text, flags=re.IGNORECASE | re.MULTILINE):
            return True
    return False


def cv_status() -> dict[str, Any]:
    exists = CV_PATH.exists() and CV_PATH.is_file()
    text = _read_cv()
    checks = {
        "hasContent": bool(text),
        "hasYears": _has_years(text),
        "hasEducation": _has_education(text),
        "hasSkills": _has_heading(text, ["技能", "Skills"]),
        "hasProjects": _has_heading(text, ["项目", "Projects"]),
        "hasExperience": _has_heading(text, ["工作经历", "工作经验", "职业经历", "Work Experience", "Employment"]),
    }
    missing = [key for key, ok in checks.items() if not ok]
    fallback_project, _ = ("", "") if text else find_sibling_cv()
    return {
        "ok": True,
        "exists": exists,
        "path": str(CV_PATH),
        "examplePath": str(CV_EXAMPLE_PATH),
        "isEmpty": exists and not bool(text),
        "checks": checks,
        "missing": missing,
        "readyForScoring": exists and checks["hasContent"] and checks["hasYears"] and checks["hasEducation"],
        "readyForMaterials": exists and checks["hasContent"] and checks["hasSkills"] and checks["hasProjects"],
        "canCreateFromTemplate": not exists and CV_EXAMPLE_PATH.exists(),
        "fallbackProject": fallback_project,
    }


def reuse_sibling_cv(source_project: str = "") -> dict[str, Any]:
    current = _resolve_cv_file()
    if source_project:
        resolved = current.resolve()
        if resolved.parent.name != "workspace" or len(resolved.parents) < 3:
            raise HTTPException(status_code=400, detail="Current workspace does not support sibling CV lookup")
        candidate = resolved.parents[2] / source_project / "workspace" / "cv.md"
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail=f"cv.md not found in project: {source_project}")
        content = candidate.read_text(encoding="utf-8")
        if not content.strip():
            raise HTTPException(status_code=400, detail=f"cv.md in project {source_project} is empty")
        return save_cv_document(content)
    project_name, content = find_sibling_cv()
    if not project_name or not content:
        raise HTTPException(status_code=404, detail="No non-empty cv.md found in other projects")
    return save_cv_document(content)


def read_cv_document() -> dict[str, Any]:
    return {
        **cv_status(),
        "content": _read_cv_source(),
    }


def save_cv_document(content: str) -> dict[str, Any]:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    CV_PATH.write_text(normalized, encoding="utf-8")
    return read_cv_document()


def create_cv_from_template() -> dict[str, Any]:
    if CV_PATH.exists():
        raise HTTPException(status_code=409, detail="cv.md already exists")
    if not CV_EXAMPLE_PATH.exists():
        raise HTTPException(status_code=404, detail="cv.example.md not found")
    shutil.copyfile(CV_EXAMPLE_PATH, CV_PATH)
    return cv_status()

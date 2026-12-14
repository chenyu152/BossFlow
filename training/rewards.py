"""Verifiable programmatic reward functions for BossFlow GRPO reinforcement training & rejection sampling.

Zero external ML dependencies — runs in pure Python for:
1. Rejection-sampling filter on teacher-distilled SFT data (`score_completion`)
2. Multi-reward functions plugged directly into TRL `GRPOTrainer`
3. Offline benchmark scoring in `evaluate_local.py`
"""
from __future__ import annotations

import json
import re
from typing import Any


_ALLOWED_CATEGORIES = {"skill", "experience", "behavior", "education", "location", "preference", "other"}
_ALLOWED_IMPORTANCE = {"required", "preferred", "context"}
_ALLOWED_JD_ROLES = {"responsibility", "qualification", "bonus", "unspecified"}
_ALLOWED_PROFICIENCY = {"unspecified", "awareness", "familiar", "working", "proficient", "expert"}
_ALLOWED_COVERAGE = {"supported", "partial", "not_found", "unknown"}
_ALLOWED_FIT_LEVELS = {"High Fit", "Worth Reviewing", "Weak Match", "Skip Unless Strategic"}
_ALLOWED_CLARITY = {"structured", "mixed", "vague"}

_MODIFIER_NOISE_RE = re.compile(
    r"(?:熟练掌握|熟练使用|深入掌握|精通|熟练|掌握|熟悉|了解|具备|拥有|\d+\s*年以上|加分项|优先考虑)"
)
_COMPOUND_NAME_RE = re.compile(r"(?:\s+and\s+|\s+or\s+|[/、｜|]|以及|或者|与.{1,8}和)", flags=re.IGNORECASE)
_ANY_OF_HINT_RE = re.compile(
    r"(?:至少\s*(?:一|1)\s*(?:门|项|种|个)|任一|任选|二选一|三选一|其中之一|"
    r"\bone\s+of\b|\bany\s+of\b|\bat\s+least\s+one\b)",
    flags=re.IGNORECASE,
)


def _compact_norm(text: str) -> str:
    cleaned = re.sub(r"\[SECTION_HINT:\s*[^\]]+\]", "", str(text or ""))
    cleaned = re.sub(r"[\s`'\"“”‘’*_\-—•·,，.。;；:：()（）\[\]【】/\\|]+", "", cleaned)
    return cleaned.casefold()


def _substring_grounded(quote: str, source: str) -> bool:
    q = _compact_norm(quote)
    s = _compact_norm(source)
    if not q or len(q) < 2:
        return False
    if q in s:
        return True
    # Allow minor ellipsis truncation when >= 85% of 4-char shingles appear in source
    if len(q) >= 10:
        shingles = [q[i : i + 4] for i in range(0, len(q) - 3, 2)]
        hits = sum(1 for sh in shingles if sh in s)
        return (hits / max(1, len(shingles))) >= 0.85
    return False


def _salvage_json_array(body: str) -> list[Any] | None:
    """Recover completed JSON objects from a leading `[` array if max_tokens cut off the tail."""
    start = body.find("[")
    if start < 0:
        return None
    decoder = json.JSONDecoder()
    idx = start + 1
    items: list[Any] = []
    n = len(body)
    while idx < n:
        while idx < n and body[idx] in " \t\r\n,":
            idx += 1
        if idx >= n or body[idx] == "]":
            break
        try:
            obj, next_idx = decoder.raw_decode(body, idx)
        except json.JSONDecodeError:
            break
        if isinstance(obj, dict):
            items.append(obj)
        idx = next_idx
    return items if len(items) >= 2 else None


def parse_task_output(task: str, text: str) -> Any | None:
    """Parse completion text according to the task's expected wire format."""
    raw = str(text or "").strip()
    if not raw:
        return None

    if task == "jd_extract":
        match = re.search(
            r"---BOSSFLOW_REQUIREMENT_ASSESSMENT---\s*([\s\S]*?)---END_REQUIREMENT_ASSESSMENT---",
            raw,
        )
        body = match.group(1).strip() if match else raw
        if body.startswith("```"):
            return None  # Penalize markdown fences when forbidden
        body = re.sub(r"^---[A-Z0-9_]+---\s*", "", body)
        body = re.sub(r"\s*---[A-Z0-9_]+---\s*$", "", body)
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            salvaged = _salvage_json_array(body)
            return salvaged
        return parsed if isinstance(parsed, list) and len(parsed) > 0 else None

    if task == "resume_extract":
        if raw.startswith("```"):
            return None
        body = re.sub(r"^---[A-Z0-9_]+---\s*", "", raw)
        body = re.sub(r"\s*---[A-Z0-9_]+---\s*$", "", body)
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            return None
        if not isinstance(parsed, dict) or not isinstance(parsed.get("capabilities"), list):
            return None
        return parsed["capabilities"]

    if task == "job_structured_eval":
        match = re.search(
            r"---BOSSFLOW_STRUCTURED_EVAL---\s*([\s\S]*?)---END_STRUCTURED_EVAL---",
            raw,
        )
        body = match.group(1).strip() if match else raw
        if body.startswith("```"):
            return None
        body = re.sub(r"^---[A-Z0-9_]+---\s*", "", body)
        body = re.sub(r"\s*---[A-Z0-9_]+---\s*$", "", body)
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    return None


def score_jd_extract(completion: str, meta: dict[str, Any]) -> dict[str, float]:
    items = parse_task_output("jd_extract", completion)
    if items is None:
        return {
            "format": 0.0,
            "grounding": -1.0,
            "atomicity": 0.0,
            "catalog": 0.0,
            "role": 0.0,
            "total": -1.0,
        }

    has_markers = (
        "---BOSSFLOW_REQUIREMENT_ASSESSMENT---" in completion
        and "---END_REQUIREMENT_ASSESSMENT---" in completion
    )
    jd_text = str(meta.get("jd_text") or "")
    cv_text = str(meta.get("cv_text") or "")
    clarity_hint = str(meta.get("jd_clarity_hint") or "mixed")
    catalog: list[dict[str, Any]] = meta.get("catalog") or []

    schema_valid_count = 0
    jd_quote_ok = 0
    cv_hallucinations = 0
    cv_refs_checked = 0
    atomic_ok = 0
    role_ok = 0

    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("canonicalKey") or "").strip()
        cap_name = str(item.get("capabilityName") or "").strip()
        label = str(item.get("label") or "").strip()
        cat = str(item.get("category") or "")
        imp = str(item.get("importance") or "")
        role = str(item.get("jdRole") or "")
        prof = str(item.get("requiredProficiency") or "unspecified")
        cov = str(item.get("coverageStatus") or "")
        refs = item.get("candidateEvidenceRefs")
        quote = str(item.get("jdQuote") or "").strip()

        refs_consistent = isinstance(refs, list) and (
            (cov == "not_found" and len(refs) == 0)
            or (cov in {"supported", "partial"} and len(refs) > 0)
            or (cov == "unknown")
        )
        if (
            key
            and cap_name
            and label
            and cat in _ALLOWED_CATEGORIES
            and imp in _ALLOWED_IMPORTANCE
            and role in _ALLOWED_JD_ROLES
            and prof in _ALLOWED_PROFICIENCY
            and cov in _ALLOWED_COVERAGE
            and refs_consistent
        ):
            schema_valid_count += 1

        if quote and "[SECTION_HINT:" not in quote and _substring_grounded(quote, jd_text):
            jd_quote_ok += 1

        if isinstance(refs, list):
            for ref in refs:
                cv_refs_checked += 1
                ref_quote = str((ref or {}).get("quote") or "").strip()
                if not ref_quote or not _substring_grounded(ref_quote, cv_text):
                    cv_hallucinations += 1

        is_clean_atom = (
            bool(cap_name)
            and len(cap_name) <= 22
            and not _MODIFIER_NOISE_RE.search(cap_name)
            and not _COMPOUND_NAME_RE.search(cap_name)
            and len(key.split("-")) <= 5
        )
        if is_clean_atom:
            atomic_ok += 1

        # Role consistency check against clause cues
        if role == "bonus" and (imp == "preferred" or re.search(r"优先|加分|preferred|bonus", f"{label} {quote}", re.I)):
            role_ok += 1
        elif role == "responsibility" and re.search(
            r"负责|主导|参与|推动|搭建|建设|承担|协同|跟进|制定|输出|规划|统筹|落地|构建|优化",
            f"{label} {quote}",
        ):
            role_ok += 1
        elif role == "qualification" and imp == "required":
            role_ok += 1
        elif role == "unspecified" and clarity_hint in {"mixed", "vague"}:
            role_ok += 0.8

    n = max(1, len(items))
    r_format = (0.7 * (schema_valid_count / n)) + (0.3 if has_markers and n <= 20 else 0.0)

    if cv_hallucinations > 0:
        r_grounding = -1.0
    else:
        jd_ratio = jd_quote_ok / n
        cv_bonus = 1.0 if cv_refs_checked == 0 or cv_hallucinations == 0 else 0.0
        r_grounding = 0.75 * jd_ratio + 0.25 * cv_bonus

    # Check any_of grouping when JD contains explicit alternative clauses
    any_of_quotes = [
        item for item in items
        if isinstance(item, dict) and _ANY_OF_HINT_RE.search(str(item.get("jdQuote") or ""))
    ]
    if len(any_of_quotes) >= 2:
        any_of_marked = sum(1 for item in any_of_quotes if item.get("requirementGroupMode") == "any_of")
        group_score = any_of_marked / len(any_of_quotes)
        r_atom = 0.7 * (atomic_ok / n) + 0.3 * group_score
    else:
        r_atom = atomic_ok / n

    # Catalog reuse reward: if catalog items appear in extracted capability names, check key reuse
    catalog_by_norm_name = {
        _compact_norm(c.get("capabilityName") or ""): str(c.get("canonicalKey") or "")
        for c in catalog
        if c.get("capabilityName") and c.get("canonicalKey")
    }
    matched_cat_hits = 0
    reused_cat_hits = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        norm_cap = _compact_norm(item.get("capabilityName") or "")
        if norm_cap in catalog_by_norm_name:
            matched_cat_hits += 1
            if str(item.get("canonicalKey") or "") == catalog_by_norm_name[norm_cap]:
                reused_cat_hits += 1
    r_catalog = (reused_cat_hits / matched_cat_hits) if matched_cat_hits > 0 else 1.0

    # Vague JD restraint check
    restraint = 1.0
    if clarity_hint == "vague" and len(items) > 6:
        restraint = max(0.0, 1.0 - 0.2 * (len(items) - 6))
    r_role = 0.7 * (role_ok / n) + 0.3 * restraint

    total = (
        0.20 * r_format
        + 0.30 * r_grounding
        + 0.20 * r_atom
        + 0.15 * r_catalog
        + 0.15 * r_role
    )
    if cv_hallucinations > 0:
        total = min(total, -0.5)
    return {
        "format": round(r_format, 4),
        "grounding": round(r_grounding, 4),
        "atomicity": round(r_atom, 4),
        "catalog": round(r_catalog, 4),
        "role": round(r_role, 4),
        "total": round(total, 4),
    }


def score_resume_extract(completion: str, meta: dict[str, Any]) -> dict[str, float]:
    caps = parse_task_output("resume_extract", completion)
    if caps is None:
        return {"format": 0.0, "grounding": -1.0, "atomicity": 0.0, "catalog": 0.0, "role": 0.0, "total": -1.0}
    if not caps:
        return {"format": 0.5, "grounding": 0.0, "atomicity": 0.0, "catalog": 0.0, "role": 0.0, "total": 0.1}

    valid_lines: dict[str, str] = meta.get("valid_lines") or {}
    catalog: list[dict[str, Any]] = meta.get("catalog") or []
    valid_schema = 0
    bad_lines = 0
    checked_lines = 0
    atomic_ok = 0

    for item in caps:
        if not isinstance(item, dict):
            continue
        key = str(item.get("canonicalKey") or "").strip()
        label = str(item.get("label") or "").strip()
        cat = str(item.get("category") or "")
        prof = str(item.get("userProficiency") or "unspecified")
        lns = item.get("lineNumbers")
        if (
            key
            and label
            and cat in {"skill", "experience", "behavior", "education"}
            and prof in _ALLOWED_PROFICIENCY
            and isinstance(lns, list)
            and len(lns) > 0
        ):
            valid_schema += 1
        if isinstance(lns, list):
            for ln in lns:
                checked_lines += 1
                if str(ln).lstrip("Ll") not in valid_lines:
                    bad_lines += 1
        if label and len(label) <= 20 and not _MODIFIER_NOISE_RE.search(label) and not _COMPOUND_NAME_RE.search(label):
            atomic_ok += 1

    n = max(1, len(caps))
    r_format = valid_schema / n
    r_grounding = -1.0 if (checked_lines == 0 or bad_lines > 0) else 1.0
    r_atom = atomic_ok / n

    catalog_by_norm = {
        _compact_norm(c.get("capabilityName") or ""): str(c.get("canonicalKey") or "")
        for c in catalog
        if c.get("capabilityName") and c.get("canonicalKey")
    }
    hits = reused = 0
    for item in caps:
        if isinstance(item, dict):
            nl = _compact_norm(item.get("label") or "")
            if nl in catalog_by_norm:
                hits += 1
                if str(item.get("canonicalKey") or "") == catalog_by_norm[nl]:
                    reused += 1
    r_catalog = (reused / hits) if hits > 0 else 1.0
    r_role = 1.0
    total = 0.20 * r_format + 0.35 * r_grounding + 0.25 * r_atom + 0.20 * r_catalog
    if checked_lines == 0 or bad_lines > 0:
        total = min(total, -0.5)
    return {
        "format": round(r_format, 4),
        "grounding": round(r_grounding, 4),
        "atomicity": round(r_atom, 4),
        "catalog": round(r_catalog, 4),
        "role": round(r_role, 4),
        "total": round(total, 4),
    }


def score_structured_eval(completion: str, meta: dict[str, Any]) -> dict[str, float]:
    payload = parse_task_output("job_structured_eval", completion)
    if payload is None:
        return {"format": 0.0, "grounding": -1.0, "atomicity": 0.0, "catalog": 0.0, "role": 0.0, "total": -1.0}

    has_markers = "---BOSSFLOW_STRUCTURED_EVAL---" in completion and "---END_STRUCTURED_EVAL---" in completion
    required_keys = (
        "coreDuties",
        "hardThresholds",
        "matchedEvidence",
        "gapsAndRisks",
        "resumeTips",
        "greetings",
        "score",
        "fitLevel",
        "jdClarity",
        "recommendation",
        "greetingReady",
        "nextAction",
    )
    present_ratio = sum(1 for k in required_keys if k in payload) / len(required_keys)
    greetings = payload.get("greetings")
    valid_greetings = (
        isinstance(greetings, list)
        and len(greetings) == 2
        and all(isinstance(g, str) and 12 <= len(g.strip()) <= 80 for g in greetings)
    )
    try:
        score_val = float(payload.get("score", -1))
        score_ok = 1.0 <= score_val <= 5.0
    except (TypeError, ValueError):
        score_ok = False

    enums_ok = (
        payload.get("fitLevel") in _ALLOWED_FIT_LEVELS
        and payload.get("jdClarity") in _ALLOWED_CLARITY
        and str(payload.get("greetingReady") or "").lower() in {"yes", "no"}
    )
    r_format = 0.4 * present_ratio + (0.25 if valid_greetings else 0.0) + (0.2 if enums_ok and score_ok else 0.0) + (0.15 if has_markers else 0.0)

    # Check numbers/percentages mentioned in greetings or matchedEvidence exist in JD or CV
    source_pool = f"{meta.get('jd_text') or ''}\n{meta.get('cv_text') or ''}"
    source_numbers = set(re.findall(r"\d+(?:\.\d+)?%?", source_pool))
    eval_claims = " ".join(str(g) for g in (greetings or [])) + " " + " ".join(
        str((m or {}).get("evidence") or "") for m in (payload.get("matchedEvidence") or []) if isinstance(m, dict)
    )
    claimed_numbers = [num for num in re.findall(r"\d+(?:\.\d+)?%?", eval_claims) if num not in {"1", "2", "3"}]
    fabricated_numbers = [num for num in claimed_numbers if num not in source_numbers]
    r_grounding = -0.8 if fabricated_numbers else 1.0

    clarity_match = 1.0 if payload.get("jdClarity") == meta.get("jd_clarity_hint") else 0.6
    distinct_greetings = (
        1.0
        if valid_greetings and _compact_norm(greetings[0]) != _compact_norm(greetings[1])
        else 0.3
    )
    total = 0.35 * r_format + 0.35 * r_grounding + 0.15 * clarity_match + 0.15 * distinct_greetings
    if fabricated_numbers:
        total = min(total, -0.5)
    return {
        "format": round(r_format, 4),
        "grounding": round(r_grounding, 4),
        "atomicity": round(distinct_greetings, 4),
        "catalog": 1.0,
        "role": round(clarity_match, 4),
        "total": round(total, 4),
    }


def score_completion(completion: str, meta: dict[str, Any]) -> dict[str, float]:
    task = str(meta.get("task") or "jd_extract")
    if task == "resume_extract":
        return score_resume_extract(completion, meta)
    if task == "job_structured_eval":
        return score_structured_eval(completion, meta)
    return score_jd_extract(completion, meta)


def _extract_completion_text(completion: Any) -> str:
    if isinstance(completion, str):
        return completion
    if isinstance(completion, list) and completion:
        last = completion[-1]
        if isinstance(last, dict):
            return str(last.get("content") or "")
    if isinstance(completion, dict):
        return str(completion.get("content") or "")
    return str(completion or "")


# TRL GRPOTrainer-compatible vector reward functions (accept `completions` + dataset columns as kwargs)
def trl_total_reward_func(completions: list[Any], meta_json: list[str], **_kwargs: Any) -> list[float]:
    scores: list[float] = []
    for comp, raw_meta in zip(completions, meta_json):
        text = _extract_completion_text(comp)
        meta = json.loads(raw_meta) if isinstance(raw_meta, str) else (raw_meta or {})
        scores.append(float(score_completion(text, meta)["total"]))
    return scores

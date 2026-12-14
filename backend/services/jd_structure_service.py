"""Non-destructive JD section hinting and clause-level role inference.

Handles three real-world BOSS JD patterns without discarding text:
1. Explicitly sectioned JDs (岗位职责 / 任职要求 / 加分项)
2. Unheaded bullet lists where duties and requirements are mixed
3. Ultra-short or conversational JDs with low structural clarity
"""
from __future__ import annotations

import re
from typing import Any

JD_ROLES = ("responsibility", "qualification", "bonus", "unspecified")
JD_CLARITY_LEVELS = ("structured", "mixed", "vague")

_ROLE_ALIASES = {
    "responsibility": "responsibility",
    "responsibilities": "responsibility",
    "duty": "responsibility",
    "duties": "responsibility",
    "work": "responsibility",
    "task": "responsibility",
    "qualification": "qualification",
    "qualifications": "qualification",
    "requirement": "qualification",
    "requirements": "qualification",
    "must_have": "qualification",
    "threshold": "qualification",
    "bonus": "bonus",
    "preferred": "bonus",
    "plus": "bonus",
    "nice_to_have": "bonus",
    "unspecified": "unspecified",
    "unknown": "unspecified",
    "other": "unspecified",
}

_SECTION_HEADER_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "responsibility",
        (
            r"岗位职责",
            r"工作职责",
            r"主要职责",
            r"核心职责",
            r"职位职责",
            r"工作内容",
            r"主要工作",
            r"日常工作",
            r"你将负责",
            r"你需要做",
            r"我们希望你负责",
            r"what\s+you(?:'ll|\s+will)\s+do",
            r"(?:key\s+|job\s+|core\s+)?responsibilities",
            r"the\s+role",
        ),
    ),
    (
        "qualification",
        (
            r"任职要求",
            r"岗位要求",
            r"职位要求",
            r"任职资格",
            r"任职条件",
            r"基本要求",
            r"核心要求",
            r"应聘要求",
            r"招聘要求",
            r"技能要求",
            r"我们希望你(?:具备)?",
            r"你需要具备",
            r"(?:minimum\s+|basic\s+|required\s+)?qualifications",
            r"(?:job\s+|role\s+)?requirements",
            r"what\s+we(?:'re|\s+are)\s+looking\s+for",
            r"who\s+you\s+are",
        ),
    ),
    (
        "bonus",
        (
            r"加分项",
            r"加分条件",
            r"优先条件",
            r"优先考虑",
            r"(?:具备)?以下(?:条件|经验)(?:者)?优先",
            r"满足以下.{0,6}优先",
            r"bonus(?:\s+points)?",
            r"preferred(?:\s+qualifications|\s+skills)?",
            r"nice\s+to\s+have",
            r"pluses",
        ),
    ),
    (
        "company_or_benefits_context",
        (
            r"福利待遇",
            r"薪酬福利",
            r"薪资福利",
            r"我们提供",
            r"你将获得",
            r"公司(?:介绍|简介|背景)",
            r"团队(?:介绍|简介|氛围)",
            r"关于我们",
            r"benefits(?:\s*&\s*perks)?",
            r"perks",
            r"what\s+we\s+offer",
            r"about\s+us",
        ),
    ),
)

_HEADER_STRIP_RE = re.compile(
    r"^[\s#*\-—•·▶▷◆◇【】\[\]()（）0-9一二三四五六七八九十.、:：]+|"
    r"[\s#*\-—:：】\]）)]+$"
)

_INLINE_HEADER_SPLIT_RE = re.compile(
    r"^(?:[\s#*\-—•·【\[0-9一二三四五六七八九十.、()（）]*)"
    r"(岗位职责|工作职责|主要职责|工作内容|任职要求|岗位要求|职位要求|任职资格|加分项|优先条件|优先考虑|福利待遇|我们提供)"
    r"\s*[】\]）)]?\s*[:：]\s*(.+)$"
)


def _match_header_section(line: str) -> tuple[str | None, str]:
    """Return (section_name, inline_remainder) if line starts or equals a JD section header."""
    stripped = line.strip()
    if not stripped:
        return None, ""

    inline_match = _INLINE_HEADER_SPLIT_RE.match(stripped)
    if inline_match:
        header_token, remainder = inline_match.group(1), inline_match.group(2).strip()
        sec, _ = _match_header_section(header_token)
        if sec:
            return sec, remainder

    # Standalone header lines are typically short (< 32 chars after decoration stripping)
    cleaned = _HEADER_STRIP_RE.sub("", stripped).strip()
    if not cleaned or len(cleaned) > 32:
        return None, ""

    for section_key, patterns in _SECTION_HEADER_PATTERNS:
        for pattern in patterns:
            if re.fullmatch(pattern, cleaned, flags=re.IGNORECASE):
                return section_key, ""
    return None, ""


def _split_flat_inline_sections(raw: str) -> list[str]:
    """Expand single-line flattened JDs (common after clean_desc strips newlines)."""
    if "\n" in raw.strip() and len([ln for ln in raw.splitlines() if ln.strip()]) >= 3:
        return raw.splitlines()
    expanded = re.sub(
        r"(?<!^)\s*(?=(?:【?(?:岗位职责|工作职责|主要职责|工作内容|任职要求|岗位要求|职位要求|任职资格|加分项|优先条件|优先考虑|福利待遇|我们提供)】?\s*[:：]?))",
        "\n",
        raw,
    )
    expanded = re.sub(r"(?<=[。；;])\s*(?=(?:\d+[.、）)]|[（(]\d+[)）]))", "\n", expanded)
    return expanded.splitlines()


def annotate_jd_sections(desc: str) -> dict[str, Any]:
    """Annotate a JD with non-destructive soft section hints and clarity assessment."""
    raw = str(desc or "").strip()
    if not raw:
        return {
            "annotatedText": "[SECTION_HINT: empty_jd]",
            "jdClarity": "vague",
            "detectedSections": [],
            "hasExplicitSections": False,
        }

    lines = _split_flat_inline_sections(raw)
    output_lines: list[str] = []
    detected_sections: list[str] = []
    current_section: str | None = None
    substantive_chars = 0
    clause_count = 0

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            output_lines.append("")
            continue
        matched_section, inline_remainder = _match_header_section(stripped)
        if matched_section:
            if matched_section != current_section:
                current_section = matched_section
                if matched_section not in detected_sections:
                    detected_sections.append(matched_section)
                output_lines.append(f"[SECTION_HINT: {matched_section}]")
            output_lines.append(stripped)
            if inline_remainder and current_section != "company_or_benefits_context":
                substantive_chars += len(inline_remainder)
                clause_count += max(1, len([p for p in re.split(r"[；;。]", inline_remainder) if p.strip()]))
            continue

        if current_section != "company_or_benefits_context":
            substantive_chars += len(stripped)
            clause_count += max(1, len([p for p in re.split(r"[；;。]", stripped) if len(p.strip()) >= 4]))
        output_lines.append(stripped)

    core_sections = [s for s in detected_sections if s in {"responsibility", "qualification", "bonus"}]
    has_explicit = len(core_sections) > 0

    if not has_explicit:
        output_lines.insert(0, "[SECTION_HINT: unstructured_mixed]")

    if substantive_chars < 55 or (not has_explicit and clause_count < 2 and substantive_chars < 95):
        clarity = "vague"
    elif "responsibility" in core_sections and "qualification" in core_sections:
        clarity = "structured"
    elif has_explicit and substantive_chars >= 80:
        clarity = "structured"
    else:
        clarity = "mixed"

    return {
        "annotatedText": "\n".join(output_lines).strip(),
        "jdClarity": clarity,
        "detectedSections": detected_sections,
        "hasExplicitSections": has_explicit,
    }


def normalize_jd_arity_clarity(value: Any, fallback: str = "mixed") -> str:
    cleaned = str(value or "").strip().lower()
    if cleaned in JD_CLARITY_LEVELS:
        return cleaned
    return fallback if fallback in JD_CLARITY_LEVELS else "mixed"


def normalize_jd_role(
    raw_role: Any,
    *,
    label: str = "",
    jd_quote: str = "",
    importance: str = "",
) -> str:
    """Normalize or infer clause-level JD role (responsibility / qualification / bonus / unspecified)."""
    mapped = _ROLE_ALIASES.get(str(raw_role or "").strip().lower(), "")
    if mapped and mapped != "unspecified":
        return mapped

    combined = f"{label} {jd_quote}".strip()
    if not combined:
        return "unspecified"

    if str(importance or "").strip().lower() == "preferred" or re.search(
        r"(?:优先|加分|更佳|尤佳|preferred|bonus|nice\s+to\s+have|\bplus\b)",
        combined,
        flags=re.IGNORECASE,
    ):
        return "bonus"

    lead = (jd_quote.strip() or label.strip())
    if re.search(
        r"^(?:[\d一二三四五六七八九十]+[.、）)\s]*)?"
        r"(?:负责|主导|参与|推动|搭建|建设|承担|协同|跟进|制定|输出|独立完成|统筹|落地|规划|设计并|构建|持续优化|深挖)",
        lead,
    ):
        return "responsibility"

    if re.search(
        r"(?:熟悉|精通|熟练|掌握|了解|具备|拥有|具有|\d+\s*(?:[-~至]\s*\d+|\+|以上)?\s*年|本科|硕士|博士|统招|学历|专业)",
        combined,
    ):
        return "qualification"

    return mapped or "unspecified"

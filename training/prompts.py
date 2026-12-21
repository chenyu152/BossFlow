"""Compact, token-efficient prompt templates shared across SFT, GRPO, and evaluation.

Focused strictly on Tasks A & C (skipping Task B Agent tool calling for now):
- Task A1 (`jd_extract`): Cross-industry JD duty/requirement atomic extraction + CV grounding
- Task A2 (`resume_extract`): Cross-industry CV line-anchored atomic capability extraction
- Task C  (`job_structured_eval`): Evidence-grounded compact job diagnostic & <=80-char greetings
"""
from __future__ import annotations

import json
import re
from typing import Any

from backend.services.jd_structure_service import annotate_jd_sections


JD_EXTRACT_SYSTEM = """你是 BossFlow 的跨行业岗位职责与要求结构化提取器。
只根据岗位 JD、候选人 cv.md 和已有能力目录输出机器可读 JSON，不要输出解释或 Markdown 代码围栏。
规则：
1. 按 JD 实际信息密度动态提取 1-20 条原子职责与要求；模糊极简 JD 有多少真实信息就提多少条，严禁脑补凑数；企业宣传与福利待遇不要提取。
2. 每项只能表达一个原子能力（并列技能必须拆成多项；“或/任一/至少一门”拆开后共享相同 requirementGroupId 并设 requirementGroupMode="any_of"，其余为 "all_of" 且组字段留空）。
3. canonicalKey（英文短横线稳定键）与 capabilityName（纯能力名词）不含熟练度、年限或岗位名；先检索已有能力目录，语义完全相同时必须复用其 canonicalKey。
4. jdRole 取值：responsibility（岗位核心职责/交付工作）、qualification（任职硬性门槛）、bonus（优先加分项）、unspecified（混写模糊无法区分）；同一句混写职责与门槛时按子句实际语义分别标记。
5. candidateEvidenceRefs 只能引用 cv.md 中真实存在的原句片段；未找到证据时必须为 [] 且 coverageStatus="not_found"。
输出格式：
---BOSSFLOW_REQUIREMENT_ASSESSMENT---
[{"canonicalKey":"","capabilityName":"","label":"","jdRole":"responsibility|qualification|bonus|unspecified","category":"skill|experience|behavior|education|location|preference|other","verificationMode":"document_fact|experience_fact|preference|behavior_example|manual_review","importance":"required|preferred|context","requiredProficiency":"unspecified|awareness|familiar|working|proficient|expert","requiredProficiencySource":"","proficiencyApplicable":true,"requirementGroupId":"","requirementGroupMode":"all_of|any_of","requirementGroupLabel":"","minimumSatisfied":1,"jdQuote":"","candidateEvidenceRefs":[{"sourceType":"cv","quote":"","locator":""}],"coverageStatus":"supported|partial|not_found|unknown","rationale":"","confidence":0.9}]
---END_REQUIREMENT_ASSESSMENT---"""


RESUME_EXTRACT_SYSTEM = """你是 BossFlow 的跨行业简历能力提取器。
根据编号后的候选人简历行，提取候选人真实具备的原子能力（不限行业：技术、产品、策划、设计、运营、市场、财务、法务、供应链、制造等均可）。
规则：
- 只提取简历原文明确体现的技能、专业方法论、工具、业务经验、学历与工作年限；严禁脑补。
- 不要提取求职意向城市、期望薪资、到岗时间等求职偏好。
- 每项必须是单个原子能力，不含“熟悉/精通/3年”等修饰语；语义与已有能力目录完全相同时必须复用其 canonicalKey。
- lineNumbers 必须填写该能力对应的真实行号整数数组（如 [3, 6]）。
- userProficiency 使用 unspecified|awareness|familiar|working|proficient|expert。
只输出合法 JSON 对象：
{"capabilities":[{"canonicalKey":"","label":"","category":"skill|experience|behavior|education","userProficiency":"unspecified","confidence":0.95,"lineNumbers":[1]}]}"""


STRUCTURED_EVAL_SYSTEM = """你是 BossFlow 的求职岗位精评估诊断助手。
根据岗位信息、已结构化提取对齐的职责/要求列表及候选人 cv.md，输出紧凑结构化精评诊断 JSON（不要输出解释或代码围栏）。
硬性规则：
- 只能使用输入中真实存在的岗位与简历事实，严禁编造经历、项目指标或公司背景。
- “当前材料未找到证据”不等于候选人不会，应归入待确认风险点，不得武断断言候选人缺乏该能力。
- greetings 必须严格包含 2 条不同侧重点的 Boss 直聘打招呼短句（每条不超过 80 字，基于真实简历事实，绝不编造未掌握经历：中高匹配时优先采用“您好，我有[简历真实经验A、B]等经验，契合贵司岗位对[JD要求X、Y]的要求，期待沟通”显式对位句式；低匹配时仅陈述真实可迁移经验与对岗位核心场景的关注，并将 greetingReady 设为 "no"）。
只输出以下合法 JSON 对象：
---BOSSFLOW_STRUCTURED_EVAL---
{"coreDuties":["核心职责1"],"hardThresholds":["硬性门槛1"],"matchedEvidence":[{"requirement":"JD要求","evidence":"cv.md真实证据摘要","strength":"直接匹配|部分相关|待确认"}],"gapsAndRisks":["缺口或模糊风险1"],"resumeTips":["简历前置或补充确认建议1"],"greetings":["话术1（<=80字）","话术2（<=80字）"],"score":3.8,"fitLevel":"High Fit|Worth Reviewing|Weak Match|Skip Unless Strategic","jdClarity":"structured|mixed|vague","scoreReason":"打分核心理由","recommendation":"一句话决策建议","greetingReady":"yes|no","nextAction":"明确下一步动作"}
---END_STRUCTURED_EVAL---"""


def number_resume_lines(cv_text: str, max_lines: int = 120) -> tuple[str, dict[int, str]]:
    """Format cv.md into numbered non-preference lines and return (formatted_text, valid_line_map)."""
    excluded_tokens = ("意向城市", "期望城市", "工作地点偏好", "求职意向", "期望薪资", "salary expectation", "preferred location")
    heading = ""
    formatted: list[str] = []
    valid_map: dict[int, str] = {}
    for idx, raw in enumerate(str(cv_text or "").splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        h_match = re.match(r"^#{1,6}\s+(.+?)\s*$", stripped)
        if h_match:
            heading = re.sub(r"[*_`]", "", h_match.group(1)).strip()
            continue
        cleaned = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", stripped)
        cleaned = re.sub(r"[*_`>\[\]]", "", cleaned).strip()
        if not cleaned:
            continue
        if any(tok in f"{heading} {cleaned}".lower() for tok in excluded_tokens):
            continue
        valid_map[idx] = cleaned
        if len(formatted) < max_lines:
            formatted.append(f"L{idx} [{heading or '正文'}]: {cleaned}")
    return "\n".join(formatted), valid_map


def build_jd_extract_messages(
    job: dict[str, Any],
    cv_text: str,
    catalog: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    raw_desc = str(job.get("desc") or "")[:3500]
    structure = annotate_jd_sections(raw_desc)
    compact_catalog = (catalog or [])[:35]
    compact_cv = str(cv_text or "").strip()[:3200]
    user = (
        f"岗位信息：\n"
        f"Company: {job.get('company') or '-'}\n"
        f"Role: {job.get('title') or '-'}\n"
        f"City: {job.get('city') or '-'}\n"
        f"Salary: {job.get('salary') or '-'}\n"
        f"Experience/Education: {job.get('exp') or '-'} / {job.get('edu') or '-'}\n"
        f"JD Structure Clarity Hint: {structure['jdClarity']}\n\n"
        f"JD:\n{structure['annotatedText']}\n\n"
        f"候选人 cv.md：\n{compact_cv or 'cv.md not found'}\n\n"
        f"已有能力目录（语义完全相同时必须复用 canonicalKey）：\n"
        f"{json.dumps(compact_catalog, ensure_ascii=False, separators=(',', ':'))}"
    )
    meta = {
        "task": "jd_extract",
        "jd_text": raw_desc,
        "jd_clarity_hint": structure["jdClarity"],
        "cv_text": compact_cv,
        "catalog": compact_catalog,
    }
    return [{"role": "system", "content": JD_EXTRACT_SYSTEM}, {"role": "user", "content": user}], meta


def build_resume_extract_messages(
    cv_text: str,
    catalog: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    numbered_cv, valid_map = number_resume_lines(cv_text)
    compact_catalog = (catalog or [])[:40]
    user = (
        f"已有能力目录（语义相同时优先复用）：\n"
        f"{json.dumps(compact_catalog, ensure_ascii=False, separators=(',', ':'))}\n\n"
        f"编号简历内容：\n{numbered_cv}"
    )
    meta = {
        "task": "resume_extract",
        "cv_text": cv_text,
        "valid_lines": {str(k): v for k, v in valid_map.items()},
        "catalog": compact_catalog,
    }
    return [{"role": "system", "content": RESUME_EXTRACT_SYSTEM}, {"role": "user", "content": user}], meta


def build_structured_eval_messages(
    job: dict[str, Any],
    cv_text: str,
    extracted_requirements: list[dict[str, Any]],
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    raw_desc = str(job.get("desc") or "")[:2400]
    structure = annotate_jd_sections(raw_desc)
    compact_cv = str(cv_text or "").strip()[:2600]
    compact_reqs = [
        {
            "capabilityName": r.get("capabilityName") or r.get("label"),
            "label": r.get("label"),
            "jdRole": r.get("jdRole", "unspecified"),
            "importance": r.get("importance", "required"),
            "coverageStatus": r.get("coverageStatus", "not_found"),
            "evidence": [ref.get("quote", "") for ref in (r.get("candidateEvidenceRefs") or [])[:2]],
        }
        for r in extracted_requirements[:18]
    ]
    user = (
        f"岗位摘要：{job.get('company') or '-'} · {job.get('title') or '-'}（{job.get('city') or '-'}｜"
        f"{job.get('salary') or '-'}｜{job.get('exp') or '-'}/{job.get('edu') or '-'}）\n"
        f"JD Clarity Hint: {structure['jdClarity']}\n"
        f"JD 原文：\n{raw_desc}\n\n"
        f"已结构化对齐的职责与要求：\n{json.dumps(compact_reqs, ensure_ascii=False, separators=(',', ':'))}\n\n"
        f"候选人 cv.md：\n{compact_cv}"
    )
    meta = {
        "task": "job_structured_eval",
        "jd_text": raw_desc,
        "jd_clarity_hint": structure["jdClarity"],
        "cv_text": compact_cv,
        "requirements": compact_reqs,
    }
    return [{"role": "system", "content": STRUCTURED_EVAL_SYSTEM}, {"role": "user", "content": user}], meta

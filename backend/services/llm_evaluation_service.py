import datetime as dt
import json
import os
import re
from pathlib import Path
from typing import Any

import requests
from fastapi import HTTPException

from backend.services.capability_service import merge_requirement_assessments, normalize_proficiency
from backend.services.evidence_service import read_capability_catalog, sync_requirement_assessment
from backend.services.jd_structure_service import (
    annotate_jd_sections,
    normalize_jd_arity_clarity,
    normalize_jd_role,
)
from backend.services.job_service import get_jobs_by_ids
from backend.services.greeting_service import sync_greeting_draft_from_report
from backend.services.pipeline_service import find_pipeline_item, read_pipeline, update_pipeline_item_metadata
from backend.services.project_service import resolve_project
from backend.services.system_settings_service import (
    has_dedicated_extraction_profile,
    resolve_active_llm_config,
    resolve_extraction_llm_config,
)
from backend.storage.file_lock import exclusive_file_lock
from backend.storage.paths import BASE_DIR
from backend.services.workspace_service import workspace_path

CV_PATH = workspace_path("cv.md")
PROFILE_PATH = workspace_path("profile.yml")
REPORTS_DIR = workspace_path("reports/jobs")
EVALUATION_PROFILE_VERSION = 4


def _read_text(path: Path, limit: int | None = None) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8").strip()
    return text[:limit].rstrip() if limit and len(text) > limit else text


def _read_cv_text(limit: int | None = None) -> str:
    local = _read_text(CV_PATH, limit)
    if local:
        return local
    from backend.services.cv_service import read_effective_cv
    fallback_text, _ = read_effective_cv(CV_PATH, limit)
    return fallback_text


def _llm_config(purpose: str = "writing") -> tuple[str, str, str]:
    api_key, api_base, model = (
        resolve_extraction_llm_config()
        if purpose == "extraction"
        else resolve_active_llm_config()
    )
    if not api_key:
        raise HTTPException(
            status_code=400,
            detail=f"Missing LLM API key. Configure an LLM profile in Settings or set BOSSSPIDER_LLM_API_KEY in {BASE_DIR / '.env'}.",
        )
    return api_key, api_base, model


def _slug(value: str, fallback: str = "job") -> str:
    value = (value or fallback).lower()
    value = re.sub(r"\s+", "-", value)
    value = re.sub(r"[^a-z0-9\u4e00-\u9fff-]+", "", value)
    return value.strip("-")[:48] or fallback


def _next_report_id() -> str:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    nums = []
    for path in REPORTS_DIR.glob("*.md"):
        prefix = path.name[:3]
        if prefix.isdigit():
            nums.append(int(prefix))
    return f"{(max(nums) + 1) if nums else 1:03d}"


def _load_pipeline_job(source_key: str) -> tuple[dict[str, Any], dict[str, Any]]:
    item = find_pipeline_item(source_key)
    if not item:
        raise HTTPException(status_code=404, detail=f"Pipeline item not found: {source_key}")
    project = item.get("project")
    job_id = item.get("jobId")
    if not project or not job_id:
        raise HTTPException(status_code=400, detail="Pipeline item is missing project/jobId metadata")
    project_dir = resolve_project(project)
    jobs = get_jobs_by_ids(project_dir, [int(job_id)])
    if not jobs:
        raise HTTPException(status_code=404, detail=f"Job not found: {project}#{job_id}")
    return item, jobs[0]


def _job_text(job: dict[str, Any], *, annotated: bool = False) -> str:
    raw_desc = (job.get("desc") or "")[:9000]
    jd_body = raw_desc
    extra_meta: list[str] = []
    if annotated:
        structure = annotate_jd_sections(raw_desc)
        jd_body = structure["annotatedText"]
        extra_meta.append(f"JD Structure Clarity Hint: {structure['jdClarity']}")
    return "\n".join(
        [
            f"Company: {job.get('company') or '-'}",
            f"Role: {job.get('title') or '-'}",
            f"City: {job.get('city') or '-'}",
            f"Salary: {job.get('salary') or '-'}",
            f"Average salary K: {job.get('avg') or 0}",
            f"Experience/Education: {job.get('exp') or '-'} / {job.get('edu') or '-'}",
            f"Categories: {', '.join(job.get('cats') or []) or job.get('tier') or '-'}",
            f"URL: {job.get('url') or '-'}",
            *extra_meta,
            "",
            "JD:",
            jd_body,
        ]
    )


def _prompt(job: dict[str, Any], item: dict[str, Any]) -> list[dict[str, str]]:
    cv_text = _read_cv_text(12000)
    profile_text = _read_text(PROFILE_PATH, 6000)
    pre_score = item.get("score")
    capability_catalog = read_capability_catalog(
        context=" ".join(
            str(value or "")
            for value in (job.get("title"), job.get("desc"), *(job.get("cats") or []))
        )
    )
    capability_catalog_text = json.dumps(capability_catalog, ensure_ascii=False, separators=(",", ":"))
    system = """你是 BossSpider 的求职岗位精评估助手。

你的任务是根据 Boss 直聘岗位 JD、候选人 cv.md、可选 profile.yml，生成一份可落地的岗位精评估报告。

硬性规则：
- 只能使用 JD、cv.md、profile.yml 中存在的信息；不要编造经历、项目、指标、公司背景。
- 如果 CV 证据不足，直接标记为缺口，不要替候选人补事实。
- Boss 直聘场景下，下一步通常是“打招呼/沟通”，不是邮件投递。
- 只生成建议和草稿，不要声称已经发送、投递或联系。
- “当前材料中未找到证据”不等于候选人不具备能力，禁止据此断言候选人不会或缺乏某项能力。
- 输出 Markdown。
- 末尾必须包含机器可读 summary block。
- summary block 后必须包含机器可读 requirement assessment block。
"""
    user = f"""请精评估以下 Boss 直聘岗位。

请按这些章节输出：

# 岗位精评估

## A. 岗位摘要
提炼公司、岗位、城市、薪资、岗位链接、核心职责、硬性要求。

## B. 简历匹配证据
用表格列出 JD 要求、CV 中可对应的证据、证据强度。证据必须来自 cv.md。

## C. 缺口和风险
列出能力缺口、年限/行业/技术栈风险、JD 本身不清晰或可疑之处。

## D. 是否值得继续
给出 1.0-5.0 分，并解释为什么。参考但不要盲从本地粗筛分数：{pre_score or "未粗筛"}。

## E. 定制简历建议
只给建议，不直接改写简历。说明哪些 bullet 应该重排或强化，哪些内容需要用户确认事实。

## F. Boss 打招呼草稿
严格输出 2 条不同侧重点的短草稿，每条不超过 80 字，必须基于真实简历事实，不得虚构经历：
- 中高匹配时（有直接或部分命中项）：优先采用高信息密度的显式对位句式——“您好，我有【简历真实经验/成果 A、B】等经验，契合贵司岗位对【JD 核心职责/要求 X、Y】的要求，期待进一步沟通。”
- 低匹配时（几乎无直接命中项）：严禁把未掌握的 JD 门槛编造为自身经历，改用克制诚恳的“真实底层可迁移经验 + 目标岗位业务切入”句式，并将下方 GREETING_READY 设为 no。
固定使用以下结构，两个标题和两条消息都必须存在；消息正文不要再添加编号、标签或备选内容：
### 话术 1（经验与岗位核心要求显式对位）
> 一条可直接使用的消息
### 话术 2（技术栈或可迁移亮点对位）
> 一条可直接使用的消息

## G. 下一步动作
给出明确建议：跳过 / 先收藏 / 生成定制简历 / 打招呼前人工确认 / 准备面试故事。

末尾必须输出：
---BOSSSPIDER_LLM_SUMMARY---
SCORE: <1.0-5.0>
FIT_LEVEL: <High Fit | Worth Reviewing | Weak Match | Skip Unless Strategic>
JD_CLARITY: <structured | mixed | vague>
RECOMMENDATION: <一句话建议>
GREETING_READY: <yes|no>
---END_SUMMARY---

紧接着 summary block 输出以下合法 JSON，不要放进 Markdown 代码块：
---BOSSFLOW_REQUIREMENT_ASSESSMENT---
[
  {{
    "canonicalKey": "纯能力的稳定键，不含熟练度、年限、岗位名称",
    "capabilityName": "原子能力名称，例如 C++、RAG、需求分析、法务合规审核",
    "label": "忠实保留该岗位的完整职责或要求表达",
    "jdRole": "responsibility|qualification|bonus|unspecified",
    "category": "skill|experience|behavior|education|location|preference|other",
    "verificationMode": "document_fact|experience_fact|preference|behavior_example|manual_review",
    "importance": "required|preferred|context",
    "requiredProficiency": "unspecified|awareness|familiar|working|proficient|expert",
    "requiredProficiencySource": "JD 中表示熟练度的原词，如了解、熟悉、掌握、熟练、精通；未说明则为空",
    "proficiencyApplicable": true,
    "requirementGroupId": "同一个任一满足组使用相同稳定标识；非任一满足组留空",
    "requirementGroupMode": "all_of|any_of",
    "requirementGroupLabel": "向用户解释任一满足关系的完整岗位要求；非任一满足组留空",
    "minimumSatisfied": 1,
    "jdQuote": "JD 中的对应短句（不含 [SECTION_HINT: ...] 提示标签）",
    "candidateEvidenceRefs": [
      {{"sourceType": "cv", "quote": "cv.md 中的对应原文或短摘要", "locator": "简历章节或项目名"}}
    ],
    "coverageStatus": "supported|partial|not_found|unknown",
    "rationale": "只说明当前输入材料是否提供了相关证据",
    "confidence": 0.0
  }}
]
---END_REQUIREMENT_ASSESSMENT---

Requirement assessment 规则：
- 按 JD 实际信息密度动态提取 1-20 条原子项，同时覆盖【岗位职责】中的核心交付能力与【任职要求/加分项】中的技能资质；只合并“同一能力的重复表达”，不能合并相关但不同的能力。
- 若 JD 描述极简或口语化模糊（JD_CLARITY=vague），有多少真实信息就提取多少条（即使只有 1-3 条），严禁为了凑数量脑补原文未提及的要求。
- `[SECTION_HINT: ...]` 为无损段落结构软提示：
  - `jdRole="responsibility"`：岗位日常负责的核心工作、交付任务或业务场景（通常由“负责/主导/搭建/推进”等引导，importance 一般为 required）；
  - `jdRole="qualification"`：任职硬性门槛或必备技能/年限/学历（importance 为 required）；
  - `jdRole="bonus"`：优先考虑、加分项（importance 为 preferred）；
  - `jdRole="unspecified"`：混写口语化短句确实无法区分职责与门槛时使用；
  - 若同一句话同时混写职责与门槛（如“负责海外投放策略，熟悉 SQL 优先”），必须按子句实际语义分别拆出 `responsibility` 与 `bonus`；`[SECTION_HINT: company_or_benefits_context]` 中的企业宣传与福利待遇不要提取为能力要求。
- 每个数组元素只能表达一个原子能力。并列技能或交付职责必须分别输出。
- 如果 JD 使用 “C++/Java”“RAG 与向量数据库”等并列或任选表达，仍拆成多个元素；每个元素的 label 和 jdQuote 可以保留同一段 JD 原文。
- 必须区分“全部都要”和“满足任一即可”。“以及/并且/同时掌握”为 all_of；“或/任一/至少一门/任选其一/one of/any of”为 any_of。
- any_of 的每个原子能力分别输出，但 requirementGroupMode 必须为 any_of，并共享 requirementGroupId、requirementGroupLabel 和 minimumSatisfied。其他要求使用 all_of 且组字段留空。
- capabilityName 只写能力名词，不包含“熟悉、精通、经验、能力、加分项、岗位名称”等修饰语。
- label 忠实保留岗位要求的精确表达；能力身份以 canonicalKey + capabilityName 为准，岗位措辞不能用作新的能力身份。
- requiredProficiency 与能力身份分离：了解=awareness，熟悉=familiar，掌握=working，熟练=proficient，精通=expert；JD 未说明则为 unspecified。
- proficiencyApplicable 仅在该要求确实比较“掌握程度”时为 true。学历、年限、行业经历、行为能力，以及只判断“是否拥有/是否做过”的要求必须为 false；未出现熟练度要求的技能也应为 false。
- canonicalKey 应简短、稳定。先检索下方已有能力目录，语义完全相同时必须复用；只是相关、上下位或包含关系时不得强行复用。
- 不允许使用 programming-language-proficiency、rag-vector-db-experience、rag-prompt-tool-calling 等“多个技能组成的 key”。
- 学历、专业、证书等可由简历原文直接核验的结构化事实使用 document_fact。
- 技能和项目经历使用 experience_fact，行为举例使用 behavior_example，地点和求职偏好使用 preference。
- candidateEvidenceRefs 只能引用 cv.md 中真实存在的内容；没有证据时必须是空数组。
- supported 表示当前材料中存在直接证据，partial 表示只有相近或不完整证据。
- 当前材料中未找到证据时只能输出 not_found，绝不能输出 user_confirmed_absent。
- 不得输出 done、adjacent、not_done、unsure；这些只能由用户交互产生。
- confidence 必须是 0 到 1 之间的数字。

已有能力目录（用于检索增强归一化；只能复用语义相同的原子能力）：
```json
{capability_catalog_text}
```

候选人 cv.md：
```markdown
{cv_text or "cv.md not found"}
```

profile.yml：
```yaml
{profile_text or "profile.yml not found"}
```

岗位信息：
```text
{_job_text(job, annotated=True)}
```
"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _narrative_only_prompt(
    job: dict[str, Any],
    item: dict[str, Any],
    extracted_requirements: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Build evaluation & greeting prompt when requirements were pre-extracted by the extraction model."""
    cv_text = _read_cv_text(12000)
    profile_text = _read_text(PROFILE_PATH, 6000)
    pre_score = item.get("score")
    extracted_json = json.dumps(extracted_requirements, ensure_ascii=False, indent=2)
    system = """你是 BossSpider 的求职岗位精评估助手。
你的任务是根据 Boss 直聘岗位 JD、已由抽取模型结构化识别的岗位职责/要求与简历证据对齐结果、候选人 cv.md，生成一份可落地的岗位精评估报告。
硬性规则：
- 只能使用 JD、cv.md、profile.yml 中真实存在的信息，严禁编造经历、指标或背景。
- “当前材料中未找到证据”不等于候选人不具备该能力，只标记为待确认或缺口。
- 输出 Markdown，并在末尾包含 ---BOSSSPIDER_LLM_SUMMARY--- 块（无需重复输出 REQUIREMENT_ASSESSMENT JSON）。"""
    user = f"""请按以下章节输出岗位精评估报告：

# 岗位精评估

## A. 岗位摘要
提炼公司、岗位、城市、薪资、岗位链接、核心职责、硬性要求（若 JD 描述较模糊请明确指出）。

## B. 简历匹配证据
结合下方已提取对齐的职责/要求，用表格列出 JD 职责或要求、CV 对应证据、证据强度。

## C. 缺口和风险
列出核心职责/硬性门槛缺口、年限/行业风险，以及 JD 本身不清晰需要沟通确认之处。

## D. 是否值得继续
给出 1.0-5.0 分并解释原因（参考本地粗筛分数：{pre_score or "未粗筛"}）。

## E. 定制简历建议
只给调整与前置建议，说明哪些内容需用户确认事实，不直接改写简历。

## F. Boss 打招呼草稿
严格输出 2 条不同侧重点的短草稿，每条不超过 80 字，基于真实简历事实，严禁虚构：
- 中高匹配时优先使用显式对位句式：“您好，我有【简历真实经验/成果 A、B】等经验，契合贵司岗位对【JD 核心职责/要求 X、Y】的要求，期待进一步沟通。”
- 低匹配时严禁伪造未掌握门槛，改用“真实可迁移底层经验 + 岗位核心场景兴趣”克制句式（并将 GREETING_READY 设为 no）：
### 话术 1（经验与岗位核心要求显式对位）
> 一条可直接使用的消息
### 话术 2（技术栈或可迁移亮点对位）
> 一条可直接使用的消息

## G. 下一步动作
给出明确建议：跳过 / 先收藏 / 生成定制简历 / 打招呼前人工确认 / 准备面试故事。

末尾必须输出：
---BOSSSPIDER_LLM_SUMMARY---
SCORE: <1.0-5.0>
FIT_LEVEL: <High Fit | Worth Reviewing | Weak Match | Skip Unless Strategic>
JD_CLARITY: <structured | mixed | vague>
RECOMMENDATION: <一句话建议>
GREETING_READY: <yes|no>
---END_SUMMARY---

已结构化提取的岗位职责与任职要求：
```json
{extracted_json}
```

候选人 cv.md：
```markdown
{cv_text or "cv.md not found"}
```

profile.yml：
```yaml
{profile_text or "profile.yml not found"}
```

岗位信息：
```text
{_job_text(job, annotated=True)}
```"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _is_local_small_model(purpose: str = "writing") -> bool:
    _, api_base, model = _llm_config(purpose=purpose)
    model_lower = str(model or "").strip().lower()
    base_lower = str(api_base or "").strip().lower()
    if "bossflow-local" in model_lower or "bossflow_local" in model_lower:
        return True
    is_local_host = any(host in base_lower for host in ("127.0.0.1:11434", "localhost:11434", "0.0.0.0:11434"))
    if is_local_host and any(tag in model_lower for tag in ("bossflow", "local", "3b", "1.7b", "1.5b")):
        return True
    return False


def _compact_local_jd_extract_messages(job: dict[str, Any]) -> list[dict[str, str]]:
    from training.prompts import build_jd_extract_messages

    cv_text = _read_cv_text(3200)
    catalog = read_capability_catalog(
        context=" ".join(
            str(value or "")
            for value in (job.get("title"), job.get("desc"), *(job.get("cats") or []))
        )
    )
    messages, _ = build_jd_extract_messages(job, cv_text, catalog=catalog)
    return messages


def _compact_local_structured_eval_messages(
    job: dict[str, Any],
    extracted_requirements: list[dict[str, Any]],
) -> list[dict[str, str]]:
    from training.prompts import build_structured_eval_messages

    cv_text = _read_cv_text(2600)
    messages, _ = build_structured_eval_messages(job, cv_text, extracted_requirements)
    return messages


def _call_llm(
    messages: list[dict[str, str]],
    *,
    max_tokens: int = 5000,
    temperature: float = 0.25,
    purpose: str = "writing",
) -> str:
    api_key, api_base, model = _llm_config(purpose=purpose)
    url = f"{api_base.rstrip('/')}/chat/completions"
    response = requests.post(
        url,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens},
        timeout=120,
    )
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail=f"LLM API failed ({response.status_code}): {response.text[:500]}")
    data = response.json()
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise HTTPException(status_code=502, detail="LLM API returned an unexpected response shape") from exc


def _parse_summary(text: str) -> dict[str, Any]:
    summary = {
        "score": None,
        "fitLevel": "",
        "jdClarity": "",
        "recommendation": "",
        "greetingReady": "",
    }
    match = re.search(r"---BOSSSPIDER_LLM_SUMMARY---\s*([\s\S]*?)---END_SUMMARY---", text)
    if not match:
        return summary
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().upper()
        value = value.strip()
        if key == "SCORE":
            try:
                summary["score"] = round(float(value), 1)
            except ValueError:
                pass
        elif key == "FIT_LEVEL":
            summary["fitLevel"] = value
        elif key == "JD_CLARITY":
            summary["jdClarity"] = normalize_jd_arity_clarity(value, "")
        elif key == "RECOMMENDATION":
            summary["recommendation"] = value
        elif key == "GREETING_READY":
            summary["greetingReady"] = value
    return summary


def _canonical_key(value: str, fallback: str) -> str:
    key = re.sub(r"\s+", "-", (value or fallback).strip().lower())
    key = re.sub(r"[^a-z0-9\u4e00-\u9fff._-]+", "-", key)
    return re.sub(r"-+", "-", key).strip("-._")[:80]


def _decode_requirement_payload(raw: str) -> list[Any] | None:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    raw = re.sub(r"^---[A-Z0-9_]+---\s*", "", raw)
    raw = re.sub(r"\s*---[A-Z0-9_]+---\s*$", "", raw)
    candidates = [raw]
    repaired = re.sub(r",\s*([}\]])", r"\1", raw)
    if repaired != raw:
        candidates.append(repaired)
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            payload = payload.get("requirements")
        if isinstance(payload, list):
            return payload
    # Salvage completed leading objects if max_tokens truncated the final element
    start = raw.find("[")
    if start >= 0:
        decoder = json.JSONDecoder()
        idx = start + 1
        salvaged: list[Any] = []
        while idx < len(raw):
            while idx < len(raw) and raw[idx] in " \t\r\n,":
                idx += 1
            if idx >= len(raw) or raw[idx] == "]":
                break
            try:
                obj, next_idx = decoder.raw_decode(raw, idx)
            except json.JSONDecodeError:
                break
            if isinstance(obj, dict):
                salvaged.append(obj)
            idx = next_idx
        if salvaged:
            return salvaged
    return None


def _requirement_payload(text: str) -> list[Any] | None:
    match = re.search(
        r"---BOSSFLOW_REQUIREMENT_ASSESSMENT---\s*([\s\S]*?)---END_REQUIREMENT_ASSESSMENT---",
        text,
    )
    if match:
        payload = _decode_requirement_payload(match.group(1))
        if payload is not None:
            return payload

    # Some OpenAI-compatible models wrap the requested JSON in a fenced block
    # or omit our marker lines. Accept only blocks that look like requirement
    # assessments so unrelated snippets in the narrative report are ignored.
    for fenced in re.findall(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE):
        if '"canonicalKey"' not in fenced:
            continue
        payload = _decode_requirement_payload(fenced)
        if payload is not None:
            return payload

    # If the response was truncated after the JSON but before the end marker,
    # JSONDecoder can still recover a complete leading array/object.
    decoder = json.JSONDecoder()
    starts: list[int] = []
    for key_match in re.finditer(r'"canonicalKey"\s*:', text):
        for delimiter in ("[", "{"):
            start = text.rfind(delimiter, 0, key_match.start())
            if start >= 0 and start not in starts:
                starts.append(start)
    for start in starts:
        fragment = text[start:].lstrip()
        try:
            decoded, _ = decoder.raw_decode(fragment)
        except json.JSONDecodeError:
            # A response can be cut off after a complete object but before
            # the closing array bracket. Recover those complete objects so a
            # provider's output limit does not turn an otherwise usable
            # assessment into a hard failure.
            if not fragment.startswith("["):
                continue
            remainder = fragment[1:].lstrip()
            recovered: list[Any] = []
            while remainder and not remainder.startswith("]"):
                try:
                    item, consumed = decoder.raw_decode(remainder)
                except json.JSONDecodeError:
                    break
                if isinstance(item, dict) and item.get("canonicalKey"):
                    recovered.append(item)
                remainder = remainder[consumed:].lstrip()
                if remainder.startswith(","):
                    remainder = remainder[1:].lstrip()
                elif not remainder.startswith("]"):
                    break
            if recovered:
                return recovered
            continue
        if isinstance(decoded, dict):
            decoded = decoded.get("requirements")
        if isinstance(decoded, list):
            return decoded
    return None


def _parse_requirement_assessment(text: str) -> list[dict[str, Any]]:
    payload = _requirement_payload(text)
    if not isinstance(payload, list):
        return []

    allowed_categories = {"skill", "experience", "behavior", "education", "location", "preference", "other"}
    allowed_importance = {"required", "preferred", "context"}
    allowed_statuses = {"supported", "partial", "not_found", "unknown"}
    allowed_verification_modes = {"document_fact", "experience_fact", "preference", "behavior_example", "manual_review"}
    requirements: list[dict[str, Any]] = []
    for raw_item in payload:
        if not isinstance(raw_item, dict):
            continue
        label = str(raw_item.get("label") or "").strip()
        canonical_key = _canonical_key(str(raw_item.get("canonicalKey") or ""), label)
        if not label or not canonical_key:
            continue
        category = str(raw_item.get("category") or "other").strip().lower()
        importance = str(raw_item.get("importance") or "context").strip().lower()
        coverage_status = str(raw_item.get("coverageStatus") or "unknown").strip().lower()
        if category not in allowed_categories:
            category = "other"
        if importance not in allowed_importance:
            importance = "context"
        if coverage_status not in allowed_statuses:
            coverage_status = "unknown"
        verification_mode = str(raw_item.get("verificationMode") or "").strip().lower()
        if verification_mode not in allowed_verification_modes:
            if category == "education":
                verification_mode = "document_fact"
            elif category in {"location", "preference"}:
                verification_mode = "preference"
            elif category == "behavior":
                verification_mode = "behavior_example"
            elif category in {"skill", "experience"}:
                verification_mode = "experience_fact"
            else:
                verification_mode = "manual_review"
        try:
            confidence = max(0.0, min(1.0, float(raw_item.get("confidence", 0))))
        except (TypeError, ValueError):
            confidence = 0.0

        refs = []
        for raw_ref in raw_item.get("candidateEvidenceRefs") or []:
            if not isinstance(raw_ref, dict):
                continue
            quote = str(raw_ref.get("quote") or "").strip()
            if not quote:
                continue
            refs.append(
                {
                    "sourceType": str(raw_ref.get("sourceType") or "cv").strip() or "cv",
                    "quote": quote,
                    "locator": str(raw_ref.get("locator") or "").strip(),
                }
            )
        if coverage_status == "not_found":
            refs = []
        elif coverage_status in {"supported", "partial"} and not refs:
            coverage_status = "not_found"
        raw_quote = re.sub(r"\[SECTION_HINT:\s*[^\]]+\]\s*", "", str(raw_item.get("jdQuote") or "")).strip()
        jd_role = normalize_jd_role(
            raw_item.get("jdRole"),
            label=label,
            jd_quote=raw_quote,
            importance=importance,
        )
        requirements.append(
            {
                "canonicalKey": canonical_key,
                "capabilityName": str(raw_item.get("capabilityName") or "").strip(),
                "label": label,
                "jdRole": jd_role,
                "category": category,
                "verificationMode": verification_mode,
                "importance": importance,
                "requiredProficiency": normalize_proficiency(
                    raw_item.get("requiredProficiency"),
                    f"{label} {raw_quote}",
                ),
                "requiredProficiencySource": str(raw_item.get("requiredProficiencySource") or "").strip(),
                "proficiencyApplicable": raw_item.get("proficiencyApplicable"),
                "requirementGroupId": str(raw_item.get("requirementGroupId") or "").strip(),
                "requirementGroupMode": (
                    "any_of"
                    if str(raw_item.get("requirementGroupMode") or "").strip().lower() == "any_of"
                    else "all_of"
                ),
                "requirementGroupLabel": str(raw_item.get("requirementGroupLabel") or "").strip(),
                "minimumSatisfied": raw_item.get("minimumSatisfied") or 1,
                "jdQuote": raw_quote,
                "candidateEvidenceRefs": refs,
                "coverageStatus": coverage_status,
                "rationale": str(raw_item.get("rationale") or "").strip(),
                "confidence": confidence,
            }
        )
    return merge_requirement_assessments(requirements)


def _repair_requirement_messages(
    job: dict[str, Any],
    item: dict[str, Any],
    previous_response: str,
) -> list[dict[str, str]]:
    return [
        *_prompt(job, item),
        {"role": "assistant", "content": previous_response[-18000:]},
        {
            "role": "user",
            "content": """上一次回答缺少可解析的 requirement assessment，或 JSON 格式不完整。
现在不要重写 Markdown 报告，只修复结构化要求。
严格输出以下三部分，不要添加解释或 Markdown 代码围栏：
---BOSSFLOW_REQUIREMENT_ASSESSMENT---
<合法 JSON 数组；字段与上一条指令完全一致>
---END_REQUIREMENT_ASSESSMENT---
按 JD 实际信息量输出 1-20 项重要职责或要求，并继续遵守 jdRole 归类、原子能力、熟练度适用性和 any_of 分组规则。""",
        },
    ]


def _structured_requirement_messages(job: dict[str, Any]) -> list[dict[str, str]]:
    """Ask for the machine-readable assessment without regenerating the report."""
    cv_text = _read_cv_text(12000)
    profile_text = _read_text(PROFILE_PATH, 6000)
    capability_catalog = read_capability_catalog(
        context=" ".join(
            str(value or "")
            for value in (job.get("title"), job.get("desc"), *(job.get("cats") or []))
        )
    )
    capability_catalog_text = json.dumps(capability_catalog, ensure_ascii=False, separators=(",", ":"))
    system = """你是 BossSpider 的跨行业岗位职责与要求结构化提取器。
只根据岗位 JD、cv.md 和 profile.yml 输出机器可读 requirement assessment。
不要输出 Markdown、解释、代码围栏或任何 JSON 之外的内容。
按 JD 实际信息密度动态输出 1-20 条原子职责与要求（模糊极简 JD 有多少真实信息就提多少条，严禁脑补凑数；公司福利与宣传语不要提取）。
同一能力可以合并，相关但不同的能力不能合并。
canonicalKey 和 capabilityName 表示跨岗位复用的纯能力身份，不得包含熟练度、年限或岗位名称。
先检索用户消息中的已有能力目录：语义完全相同时必须复用 canonicalKey；相关、上下位或包含关系不得强行复用。
使用 jdRole 标记每项在 JD 中的角色：responsibility（岗位职责/核心交付工作）、qualification（任职硬性门槛）、bonus（优先加分项）、unspecified（混写模糊无法区分）；同一句混写职责与要求时按子句实际语义分别标记。
并列技能必须拆成多个元素；任一满足关系使用相同 requirementGroupId 和 any_of。
candidateEvidenceRefs 只能引用 cv.md 中真实存在的内容；没有证据时必须为空数组并使用 not_found。
coverageStatus 只能使用 supported、partial、not_found、unknown。
输出格式必须是：
---BOSSFLOW_REQUIREMENT_ASSESSMENT---
[合法 JSON 数组]
---END_REQUIREMENT_ASSESSMENT---
每项包含 canonicalKey、capabilityName、label、jdRole、category、verificationMode、importance、
requiredProficiency、proficiencyApplicable、jdQuote、candidateEvidenceRefs、coverageStatus、rationale、confidence。
category 使用 skill|experience|behavior|education|location|preference|other；
verificationMode 使用 document_fact|experience_fact|preference|behavior_example|manual_review；
importance 使用 required|preferred|context；confidence 是 0 到 1 的数字。"""
    user = f"""岗位信息：
```text
{_job_text(job, annotated=True)}
```

候选人 cv.md：
```markdown
{cv_text or "cv.md not found"}
```

profile.yml：
```yaml
{profile_text or "profile.yml not found"}
```

已有能力目录（只能复用语义完全相同的原子能力）：
```json
{capability_catalog_text}
```"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _save_failed_llm_output(
    job: dict[str, Any],
    initial_response: str,
    repair_response: str,
    structured_response: str = "",
) -> Path:
    failed_dir = REPORTS_DIR / "_failed-evaluations"
    failed_dir.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    filename = f"{timestamp}-{_slug(job.get('company'))}-{_slug(job.get('title'))}.md"
    path = failed_dir / filename
    path.write_text(
        "\n".join(
            [
                "# Initial LLM response",
                "",
                initial_response,
                "",
                "# Automatic repair response",
                "",
                repair_response,
                "",
                "# Dedicated structured extraction response",
                "",
                structured_response,
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def _strip_requirement_assessment_block(text: str) -> str:
    return re.sub(
        r"\n?---BOSSFLOW_REQUIREMENT_ASSESSMENT---\s*[\s\S]*?(?:---END_REQUIREMENT_ASSESSMENT---\s*|$)",
        "\n",
        text,
    ).rstrip() + "\n"


def _extract_structured_eval_json(text: str) -> dict[str, Any] | None:
    """Detect and decode a compact structured diagnostic JSON output from a local small model."""
    stripped = str(text or "").strip()
    if not stripped:
        return None
    marker_match = re.search(
        r"---BOSSFLOW_STRUCTURED_EVAL---\s*([\s\S]*?)(?:---END_STRUCTURED_EVAL---|$)",
        stripped,
    )
    candidate = marker_match.group(1).strip() if marker_match else stripped
    candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.IGNORECASE).strip()
    if not candidate.startswith("{"):
        return None
    try:
        payload = json.loads(candidate)
    except json.JSONDecodeError:
        repaired = re.sub(r",\s*([}\]])", r"\1", candidate)
        try:
            payload = json.loads(repaired)
        except json.JSONDecodeError:
            return None
    if not isinstance(payload, dict):
        return None
    if not any(key in payload for key in ("matchedEvidence", "gapsAndRisks", "greetings", "coreDuties")):
        return None
    return payload


def render_structured_eval_to_markdown(job: dict[str, Any], payload: dict[str, Any]) -> str:
    """Render a small-model structured diagnostic JSON into BossFlow's standard A-G report + SUMMARY."""
    company = str(job.get("company") or "-")
    title = str(job.get("title") or "-")
    city = str(job.get("city") or "-")
    salary = str(job.get("salary") or "-")
    url = str(job.get("url") or "-")

    duties = [str(x).strip() for x in (payload.get("coreDuties") or []) if str(x).strip()]
    thresholds = [str(x).strip() for x in (payload.get("hardThresholds") or []) if str(x).strip()]
    matches = [x for x in (payload.get("matchedEvidence") or []) if isinstance(x, dict)]
    gaps = [str(x).strip() for x in (payload.get("gapsAndRisks") or []) if str(x).strip()]
    tips = [str(x).strip() for x in (payload.get("resumeTips") or []) if str(x).strip()]
    greetings = [str(x).strip().replace("\n", " ")[:80] for x in (payload.get("greetings") or []) if str(x).strip()]
    while len(greetings) < 2:
        greetings.append(f"您好，看到贵司在招{title}，我的相关项目经历与岗位需求较为契合，期待进一步沟通。")

    try:
        score = round(max(1.0, min(5.0, float(payload.get("score", 3.2)))), 1)
    except (TypeError, ValueError):
        score = 3.2
    allowed_fits = {"High Fit", "Worth Reviewing", "Weak Match", "Skip Unless Strategic"}
    fit_level = str(payload.get("fitLevel") or "").strip()
    if fit_level not in allowed_fits:
        fit_level = (
            "High Fit" if score >= 4.2
            else "Worth Reviewing" if score >= 3.4
            else "Weak Match" if score >= 2.6
            else "Skip Unless Strategic"
        )
    jd_clarity = normalize_jd_arity_clarity(payload.get("jdClarity"), "mixed")
    recommendation = str(payload.get("recommendation") or "建议结合能力缺口核对后再决定是否沟通。").strip()
    greeting_ready = "yes" if str(payload.get("greetingReady") or "").strip().lower() in {"yes", "true", "1"} else "no"
    next_action = str(payload.get("nextAction") or recommendation).strip()
    rationale = str(payload.get("scoreReason") or recommendation).strip()

    lines = [
        "# 岗位精评估",
        "",
        "## A. 岗位摘要",
        f"- **公司 / 岗位**：{company} · {title}（{city}｜{salary}）",
        f"- **岗位链接**：{url}",
        f"- **核心职责**：{'；'.join(duties) if duties else '见下方提取清单'}",
        f"- **硬性要求**：{'；'.join(thresholds) if thresholds else '见下方提取清单'}",
    ]
    if jd_clarity == "vague":
        lines.append("- **JD 清晰度提示**：原始 JD 描述较简略/模糊，建议沟通时重点确认具体负责模块与考核指标。")

    lines.extend(["", "## B. 简历匹配证据", "| JD 职责或要求 | 简历对应证据 | 证据强度 |", "| --- | --- | --- |"])
    if matches:
        for row in matches[:12]:
            req = str(row.get("requirement") or "-").replace("|", "｜")
            raw_ev = row.get("evidence")
            if isinstance(raw_ev, list):
                ev_str = "；".join(str(x).strip() for x in raw_ev if str(x).strip()) or "当前材料未找到直接证据"
            else:
                ev_str = str(raw_ev or "当前材料未找到直接证据").strip()
            ev = ev_str.replace("|", "｜")
            strength = str(row.get("strength") or "待确认").replace("|", "｜")
            lines.append(f"| {req} | {ev} | {strength} |")
    else:
        lines.append("| 暂无直接命中项 | 建议先在能力档案中补充或确认经历证据 | 待确认 |")

    lines.extend(["", "## C. 缺口和风险"])
    if gaps:
        lines.extend(f"- {gap}" for gap in gaps[:8])
    else:
        lines.append("- 暂未发现明显硬性阻断项，建议核对具体项目深度。")

    lines.extend([
        "",
        "## D. 是否值得继续",
        f"- **综合评分**：**{score:.1f} / 5.0**（{fit_level}）",
        f"- **判断依据**：{rationale}",
        "",
        "## E. 定制简历建议",
    ])
    if tips:
        lines.extend(f"- {tip}" for tip in tips[:8])
    else:
        lines.append("- 将与岗位核心职责最相关的真实项目经历前置，补充可核验的交付结果。")

    lines.extend([
        "",
        "## F. Boss 打招呼草稿",
        "### 话术 1（突出最强项目或业务匹配点）",
        f"> {greetings[0]}",
        "### 话术 2（突出技能组合或岗位兴趣）",
        f"> {greetings[1]}",
        "",
        "## G. 下一步动作",
        f"- {next_action}",
        "",
        "---BOSSSPIDER_LLM_SUMMARY---",
        f"SCORE: {score:.1f}",
        f"FIT_LEVEL: {fit_level}",
        f"JD_CLARITY: {jd_clarity}",
        f"RECOMMENDATION: {recommendation}",
        f"GREETING_READY: {greeting_ready}",
        "---END_SUMMARY---",
    ])
    return "\n".join(lines) + "\n"


def synthesize_markdown_from_requirements(
    job: dict[str, Any],
    requirements: list[dict[str, Any]],
    existing_summary: dict[str, Any] | None = None,
) -> str:
    """Synthesize a complete A-G evaluation report from extracted requirements when LLM omitted narrative."""
    structure = annotate_jd_sections(job.get("desc") or "")
    duties = [
        str(r.get("label") or r.get("capabilityName") or "").strip()
        for r in requirements
        if isinstance(r, dict) and r.get("jdRole") == "responsibility"
    ][:6]
    thresholds = [
        str(r.get("label") or r.get("capabilityName") or "").strip()
        for r in requirements
        if isinstance(r, dict) and r.get("jdRole") != "responsibility" and r.get("importance") == "required"
    ][:6]

    matched_rows: list[dict[str, Any]] = []
    gaps: list[str] = []
    supported_req = 0
    partial_req = 0
    required_total = 0

    for r in requirements:
        if not isinstance(r, dict):
            continue
        label = str(r.get("label") or r.get("capabilityName") or "-").strip()
        status = str(r.get("coverageStatus") or "unknown")
        imp = str(r.get("importance") or "required")
        refs = [
            str(ref.get("quote") or "").strip()
            for ref in (r.get("candidateEvidenceRefs") or [])
            if isinstance(ref, dict) and str(ref.get("quote") or "").strip()
        ]
        if imp == "required":
            required_total += 1
        if status == "supported":
            supported_req += 1 if imp == "required" else 0
            matched_rows.append({"requirement": label, "evidence": refs or "简历已包含直接对应证据", "strength": "直接匹配"})
        elif status == "partial" or refs:
            partial_req += 1 if imp == "required" else 0
            matched_rows.append({"requirement": label, "evidence": refs or str(r.get("rationale") or "存在相近经历，待补充细节"), "strength": "部分相关"})
        else:
            rationale = str(r.get("rationale") or "当前材料中未找到直接证据，需在能力档案确认").strip()
            if imp == "required":
                gaps.append(f"【核心待确认】{label}（{rationale}）")
            else:
                gaps.append(f"【加分项待确认】{label}")

    denom = max(1, required_total)
    ratio = (supported_req + 0.55 * partial_req) / denom
    computed_score = round(max(1.5, min(4.8, 1.8 + ratio * 3.0)), 1)
    score = (
        float(existing_summary["score"])
        if existing_summary and existing_summary.get("score") is not None
        else computed_score
    )
    fit_level = (
        str(existing_summary.get("fitLevel") or "").strip()
        if existing_summary and existing_summary.get("fitLevel")
        else (
            "High Fit" if score >= 4.2
            else "Worth Reviewing" if score >= 3.3
            else "Weak Match" if score >= 2.5
            else "Skip Unless Strategic"
        )
    )
    jd_clarity = (
        str(existing_summary.get("jdClarity") or "").strip()
        if existing_summary and existing_summary.get("jdClarity")
        else structure["jdClarity"]
    )
    title = str(job.get("title") or "该岗位").strip()
    company = str(job.get("company") or "贵司").strip()
    cv_lower = _read_cv_text(6000).casefold()

    def _clean_cap_phrase(text: str, max_len: int = 18) -> str:
        cleaned = re.sub(r"^(?:负责|主导|参与|熟悉|精通|掌握|具备|拥有)+", "", text).strip()
        if len(cleaned) <= max_len:
            return cleaned
        cut = cleaned[:max_len]
        # Avoid cutting an English identifier mid-word (e.g. "LangGraph Agen")
        if re.search(r"[A-Za-z0-9]$", cut) and max_len < len(cleaned) and re.match(r"[A-Za-z0-9]", cleaned[max_len]):
            trimmed = re.sub(r"\s+[A-Za-z0-9+#.-]*$", "", cut).strip()
            if trimmed:
                return trimmed
        return cut.strip()

    def _cap_hits_cv(cap_text: str) -> bool:
        if not cv_lower or not cap_text:
            return False
        folded = cap_text.casefold()
        if len(folded) >= 2 and folded in cv_lower:
            return True
        en_tokens = [tok.casefold() for tok in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]{1,}", cap_text)]
        specific_en = [t for t in en_tokens if t not in {"ai", "agent", "llm", "api", "web", "app", "dev"}]
        if specific_en and any(t in cv_lower for t in specific_en):
            return True
        zh_chunks = re.findall(r"[\u4e00-\u9fff]{2,}", cap_text)
        zh_bigrams = [
            chunk[i : i + 2]
            for chunk in zh_chunks
            for i in range(len(chunk) - 1)
            if chunk[i : i + 2] not in {"经验", "能力", "相关", "开发", "熟悉", "精通", "负责", "要求", "优先", "具备"}
        ]
        if en_tokens and any(t in cv_lower for t in en_tokens) and any(bg in cv_lower for bg in zh_bigrams):
            return True
        return sum(1 for bg in set(zh_bigrams) if bg in cv_lower) >= 2

    matched_caps: list[str] = []
    target_jd_reqs: list[str] = []
    for r in requirements:
        if not isinstance(r, dict):
            continue
        cap_name = str(r.get("capabilityName") or r.get("label") or "").strip()
        short_cap = _clean_cap_phrase(cap_name, 18)
        if not short_cap:
            continue
        if r.get("jdRole") == "responsibility" or r.get("importance") == "required":
            label_phrase = _clean_cap_phrase(str(r.get("label") or cap_name), 18)
            req_item = label_phrase or short_cap
            if req_item not in target_jd_reqs:
                target_jd_reqs.append(req_item)
        is_hit = r.get("coverageStatus") in {"supported", "partial"} or _cap_hits_cv(cap_name)
        if is_hit and short_cap not in matched_caps:
            matched_caps.append(short_cap)

    exp_phrase = "、".join(matched_caps[:2])[:26]
    req_candidates = [x for x in target_jd_reqs if x not in matched_caps[:2]] or target_jd_reqs
    req_phrase = "、".join((req_candidates or matched_caps)[:2])[:26]

    if exp_phrase and req_phrase:
        g1 = f"您好，我有{exp_phrase}等实践经验，契合贵司{title}对{req_phrase}的要求，期待进一步沟通。"[:80]
        exp_more = "、".join(matched_caps[:3])[:28]
        g2 = f"您好，关注到{company}在招{title}，我在{exp_more}方向有实际项目落地积累，盼进一步交流。"[:80]
    else:
        focus_req = target_jd_reqs[0][:18] if target_jd_reqs else "核心业务场景"
        g1 = f"您好，我具备相关研发与项目落地经验，近期重点深耕{title}方向，希望了解贵司在{focus_req}上的具体期望，盼交流。"[:80]
        g2 = f"您好，关注到{company}的{title}岗位，已仔细阅读职责要求，期待有机会沟通过往可迁移经验与岗位匹配细节。"[:80]

    tips = [
        "在「能力档案」中优先确认核心待核验要求，避免把未写入简历的真实经历遗漏为缺口。",
        "针对核心职责将最相关的项目成果与量化指标前置到简历首屏。",
    ]
    recommendation = (
        str(existing_summary.get("recommendation") or "").strip()
        if existing_summary and existing_summary.get("recommendation")
        else (
            "核心要求覆盖度较高，建议核对打招呼草稿后直接发起沟通。"
            if score >= 3.8
            else "部分核心要求尚待材料确认，建议先在能力档案完成勾选确认后再决定是否沟通。"
        )
    )
    payload = {
        "coreDuties": duties,
        "hardThresholds": thresholds,
        "matchedEvidence": matched_rows or [
            {
                "requirement": str(r.get("label") or r.get("capabilityName") or "-"),
                "evidence": str(r.get("rationale") or "当前材料未找到直接证据，待确认"),
                "strength": "待确认",
            }
            for r in requirements[:8]
            if isinstance(r, dict)
        ],
        "gapsAndRisks": gaps,
        "resumeTips": tips,
        "greetings": [g1, g2],
        "score": score,
        "fitLevel": fit_level,
        "jdClarity": jd_clarity,
        "scoreReason": f"共识别 {len(requirements)} 项职责与要求（其中硬性要求 {required_total} 项，已匹配 {supported_req} 项、部分相关 {partial_req} 项）。",
        "recommendation": recommendation,
        "greetingReady": "yes" if score >= 3.6 and supported_req > 0 else "no",
        "nextAction": "先在能力档案确认待核验项，再微调打招呼话术或生成定制简历。",
    }
    return render_structured_eval_to_markdown(job, payload)


def llm_evaluate_pipeline_item(source_key: str) -> dict[str, Any]:
    item, job = _load_pipeline_job(source_key)
    structure_info = annotate_jd_sections(job.get("desc") or "")
    requirement_assessment: list[dict[str, Any]] = []
    report_text = ""

    local_extract = _is_local_small_model("extraction")
    local_writing = _is_local_small_model("writing")

    if has_dedicated_extraction_profile() or local_writing:
        try:
            extract_msgs = (
                _compact_local_jd_extract_messages(job)
                if local_extract
                else _structured_requirement_messages(job)
            )
            dedicated_raw = _call_llm(
                extract_msgs,
                max_tokens=4500 if local_extract else 6000,
                temperature=0.05,
                purpose="extraction",
            )
            requirement_assessment = _parse_requirement_assessment(dedicated_raw)
        except HTTPException:
            requirement_assessment = []

        if requirement_assessment:
            writing_msgs = (
                _compact_local_structured_eval_messages(job, requirement_assessment)
                if local_writing
                else _narrative_only_prompt(job, item, requirement_assessment)
            )
            report_text = _call_llm(
                writing_msgs,
                max_tokens=2200 if local_writing else 5000,
                temperature=0.1 if local_writing else 0.25,
                purpose="writing",
            )

    if not report_text:
        if local_writing:
            report_text = _call_llm(
                _compact_local_structured_eval_messages(job, requirement_assessment),
                max_tokens=2200,
                temperature=0.1,
                purpose="writing",
            )
        else:
            report_text = _call_llm(_prompt(job, item), purpose="writing")
            requirement_assessment = _parse_requirement_assessment(report_text)

    structured_eval = _extract_structured_eval_json(report_text)
    if structured_eval is not None:
        if not requirement_assessment and isinstance(structured_eval.get("requirements"), list):
            requirement_assessment = _parse_requirement_assessment(
                json.dumps(structured_eval["requirements"], ensure_ascii=False)
            )
        report_text = render_structured_eval_to_markdown(job, structured_eval)

    summary = _parse_summary(report_text)
    if not summary.get("jdClarity"):
        summary["jdClarity"] = structure_info["jdClarity"]

    if not requirement_assessment:
        repair_text = _call_llm(
            _repair_requirement_messages(job, item, report_text),
            max_tokens=5000,
            temperature=0.05,
            purpose="extraction",
        )
        requirement_assessment = _parse_requirement_assessment(repair_text)
        if not requirement_assessment:
            structured_text = _call_llm(
                _structured_requirement_messages(job),
                max_tokens=6000,
                temperature=0.05,
                purpose="extraction",
            )
            requirement_assessment = _parse_requirement_assessment(structured_text)
            if not requirement_assessment:
                failed_path = _save_failed_llm_output(job, report_text, repair_text, structured_text)
                raise HTTPException(
                    status_code=502,
                    detail=(
                        "LLM returned an invalid structured requirement assessment after automatic repair and "
                        "dedicated extraction fallback. "
                        f"Raw responses were saved to {failed_path}"
                    ),
                )
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    cleaned_markdown = _strip_requirement_assessment_block(report_text)
    if not cleaned_markdown.strip():
        cleaned_markdown = synthesize_markdown_from_requirements(job, requirement_assessment, summary)
        summary = _parse_summary(cleaned_markdown)
    elif summary.get("score") is None and requirement_assessment:
        fallback_summary = _parse_summary(
            synthesize_markdown_from_requirements(job, requirement_assessment, summary)
        )
        for k, v in fallback_summary.items():
            if not summary.get(k) and v is not None:
                summary[k] = v
    if not summary.get("jdClarity"):
        summary["jdClarity"] = structure_info["jdClarity"]
    with exclusive_file_lock(REPORTS_DIR / ".report-id.lock"):
        report_id = _next_report_id()
        filename = f"{report_id}-{_slug(job.get('company'))}-{_slug(job.get('title'))}-{dt.datetime.now().strftime('%Y-%m-%d')}.md"
        report_path = REPORTS_DIR / filename
        report_path.write_text(cleaned_markdown, encoding="utf-8")
    evidence_sync = sync_requirement_assessment(source_key, requirement_assessment)
    # Persist and return the commit-time identities.  Under concurrent fine
    # reviews these may differ from the raw model keys because another review
    # committed an equivalent capability while this LLM request was running.
    committed_requirement_assessment = evidence_sync.get("requirements") or requirement_assessment
    evidence_summary = evidence_sync["summary"]
    json_path = report_path.with_suffix(".json")
    json_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "evaluationProfileVersion": EVALUATION_PROFILE_VERSION,
                "reportId": report_id,
                "sourceKey": source_key,
                "generatedAt": dt.datetime.now().isoformat(),
                "job": job,
                "summary": summary,
                "requirementAssessment": committed_requirement_assessment,
                "evidenceSummary": evidence_summary,
                "evidenceCoverages": evidence_sync["coverages"],
                "reportPath": str(report_path),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    update_pipeline_item_metadata(
        source_key,
        {
            "llmScore": summary["score"],
            "llmFitLevel": summary["fitLevel"],
            "llmRecommendation": summary["recommendation"],
            "greetingReady": summary["greetingReady"],
            "reportPath": str(report_path),
            "reportId": report_id,
            "evaluationProfileVersion": EVALUATION_PROFILE_VERSION,
            "evaluatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "decisionStatus": "needs_review",
            **evidence_summary,
        },
    )
    sync_greeting_draft_from_report(source_key)

    return {
        "ok": True,
        "reportId": report_id,
        "reportPath": str(report_path),
        "jsonPath": str(json_path),
        "summary": summary,
        "requirementAssessment": committed_requirement_assessment,
        "evidenceSummary": evidence_summary,
        "pipeline": read_pipeline(),
    }

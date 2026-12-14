"""Build cross-industry SFT & GRPO datasets for BossFlow's local small model.

Combines:
1. Real BOSS JDs sampled from local project SQLite DBs (AI, Product, Game Design, etc.)
2. Built-in cross-industry seed JDs (Legal, Finance, Marketing, UI Design, Supply Chain,
   Manufacturing, Biotech, HR, Sales, Operations) across structured / mixed / vague styles
3. Synthetic multi-persona candidate resumes (zero personal privacy leak!)
4. Teacher LLM distillation with programmatic rejection sampling via `training.rewards`

Usage:
  # Step 1: Export balanced multi-task prompt pool (offline, 0 API cost)
  python -m training.build_dataset --export-prompts --max-real-per-db 80

  # Step 2: Distill SFT + GRPO datasets using the configured Teacher LLM with rejection sampling
  python -m training.build_dataset --distill --limit 600 --workers 4
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import random
import sqlite3
import sys
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.services.system_settings_service import resolve_active_llm_config
from training.prompts import (
    build_jd_extract_messages,
    build_resume_extract_messages,
    build_structured_eval_messages,
)
from training.rewards import parse_task_output, score_completion

DATASETS_DIR = ROOT_DIR / "training" / "datasets"


SYNTHETIC_PERSONAS: list[dict[str, Any]] = [
    {
        "domain": "ai_eng",
        "catalog": [
            {"canonicalKey": "python-programming", "capabilityName": "Python", "category": "skill"},
            {"canonicalKey": "rag-systems", "capabilityName": "RAG", "category": "skill"},
            {"canonicalKey": "langgraph-framework", "capabilityName": "LangGraph", "category": "skill"},
            {"canonicalKey": "vector-database", "capabilityName": "向量数据库", "category": "skill"},
        ],
        "cv": """# 个人简历
## 教育经历
- 硕士，软件工程，2023年毕业（3年后端与AI应用开发经验）
## 专业技能
- 熟练掌握 Python 与 FastAPI 异步微服务开发，熟悉 Docker 与 Linux 部署
- 熟悉 RAG 检索增强生成架构、Milvus 向量数据库与重排优化
- 掌握 LangGraph 工作流编排与 Tool Calling 工具调用机制
## 项目经历
- 企业知识问答助手：负责文档切分、混合检索与评测集搭建，检索召回准确率提升至 86%""",
    },
    {
        "domain": "product",
        "catalog": [
            {"canonicalKey": "prd-prototyping", "capabilityName": "PRD与原型设计", "category": "skill"},
            {"canonicalKey": "ab-testing", "capabilityName": "A/B 实验", "category": "skill"},
            {"canonicalKey": "sql-analysis", "capabilityName": "SQL数据分析", "category": "skill"},
            {"canonicalKey": "ai-eval-system", "capabilityName": "AI评测体系搭建", "category": "experience"},
        ],
        "cv": """# 个人简历
## 基本信息
- 本科，信息管理与信息系统，4年互联网产品经理经验
- 求职意向：期望城市上海/深圳，期望薪资 25-35K
## 核心能力
- 熟练使用 Figma、Axure 完成交互原型与高质量 PRD 文档撰写
- 熟悉 SQL 数据查询与漏斗分析，主导过 15+ 次增长与推荐策略 A/B 实验
## 工作经历
- 智能客服产品负责人：主导大模型对话流程改版与 Badcase 评测集建设，人工转接率下降 18%""",
    },
    {
        "domain": "game_design",
        "catalog": [
            {"canonicalKey": "numerical-balance", "capabilityName": "数值平衡设计", "category": "skill"},
            {"canonicalKey": "combat-system-design", "capabilityName": "战斗系统策划", "category": "skill"},
            {"canonicalKey": "vba-excel", "capabilityName": "Excel与VBA", "category": "skill"},
        ],
        "cv": """# 个人简历
## 教育背景
- 本科，数字媒体技术，2年游戏系统与数值策划经验
## 技能与工具
- 精通 Excel 数据建模与 VBA 宏脚本，熟悉 Unity 基础配置流程
## 项目经历
- 二次元动作手游：负责角色成长曲线、抽卡商业化卡池概率模拟及装备经济系统平衡""",
    },
    {
        "domain": "legal_finance",
        "catalog": [
            {"canonicalKey": "contract-compliance-review", "capabilityName": "合同合规审查", "category": "skill"},
            {"canonicalKey": "data-privacy-compliance", "capabilityName": "数据合规与出境评估", "category": "experience"},
            {"canonicalKey": "legal-bar-qualification", "capabilityName": "法律职业资格证", "category": "skill"},
        ],
        "cv": """# 个人简历
## 教育与资质
- 法学硕士，已通过国家统一法律职业资格考试（A证），5年企业法务合规经验
## 工作经历
- 跨国科技企业法务经理：负责中英文商业合同合规审查、知识产权维权及 GDPR 数据出境合规评估""",
    },
    {
        "domain": "marketing_ops",
        "catalog": [
            {"canonicalKey": "overseas-influencer-marketing", "capabilityName": "海外红人营销", "category": "experience"},
            {"canonicalKey": "tiktok-ad-placement", "capabilityName": "TikTok广告投放", "category": "skill"},
            {"canonicalKey": "roi-attribution-analysis", "capabilityName": "ROI归因分析", "category": "skill"},
        ],
        "cv": """# 个人简历
## 教育经历
- 本科，市场营销，英语专业八级，3年跨境出海品牌增长经验
## 工作经历
- 出海消费电子增长运营：负责北美区 TikTok 与 YouTube 红人建联投放，管理月均 30 万美金预算，季度 ROI 达 2.4""",
    },
    {
        "domain": "supply_mfg",
        "catalog": [
            {"canonicalKey": "demand-forecasting", "capabilityName": "需求预测与预测准确率", "category": "skill"},
            {"canonicalKey": "inventory-management", "capabilityName": "库存管理与补货优化", "category": "skill"},
            {"canonicalKey": "erp-systems", "capabilityName": "ERP / SAP / Oracle", "category": "skill"},
        ],
        "cv": """# 个人简历
## 教育经历
- 本科，物流管理，4年快消与智能硬件供应链计划经验
## 核心技能
- 熟练操作 SAP ERP 系统与高级透视表，负责 S&OP 产销协同与安全库存周转优化，呆滞库存率降低 14%""",
    },
]


CROSS_INDUSTRY_SEED_JDS: list[dict[str, Any]] = [
    # Structured explicit JDs
    {
        "company": "星海法务咨询",
        "title": "高级数据合规法务专家",
        "city": "上海",
        "salary": "30-45K·15薪",
        "exp": "3-5年",
        "edu": "硕士",
        "domain": "legal_finance",
        "desc": "岗位职责：\n1. 负责集团出海业务的数据隐私合规体系搭建，跟进 GDPR 与个人信息出境安全评估；\n2. 负责重大中英文商事合同起草与合规审查。\n任职要求：\n1. 法学本科及以上学历，持有中国法律职业资格证（A证）；\n2. 3年以上互联网或涉外律所数据合规工作经验，英语可作为工作语言。\n加分项：\n持有 CIPP/E 认证或有 AI 大模型备案经验者优先。\n福利待遇：六险二金、年度体检、带薪年假15天。",
    },
    {
        "company": "潮汐跨境科技",
        "title": "海外增长投放经理",
        "city": "深圳",
        "salary": "20-35K",
        "exp": "1-3年",
        "edu": "本科",
        "domain": "marketing_ops",
        "desc": "【工作内容】1. 负责欧美市场独立站引流，统筹 Meta 或 TikTok 广告投放策略与素材迭代；2. 监控投放漏斗与 ROI 归因复盘，跨团队协同设计团队优化高转化视频素材。【任职资格】1. 本科及以上学历，英语四级或六级以上；2. 至少熟悉 Meta Ads、Google Ads、TikTok Ads 其中一种广告后台；3. 对数字敏感，具备较强的数据复盘能力；有红人营销经验加分。",
    },
    {
        "company": "幻境互娱",
        "title": "资深系统数值策划",
        "city": "广州",
        "salary": "25-40K·16薪",
        "exp": "3-5年",
        "edu": "本科",
        "domain": "game_design",
        "desc": "岗位职责：\n1. 负责 ARPG 项目全局经济系统、商业化礼包与角色养成数值模型搭建；\n2. 输出结构清晰的策划配置表并跟进程序验收。\n岗位要求：\n1. 3年以上商业化手游数值策划经验，至少完整经历过一款上线项目；\n2. 精通 Excel 公式建模与 VBA/Python 战斗模拟工具之一；\n3. 逻辑严密，抗压能力强。",
    },
    {
        "company": "智源财务顾问",
        "title": "制造业成本会计主管",
        "city": "苏州",
        "salary": "15-22K",
        "exp": "3-5年",
        "edu": "本科",
        "domain": "legal_finance",
        "desc": "岗位职责：1. 负责工厂月度标准成本核算、BOM 成本差异分析及存货盘点稽核；2. 推动产线降本增效专项测算。任职要求：1. 财务管理或会计学相关专业本科；2. 熟练使用 SAP 或用友 U8 财务模块，精通 Excel；3. 持有中级会计职称或 CPA 部分科目通过者优先。",
    },
    {
        "company": "极光视觉设计",
        "title": "高级 B 端体验设计师 (UI/UX)",
        "city": "杭州",
        "salary": "22-35K",
        "exp": "3-5年",
        "edu": "本科",
        "domain": "product",
        "desc": "你将负责：\n- 主导复杂 SaaS 数据中台与 AI 工作台全链路交互体验设计；\n- 建设并维护跨产品线的 Figma Design System 组件库规范。\n我们希望你具备：\n- 3年以上 ToB 或工具类产品 UI/UX 设计经验，附高质量作品集；\n- 精通 Figma 自动布局与变量系统，了解前端 HTML/CSS 实现边界更佳。",
    },
    {
        "company": "康诺生物医药",
        "title": "临床注册专员 (RA)",
        "city": "北京",
        "salary": "18-28K",
        "exp": "1-3年",
        "edu": "硕士",
        "domain": "supply_mfg",
        "desc": "岗位职责：负责三类医疗器械国内 NMPA 注册申报资料编写、检验跟进及发补沟通。任职要求：生物医学工程、药学相关专业硕士学历；熟悉医疗器械注册法规与临床评价指导原则；具备 FDA 510(k) 或欧盟 MDR 申报经验优先。",
    },
    # Unheaded mixed JDs
    {
        "company": "矩石智能",
        "title": "AI Agent 产品经理",
        "city": "北京",
        "salary": "28-45K·15薪",
        "exp": "3-5年",
        "edu": "本科",
        "domain": "product",
        "desc": "1. 负责企业级智能体工作流平台的需求调研、PRD 撰写与产品迭代落地；\n2. 搭建 Agent 任务成功率评测集，持续跟进 Badcase 归因与 Prompt/工具链调优；\n3. 统招本科及以上学历，3年以上 B 端或 AI 产品经验；\n4. 熟悉 RAG、Function Calling 基本原理，熟练使用 SQL 或 Python 分析数据者优先。",
    },
    {
        "company": "锐科精密制造",
        "title": "供应链 S&OP 计划专家",
        "city": "深圳",
        "salary": "22-32K",
        "exp": "3-5年",
        "edu": "本科",
        "domain": "supply_mfg",
        "desc": "1、主导月度 S&OP 产销协同会议，平衡前端销售预测与工厂产能排程；2、监控全球仓网库存周转天数与缺货率异常闭环；3、本科以上学历，3年以上消费电子需求计划或供应计划经验；4、熟练掌握 SAP/Oracle ERP 及 PowerBI/Tableau 可视化工具之一。",
    },
    # Ultra-short / vague conversational JDs
    {
        "company": "轻舟创新工场",
        "title": "AI 应用全栈工程师",
        "city": "上海",
        "salary": "25-40K",
        "exp": "经验不限",
        "edu": "本科",
        "domain": "ai_eng",
        "desc": "创业团队招能独立扛事的 AI 开发，主要一起折腾海外 Agent 新产品，最好熟悉 Python 和 React，扁平不打卡。",
    },
    {
        "company": "星火新媒体",
        "title": "小红书内容运营",
        "city": "杭州",
        "salary": "12-18K",
        "exp": "1-3年",
        "edu": "大专",
        "domain": "marketing_ops",
        "desc": "负责美妆账号日常爆款选题策划与达人种草对接，要求网感好有出过万赞笔记经验。",
    },
]


def load_real_local_jds(max_per_db: int = 80, seed: int = 42) -> list[dict[str, Any]]:
    """Sample real JDs from local BossFlow SQLite databases without modifying them."""
    rng = random.Random(seed)
    db_candidates = [
        *ROOT_DIR.glob("projects/*/jobs_data.db"),
        *(Path.home() / "Documents" / "BossFlow" / "projects").glob("*/jobs_data.db"),
    ]
    sampled: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for db_path in db_candidates:
        if not db_path.exists() or db_path.stat().st_size < 40_000:
            continue
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT title, company, city, salary, exp, edu, desc FROM jobs WHERE length(trim(desc)) >= 25"
            ).fetchall()
            conn.close()
        except sqlite3.Error:
            continue

        records = [dict(r) for r in rows]
        rng.shuffle(records)
        count = 0
        for row in records:
            dedup = f"{row.get('company')}|{row.get('title')}"
            if dedup in seen_keys:
                continue
            seen_keys.add(dedup)
            row["domain"] = db_path.parent.name
            sampled.append(row)
            count += 1
            if count >= max_per_db:
                break
    return sampled


def build_prompt_records(max_real_per_db: int = 80, seed: int = 42) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    jds = [*CROSS_INDUSTRY_SEED_JDS, *load_real_local_jds(max_per_db=max_real_per_db, seed=seed)]
    rng.shuffle(jds)

    records: list[dict[str, Any]] = []

    # Task A2: Resume extraction prompts across all synthetic personas (with partial & empty catalogs)
    for idx, persona in enumerate(SYNTHETIC_PERSONAS):
        for cat_variant, suffix in ((persona["catalog"], "with_cat"), ([], "empty_cat")):
            messages, meta = build_resume_extract_messages(persona["cv"], catalog=cat_variant)
            records.append(
                {
                    "id": f"resume_extract_{idx}_{suffix}",
                    "task": "resume_extract",
                    "messages": messages,
                    "meta": meta,
                }
            )

    # Task A1: JD duty/requirement extraction prompts (75% domain-matched CV, 25% cross-domain mismatch CV)
    for idx, job in enumerate(jds):
        domain_hint = str(job.get("domain") or "").lower()
        if rng.random() < 0.75:
            if "cehua" in domain_hint or "策划" in str(job.get("title") or ""):
                persona = next(p for p in SYNTHETIC_PERSONAS if p["domain"] == "game_design")
            elif "产品" in domain_hint or "产品" in str(job.get("title") or ""):
                persona = next(p for p in SYNTHETIC_PERSONAS if p["domain"] == "product")
            elif domain_hint in {p["domain"] for p in SYNTHETIC_PERSONAS}:
                persona = next(p for p in SYNTHETIC_PERSONAS if p["domain"] == domain_hint)
            else:
                persona = SYNTHETIC_PERSONAS[0]
        else:
            persona = rng.choice(SYNTHETIC_PERSONAS)

        catalog = persona["catalog"] if rng.random() < 0.8 else []
        messages, meta = build_jd_extract_messages(job, persona["cv"], catalog=catalog)
        records.append(
            {
                "id": f"jd_extract_{idx}",
                "task": "jd_extract",
                "job": {k: job.get(k, "") for k in ("company", "title", "city", "salary", "exp", "edu", "desc")},
                "cv": persona["cv"],
                "messages": messages,
                "meta": meta,
            }
        )
    return records


def _call_teacher_llm(messages: list[dict[str, str]], api_key: str, api_base: str, model: str) -> str:
    resp = requests.post(
        f"{api_base.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"model": model, "messages": messages, "temperature": 0.15, "max_tokens": 3500},
        timeout=90,
    )
    resp.raise_for_status()
    return str(resp.json()["choices"][0]["message"]["content"])


def distill_datasets(
    prompt_file: Path,
    *,
    limit: int = 400,
    min_reward: float = 0.82,
    workers: int = 4,
) -> dict[str, int]:
    api_key, api_base, model = resolve_active_llm_config()
    if not api_key:
        raise RuntimeError("Teacher LLM API key is not configured. Configure an active LLM profile in BossFlow Settings first.")

    raw_records = [
        json.loads(line)
        for line in prompt_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ][:limit]

    accepted_sft: list[dict[str, Any]] = []
    grpo_pool: list[dict[str, Any]] = []
    rejected = 0

    def process_record(rec: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        outputs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        completion = _call_teacher_llm(rec["messages"], api_key, api_base, model)
        scores = score_completion(completion, rec["meta"])
        grpo_entry = {
            "id": rec["id"],
            "task": rec["task"],
            "prompt": rec["messages"],
            "meta_json": json.dumps(rec["meta"], ensure_ascii=False),
        }
        if scores["total"] >= min_reward and scores["grounding"] > 0:
            sft_entry = {
                "id": rec["id"],
                "task": rec["task"],
                "messages": [*rec["messages"], {"role": "assistant", "content": completion}],
                "reward": scores["total"],
            }
            outputs.append((sft_entry, grpo_entry))

            # Chain Task C (`job_structured_eval`) from high-quality extracted JD requirements!
            if rec["task"] == "jd_extract" and rec.get("job") and rec.get("cv"):
                extracted = parse_task_output("jd_extract", completion) or []
                if extracted:
                    eval_msgs, eval_meta = build_structured_eval_messages(rec["job"], rec["cv"], extracted)
                    eval_comp = _call_teacher_llm(eval_msgs, api_key, api_base, model)
                    eval_scores = score_completion(eval_comp, eval_meta)
                    eval_grpo = {
                        "id": f"eval_{rec['id']}",
                        "task": "job_structured_eval",
                        "prompt": eval_msgs,
                        "meta_json": json.dumps(eval_meta, ensure_ascii=False),
                    }
                    if eval_scores["total"] >= min_reward and eval_scores["grounding"] > 0:
                        eval_sft = {
                            "id": f"eval_{rec['id']}",
                            "task": "job_structured_eval",
                            "messages": [*eval_msgs, {"role": "assistant", "content": eval_comp}],
                            "reward": eval_scores["total"],
                        }
                        outputs.append((eval_sft, eval_grpo))
        return outputs

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(process_record, rec) for rec in raw_records]
        for idx, fut in enumerate(concurrent.futures.as_completed(futures), start=1):
            try:
                pairs = fut.result()
            except Exception as exc:
                rejected += 1
                print(f"[WARN] [{idx}/{len(raw_records)}] Teacher request failed: {exc}")
                continue
            if not pairs:
                rejected += 1
            for sft_item, grpo_item in pairs:
                accepted_sft.append(sft_item)
                grpo_pool.append(grpo_item)
            if idx % 20 == 0 or idx == len(raw_records):
                print(f"[PROGRESS] {idx}/{len(raw_records)} processed | accepted={len(accepted_sft)} | rejected={rejected}")

    random.Random(42).shuffle(accepted_sft)
    random.Random(42).shuffle(grpo_pool)
    holdout_size = max(10, int(len(grpo_pool) * 0.1)) if len(grpo_pool) >= 30 else max(1, len(grpo_pool) // 5)
    eval_holdout = grpo_pool[:holdout_size]
    grpo_train = grpo_pool[holdout_size:]

    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    for filename, rows in (
        ("sft_train.jsonl", accepted_sft),
        ("grpo_train.jsonl", grpo_train),
        ("eval_holdout.jsonl", eval_holdout),
    ):
        target = DATASETS_DIR / filename
        target.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""), encoding="utf-8")

    return {
        "sft_train": len(accepted_sft),
        "grpo_train": len(grpo_train),
        "eval_holdout": len(eval_holdout),
        "rejected": rejected,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="BossFlow local small model dataset builder & teacher distiller")
    parser.add_argument("--export-prompts", action="store_true", help="Sample real local JDs + cross-industry seeds into raw_prompts.jsonl")
    parser.add_argument("--distill", action="store_true", help="Distill SFT + GRPO datasets using active Teacher LLM with rejection sampling")
    parser.add_argument("--max-real-per-db", type=int, default=80)
    parser.add_argument("--limit", type=int, default=400)
    parser.add_argument("--min-reward", type=float, default=0.82)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    prompt_file = DATASETS_DIR / "raw_prompts.jsonl"

    if args.export_prompts or not prompt_file.exists():
        records = build_prompt_records(max_real_per_db=args.max_real_per_db)
        prompt_file.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
        print(f"[OK] Exported {len(records)} multi-task prompt records -> {prompt_file}")

    if args.distill:
        stats = distill_datasets(prompt_file, limit=args.limit, min_reward=args.min_reward, workers=args.workers)
        print(f"[OK] Distillation finished: {json.dumps(stats, ensure_ascii=False)}")


if __name__ == "__main__":
    main()

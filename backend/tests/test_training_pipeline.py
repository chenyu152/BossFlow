import json
import unittest

from backend.services import greeting_service, llm_evaluation_service
from training.build_dataset import build_prompt_records
from training.prompts import (
    build_jd_extract_messages,
    build_resume_extract_messages,
    build_structured_eval_messages,
)
from training.rewards import score_completion, trl_total_reward_func


class TrainingPipelineAndStructuredEvalTest(unittest.TestCase):
    def test_structured_eval_json_renders_compatible_report_and_greetings(self):
        job = {
            "company": "星海法务",
            "title": "数据合规法务专家",
            "city": "上海",
            "salary": "30-45K",
            "url": "https://www.zhipin.com/job_detail/test.html",
        }
        raw_small_model_output = (
            "---BOSSFLOW_STRUCTURED_EVAL---\n"
            + json.dumps(
                {
                    "coreDuties": ["负责出海业务 GDPR 与数据出境合规评估", "主导中英文商事合同合规审查"],
                    "hardThresholds": ["法学相关学历与法律职业资格证（A证）", "3年以上数据合规经验"],
                    "matchedEvidence": [
                        {
                            "requirement": "负责中英文商事合同审查",
                            "evidence": "5年跨国企业中英文商业合同审查与 GDPR 评估经验",
                            "strength": "直接匹配",
                        }
                    ],
                    "gapsAndRisks": ["CIPP/E 认证在当前简历中未提及，建议确认是否持有"],
                    "resumeTips": ["将跨国科技企业 GDPR 数据出境评估案例前置到第一段"],
                    "greetings": [
                        "您好，看到贵司招聘数据合规法务专家，我有5年跨国企业中英文合同审查与GDPR数据出境合规经验，已过法考A证，期待沟通。",
                        "您好，关注到星海法务的数据合规岗位，我长期负责出海隐私合规体系搭建与商事合同审核，经历与岗位职责高度契合，盼交流。",
                    ],
                    "score": 4.4,
                    "fitLevel": "High Fit",
                    "jdClarity": "structured",
                    "scoreReason": "核心职责与资质证据高度吻合。",
                    "recommendation": "匹配度高，建议直接沟通。",
                    "greetingReady": "yes",
                    "nextAction": "核对 CIPP/E 证书情况后发送打招呼消息。",
                },
                ensure_ascii=False,
            )
            + "\n---END_STRUCTURED_EVAL---"
        )

        extracted = llm_evaluation_service._extract_structured_eval_json(raw_small_model_output)
        self.assertIsNotNone(extracted)
        markdown = llm_evaluation_service.render_structured_eval_to_markdown(job, extracted)
        summary = llm_evaluation_service._parse_summary(markdown)
        self.assertEqual(summary["score"], 4.4)
        self.assertEqual(summary["fitLevel"], "High Fit")
        self.assertEqual(summary["jdClarity"], "structured")
        self.assertEqual(summary["greetingReady"], "yes")

        # Verify downstream greeting parser extracts both 80-char greetings cleanly
        options = greeting_service.extract_greeting_options(markdown)
        self.assertEqual(len(options), 2)
        self.assertIn("GDPR数据出境合规经验", options[0])

    def test_jd_extract_verifiable_reward_rewards_grounded_and_penalizes_hallucination(self):
        job = {
            "company": "潮汐科技",
            "title": "海外增长经理",
            "city": "深圳",
            "salary": "25-35K",
            "exp": "3-5年",
            "edu": "本科",
            "desc": "岗位职责：1. 负责欧美区 TikTok 广告投放与 ROI 归因复盘。任职要求：1. 至少熟悉 Meta Ads 或 TikTok Ads 其中一种后台；2. 有海外红人营销经验优先。",
        }
        cv = "# 个人简历\n## 工作经历\n- 负责北美区 TikTok 红人建联投放，季度 ROI 达 2.4"
        catalog = [
            {"canonicalKey": "tiktok-ad-placement", "capabilityName": "TikTok广告投放", "category": "skill"},
            {"canonicalKey": "roi-attribution-analysis", "capabilityName": "ROI归因分析", "category": "skill"},
        ]
        _, meta = build_jd_extract_messages(job, cv, catalog=catalog)

        good_output = (
            "---BOSSFLOW_REQUIREMENT_ASSESSMENT---\n"
            + json.dumps(
                [
                    {
                        "canonicalKey": "tiktok-ad-placement",
                        "capabilityName": "TikTok广告投放",
                        "label": "负责欧美区 TikTok 广告投放",
                        "jdRole": "responsibility",
                        "category": "skill",
                        "verificationMode": "experience_fact",
                        "importance": "required",
                        "requiredProficiency": "familiar",
                        "requiredProficiencySource": "熟悉",
                        "proficiencyApplicable": True,
                        "requirementGroupId": "ads-platform",
                        "requirementGroupMode": "any_of",
                        "requirementGroupLabel": "至少熟悉 Meta Ads 或 TikTok Ads 其中一种后台",
                        "minimumSatisfied": 1,
                        "jdQuote": "负责欧美区 TikTok 广告投放",
                        "candidateEvidenceRefs": [
                            {"sourceType": "cv", "quote": "负责北美区 TikTok 红人建联投放", "locator": "工作经历"}
                        ],
                        "coverageStatus": "partial",
                        "rationale": "简历有 TikTok 投放相关记录。",
                        "confidence": 0.92,
                    },
                    {
                        "canonicalKey": "meta-ads",
                        "capabilityName": "Meta Ads",
                        "label": "熟悉 Meta Ads 后台",
                        "jdRole": "qualification",
                        "category": "skill",
                        "verificationMode": "experience_fact",
                        "importance": "required",
                        "requiredProficiency": "familiar",
                        "requiredProficiencySource": "熟悉",
                        "proficiencyApplicable": True,
                        "requirementGroupId": "ads-platform",
                        "requirementGroupMode": "any_of",
                        "requirementGroupLabel": "至少熟悉 Meta Ads 或 TikTok Ads 其中一种后台",
                        "minimumSatisfied": 1,
                        "jdQuote": "至少熟悉 Meta Ads 或 TikTok Ads 其中一种后台",
                        "candidateEvidenceRefs": [],
                        "coverageStatus": "not_found",
                        "rationale": "当前简历未提及 Meta Ads。",
                        "confidence": 0.9,
                    },
                ],
                ensure_ascii=False,
            )
            + "\n---END_REQUIREMENT_ASSESSMENT---"
        )
        good_score = score_completion(good_output, meta)
        self.assertGreaterEqual(good_score["total"], 0.9)
        self.assertEqual(good_score["catalog"], 1.0)
        self.assertGreater(good_score["grounding"], 0.9)

        # Hallucinated CV quote must receive strict -1.0 grounding penalty
        hallucinated = good_output.replace("负责北美区 TikTok 红人建联投放", "曾在 Google 负责百万美金 Meta 投放")
        bad_score = score_completion(hallucinated, meta)
        self.assertEqual(bad_score["grounding"], -1.0)
        self.assertLess(bad_score["total"], 0.4)

        # TRL batch wrapper
        batch_scores = trl_total_reward_func(
            [[{"role": "assistant", "content": good_output}], hallucinated],
            [json.dumps(meta, ensure_ascii=False), json.dumps(meta, ensure_ascii=False)],
        )
        self.assertEqual(len(batch_scores), 2)
        self.assertGreater(batch_scores[0], batch_scores[1])

    def test_resume_and_structured_eval_rewards_catch_bad_lines_and_fabricated_metrics(self):
        cv = "# 个人简历\n## 求职意向\n- 期望城市：北京\n## 工作经历\n- 主导S&OP产销协同，呆滞库存率降低 14%"
        _, res_meta = build_resume_extract_messages(cv, catalog=[])
        # Line 3 is excluded preference; line 5 is valid
        valid_res = json.dumps(
            {
                "capabilities": [
                    {
                        "canonicalKey": "sop-ibp",
                        "label": "S&OP产销协同",
                        "category": "skill",
                        "userProficiency": "working",
                        "confidence": 0.95,
                        "lineNumbers": [5],
                    }
                ]
            },
            ensure_ascii=False,
        )
        self.assertGreaterEqual(score_completion(valid_res, res_meta)["total"], 0.9)

        invalid_line_res = valid_res.replace("[5]", "[3]")
        self.assertEqual(score_completion(invalid_line_res, res_meta)["grounding"], -1.0)

        job = {"company": "锐科", "title": "计划专家", "desc": "主导S&OP产销协同"}
        _, eval_meta = build_structured_eval_messages(job, cv, [])
        fabricated_eval = (
            "---BOSSFLOW_STRUCTURED_EVAL---\n"
            + json.dumps(
                {
                    "coreDuties": ["S&OP产销协同"],
                    "hardThresholds": [],
                    "matchedEvidence": [],
                    "gapsAndRisks": [],
                    "resumeTips": [],
                    "greetings": [
                        "您好，我曾将库存周转率提升 99%，非常适合贵司计划专家岗位，期待沟通交流。",
                        "您好，我有S&OP产销协同经验，曾使呆滞库存率降低 14%，期待与您进一步沟通。",
                    ],
                    "score": 4.0,
                    "fitLevel": "Worth Reviewing",
                    "jdClarity": "vague",
                    "recommendation": "建议沟通",
                    "greetingReady": "yes",
                    "nextAction": "发送问候",
                },
                ensure_ascii=False,
            )
            + "\n---END_STRUCTURED_EVAL---"
        )
        # 99% does not exist in JD or CV -> grounding penalty
        self.assertLess(score_completion(fabricated_eval, eval_meta)["grounding"], 0)

    def test_dataset_builder_exports_balanced_prompts_without_personal_cv(self):
        records = build_prompt_records(max_real_per_db=3)
        tasks = {r["task"] for r in records}
        self.assertIn("jd_extract", tasks)
        self.assertIn("resume_extract", tasks)
        self.assertGreaterEqual(len(records), 22)


if __name__ == "__main__":
    unittest.main()

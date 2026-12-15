import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.services import cv_service, pipeline_service, story_memory_service
from crawler.boss import BossCrawler
from crawler.db import upsert_jobs
from crawler.pipeline import process_one


class UxAndMemoryEnhancementsTest(unittest.TestCase):
    def test_empty_2byte_markdown_report_self_heals_from_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports_dir = root / "reports" / "jobs"
            reports_dir.mkdir(parents=True)
            md_path = reports_dir / "001-test-company-ai-pm-2026-12-14.md"
            json_path = md_path.with_suffix(".json")
            md_path.write_text("\n", encoding="utf-8")
            json_path.write_text(
                json.dumps(
                    {
                        "reportId": "001",
                        "sourceKey": "Agent:1",
                        "job": {
                            "company": "测试社交科技",
                            "title": "AI Agent产品经理",
                            "city": "北京",
                            "salary": "40-70K",
                            "url": "https://www.zhipin.com/job_detail/x.html",
                        },
                        "summary": {"score": None, "fitLevel": "", "recommendation": "", "greetingReady": ""},
                        "requirementAssessment": [
                            {
                                "canonicalKey": "agent-workflow",
                                "capabilityName": "Agent工作流设计",
                                "label": "负责企业级 Agent 工作流产品设计",
                                "jdRole": "responsibility",
                                "importance": "required",
                                "coverageStatus": "supported",
                                "candidateEvidenceRefs": [{"quote": "主导知识库与 Agent 编排落地"}],
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            fake_item = {
                "sourceKey": "Agent:1",
                "company": "测试社交科技",
                "title": "AI Agent产品经理",
                "reportId": "001",
                "reportPath": str(md_path),
                "llmScore": None,
            }
            patched_meta = {}
            with (
                patch.object(pipeline_service, "REPORTS_DIR", reports_dir),
                patch.object(pipeline_service, "find_pipeline_item", return_value=fake_item),
                patch.object(pipeline_service, "update_pipeline_item_metadata", side_effect=lambda _k, m: patched_meta.update(m)),
            ):
                res = pipeline_service.read_pipeline_report("Agent:1")

            self.assertTrue(res["healedFromJson"])
            self.assertIn("# 岗位精评估", res["content"])
            self.assertIn("Agent工作流设计", res["content"])
            self.assertGreater(len(md_path.read_text(encoding="utf-8")), 200)
            self.assertIsNotNone(patched_meta.get("llmScore"))

    def test_sibling_project_cv_fallback_reads_latest_without_mutating_new_direction(self):
        with tempfile.TemporaryDirectory() as tmp:
            projects_dir = Path(tmp) / "projects"
            p_main = projects_dir / "产品经理"
            p_new = projects_dir / "Agent"
            (p_main / "workspace").mkdir(parents=True)
            (p_new / "workspace").mkdir(parents=True)
            (p_main / "config.json").write_text("{}", encoding="utf-8")
            (p_new / "config.json").write_text("{}", encoding="utf-8")
            (p_main / "workspace" / "cv.md").write_text("# 个人简历\n- 5年产品经验，硕士", encoding="utf-8")

            new_cv_path = p_new / "workspace" / "cv.md"
            text, source_proj = cv_service.read_effective_cv(new_cv_path)
            self.assertEqual(source_proj, "产品经理")
            self.assertIn("5年产品经验", text)
            self.assertFalse(new_cv_path.exists())

    def test_streaming_upsert_returns_ids_and_registers_persisted_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "jobs.db"
            cleaned = process_one(
                {
                    "title": "AI Agent 架构师",
                    "company": "星辰科技",
                    "city": "上海",
                    "salary": "40-60K",
                    "desc": "负责多智能体架构演进",
                    "security_id": "sec-1",
                }
            )
            stats = upsert_jobs([cleaned], db_path)
            self.assertEqual(stats["inserted"], 1)
            row_id = stats["id_by_key"][cleaned["_key"]]
            self.assertGreater(row_id, 0)

            crawler = BossCrawler(profile_dir=Path(tmp) / "prof")
            crawler.register_persisted_job("enc-999", cleaned["_key"], row_id)
            self.assertEqual(
                crawler._existing_db_id({"encrypt_job_id": "enc-999", "job_name": "AI Agent 架构师", "company": "星辰科技", "city": "上海"}),
                row_id,
            )

    def test_obsidian_vault_markdown_memory_preserves_body_verbatim_on_ai_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault_root = Path(tmp) / "MyObsidianVault"
            (vault_root / ".obsidian").mkdir(parents=True)
            stories_dir = vault_root / "Career" / "Stories"
            fake_projects = Path(tmp) / "BossFlowData" / "projects"
            fake_projects.mkdir(parents=True)

            with patch.object(story_memory_service, "PROJECTS_DIR", fake_projects):
                saved_settings = story_memory_service.save_memory_settings(str(stories_dir))
                self.assertTrue(saved_settings["isObsidianVault"])
                self.assertEqual(saved_settings["obsidianVaultName"], "MyObsidianVault")

                original_body = "# 字节 AI PM 一面复盘\n\n面试官追问了 [[RAG检索评估]] 与 badcase 归因闭环，我重点讲了混合检索重排将召回提升至 86%。 #面后复盘"
                created = story_memory_service.create_memory_note(
                    {
                        "title": "字节 AI PM 一面复盘",
                        "body": original_body,
                        "kind": "interview_debrief",
                        "company": "字节跳动",
                    }
                )
                note = created["note"]
                self.assertIn("obsidian://open?vault=MyObsidianVault", note["obsidianUri"])
                self.assertIn("RAG检索评估", note["wikilinks"])

                fake_llm_json = json.dumps(
                    {
                        "suggestedTitle": "字节 AI PM 一面复盘",
                        "aiSummary": "复盘 RAG 混合检索与重排将召回率提升至 86% 的深水区追问。",
                        "tags": ["RAG", "重排优化"],
                        "capabilities": ["rag", "reranking"],
                        "situation": "企业知识库长文档检索召回偏低",
                        "task": "构建评测集并提升召回准确率",
                        "action": "引入混合检索与 Cross-Encoder 重排",
                        "result": "检索召回准确率提升至 86%",
                    },
                    ensure_ascii=False,
                )
                with (
                    patch("backend.services.llm_evaluation_service._call_llm", return_value=fake_llm_json),
                    patch("backend.services.evidence_service.read_capability_catalog", return_value=[]),
                ):
                    indexed = story_memory_service.extract_memory_index(note["id"])

                updated_note = indexed["note"]
                self.assertEqual(updated_note["body"].strip(), original_body.strip())
                self.assertIn("rag", updated_note["capabilities"])
                self.assertEqual(updated_note["star"]["result"], "检索召回准确率提升至 86%")


if __name__ == "__main__":
    unittest.main()

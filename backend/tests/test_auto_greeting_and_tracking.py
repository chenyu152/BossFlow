import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.schemas.greeting import BatchAutoGreetingRequest
from backend.services import (
    account_activity_service,
    crawler_service,
    greeting_prepare_service,
    greeting_service,
    job_service,
    pipeline_service,
    project_service,
    workspace_service,
)
from crawler import db as crawler_db


class AutoGreetingAndTrackingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.projects_root = Path(self.temp_dir.name) / "projects"
        self.project_dir = self.projects_root / "Agent"
        (self.project_dir / "workspace" / "data").mkdir(parents=True)
        (self.project_dir / "workspace" / "reports" / "jobs").mkdir(parents=True)
        (self.project_dir / "config.json").write_text("{}", encoding="utf-8")
        (self.project_dir / "cv.md").write_text(
            "# 个人简历\n- 熟悉 LangGraph 多智能体编排与 RAG 评测体系落地\n- 具备 Python 后端与 Agent 工具调用工程经验\n",
            encoding="utf-8",
        )
        self.db_path = self.project_dir / "jobs_data.db"
        self._init_jobs_db()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _init_jobs_db(self):
        conn = crawler_db.connect(self.db_path)
        conn.executemany(
            """
            INSERT INTO jobs (id, job_key, title, company, city, salary, avg, tier, exp, edu, cats_json, desc, url, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    9,
                    "enc009",
                    "agent开发（薪资open）",
                    "北京某小型人工智能公司",
                    "北京",
                    "65-90K",
                    77.5,
                    "通用",
                    "3-5年",
                    "本科",
                    '["AI Agent"]',
                    "负责企业级 Agent 编排、工具调用与 RAG 检索增强系统建设。",
                    "https://www.zhipin.com/job_detail/enc009.html",
                    "2026-12-14 10:00:00",
                    "2026-12-14 10:00:00",
                ),
                (
                    10,
                    "enc010",
                    "AI产品经理（agent）",
                    "作业帮",
                    "北京",
                    "40-70K",
                    55.0,
                    "通用",
                    "3-5年",
                    "本科",
                    '["AI产品"]',
                    "负责教育场景 Agent 产品规划。",
                    "https://www.zhipin.com/job_detail/enc010.html",
                    "2026-12-14 11:00:00",
                    "2026-12-14 11:00:00",
                ),
            ],
        )
        conn.commit()
        conn.close()

    def test_selecting_historical_2byte_report_self_heals_explicit_mapping_greeting(self):
        report_md = self.project_dir / "workspace" / "reports" / "jobs" / "009-agent.md"
        report_json = report_md.with_suffix(".json")
        # Simulate historical 2-byte empty markdown report
        report_md.write_text("\n", encoding="utf-8")
        report_json.write_text(
            json.dumps(
                {
                    "reportId": "009",
                    "sourceKey": "Agent:9",
                    "company": "北京某小型人工智能公司",
                    "title": "agent开发（薪资open）",
                    "summary": {"score": None, "fitLevel": "", "recommendation": "", "greetingReady": ""},
                    "requirementAssessment": [
                        {
                            "capabilityName": "LangGraph Agent编排",
                            "label": "负责 Multi-Agent 编排框架开发",
                            "importance": "required",
                            "coverageStatus": "not_found",
                            "candidateEvidenceRefs": [],
                        },
                        {
                            "capabilityName": "RAG检索与评测",
                            "label": "构建高准确率 RAG 管线",
                            "importance": "required",
                            "coverageStatus": "not_found",
                            "candidateEvidenceRefs": [],
                        },
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        with (
            patch.object(project_service, "PROJECTS_DIR", self.projects_root),
            workspace_service.project_workspace("Agent"),
        ):
            pipeline_service.add_jobs_to_pipeline("Agent", [9])
            pipeline_service.update_pipeline_item_metadata(
                "Agent:9",
                {"reportId": "009", "reportPath": str(report_md)},
            )

            # Directly reading greeting draft (without opening View Report first) must self-heal .md and extract greeting!
            draft_resp = greeting_service.read_greeting_draft("Agent:9")

        draft = draft_resp["draft"]
        self.assertTrue(len(report_md.read_text(encoding="utf-8")) > 100)
        self.assertGreaterEqual(len(draft["draftOptions"]), 2)
        self.assertIn("您好，我有", draft["draftText"])
        self.assertIn("契合贵司", draft["draftText"])
        self.assertTrue("LangGraph" in draft["draftText"] or "RAG" in draft["draftText"])

    def test_extended_communication_stages_and_query_jobs_enrichment(self):
        fake_account_db = Path(self.temp_dir.name) / "empty_account.db"
        with (
            patch.object(project_service, "PROJECTS_DIR", self.projects_root),
            patch.object(account_activity_service, "ACCOUNT_ACTIVITY_DB", fake_account_db),
            workspace_service.project_workspace("Agent"),
        ):
            pipeline_service.add_jobs_to_pipeline("Agent", [9])
            updated = pipeline_service.update_pipeline_item_status("Agent:9", "replied")
            item9 = updated["pending"][0]
            self.assertEqual(item9["decisionStatus"], "replied")
            self.assertTrue(item9["communicated"])
            self.assertTrue(bool(item9["greetedAt"]))

            jobs_resp = job_service.query_jobs(self.project_dir)

        by_id = {row["id"]: row for row in jobs_resp["items"]}
        self.assertTrue(by_id[9]["communicated"])
        self.assertEqual(by_id[9]["communicationStage"], "replied")
        self.assertFalse(by_id[10]["communicated"])
        self.assertEqual(by_id[10]["communicationStage"], "uncontacted")

    def test_auto_greet_browser_modes_and_circuit_breaker(self):
        item = {
            "sourceKey": "Agent:9",
            "project": "Agent",
            "jobId": 9,
            "company": "北京某小型人工智能公司",
            "title": "agent开发（薪资open）",
            "url": "https://www.zhipin.com/job_detail/enc009.html",
        }

        class FakeStates:
            is_displayed = True

        class FakeElement:
            def __init__(self, text="", on_click=None):
                self.text = text
                self.states = FakeStates()
                self.clicks = 0
                self.value = ""
                self.inputs = []
                self._on_click = on_click

            def click(self, timeout=0):
                self.clicks += 1
                if self._on_click:
                    self._on_click()
                return self

            def input(self, val, clear=False):
                self.inputs.append((val, clear))
                self.value = val
                return self

        def make_page(button_text="立即沟通", extra_body="", has_send_btn=True):
            entry = FakeElement(button_text)
            chat_input = FakeElement("")
            send_btn = FakeElement("发送", on_click=lambda: setattr(chat_input, "value", ""))

            class FakePage:
                url = item["url"]

                def get(self, _u):
                    return None

                def eles(self, locator, timeout=None):
                    if "立即沟通" in locator or "继续沟通" in locator:
                        return [entry]
                    if "发送" in locator:
                        return [send_btn] if has_send_btn else []
                    return []

                def ele(self, locator, timeout=None):
                    if locator == "#chat-input":
                        return chat_input
                    return None

                def run_js(self, script):
                    if "document.body?.innerText" in script:
                        return f"{item['company']} {item['title']} {extra_body}"
                    if "#chat-input" in script:
                        return chat_input.value
                    return False

            return FakePage(), entry, chat_input, send_btn

        with patch.object(greeting_prepare_service.time, "sleep", return_value=None):
            # Case 1: Un-evaluated sea-apply -> clicks `立即沟通` ONLY, sends BOSS platform default greeting
            page1, entry1, input1, send1 = make_page("立即沟通")
            res1 = greeting_prepare_service._auto_greet_single_job_on_page(
                page1, item, custom_message="", skip_if_existing=True
            )
            self.assertEqual(res1["status"], "platform_greeted")
            self.assertEqual(res1["method"], "platform_default")
            self.assertEqual(entry1.clicks, 1)
            self.assertEqual(input1.value, "")
            self.assertEqual(send1.clicks, 0)

            # Case 2: Evaluated job -> clicks `立即沟通`, fills `#chat-input`, and clicks `发送`
            page2, entry2, input2, send2 = make_page("立即沟通")
            custom = "您好，我有LangGraph编排与RAG评测经验，契合贵司对Multi-Agent开发的要求，期待进一步沟通。"
            res2 = greeting_prepare_service._auto_greet_single_job_on_page(
                page2, item, custom_message=custom, skip_if_existing=True
            )
            self.assertEqual(res2["status"], "auto_sent")
            self.assertEqual(res2["method"], "custom_auto")
            self.assertEqual(res2["sentMessage"], custom)
            self.assertEqual(entry2.clicks, 1)
            self.assertEqual(input2.inputs, [(custom, True)])
            self.assertEqual(send2.clicks, 1)

            # Case 3: Existing conversation (`继续沟通`) -> skips without clicking!
            page3, entry3, _, _ = make_page("继续沟通")
            res3 = greeting_prepare_service._auto_greet_single_job_on_page(
                page3, item, custom_message=custom, skip_if_existing=True
            )
            self.assertEqual(res3["status"], "already_communicated")
            self.assertEqual(res3["method"], "platform_existing")
            self.assertEqual(entry3.clicks, 0)

            # Case 4: Safety circuit breaker on daily limit or verification
            page4, _, _, _ = make_page("立即沟通", extra_body="今日沟通人数已达上限")
            with self.assertRaises(greeting_prepare_service.GreetingCircuitBreakerError):
                greeting_prepare_service._auto_greet_single_job_on_page(
                    page4, item, custom_message="", skip_if_existing=True
                )

            # Case 5: Closed job returns job_closed instead of generic failure
            page5, entry5, _, _ = make_page("立即沟通", extra_body="职位已关闭")
            res5 = greeting_prepare_service._auto_greet_single_job_on_page(
                page5, item, custom_message="", skip_if_existing=True
            )
            self.assertEqual(res5["status"], "job_closed")
            self.assertEqual(entry5.clicks, 0)

    def test_halved_delay_defaults_closed_persistence_pin_batch_delete_and_auto_eval(self):
        # 1. Default batch delay is halved to 5~10s
        req = BatchAutoGreetingRequest(project="Agent")
        self.assertEqual(req.minDelaySeconds, 5)
        self.assertEqual(req.maxDelaySeconds, 10)

        fake_account_db = Path(self.temp_dir.name) / "empty_account2.db"
        with (
            patch.object(project_service, "PROJECTS_DIR", self.projects_root),
            patch.object(account_activity_service, "ACCOUNT_ACTIVITY_DB", fake_account_db),
            workspace_service.project_workspace("Agent"),
        ):
            pipeline_service.add_jobs_to_pipeline("Agent", [9, 10])

            # 2. Closed job detected during greeting writes back to jobs_data.db AND pipeline.md
            marked = job_service.mark_job_closed_in_db(self.project_dir, 9, "https://www.zhipin.com/job_detail/enc009.html")
            self.assertTrue(marked)
            greeting_service.record_auto_greeting_result(
                "Agent:9",
                status="job_closed",
                method="none",
                error="岗位已关闭",
            )
            jobs_after = {r["id"]: r for r in job_service.query_jobs(self.project_dir)["items"]}
            self.assertEqual(jobs_after[9]["liveStatus"], "closed")
            self.assertEqual(jobs_after[9]["recruitmentObservationStatus"], "closed_observed")

            pipe_after = pipeline_service.read_pipeline()
            by_sk = {it["sourceKey"]: it for it in pipe_after["pending"]}
            self.assertEqual(by_sk["Agent:9"]["liveStatus"], "closed")
            self.assertEqual(by_sk["Agent:10"]["firstSeen"], "2026-12-14 11:00:00")

            # 3. Pin & batch delete
            pin_res = pipeline_service.set_pipeline_items_pinned(["Agent:10"], True)
            by_sk_pin = {it["sourceKey"]: it for it in pin_res["pending"]}
            self.assertTrue(by_sk_pin["Agent:10"]["pinned"])
            self.assertFalse(by_sk_pin["Agent:9"]["pinned"])

            del_res = pipeline_service.batch_delete_pipeline_items(["Agent:9", "Agent:10"])
            self.assertEqual(del_res["deletedCount"], 2)
            self.assertEqual(len(del_res["pending"]), 0)

            # 4. Auto-shortlisting high-fit jobs queues background LLM fine evaluation
            with (
                patch.object(
                    crawler_service,
                    "score_jobs",
                    return_value={"results": [{"jobId": 10, "score": 4.3, "fitLevel": "优先查看"}]},
                ),
                patch.object(crawler_service, "enqueue_auto_llm_evaluations", return_value=1) as mock_enqueue,
            ):
                shortlisted = crawler_service._auto_score_and_shortlist("Agent", [10], auto_shortlist=True)
                self.assertEqual(shortlisted, 1)
                mock_enqueue.assert_called_once_with("Agent", ["Agent:10"], task_manager=None)


if __name__ == "__main__":
    unittest.main()

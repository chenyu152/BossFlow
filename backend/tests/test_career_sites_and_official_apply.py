from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.schemas.career_sites import (
    CareerSiteUpsertRequest,
    OfficialApplyAiFillRequest,
    OfficialApplyOpenRequest,
)
from backend.services.career_site_service import (
    _extract_jobs_from_json_payload,
    delete_career_site,
    list_career_sites,
    sync_career_sites_now,
    upsert_career_site,
)
from backend.services.job_service import query_jobs
from backend.services.official_apply_service import (
    ai_assist_fill_official_form,
    open_official_apply_session,
)
from backend.services.pipeline_service import add_jobs_to_pipeline, read_pipeline
from backend.services.workspace_service import project_workspace


class _FakeHttpResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 300

    def raise_for_status(self) -> None:
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


class _FakeCareerHttpSession:
    def get(self, url: str, params=None, headers=None, timeout=15):
        if "post/Query" in url:
            kw = (params or {}).get("keyword", "")
            page_idx = int((params or {}).get("pageIndex", 1))
            if page_idx > 1:
                return _FakeHttpResponse({"Data": {"Posts": []}})
            return _FakeHttpResponse(
                {
                    "Data": {
                        "Posts": [
                            {
                                "PostId": "1001",
                                "RecruitPostName": f"AI Agent 研发工程师 ({kw})",
                                "LocationName": "深圳",
                                "Responsibility": "负责大模型 Agent 架构设计与工具调用研发",
                                "LastUpdateTime": "2026年12月20日",
                                "PostURL": "https://careers.tencent.com/jobdesc.html?postId=1001",
                            },
                            {
                                "PostId": "1002",
                                "RecruitPostName": "海外游戏社区内容运营",
                                "LocationName": "深圳",
                                "Responsibility": "负责社区日常运营与活动策划",
                            },
                            {
                                "PostId": "1003",
                                "RecruitPostName": "电话客服专员",
                                "LocationName": "深圳",
                                "Responsibility": "负责客户咨询接待",
                            },
                            {
                                "PostId": "1004",
                                "RecruitPostName": "AI Agent 算法工程师",
                                "LocationName": "哈尔滨",
                                "Responsibility": "负责多智能体协同",
                            },
                        ]
                    }
                }
            )
        if "post/ByPostId" in url:
            post_id = str((params or {}).get("postId") or "")
            if post_id == "9999":
                return _FakeHttpResponse({"Data": None})
            return _FakeHttpResponse(
                {
                    "Data": {
                        "PostId": post_id,
                        "RecruitPostName": "AI Agent 研发工程师",
                        "LastUpdateTime": "2026年12月20日",
                        "Responsibility": "1. 负责企业级 AI Agent 核心框架与 RAG 检索系统研发。",
                        "Requirement": "1. 熟练掌握 Python、LLM 应用开发与 LangGraph。",
                        "RequireWorkYearsName": "3年以上",
                        "PostURL": f"https://careers.tencent.com/jobdesc.html?postId={post_id}",
                    }
                }
            )
        raise AssertionError(f"Unexpected GET {url}")

    def post(self, url: str, json=None, headers=None, timeout=15):
        if "/api/v1/csrf/token" in url:
            return _FakeHttpResponse({"code": 0, "data": {"token": "fake-csrf"}})
        if "/api/v1/search/job/posts" in url:
            return _FakeHttpResponse(
                {
                    "code": 0,
                    "data": {
                        "job_post_list": [
                            {
                                "id": "75001",
                                "title": "高级 AI Agent 应用工程师",
                                "description": "构建智能硬件配套 Agent 系统",
                                "requirement": "熟悉 Python、Agent 工作流与工具编排",
                                "city_info": {"name": "深圳"},
                            },
                            {
                                "id": "75002",
                                "title": "跨境电商客服主管",
                                "description": "负责售后客服团队管理",
                                "requirement": "3年客服经验",
                                "city_info": {"name": "深圳"},
                            },
                        ]
                    },
                }
            )
        raise AssertionError(f"Unexpected POST {url}")


class _FakeApplyTab:
    def __init__(self, inspection_result: dict):
        self.inspection_result = inspection_result
        self.last_fill_payload: list[dict] = []
        self.url = inspection_result.get("currentUrl", "")

    def run_js(self, script: str):
        if "data-bossflow-field-idx" in script and "location.href" in script:
            return self.inspection_result
        if "setNativeValue" in script:
            marker = "})("
            raw_arg = script.split(marker, 1)[1].rsplit(")", 1)[0]
            fills = json.loads(raw_arg)
            existing_by_idx = {f["idx"]: f for f in self.inspection_result.get("fields", [])}
            filled_labels = []
            skipped_prefilled = 0
            for entry in fills:
                field = existing_by_idx.get(entry["idx"])
                if not field:
                    continue
                if field.get("hasValue"):
                    skipped_prefilled += 1
                    continue
                self.last_fill_payload.append(entry)
                filled_labels.append(entry.get("label") or "")
            return {
                "filledCount": len(self.last_fill_payload),
                "skippedPreFilled": skipped_prefilled,
                "filledLabels": filled_labels,
            }
        raise AssertionError("Unexpected JS script")


class CareerSitesAndOfficialApplyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.projects_root = Path(self.temp_dir.name) / "projects"
        self.project_name = "agent_dir"
        self.project_dir = self.projects_root / self.project_name
        (self.project_dir / "workspace" / "data").mkdir(parents=True, exist_ok=True)

        config = {
            "keywords": ["AI Agent"],
            "cities": {"深圳": "101280600", "北京": "101010100"},
            "relevance_keywords": ["Agent", "大模型"],
            "blacklist_keywords": ["客服", "运营"],
            "auto_shortlist": False,
        }
        (self.project_dir / "config.json").write_text(
            json.dumps(config, ensure_ascii=False),
            encoding="utf-8",
        )
        (self.project_dir / "workspace" / "cv.md").write_text(
            "# 张三\n\n- 手机：13812345678\n- 邮箱：zhangsan@example.com\n- GitHub：https://github.com/zhangsan-ai\n\n"
            "## 项目经历\n- 主导企业级 Python AI Agent 与 LangGraph 编排平台研发。\n",
            encoding="utf-8",
        )

        self.patcher_projects = mock.patch("backend.services.project_service.PROJECTS_DIR", self.projects_root)
        self.patcher_projects.start()

    def tearDown(self) -> None:
        self.patcher_projects.stop()
        self.temp_dir.cleanup()

    def test_career_site_sync_reuses_direction_filters_and_tags_official_sources(self) -> None:
        upsert_career_site(
            CareerSiteUpsertRequest(
                project=self.project_name,
                id="tencent",
                name="腾讯招聘",
                company="腾讯",
                connector="tencent",
                listUrl="https://careers.tencent.com/search.html",
            )
        )
        upsert_career_site(
            CareerSiteUpsertRequest(
                project=self.project_name,
                id="anker",
                name="安克创新招聘",
                company="安克创新",
                connector="feishu",
                listUrl="https://anker-in.jobs.feishu.cn/index",
            )
        )

        listed = list_career_sites(self.project_name)
        self.assertEqual(len(listed["sites"]), 2)
        self.assertEqual(listed["directionFilters"]["blacklistKeywords"], ["客服", "运营"])

        fake_http = _FakeCareerHttpSession()
        with project_workspace(self.project_name):
            summary = sync_career_sites_now(
                self.project_name,
                http_session=fake_http,
            )

            # Tencent had 4 posts (1深圳Agent admitted; 1运营 + 1客服 + 1哈尔滨 filtered = 3 filtered)
            # Anker had 2 posts (1深圳Agent admitted; 1客服 filtered = 1 filtered)
            self.assertEqual(summary["sitesChecked"], 2)
            self.assertEqual(summary["discovered"], 6)
            self.assertEqual(summary["filteredOut"], 4)
            self.assertEqual(summary["admitted"], 2)
            self.assertEqual(summary["inserted"], 2)

            all_jobs = query_jobs(self.project_dir)
            self.assertEqual(all_jobs["total"], 2)
            titles = {item["title"] for item in all_jobs["items"]}
            self.assertTrue(all("客服" not in t and "运营" not in t for t in titles))
            self.assertTrue(all(item["isOfficial"] for item in all_jobs["items"]))

            tencent_only = query_jobs(self.project_dir, sources=["official:tencent"])
            self.assertEqual(tencent_only["total"], 1)
            self.assertEqual(tencent_only["items"][0]["sourceLabel"], "腾讯官网")
            self.assertEqual(tencent_only["items"][0]["postedAt"], "2026-12-20")

            # Seed an older Tencent job (9999) that will be missing in next sync and returns Data=None on ByPostId
            from crawler.db import upsert_jobs
            upsert_jobs(
                [
                    {
                        "title": "AI Agent 架构师（已下线测试）",
                        "company": "腾讯",
                        "city": "深圳",
                        "salary": "薪资面议",
                        "avg": 0,
                        "tier": "<8K",
                        "exp": "",
                        "edu": "",
                        "cats": ["通用"],
                        "kw": [],
                        "desc": "测试下线岗位",
                        "url": "https://careers.tencent.com/jobdesc.html?postId=9999",
                        "posted_at": "2026-11-01",
                        "_key": "official:tencent:9999",
                        "_source": "official:tencent",
                    }
                ],
                str(self.project_dir / "jobs_data.db"),
            )
            sync_career_sites_now(self.project_name, site_ids=["tencent"], http_session=fake_http)
            after_close = query_jobs(self.project_dir, sources=["official:tencent"])
            closed_row = next(j for j in after_close["items"] if "9999" in j["url"])
            self.assertEqual(closed_row["liveStatus"], "closed")

            boss_only = query_jobs(self.project_dir, sources=["boss"])
            self.assertEqual(boss_only["total"], 0)

            # Adding official job to candidate pipeline preserves source & sourceLabel
            added = add_jobs_to_pipeline(self.project_name, [tencent_only["items"][0]["id"]])
            self.assertEqual(added["added"], 1)
            pipe = read_pipeline()
            self.assertTrue(pipe["pending"][0]["isOfficial"])
            self.assertEqual(pipe["pending"][0]["sourceLabel"], "腾讯官网")

        after_del = delete_career_site(self.project_name, "anker")
        self.assertEqual(len(after_del["sites"]), 1)

    def test_json_payload_extractor_handles_generic_spa_xhr_structures(self) -> None:
        out: list[dict] = []
        sample_xhr = {
            "code": 0,
            "data": {
                "list": [
                    {
                        "positionId": "XM-889",
                        "positionName": "大模型 Agent 算法工程师",
                        "workLocation": "北京",
                        "jobDuty": "负责小米端云协同 Agent 研发",
                        "jobRequirement": "熟悉大模型微调与强化学习",
                        "detailUrl": "/jobs/XM-889",
                    }
                ]
            },
        }
        _extract_jobs_from_json_payload(sample_xhr, "https://hr.xiaomi.com/jobs", out)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["id"], "XM-889")
        self.assertEqual(out[0]["city"], "北京")
        self.assertEqual(out[0]["url"], "https://hr.xiaomi.com/jobs/XM-889")
        self.assertIn("端云协同", out[0]["desc"])

    def test_official_apply_detects_login_ready_and_on_demand_ai_fill_only_blanks(self) -> None:
        # 1. Login required -> prompts user to log in themselves
        login_tab = _FakeApplyTab(
            {
                "currentUrl": "https://careers.tencent.com/login",
                "pageTitle": "登录",
                "loginDetected": True,
                "applyButtonVisible": False,
                "fields": [],
            }
        )
        res_login = open_official_apply_session(
            OfficialApplyOpenRequest(
                project=self.project_name,
                url="https://careers.tencent.com/jobdesc.html?postId=1001",
            ),
            tab_provider=lambda _url, _recheck: login_tab,
        )
        self.assertEqual(res_login["state"], "login_required")
        self.assertFalse(res_login["promptAiFill"])
        self.assertEqual(login_tab.last_fill_payload, [])

        # 2. Portal already remembers online resume (no blank fields) -> ready for human submit
        ready_tab = _FakeApplyTab(
            {
                "currentUrl": "https://anker-in.jobs.feishu.cn/index/position/75001/apply",
                "pageTitle": "投递简历",
                "loginDetected": False,
                "applyButtonVisible": True,
                "fields": [
                    {"idx": 0, "label": "姓名", "placeholder": "", "tagName": "input", "type": "text", "hasValue": True},
                    {"idx": 1, "label": "手机号", "placeholder": "", "tagName": "input", "type": "tel", "hasValue": True},
                ],
            }
        )
        res_ready = open_official_apply_session(
            OfficialApplyOpenRequest(
                project=self.project_name,
                url="https://anker-in.jobs.feishu.cn/index/position/75001/detail",
            ),
            tab_provider=lambda _url, _recheck: ready_tab,
        )
        self.assertEqual(res_ready["state"], "ready_for_human")
        self.assertFalse(res_ready["promptAiFill"])
        self.assertEqual(res_ready["filledFieldCount"], 2)

        # 3. First-time portal form has blank fields -> asks whether to use AI assist, does NOT auto-fill on open
        form_tab = _FakeApplyTab(
            {
                "currentUrl": "https://talent.lenovo.com.cn/apply/99",
                "pageTitle": "完善简历",
                "loginDetected": False,
                "applyButtonVisible": False,
                "fields": [
                    {"idx": 0, "label": "姓名", "placeholder": "", "tagName": "input", "type": "text", "hasValue": True},
                    {"idx": 1, "label": "手机号", "placeholder": "请输入手机号", "tagName": "input", "type": "tel", "hasValue": False},
                    {"idx": 2, "label": "邮箱", "placeholder": "请输入邮箱", "tagName": "input", "type": "email", "hasValue": False},
                    {"idx": 3, "label": "身份证号", "placeholder": "", "tagName": "input", "type": "text", "hasValue": False},
                ],
            }
        )
        res_empty = open_official_apply_session(
            OfficialApplyOpenRequest(
                project=self.project_name,
                url="https://talent.lenovo.com.cn/apply/99",
            ),
            tab_provider=lambda _url, _recheck: form_tab,
        )
        self.assertEqual(res_empty["state"], "has_empty_fields")
        self.assertTrue(res_empty["promptAiFill"])
        self.assertEqual(res_empty["emptyFieldCount"], 3)
        # Crucially, opening never fills anything automatically!
        self.assertEqual(form_tab.last_fill_payload, [])

        # 4. User explicitly clicks "AI 辅助填写空白项" -> fills ONLY blank fields present in cv.md, never overwrites idx=0, leaves unknown ID card blank
        fill_res = ai_assist_fill_official_form(
            OfficialApplyAiFillRequest(project=self.project_name),
            tab_getter=lambda: form_tab,
            field_mapper=lambda cv_text, empty_fields, _info: [
                {"idx": 0, "label": "姓名", "value": "试图覆盖已有姓名"},
                {"idx": 1, "label": "手机号", "value": "13812345678"},
                {"idx": 2, "label": "邮箱", "value": "zhangsan@example.com"},
            ],
        )
        self.assertEqual(fill_res["filledCount"], 2)
        self.assertEqual(fill_res["filledLabels"], ["手机号", "邮箱"])
        self.assertEqual([item["idx"] for item in form_tab.last_fill_payload], [1, 2])


if __name__ == "__main__":
    unittest.main()

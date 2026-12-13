import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from crawler.db import (
    init_db,
    load_existing_job_index,
    touch_existing_jobs,
    upsert_jobs,
)
from crawler.boss import BossCrawler, collect_api_responses
from crawler.pipeline import process_one


class CrawlerSecurityIdTest(unittest.TestCase):
    def test_pipeline_and_database_preserve_security_id(self):
        job = process_one(
            {
                "title": "Agent 开发工程师",
                "company": "示例公司",
                "city": "深圳市",
                "salary": "20-30K",
                "desc": "负责 Agent 平台开发",
                "security_id": "security-123",
            },
            cat_rules={"Agent": ["Agent"]},
            min_salary=0,
        )
        self.assertIsNotNone(job)
        self.assertEqual(job["security_id"], "security-123")

        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "jobs.db"
            upsert_jobs([job], db_path)
            conn = sqlite3.connect(db_path)
            try:
                saved = conn.execute("SELECT security_id FROM jobs").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(saved, "security-123")

    def test_existing_database_is_migrated_with_security_id_column(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "legacy.db"
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    """
                    CREATE TABLE jobs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        job_key TEXT NOT NULL UNIQUE,
                        title TEXT NOT NULL,
                        company TEXT NOT NULL,
                        city TEXT,
                        salary TEXT,
                        avg REAL DEFAULT 0,
                        tier TEXT,
                        exp TEXT,
                        edu TEXT,
                        cats_json TEXT,
                        kw_json TEXT,
                        desc TEXT,
                        url TEXT,
                        source TEXT DEFAULT 'boss',
                        first_seen TEXT,
                        last_seen TEXT,
                        crawled_at TEXT,
                        is_new INTEGER DEFAULT 0,
                        raw_json TEXT
                    )
                    """
                )
                init_db(conn)
                columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
            finally:
                conn.close()
            self.assertIn("security_id", columns)

    def test_known_job_can_skip_detail_and_refresh_seen_time(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "jobs.db"
            job = process_one(
                {
                    "title": "Agent 开发工程师",
                    "company": "示例公司",
                    "city": "深圳",
                    "salary": "20-30K",
                    "desc": "旧详情内容",
                    "url": "https://www.zhipin.com/job_detail/encrypt-123.html",
                    "security_id": "security-123",
                },
                min_salary=0,
            )
            upsert_jobs([job], db_path)

            index = load_existing_job_index(db_path)
            crawler = BossCrawler(profile_dir=Path(temp_dir) / "profile")
            crawler.set_existing_job_index(index)
            listed_job = {
                "job_name": "Agent 开发工程师",
                "company": "示例公司",
                "city": "深圳",
                "encrypt_job_id": "encrypt-123",
                "security_id": "security-123",
            }
            row_id = crawler._existing_db_id(listed_job)
            self.assertIsNotNone(row_id)
            crawler.page = SimpleNamespace(title="ready")
            crawler.all_jobs = {"id:encrypt-123": listed_job}
            self.assertEqual(crawler.run_keyword("Agent", {}), [])
            self.assertEqual(crawler.seen_existing_job_ids, {row_id})

            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    "UPDATE jobs SET last_seen = '2020-01-01', crawled_at = '2020-01-01 00:00' WHERE id = ?",
                    (row_id,),
                )
                conn.commit()
            finally:
                conn.close()

            self.assertEqual(touch_existing_jobs([row_id], db_path), 1)
            conn = sqlite3.connect(db_path)
            try:
                last_seen, crawled_at, description = conn.execute(
                    "SELECT last_seen, crawled_at, desc FROM jobs WHERE id = ?",
                    (row_id,),
                ).fetchone()
            finally:
                conn.close()
            self.assertNotEqual(last_seen, "2020-01-01")
            self.assertEqual(crawled_at, "2020-01-01 00:00")
            self.assertEqual(description, "旧详情内容")

    def test_list_rows_count_database_new_jobs_and_respect_total_limit(self):
        crawler = BossCrawler(profile_dir=Path("unused-profile"))
        crawler.is_relevant_job = lambda *_args: True
        crawler.set_existing_job_index({"by_encrypt_id": {"known": 7}})
        rows = [
            {"job_name": "已采集岗位", "company": "A", "city": "深圳", "encrypt_job_id": "known"},
            {"job_name": "新岗位一", "company": "B", "city": "深圳", "encrypt_job_id": "new-1"},
            {"job_name": "新岗位二", "company": "C", "city": "深圳", "encrypt_job_id": "new-2"},
        ]

        _, _, _, database_new, observed = crawler._add_jobs(
            rows,
            combo_seen_keys=set(),
            remaining_limit=2,
        )

        self.assertEqual(observed, 2)
        self.assertEqual(database_new, 1)
        self.assertEqual(crawler.seen_existing_job_ids, {7})

    def test_collect_api_responses_uses_short_drain_timeout_after_first_packet(self):
        timeouts = []
        packet = SimpleNamespace(
            response=SimpleNamespace(
                body={"zpData": {"jobList": [{"jobName": "AI产品经理", "brandName": "A", "encryptJobId": "j1"}]}}
            )
        )

        def fake_wait(timeout=5):
            timeouts.append(timeout)
            return packet if len(timeouts) == 1 else None

        fake_page = SimpleNamespace(listen=SimpleNamespace(wait=fake_wait))
        jobs = collect_api_responses(fake_page, timeout=8, drain_timeout=0.25)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(timeouts, [8, 0.25])

    def test_scroll_does_not_treat_title_filtered_batches_as_empty_api_end(self):
        from unittest.mock import patch

        crawler = BossCrawler(profile_dir=Path("unused-profile"), scroll_max_scrolls=8)
        crawler.is_relevant_job = lambda name, *_args: "Agent" in name
        crawler._safe_listen_start = lambda *_args: True
        crawler._safe_listen_stop = lambda *_args: None
        crawler.page = SimpleNamespace(
            get=lambda *_args: None,
            scroll=SimpleNamespace(down=lambda *_args: None, to_bottom=lambda *_args: None),
            run_js=lambda *_args: None,
        )

        # Initial load + 5 filtered scrolls + 6th scroll with a matching job
        batches = [
            [{"job_name": "普通产品经理0", "company": "C0", "city": "广州", "encrypt_job_id": "e0"}],
            [{"job_name": "普通产品经理1", "company": "C1", "city": "广州", "encrypt_job_id": "e1"}],
            [{"job_name": "普通产品经理2", "company": "C2", "city": "广州", "encrypt_job_id": "e2"}],
            [{"job_name": "普通产品经理3", "company": "C3", "city": "广州", "encrypt_job_id": "e3"}],
            [{"job_name": "普通产品经理4", "company": "C4", "city": "广州", "encrypt_job_id": "e4"}],
            [{"job_name": "普通产品经理5", "company": "C5", "city": "广州", "encrypt_job_id": "e5"}],
            [{"job_name": "AI Agent产品经理", "company": "C6", "city": "广州", "encrypt_job_id": "e6"}],
        ]

        with (
            patch("crawler.boss.collect_api_responses", side_effect=batches),
            patch("crawler.boss.random_delay", lambda *_args, **_kwargs: None),
            patch("crawler.boss.simulate_human", lambda *_args, **_kwargs: None),
            patch("crawler.boss.time.sleep", lambda *_args: None),
        ):
            result = crawler.scrape_keyword_scroll(
                "AI 产品经理",
                "101280100",
                "广州",
                new_job_target=1,
                max_jobs=100,
            )

        self.assertEqual(result["newJobs"], 1)
        self.assertEqual(result["stopReason"], "new_job_target")
        self.assertEqual(crawler.skipped, 6)


if __name__ == "__main__":
    unittest.main()

import datetime as dt
import json
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend.schemas.config import ConfigUpdate, CrawlRequest, ProcessPartialRequest
from backend.services.evaluation_service import score_jobs
from backend.services.pipeline_service import add_jobs_to_pipeline, find_pipeline_item, update_pipeline_item_metadata
from backend.services.project_service import find_free_port, save_form_config
from backend.services.login_state_service import record_login_invalidated, record_login_verified
from backend.services.system_settings_service import resolve_active_llm_config
from backend.services.task_service import TaskManager, capture_task_output
from backend.services.workspace_service import project_workspace
from crawler.boss import BossCrawler, has_complete_job_detail
from crawler.db import (
    load_existing_job_index,
    save_run,
    touch_existing_jobs,
    upsert_jobs,
)
from crawler.pipeline import MIN_AVG_SALARY_K, process_batch, process_one


_AUTO_EVAL_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bossflow-auto-eval")
_AUTO_EVAL_LOCK = threading.Lock()
_AUTO_EVAL_IN_FLIGHT: set[str] = set()


def enqueue_auto_llm_evaluations(
    project_name: str,
    source_keys: list[str],
    *,
    task_manager: TaskManager | None = None,
) -> int:
    """Run background LLM fine evaluations for newly auto-shortlisted high-fit jobs."""
    unique_keys = [str(k).strip() for k in dict.fromkeys(source_keys) if str(k).strip()]
    if not unique_keys:
        return 0
    api_key, _, _ = resolve_active_llm_config()
    if not api_key:
        if task_manager is not None:
            task_manager.append_log("  [INFO] 尚未配置 LLM API Key，自动入候选岗位暂跳过后台自动精评")
        return 0

    to_submit: list[str] = []
    with _AUTO_EVAL_LOCK:
        for sk in unique_keys:
            if sk not in _AUTO_EVAL_IN_FLIGHT:
                _AUTO_EVAL_IN_FLIGHT.add(sk)
                to_submit.append(sk)

    if not to_submit:
        return 0

    with project_workspace(project_name):
        for sk in to_submit:
            try:
                update_pipeline_item_metadata(sk, {"autoEvaluating": True})
            except Exception:
                pass

    def _run_one(sk: str) -> None:
        from backend.services.llm_evaluation_service import llm_evaluate_pipeline_item

        try:
            with project_workspace(project_name):
                item = find_pipeline_item(sk) or {}
                label = f"{item.get('company') or ''} · {item.get('title') or sk}".strip(" ·")
                res = llm_evaluate_pipeline_item(sk)
                score = (res.get("summary") or {}).get("score")
                score_txt = f" ({score:.1f}/5.0)" if isinstance(score, (int, float)) else ""
                if task_manager is not None:
                    task_manager.append_log(f"  [LIVE] 高匹配自动精评完成: {label}{score_txt}")
        except Exception as exc:
            if task_manager is not None:
                task_manager.append_log(f"  [WARN] 高匹配自动精评失败 ({sk}): {exc}")
        finally:
            try:
                with project_workspace(project_name):
                    update_pipeline_item_metadata(sk, {"autoEvaluating": False})
            except Exception:
                pass
            with _AUTO_EVAL_LOCK:
                _AUTO_EVAL_IN_FLIGHT.discard(sk)

    for sk in to_submit:
        _AUTO_EVAL_EXECUTOR.submit(_run_one, sk)
    return len(to_submit)


def _auto_score_and_shortlist(
    project_name: str,
    job_ids: list[int],
    *,
    auto_shortlist: bool,
    task_manager: TaskManager | None = None,
) -> int:
    """Automatically score newly persisted jobs, shortlist high-fit roles, and queue fine review."""
    if not job_ids:
        return 0
    shortlisted = 0
    try:
        with project_workspace(project_name):
            scored = score_jobs(project_name, job_ids)
            if auto_shortlist:
                high_fit_ids = [
                    int(entry["jobId"])
                    for entry in (scored.get("results") or [])
                    if entry.get("fitLevel") == "优先查看" or float(entry.get("score") or 0) >= 4.0
                ]
                if high_fit_ids:
                    res = add_jobs_to_pipeline(project_name, high_fit_ids)
                    shortlisted = int(res.get("added") or 0)
                    added_keys = list(res.get("addedSourceKeys") or [])
                    if added_keys:
                        enqueue_auto_llm_evaluations(project_name, added_keys, task_manager=task_manager)
    except Exception as exc:
        print(f"[WARN] 自动粗筛/入候选池跳过: {exc}")
    return shortlisted


def start_crawl_task(payload: CrawlRequest, task_manager: TaskManager, on_complete=None) -> dict:
    project_dir, config, paths = save_form_config(payload, persist=payload.persistConfig)

    def worker():
        with capture_task_output(task_manager):
            keywords = list(config.get("keywords") or [])
            cities = dict(config.get("cities") or {})
            auto_shortlist = bool(config.get("auto_shortlist", True))
            mode = "scroll"
            port = find_free_port(9222)
            print(f"[INFO] Project: {project_dir.name}")
            print(f"[INFO] Config: {paths['configPath']}")
            print(f"[INFO] Chrome profile: {paths['profilePath']}")
            print(f"[INFO] Chrome debug port: {port}")
            crawler = BossCrawler(
                profile_dir=paths["profilePath"],
                chrome_port=port,
                config_file=paths["configPath"],
                partial_file=paths["partialPath"],
                scroll_max_scrolls=max(20, math.ceil(payload.maxJobs / 10) + 10),
            )
            def mark_authenticated():
                record_login_verified(project_dir.name)
                task_manager.mark_crawl_authenticated()

            crawler.set_auth_failed_callback(
                lambda: record_login_invalidated(project_dir.name, "server_auth_failed")
            )
            crawler.set_crawl_started_callback(mark_authenticated)

            stream_stats = {"cleaned": 0, "inserted": 0, "updated": 0, "skipped": 0, "shortlisted": 0}
            persisted_keys: set[str] = set()

            if payload.autoSqlite:
                crawler.set_existing_job_index(load_existing_job_index(paths["dbPath"]))

                def on_job_ready(raw_job: dict):
                    cleaned_one = process_one(
                        raw_job,
                        cat_rules=config.get("cat_rules"),
                        min_salary=float(config.get("min_salary", MIN_AVG_SALARY_K)),
                        relevance_keywords=config.get("relevance_keywords"),
                        blacklist_keywords=config.get("blacklist_keywords"),
                        target_keywords=keywords,
                    )
                    if not cleaned_one:
                        return
                    jkey = cleaned_one["_key"]
                    if jkey in persisted_keys:
                        return
                    persisted_keys.add(jkey)
                    stream_stats["cleaned"] += 1
                    st = upsert_jobs([cleaned_one], paths["dbPath"])
                    stream_stats["inserted"] += st["inserted"]
                    stream_stats["updated"] += st["updated"]
                    stream_stats["skipped"] += st["skipped"]
                    row_id = st["id_by_key"].get(jkey, 0)
                    if row_id:
                        crawler.register_persisted_job(
                            str(raw_job.get("encrypt_job_id") or ""),
                            jkey,
                            row_id,
                        )
                        added_shortlist = _auto_score_and_shortlist(
                            project_dir.name,
                            [row_id],
                            auto_shortlist=auto_shortlist,
                            task_manager=task_manager,
                        )
                        stream_stats["shortlisted"] += added_shortlist
                        tag = " [自动入候选+后台精评]" if added_shortlist else ""
                        print(f"  [LIVE] 实时入库 #{stream_stats['cleaned']}: {cleaned_one['company']} · {cleaned_one['title']}{tag}")

                crawler.set_job_ready_callback(on_job_ready)

            task_manager.current_crawler = crawler
            run_started_at = dt.datetime.now()
            raw_jobs = crawler.run(
                keywords=keywords,
                cities=cities,
                headless=bool(payload.headlessMode),
                new_job_target=int(payload.newJobTarget),
                max_jobs=int(payload.maxJobs),
                search_filters=config.get("search_filters"),
            )
            reused_count = 0
            if payload.autoSqlite:
                reused_count = touch_existing_jobs(
                    crawler.seen_existing_job_ids,
                    paths["dbPath"],
                )
                if reused_count:
                    print(f"[OK] 已有岗位快速刷新: {reused_count} 条，未重复获取详情")
            if payload.autoSqlite:
                remaining_cleaned = []
                final_stats = {"inserted": 0, "updated": 0, "skipped": 0, "upserted_ids": []}
                if raw_jobs:
                    all_cleaned = process_batch(
                        raw_jobs,
                        cat_rules=config.get("cat_rules"),
                        min_salary=float(config.get("min_salary", MIN_AVG_SALARY_K)),
                        relevance_keywords=config.get("relevance_keywords"),
                        blacklist_keywords=config.get("blacklist_keywords"),
                        target_keywords=keywords,
                    )
                    remaining_cleaned = [j for j in all_cleaned if j["_key"] not in persisted_keys]
                    if remaining_cleaned:
                        final_stats = upsert_jobs(remaining_cleaned, paths["dbPath"])
                        stream_stats["shortlisted"] += _auto_score_and_shortlist(
                            project_dir.name,
                            final_stats.get("upserted_ids") or [],
                            auto_shortlist=auto_shortlist,
                            task_manager=task_manager,
                        )
                total_cleaned = stream_stats["cleaned"] + len(remaining_cleaned)
                total_inserted = stream_stats["inserted"] + final_stats["inserted"]
                total_updated = stream_stats["updated"] + final_stats["updated"]
                total_skipped = stream_stats["skipped"] + final_stats["skipped"]
                save_run(
                    paths["dbPath"],
                    started_at=run_started_at.strftime("%Y-%m-%d %H:%M:%S"),
                    keywords=keywords,
                    cities=list(cities.keys()),
                    mode=mode,
                    raw_count=crawler.discovered_job_count,
                    cleaned_count=total_cleaned,
                    added_count=total_inserted,
                    note=f"detail={len(raw_jobs)}, reused={reused_count}, shortlisted={stream_stats['shortlisted']}",
                )
                shortlist_msg = f"，高匹配自动入候选 {stream_stats['shortlisted']}" if stream_stats["shortlisted"] else ""
                print(f"[OK] SQLite 写入完成: 新增 {total_inserted}，刷新 {total_updated}，跳过 {total_skipped}{shortlist_msg}")

    task_manager.start("crawling", worker, on_complete=on_complete)
    return {"ok": True, "status": "crawling"}


def start_login_task(payload: ConfigUpdate, task_manager: TaskManager) -> dict:
    project_dir, config, paths = save_form_config(payload)

    def worker():
        with capture_task_output(task_manager):
            port = find_free_port(9222)
            print(f"[INFO] Project: {project_dir.name}")
            print(f"[INFO] Chrome profile: {paths['profilePath']}")
            print(f"[INFO] Chrome debug port: {port}")
            crawler = BossCrawler(
                profile_dir=paths["profilePath"],
                chrome_port=port,
                config_file=paths["configPath"],
                partial_file=paths["partialPath"],
                scroll_max_scrolls=max(20, math.ceil(payload.maxJobs / 10) + 10),
            )
            task_manager.current_crawler = crawler
            crawler.set_auth_failed_callback(
                lambda: record_login_invalidated(project_dir.name, "server_auth_failed")
            )
            crawler.start_browser(headless=False)
            first_city = next(iter(config.get("cities") or {"北京": "101010100"}.values()))
            if not crawler.ensure_login(first_city):
                raise RuntimeError("BOSS login was not verified; Cookie was not saved")
            record_login_verified(project_dir.name)
            if crawler.page:
                crawler.page.quit()

    task_manager.start("login", worker)
    return {"ok": True, "status": "login"}


def process_partial_task(payload: ProcessPartialRequest, task_manager: TaskManager) -> dict:
    _, config, paths = save_form_config(payload)

    def worker():
        with capture_task_output(task_manager):
            partial = Path(paths["partialPath"])
            if not partial.exists():
                raise FileNotFoundError(partial)
            data = json.loads(partial.read_text(encoding="utf-8"))
            raw_jobs = data.get("jobs", data if isinstance(data, list) else [])
            print(f"[INFO] 已读取中断文件: {partial}，共 {len(raw_jobs)} 条")
            if payload.autoSqlite:
                complete_jobs = [
                    job for job in raw_jobs
                    if has_complete_job_detail(job)
                ]
                deferred_count = len(raw_jobs) - len(complete_jobs)
                if deferred_count:
                    print(
                        f"[INFO] 跳过 {deferred_count} 条尚未完成详情采集的岗位；"
                        "它们仍保留在中断文件中"
                    )
                cleaned = process_batch(
                    complete_jobs,
                    cat_rules=config.get("cat_rules"),
                    min_salary=float(config.get("min_salary", MIN_AVG_SALARY_K)),
                    relevance_keywords=config.get("relevance_keywords"),
                    blacklist_keywords=config.get("blacklist_keywords"),
                    target_keywords=config.get("keywords") or [],
                )
                stats = upsert_jobs(cleaned, paths["dbPath"])
                shortlisted = _auto_score_and_shortlist(
                    _.name,
                    stats.get("upserted_ids") or [],
                    auto_shortlist=bool(config.get("auto_shortlist", True)),
                    task_manager=task_manager,
                )
                save_run(
                    paths["dbPath"],
                    mode="process_partial",
                    raw_count=len(raw_jobs),
                    cleaned_count=len(cleaned),
                    added_count=stats["inserted"],
                    note=f"partial={partial}, deferred_detail={deferred_count}, shortlisted={shortlisted}",
                )
                print(f"[OK] 清洗 {len(cleaned)}，新增 {stats['inserted']}，刷新 {stats['updated']}，自动入候选 {shortlisted}")

    task_manager.start("processing-partial", worker)
    return {"ok": True, "status": "processing-partial"}

import io
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from fastapi.responses import Response

from backend.services.score_store import apply_scores_to_jobs


_KNOWN_OFFICIAL_LABELS: dict[str, str] = {
    "official:tencent": "腾讯官网",
    "official:anker": "安克官网",
    "official:xiaomi": "小米官网",
    "official:lenovo": "联想官网",
    "official:bytedance": "字节官网",
    "official:huawei": "华为官网",
    "official:alibaba": "阿里官网",
    "official:dji": "大疆官网",
    "official:antgroup": "蚂蚁官网",
    "official:baidu": "百度官网",
    "official:meituan": "美团官网",
    "official:jd": "京东官网",
    "official:xiaohongshu": "小红书官网",
    "official:kuaishou": "快手官网",
    "official:netease": "网易官网",
    "official:mihoyo": "米哈游官网",
    "official:pinduoduo": "拼多多官网",
    "official:oppo": "OPPO官网",
    "official:vivo": "vivo官网",
    "official:byd": "比亚迪官网",
    "official:nio": "蔚来官网",
    "official:lixiang": "理想官网",
}


def describe_job_source(raw_source: Any, company: str = "", url: str = "") -> dict[str, Any]:
    source = str(raw_source or "boss").strip() or "boss"
    clean_company = str(company or "").strip()
    clean_url = str(url or "").strip().lower()
    if source.startswith("official:"):
        label = _KNOWN_OFFICIAL_LABELS.get(source)
        if not label:
            short_co = clean_company[:8] if clean_company else ""
            label = f"{short_co}官网" if short_co and not short_co.endswith("官网") else (short_co or "招聘官网")
        return {"source": source, "isOfficial": True, "sourceLabel": label}
    if source == "manual":
        non_boss_http = clean_url.startswith(("http://", "https://")) and "zhipin.com" not in clean_url
        if non_boss_http:
            short_co = clean_company[:8] if clean_company else ""
            label = f"{short_co}官网" if short_co and not short_co.endswith("官网") else "招聘官网"
            return {"source": source, "isOfficial": True, "sourceLabel": label}
        return {"source": "manual", "isOfficial": False, "sourceLabel": "手动添加"}
    return {"source": source, "isOfficial": False, "sourceLabel": "BOSS直聘"}


def _recruitment_observation_status(live_status: str, raw: str, checked_at: str) -> str:
    if not checked_at:
        return "not_checked"
    if live_status == "open":
        return "open_observed"
    if live_status == "closed":
        return "closed_observed"
    if raw == "login_required":
        return "login_required"
    if raw == "captcha_required":
        return "verification_required"
    if raw == "security_check":
        return "security_check"
    return "unknown_observed"


def _live_observation_fields(row: sqlite3.Row) -> dict[str, str]:
    live_status = row["live_status"] or ""
    raw = row["live_status_raw"] or ""
    checked_at = row["live_checked_at"] or ""
    return {
        "liveStatus": live_status,
        "liveStatusRaw": raw,
        "liveCheckedAt": checked_at,
        "liveClosedAt": row["live_closed_at"] or "",
        "liveCheckError": row["live_check_error"] or "",
        "recruitmentObservationStatus": _recruitment_observation_status(live_status, raw, checked_at),
        "recruitmentObservationRaw": raw,
        "recruitmentObservedAt": checked_at,
    }


def query_jobs(
    project_dir: Path,
    search: str = "",
    limit: int = 500,
    offset: int = 0,
    *,
    cities: Optional[list[str]] = None,
    tiers: Optional[list[str]] = None,
    categories: Optional[list[str]] = None,
    min_avg: float | None = None,
    max_avg: float | None = None,
    min_score: float | None = None,
    fit_levels: Optional[list[str]] = None,
    experience_risks: Optional[list[str]] = None,
    education_risks: Optional[list[str]] = None,
    recruitment_statuses: Optional[list[str]] = None,
    seen_since: str = "",
    scored_only: bool = False,
    communicated: Optional[bool] = None,
    exclude_closed: bool = False,
    sources: Optional[list[str]] = None,
    sort_by: str = "salary_desc",
) -> Dict[str, Any]:
    db_path = project_dir / "jobs_data.db"
    if not db_path.exists() or db_path.stat().st_size == 0:
        return {"items": [], "total": 0}
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        clauses: list[str] = []
        params: List[Any] = []
        if search:
            clauses.append("(title LIKE ? OR company LIKE ? OR desc LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like, like])
        for values, column in ((cities or [], "city"), (tiers or [], "tier")):
            normalized = [str(value).strip() for value in values if str(value).strip()]
            if normalized:
                clauses.append(f"{column} IN ({','.join('?' for _ in normalized)})")
                params.extend(normalized)
        if min_avg is not None:
            clauses.append("avg >= ?")
            params.append(float(min_avg))
        if max_avg is not None:
            clauses.append("avg <= ?")
            params.append(float(max_avg))
        if seen_since:
            clauses.append("last_seen >= ?")
            params.append(seen_since)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT * FROM jobs {where}
            ORDER BY avg DESC, last_seen DESC, id DESC
            """,
            params,
        ).fetchall()
    finally:
        conn.close()

    items = []
    for row in rows:
        try:
            cats = json.loads(row["cats_json"] or "[]")
        except Exception:
            cats = []
        item = {
            "id": row["id"],
            "title": row["title"] or "",
            "company": row["company"] or "",
            "city": row["city"] or "",
            "salary": row["salary"] or "",
            "avg": float(row["avg"] or 0),
            "tier": row["tier"] or "",
            "exp": row["exp"] or "",
            "edu": row["edu"] or "",
            "cats": cats,
            "desc": row["desc"] or "",
            "url": row["url"] or "",
            "firstSeen": row["first_seen"] or "",
            "lastSeen": row["last_seen"] or "",
        }
        keys = set(row.keys())
        raw_source = row["source"] if "source" in keys else "boss"
        item["postedAt"] = str(row["posted_at"] or "") if "posted_at" in keys else ""
        item["pinned"] = bool(row["pinned"]) if "pinned" in keys else False
        item["pinnedAt"] = str(row["pinned_at"] or "") if "pinned_at" in keys else ""
        item.update(describe_job_source(raw_source, item["company"], item["url"]))
        if "live_status" in keys:
            item.update(_live_observation_fields(row))
        items.append(item)
    items = apply_scores_to_jobs(project_dir.name, items)
    try:
        from backend.services.greeting_service import _JOB_ENCRYPT_ID_RE, load_communicated_lookup

        comm_lookup = load_communicated_lookup(project_dir.name)
        by_jid = comm_lookup["by_job_id"]
        by_eid = comm_lookup["by_encrypt_id"]
        by_url = comm_lookup["by_url"]
        for item in items:
            url = str(item.get("url") or "").strip()
            m = _JOB_ENCRYPT_ID_RE.search(url)
            eid = m.group(1) if m else ""
            hit = by_jid.get(int(item["id"])) or (by_eid.get(eid) if eid else None) or (by_url.get(url) if url else None)
            if hit:
                item["communicated"] = True
                item["communicationStage"] = hit["stage"]
                item["communicationSource"] = hit["source"]
                item["greetedAt"] = hit["at"]
            else:
                item["communicated"] = False
                item["communicationStage"] = "uncontacted"
                item["communicationSource"] = ""
                item["greetedAt"] = ""
    except Exception:
        pass
    category_set = {str(value).strip() for value in (categories or []) if str(value).strip()}
    fit_set = {str(value).strip() for value in (fit_levels or []) if str(value).strip()}
    experience_set = {str(value).strip() for value in (experience_risks or []) if str(value).strip()}
    education_set = {str(value).strip() for value in (education_risks or []) if str(value).strip()}
    recruitment_set = {str(value).strip() for value in (recruitment_statuses or []) if str(value).strip()}
    source_filters = {str(value).strip() for value in (sources or []) if str(value).strip()}
    filtered = []
    for item in items:
        if source_filters:
            item_src = str(item.get("source") or "boss")
            matched_src = (
                item_src in source_filters
                or ("official" in source_filters and bool(item.get("isOfficial")))
                or ("boss" in source_filters and not bool(item.get("isOfficial")) and item_src == "boss")
            )
            if not matched_src:
                continue
        if category_set and not category_set.intersection(str(value) for value in item.get("cats", [])):
            continue
        if min_score is not None and (item.get("score") is None or float(item["score"]) < float(min_score)):
            continue
        if scored_only and item.get("score") is None:
            continue
        if fit_set and str(item.get("fitLevel") or "") not in fit_set:
            continue
        if experience_set and str(item.get("experienceRisk") or "") not in experience_set:
            continue
        if education_set and str(item.get("educationRisk") or "") not in education_set:
            continue
        if recruitment_set and str(item.get("recruitmentObservationStatus") or "not_checked") not in recruitment_set:
            continue
        if communicated is not None and bool(item.get("communicated")) != bool(communicated):
            continue
        if exclude_closed and str(item.get("liveStatus") or "") == "closed":
            continue
        filtered.append(item)

    if sort_by == "newest":
        filtered.sort(key=lambda item: (str(item.get("lastSeen") or ""), int(item.get("id") or 0)), reverse=True)
    elif sort_by == "score_desc":
        filtered.sort(key=lambda item: (float(item.get("score") or -1), float(item.get("avg") or 0)), reverse=True)
    else:
        filtered.sort(key=lambda item: (float(item.get("avg") or 0), str(item.get("lastSeen") or ""), int(item.get("id") or 0)), reverse=True)
    total = len(filtered)
    return {"items": filtered[offset:offset + limit], "total": total, "offset": offset, "limit": limit}


def get_jobs_by_ids(project_dir: Path, job_ids: list[int]) -> list[dict[str, Any]]:
    ids = [int(job_id) for job_id in job_ids if int(job_id) > 0]
    if not ids:
        return []
    db_path = project_dir / "jobs_data.db"
    if not db_path.exists() or db_path.stat().st_size == 0:
        return []

    placeholders = ",".join("?" for _ in ids)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            f"SELECT * FROM jobs WHERE id IN ({placeholders}) ORDER BY avg DESC, last_seen DESC, id DESC",
            ids,
        ).fetchall()
    finally:
        conn.close()

    items: list[dict[str, Any]] = []
    for row in rows:
        try:
            cats = json.loads(row["cats_json"] or "[]")
        except Exception:
            cats = []
        item = {
            "id": row["id"],
            "title": row["title"] or "",
            "company": row["company"] or "",
            "city": row["city"] or "",
            "salary": row["salary"] or "",
            "avg": float(row["avg"] or 0),
            "tier": row["tier"] or "",
            "exp": row["exp"] or "",
            "edu": row["edu"] or "",
            "cats": cats,
            "desc": row["desc"] or "",
            "url": row["url"] or "",
            "firstSeen": row["first_seen"] or "",
            "lastSeen": row["last_seen"] or "",
        }
        keys = set(row.keys())
        raw_source = row["source"] if "source" in keys else "boss"
        item["postedAt"] = str(row["posted_at"] or "") if "posted_at" in keys else ""
        item["pinned"] = bool(row["pinned"]) if "pinned" in keys else False
        item["pinnedAt"] = str(row["pinned_at"] or "") if "pinned_at" in keys else ""
        item.update(describe_job_source(raw_source, item["company"], item["url"]))
        if "live_status" in keys:
            item.update(_live_observation_fields(row))
        items.append(item)
    return apply_scores_to_jobs(project_dir.name, items)


def get_job_by_id(project_dir: Path, job_id: int) -> dict[str, Any]:
    jobs = get_jobs_by_ids(project_dir, [job_id])
    if not jobs:
        raise HTTPException(status_code=404, detail=f"Job not found: {project_dir.name}#{job_id}")
    return jobs[0]


def create_job(payload) -> dict[str, Any]:
    """Create a job manually, running it through the same pipeline as crawled jobs."""
    from crawler.pipeline import process_one
    from crawler.db import connect, upsert_jobs
    from backend.services.project_service import resolve_project
    from crawler.boss import load_config

    project_dir: Path = resolve_project(payload.project)
    config = load_config(str(project_dir))

    cat_rules = config.get("cat_rules")
    relevance_keywords = config.get("relevance_keywords")
    blacklist_keywords = config.get("blacklist_keywords")
    min_salary = config.get("min_salary")

    raw = {
        "title": payload.title,
        "company": payload.company,
        "city": payload.city,
        "salary": payload.salary,
        "exp": payload.exp,
        "edu": payload.edu,
        "desc": payload.desc,
        "url": payload.url,
        "security_id": payload.security_id,
        "_source": "manual",
    }

    cleaned = process_one(
        raw,
        cat_rules=cat_rules,
        min_salary=min_salary,
        relevance_keywords=relevance_keywords,
        blacklist_keywords=blacklist_keywords,
        target_keywords=config.get("keywords") or [],
    )

    if cleaned is None:
        raise HTTPException(status_code=400, detail="岗位被匹配规则过滤，无法添加")

    cleaned["_source"] = "manual"

    db_file = str(project_dir / "jobs_data.db")
    stats = upsert_jobs([cleaned], db_file)

    if stats.get("inserted", 0) == 0 and stats.get("updated", 0) == 0:
        raise HTTPException(status_code=400, detail="岗位已存在，未能添加（重复键）")

    conn = connect(db_file)
    try:
        row = conn.execute(
            "SELECT id FROM jobs WHERE job_key = ?",
            (cleaned["_key"],),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=500, detail="岗位已写入但无法读取数据库编号")

    return {"ok": True, "jobId": int(row["id"]), "job": cleaned}


def export_jobs_response(rows: list[dict[str, Any]]) -> Response:
    if not rows:
        raise HTTPException(status_code=404, detail="当前筛选条件下没有可导出的数据")
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError as exc:
        raise HTTPException(status_code=500, detail="Missing dependency: openpyxl") from exc

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "岗位数据"
    headers = ["岗位名称", "公司名称", "城市", "薪资", "平均薪资(K)", "经验", "学历", "分类", "岗位详情", "最后活跃", "详情链接"]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(name="Microsoft YaHei", size=11, bold=True, color="FFFFFF")
        cell.fill = PatternFill(start_color="0067c0", end_color="0067c0", fill_type="solid")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in rows:
        ws.append(
            [
                row["title"],
                row["company"],
                row["city"],
                row["salary"],
                row["avg"],
                row["exp"],
                row["edu"],
                ", ".join(row["cats"]),
                row.get("desc", ""),
                row["lastSeen"],
                row["url"],
            ]
        )
    for cell in ws["I"][1:]:
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for col in ws.columns:
        width = max(len(str(cell.value or "")) for cell in col) + 3
        if col[0].column_letter == "I":
            ws.column_dimensions[col[0].column_letter].width = 80
        else:
            ws.column_dimensions[col[0].column_letter].width = max(10, min(width, 42))
    out = io.BytesIO()
    wb.save(out)
    return Response(
        out.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="boss_jobs_export.xlsx"'},
    )


def mark_job_closed_in_db(
    project_dir: Path,
    job_id: int | None = None,
    url: str = "",
    raw_marker: str = "职位已关闭",
) -> bool:
    """Persist closed job observation into jobs_data.db when detected during greeting."""
    import datetime as dt

    db_path = project_dir / "jobs_data.db"
    if not db_path.is_file():
        return False
    clean_url = str(url or "").strip()
    if job_id is None and not clean_url:
        return False

    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    live_cols = {
        "live_status": "TEXT",
        "live_status_raw": "TEXT",
        "live_checked_at": "TEXT",
        "live_closed_at": "TEXT",
        "live_check_error": "TEXT",
    }
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        existing = {str(r["name"]) for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        for col_name, col_type in live_cols.items():
            if col_name not in existing:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {col_name} {col_type}")
        if job_id is not None:
            cur = conn.execute(
                """
                UPDATE jobs
                SET live_status = 'closed',
                    live_status_raw = ?,
                    live_checked_at = ?,
                    live_closed_at = CASE WHEN COALESCE(live_closed_at, '') != '' THEN live_closed_at ELSE ? END,
                    live_check_error = ''
                WHERE id = ?
                """,
                (raw_marker, now, now, int(job_id)),
            )
        else:
            cur = conn.execute(
                """
                UPDATE jobs
                SET live_status = 'closed',
                    live_status_raw = ?,
                    live_checked_at = ?,
                    live_closed_at = CASE WHEN COALESCE(live_closed_at, '') != '' THEN live_closed_at ELSE ? END,
                    live_check_error = ''
                WHERE url = ?
                """,
                (raw_marker, now, now, clean_url),
            )
        conn.commit()
        return (cur.rowcount or 0) > 0
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def delete_jobs(project_dir: Path, job_ids: list[int]) -> dict[str, Any]:
    """Delete selected jobs from jobs_data.db."""
    ids = sorted({int(jid) for jid in job_ids if int(jid) > 0})
    if not ids:
        return {"ok": True, "deleted": 0, "deletedIds": []}
    db_path = project_dir / "jobs_data.db"
    if not db_path.is_file():
        return {"ok": True, "deleted": 0, "deletedIds": []}
    placeholders = ",".join("?" for _ in ids)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        cur = conn.execute(f"DELETE FROM jobs WHERE id IN ({placeholders})", ids)
        conn.commit()
        deleted = max(0, int(cur.rowcount or 0))
    finally:
        conn.close()
    return {"ok": True, "deleted": deleted, "deletedIds": ids}


def set_jobs_pinned(project_dir: Path, job_ids: list[int], pinned: bool = True) -> dict[str, Any]:
    """Pin or unpin jobs in jobs_data.db."""
    import datetime as dt

    ids = sorted({int(jid) for jid in job_ids if int(jid) > 0})
    if not ids:
        return {"ok": True, "updated": 0, "pinned": pinned}
    db_path = project_dir / "jobs_data.db"
    if not db_path.is_file():
        return {"ok": True, "updated": 0, "pinned": pinned}
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S") if pinned else ""
    placeholders = ",".join("?" for _ in ids)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        if "pinned" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN pinned INTEGER DEFAULT 0")
        if "pinned_at" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN pinned_at TEXT DEFAULT ''")
        cur = conn.execute(
            f"UPDATE jobs SET pinned = ?, pinned_at = ? WHERE id IN ({placeholders})",
            (1 if pinned else 0, now, *ids),
        )
        conn.commit()
        updated = max(0, int(cur.rowcount or 0))
    finally:
        conn.close()
    return {"ok": True, "updated": updated, "pinned": pinned, "jobIds": ids}


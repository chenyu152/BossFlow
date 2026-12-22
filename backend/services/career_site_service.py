from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
import re
import sqlite3
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

import requests
from fastapi import HTTPException

from backend.schemas.career_sites import (
    CareerSiteScheduleUpdateRequest,
    CareerSiteSyncRequest,
    CareerSiteUpsertRequest,
)
from backend.services.crawler_service import _auto_score_and_shortlist
from backend.services.job_service import mark_job_closed_in_db
from backend.services.pipeline_service import find_pipeline_item, update_pipeline_item_metadata
from backend.services.project_service import find_free_port, project_names, resolve_project
from backend.services.task_service import TaskManager, capture_task_output
from backend.services.workspace_service import project_workspace
from crawler.boss import load_config
from crawler.db import load_existing_job_index, save_run, touch_existing_jobs, upsert_jobs
from crawler.pipeline import MIN_AVG_SALARY_K, admission_decision, norm_city, process_one

PRESET_CAREER_SITES: list[dict[str, Any]] = [
    {
        "id": "tencent",
        "name": "腾讯招聘",
        "company": "腾讯",
        "category": "互联网与AI",
        "badge": "腾",
        "accent": "sky",
        "citiesHint": "深圳 / 北京 / 上海 / 广州 / 成都",
        "connector": "tencent",
        "listUrl": "https://careers.tencent.com/search.html",
        "description": "微信、混元大模型、腾讯云、IEG 游戏及平台研发社招",
        "recommended": True,
    },
    {
        "id": "bytedance",
        "name": "字节跳动招聘",
        "company": "字节跳动",
        "category": "互联网与AI",
        "badge": "字",
        "accent": "cyan",
        "citiesHint": "北京 / 上海 / 深圳 / 杭州 / 广州",
        "connector": "browser",
        "listUrl": "https://jobs.bytedance.com/experienced/position?keywords={keyword}",
        "description": "豆包大模型、Seed、抖音、TikTok、火山引擎社招",
        "recommended": True,
    },
    {
        "id": "anker",
        "name": "安克创新招聘",
        "company": "安克创新",
        "category": "智能硬件与终端",
        "badge": "安",
        "accent": "blue",
        "citiesHint": "深圳 / 长沙",
        "connector": "feishu",
        "listUrl": "https://anker-in.jobs.feishu.cn/index",
        "description": "全球化智能硬件、储能、智能家居与 AI 硬件应用研发",
        "recommended": True,
    },
    {
        "id": "xiaomi",
        "name": "小米集团招聘",
        "company": "小米",
        "category": "智能硬件与终端",
        "badge": "米",
        "accent": "orange",
        "citiesHint": "北京 / 上海 / 深圳 / 武汉 / 南京",
        "connector": "feishu",
        "listUrl": "https://xiaomi.jobs.f.mioffice.cn/index",
        "description": "手机终端、澎湃OS、AI 大模型、智能汽车与 IoT 社招",
        "recommended": True,
    },
    {
        "id": "lenovo",
        "name": "联想集团招聘",
        "company": "联想",
        "category": "智能硬件与终端",
        "badge": "联",
        "accent": "rose",
        "citiesHint": "北京 / 上海 / 深圳 / 武汉 / 天津",
        "connector": "browser",
        "listUrl": "https://jobs.lenovo.com/zh_CN/careers/SearchJobs/{keyword}",
        "description": "AI PC、个人智能体、服务器基础设施与全球研发社招",
        "recommended": True,
    },
    {
        "id": "huawei",
        "name": "华为招聘",
        "company": "华为",
        "category": "智能硬件与终端",
        "badge": "华",
        "accent": "red",
        "citiesHint": "深圳 / 上海 / 北京 / 东莞 / 杭州 / 西安",
        "connector": "browser",
        "listUrl": "https://career.huawei.com/cn/social-recruitment-job-list?keyWord={keyword}",
        "description": "终端鸿蒙、昇腾计算、华为云、ICT 与智能汽车解决方案",
        "recommended": True,
    },
    {
        "id": "alibaba",
        "name": "阿里巴巴招聘",
        "company": "阿里巴巴",
        "category": "互联网与AI",
        "badge": "阿",
        "accent": "amber",
        "citiesHint": "杭州 / 北京 / 上海 / 深圳 / 广州",
        "connector": "browser",
        "listUrl": "https://talent.alibaba.com/off-campus/position-list?lang=zh",
        "description": "阿里云、通义大模型、淘天集团、国际数字商业社招",
        "recommended": True,
    },
    {
        "id": "dji",
        "name": "大疆创新招聘",
        "company": "大疆创新",
        "category": "智能硬件与终端",
        "badge": "疆",
        "accent": "slate",
        "citiesHint": "深圳 / 上海",
        "connector": "browser",
        "listUrl": "https://we.dji.com/zh-CN/social",
        "description": "无人机系统、智能影像、机器人嵌入式与空间智能算法",
        "recommended": True,
    },
    {
        "id": "antgroup",
        "name": "蚂蚁集团招聘",
        "company": "蚂蚁集团",
        "category": "互联网与AI",
        "badge": "蚂",
        "accent": "indigo",
        "citiesHint": "杭州 / 上海 / 北京 / 深圳",
        "connector": "browser",
        "listUrl": "https://talent.antgroup.com/off-campus",
        "description": "支付宝、百灵大模型、AI Agent 平台与金融级分布式架构",
        "recommended": False,
    },
    {
        "id": "baidu",
        "name": "百度招聘",
        "company": "百度",
        "category": "互联网与AI",
        "badge": "度",
        "accent": "blue",
        "citiesHint": "北京 / 上海 / 深圳",
        "connector": "browser",
        "listUrl": "https://talent.baidu.com/jobs/social-list",
        "description": "文心大模型、智能云、搜索架构与 Apollo 自动驾驶",
        "recommended": False,
    },
    {
        "id": "meituan",
        "name": "美团招聘",
        "company": "美团",
        "category": "互联网与AI",
        "badge": "美",
        "accent": "amber",
        "citiesHint": "北京 / 上海 / 成都 / 深圳",
        "connector": "browser",
        "listUrl": "https://zhaopin.meituan.com/web/social",
        "description": "核心本地商业、大模型与 Agent 应用、无人机与自动配送",
        "recommended": False,
    },
    {
        "id": "jd",
        "name": "京东招聘",
        "company": "京东",
        "category": "互联网与AI",
        "badge": "京",
        "accent": "red",
        "citiesHint": "北京 / 上海 / 深圳 / 成都",
        "connector": "browser",
        "listUrl": "https://zhaopin.jd.com/web/job/job_info_list/3",
        "description": "京东零售、言犀大模型、智能供应链与京东物流技术",
        "recommended": False,
    },
    {
        "id": "xiaohongshu",
        "name": "小红书招聘",
        "company": "小红书",
        "category": "互联网与AI",
        "badge": "红",
        "accent": "rose",
        "citiesHint": "上海 / 北京 / 深圳",
        "connector": "browser",
        "listUrl": "https://job.xiaohongshu.com/social/position",
        "description": "社区搜索推荐、多模态大模型、商业化与创作工具研发",
        "recommended": False,
    },
    {
        "id": "kuaishou",
        "name": "快手招聘",
        "company": "快手",
        "category": "互联网与AI",
        "badge": "快",
        "accent": "orange",
        "citiesHint": "北京 / 上海 / 深圳 / 杭州",
        "connector": "browser",
        "listUrl": "https://zhaopin.kuaishou.cn/recruit/e/#/official/social/",
        "description": "可灵视频大模型、推荐算法、直播电商与基础架构",
        "recommended": False,
    },
    {
        "id": "netease",
        "name": "网易招聘",
        "company": "网易",
        "category": "互联网与AI",
        "badge": "易",
        "accent": "red",
        "citiesHint": "杭州 / 广州 / 北京 / 上海",
        "connector": "browser",
        "listUrl": "https://hr.163.com/job-list.html",
        "description": "网易游戏、雷火伏羲 AI 实验室、有道 AI 与云音乐社招",
        "recommended": False,
    },
    {
        "id": "mihoyo",
        "name": "米哈游招聘",
        "company": "米哈游",
        "category": "互联网与AI",
        "badge": "米",
        "accent": "indigo",
        "citiesHint": "上海",
        "connector": "browser",
        "listUrl": "https://jobs.mihoyo.com/#/position",
        "description": "游戏客户端/服务端、图形引擎、大模型与智能体研发",
        "recommended": False,
    },
    {
        "id": "pinduoduo",
        "name": "拼多多招聘",
        "company": "拼多多",
        "category": "互联网与AI",
        "badge": "拼",
        "accent": "rose",
        "citiesHint": "上海 / 广州",
        "connector": "browser",
        "listUrl": "https://careers.pinduoduo.com/jobs",
        "description": "主站电商、跨境 Temu、大模型应用与高并发服务端研发",
        "recommended": False,
    },
    {
        "id": "oppo",
        "name": "OPPO 招聘",
        "company": "OPPO",
        "category": "智能硬件与终端",
        "badge": "O",
        "accent": "emerald",
        "citiesHint": "深圳 / 东莞 / 上海 / 北京 / 成都",
        "connector": "browser",
        "listUrl": "https://career.oppo.com/official/oppo/recruitment/post?recruitType=SOCIAL-RECRUITMENT",
        "description": "AI 手机、ColorOS 系统、端侧大模型与智能硬件研发",
        "recommended": False,
    },
    {
        "id": "vivo",
        "name": "vivo 招聘",
        "company": "vivo",
        "category": "智能硬件与终端",
        "badge": "V",
        "accent": "blue",
        "citiesHint": "深圳 / 东莞 / 杭州 / 上海 / 北京",
        "connector": "browser",
        "listUrl": "https://hr.vivo.com/wt/vivo/web/index/social",
        "description": "蓝心大模型、OriginOS 终端系统、影像与通信研发",
        "recommended": False,
    },
    {
        "id": "byd",
        "name": "比亚迪招聘",
        "company": "比亚迪",
        "category": "智能汽车与机器人",
        "badge": "迪",
        "accent": "sky",
        "citiesHint": "深圳 / 西安 / 上海 / 长沙",
        "connector": "browser",
        "listUrl": "https://job.byd.com/portal/pc/#/social/socialMainPageSocial",
        "description": "智能驾驶、智能座舱、整车嵌入式电子与 AI 算法工程",
        "recommended": False,
    },
    {
        "id": "nio",
        "name": "蔚来招聘",
        "company": "蔚来",
        "category": "智能汽车与机器人",
        "badge": "蔚",
        "accent": "cyan",
        "citiesHint": "上海 / 合肥 / 北京 / 深圳",
        "connector": "feishu",
        "listUrl": "https://nio.jobs.feishu.cn/index",
        "description": "NOMI 智能座舱、自动驾驶算法、数字系统与整车软件",
        "recommended": False,
    },
    {
        "id": "lixiang",
        "name": "理想汽车招聘",
        "company": "理想汽车",
        "category": "智能汽车与机器人",
        "badge": "理",
        "accent": "emerald",
        "citiesHint": "北京 / 上海 / 深圳",
        "connector": "feishu",
        "listUrl": "https://li.jobs.feishu.cn/index",
        "description": "MindGPT 理想同学、端到端自动驾驶、空间机器人与系统研发",
        "recommended": False,
    },
]

_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def _sites_file(project_dir: Path) -> Path:
    return project_dir / "career_sites.json"


def _slugify_site_id(raw_id: str, company: str, list_url: str) -> str:
    candidate = re.sub(r"[^a-z0-9_-]+", "", str(raw_id or "").strip().lower())
    if candidate:
        return candidate[:32]
    ascii_company = re.sub(r"[^a-z0-9_-]+", "", str(company or "").strip().lower())
    if ascii_company:
        return ascii_company[:24]
    parsed = urllib.parse.urlparse(list_url)
    host_part = re.sub(r"[^a-z0-9]+", "-", (parsed.hostname or "site").lower()).strip("-")
    digest = hashlib.md5(f"{company}:{list_url}".encode("utf-8")).hexdigest()[:6]
    return f"{host_part[:18]}-{digest}".strip("-")


def resolve_connector(connector: str, list_url: str) -> str:
    explicit = str(connector or "auto").strip().lower()
    if explicit in {"tencent", "feishu", "moka", "browser"}:
        return explicit
    host = (urllib.parse.urlparse(list_url).hostname or "").lower()
    if "careers.tencent.com" in host:
        return "tencent"
    if ".jobs.feishu.cn" in host or ".jobs.f.mioffice.cn" in host:
        return "feishu"
    if "mokahr.com" in host:
        return "moka"
    return "browser"


def _validate_http_url(url: str) -> str:
    cleaned = str(url or "").strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=400, detail="请输入有效的 http:// 或 https:// 招聘官网地址")
    return cleaned


def _default_schedule() -> dict[str, Any]:
    return {
        "enabled": False,
        "mode": "daily_time",
        "timeOfDay": "09:00",
        "intervalHours": 12,
        "lastAutoRunAt": "",
        "nextAutoRunAt": "",
    }


def _normalize_time_of_day(raw: str) -> tuple[int, int, str]:
    m = re.match(r"^\s*(\d{1,2})\s*:\s*(\d{1,2})\s*$", str(raw or ""))
    if not m:
        raise HTTPException(status_code=400, detail="请输入有效的 24 小时制时间，例如 09:00 或 21:30")
    hour, minute = int(m.group(1)), int(m.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise HTTPException(status_code=400, detail="时间范围需在 00:00 至 23:59 之间")
    return hour, minute, f"{hour:02d}:{minute:02d}"


def _compute_next_auto_run(now: dt.datetime, mode: str, time_of_day: str, interval_hours: int) -> str:
    if mode == "interval_hours":
        return (now + dt.timedelta(hours=max(1, min(168, int(interval_hours))))).strftime("%Y-%m-%d %H:%M:%S")
    hour, minute, _ = _normalize_time_of_day(time_of_day)
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate = candidate + dt.timedelta(days=1)
    return candidate.strftime("%Y-%m-%d %H:%M:%S")


_LEGACY_PRESET_URLS: dict[str, set[str]] = {
    "xiaomi": {"https://xiaomi.jobs.feishu.cn/index"},
    "lenovo": {"https://talent.lenovo.com.cn/"},
    "huawei": {"https://career.huawei.com/reccampportal/portal5/social-recruitment.html"},
    "dji": {"https://apply.careers.dji.com/social-recruitment/dji/170070#/jobs"},
    "xiaohongshu": {"https://job.xiaohongshu.com/social"},
    "oppo": {"https://careers.oppo.com/university/oppo/social", "https://career.oppo.com/official/oppo/"},
    "byd": {"https://job.byd.com/zpweb/zpweb/bulletinList.do"},
}


def _migrate_legacy_presets(sites: list[dict[str, Any]]) -> bool:
    preset_by_id = {str(p["id"]): p for p in PRESET_CAREER_SITES}
    changed = False
    for s in sites:
        sid = str(s.get("id") or "")
        legacy_urls = _LEGACY_PRESET_URLS.get(sid)
        if not legacy_urls:
            continue
        cur_url = str(s.get("listUrl") or "").strip()
        if cur_url in legacy_urls and sid in preset_by_id:
            p = preset_by_id[sid]
            s["listUrl"] = p["listUrl"]
            s["connector"] = p["connector"]
            s["resolvedConnector"] = resolve_connector(p["connector"], p["listUrl"])
            changed = True
    return changed


def _load_sites_doc(project_dir: Path) -> dict[str, Any]:
    path = _sites_file(project_dir)
    if not path.is_file():
        return {"sites": [], "schedule": _default_schedule()}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            sites = [s for s in (data.get("sites") or []) if isinstance(s, dict)]
            sched = {**_default_schedule(), **(data.get("schedule") if isinstance(data.get("schedule"), dict) else {})}
            doc = {"sites": sites, "schedule": sched}
            if _migrate_legacy_presets(sites):
                _save_sites_doc(project_dir, doc)
            return doc
        if isinstance(data, list):
            sites = [s for s in data if isinstance(s, dict)]
            doc = {"sites": sites, "schedule": _default_schedule()}
            if _migrate_legacy_presets(sites):
                _save_sites_doc(project_dir, doc)
            return doc
    except Exception:
        pass
    return {"sites": [], "schedule": _default_schedule()}


def _save_sites_doc(project_dir: Path, doc: dict[str, Any]) -> None:
    path = _sites_file(project_dir)
    payload = {
        "sites": list(doc.get("sites") or []),
        "schedule": {**_default_schedule(), **(doc.get("schedule") or {})},
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _load_sites_raw(project_dir: Path) -> list[dict[str, Any]]:
    return list(_load_sites_doc(project_dir)["sites"])


def _save_sites_raw(project_dir: Path, sites: list[dict[str, Any]]) -> None:
    doc = _load_sites_doc(project_dir)
    doc["sites"] = sites
    _save_sites_doc(project_dir, doc)


def list_career_sites(project_name: Optional[str] = None) -> dict[str, Any]:
    project_dir = resolve_project(project_name)
    config = load_config(str(project_dir))
    doc = _load_sites_doc(project_dir)
    return {
        "project": project_dir.name,
        "sites": doc["sites"],
        "schedule": doc["schedule"],
        "presets": PRESET_CAREER_SITES,
        "directionFilters": {
            "keywords": list(config.get("keywords") or []),
            "cities": list((config.get("cities") or {}).keys()),
            "relevanceKeywords": list(config.get("relevance_keywords") or []),
            "blacklistKeywords": list(config.get("blacklist_keywords") or []),
        },
    }


def update_career_site_schedule(payload: CareerSiteScheduleUpdateRequest) -> dict[str, Any]:
    project_dir = resolve_project(payload.project)
    doc = _load_sites_doc(project_dir)
    now = dt.datetime.now()
    mode = payload.mode if payload.mode in {"daily_time", "interval_hours"} else "daily_time"
    _, _, norm_time = _normalize_time_of_day(payload.timeOfDay)
    interval = max(1, min(168, int(payload.intervalHours)))
    next_run = _compute_next_auto_run(now, mode, norm_time, interval) if payload.enabled else ""
    doc["schedule"] = {
        **doc["schedule"],
        "enabled": bool(payload.enabled),
        "mode": mode,
        "timeOfDay": norm_time,
        "intervalHours": interval,
        "nextAutoRunAt": next_run,
    }
    _save_sites_doc(project_dir, doc)
    return {"ok": True, **list_career_sites(project_dir.name)}


def upsert_career_site(payload: CareerSiteUpsertRequest) -> dict[str, Any]:
    project_dir = resolve_project(payload.project)
    clean_url = _validate_http_url(payload.listUrl)
    site_id = _slugify_site_id(payload.id, payload.company, clean_url)
    sites = _load_sites_raw(project_dir)
    existing = next((s for s in sites if s.get("id") == site_id), None)

    record: dict[str, Any] = {
        **(existing or {}),
        "id": site_id,
        "name": payload.name.strip(),
        "company": payload.company.strip(),
        "connector": payload.connector,
        "resolvedConnector": resolve_connector(payload.connector, clean_url),
        "listUrl": clean_url,
        "enabled": bool(payload.enabled),
        "useDirectionKeywords": bool(payload.useDirectionKeywords),
        "useDirectionCities": bool(payload.useDirectionCities),
        "maxItemsPerSync": int(payload.maxItemsPerSync),
    }
    record.setdefault("lastSyncAt", "")
    record.setdefault("lastDiscoveredCount", 0)
    record.setdefault("lastAdmittedCount", 0)
    record.setdefault("lastFilteredCount", 0)
    record.setdefault("lastInsertedCount", 0)
    record.setdefault("lastError", "")

    if existing is not None:
        sites = [record if s.get("id") == site_id else s for s in sites]
    else:
        sites.append(record)
    _save_sites_raw(project_dir, sites)
    return {"ok": True, "site": record, **list_career_sites(project_dir.name)}


def delete_career_site(project_name: Optional[str], site_id: str) -> dict[str, Any]:
    project_dir = resolve_project(project_name)
    target = str(site_id or "").strip()
    sites = [s for s in _load_sites_raw(project_dir) if s.get("id") != target]
    _save_sites_raw(project_dir, sites)
    return {"ok": True, **list_career_sites(project_dir.name)}


def _city_matches_direction(raw_city: str, allowed_cities: list[str]) -> bool:
    if not allowed_cities:
        return True
    cleaned = str(raw_city or "").strip()
    if not cleaned or cleaned in {"不限", "全国", "远程", "中国"}:
        return True
    parts = [norm_city(p) for p in re.split(r"[,，/、|\s·-]+", cleaned) if p.strip()]
    if not parts:
        return True
    allowed_set = {norm_city(c) for c in allowed_cities if norm_city(c) and norm_city(c) != "全国"}
    if not allowed_set:
        return True
    return any(p in allowed_set or any(a in p or p in a for a in allowed_set) for p in parts if p)


def matches_direction_filters(
    title: str,
    city: str,
    *,
    keywords: list[str],
    allowed_cities: list[str],
    relevance_keywords: Optional[list[str]],
    blacklist_keywords: Optional[list[str]],
    enforce_cities: bool = True,
) -> tuple[bool, str]:
    decision = admission_decision(
        {"title": title},
        relevance_keywords=relevance_keywords,
        blacklist_keywords=blacklist_keywords,
        target_keywords=keywords,
    )
    if not decision["accepted"]:
        return False, str(decision.get("reasonCode") or "filtered_title")
    if enforce_cities and not _city_matches_direction(city, allowed_cities):
        return False, "city_mismatch"
    return True, "accepted"


def _normalize_posted_at(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        if 946684800 <= ts <= 4102444800:
            return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        return ""
    text = str(value).strip()
    if not text:
        return ""
    if text.isdigit() and len(text) in (10, 13):
        return _normalize_posted_at(int(text))
    m_cn = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?", text)
    if m_cn:
        return f"{int(m_cn.group(1)):04d}-{int(m_cn.group(2)):02d}-{int(m_cn.group(3)):02d}"
    m_iso = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if m_iso:
        return f"{int(m_iso.group(1)):04d}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"
    return ""


def _strip_html(text: Any) -> str:
    s = str(text or "")
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"</p>|</li>|</div>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"[ \t]+", " ", s).strip()


def _compose_jd(
    responsibility: Any,
    requirement: Any,
    extra: Any = "",
    *,
    bonus: Any = "",
    highlights: Any = "",
) -> str:
    parts: list[str] = []
    resp = _strip_html(responsibility)
    req = _strip_html(requirement)
    bon = _strip_html(bonus)
    hl = _strip_html(highlights)
    ext = _strip_html(extra)
    if resp:
        parts.append(f"岗位职责：\n{resp}" if "职责" not in resp[:12] else resp)
    if req:
        parts.append(f"岗位要求：\n{req}" if "要求" not in req[:12] and "资格" not in req[:12] else req)
    if bon:
        parts.append(f"加分项：\n{bon}" if "加分" not in bon[:12] else bon)
    if hl:
        parts.append(f"岗位亮点：\n{hl}" if "亮点" not in hl[:12] else hl)
    if ext and ext not in resp and ext not in req:
        parts.append(ext)
    return "\n\n".join(parts).strip()


def _sync_tencent_site(
    site: dict[str, Any],
    *,
    search_keywords: list[str],
    allowed_cities: list[str],
    relevance_keywords: Optional[list[str]],
    blacklist_keywords: Optional[list[str]],
    existing_by_key: dict[str, int],
    keys_needing_backfill: set[str] = frozenset(),
    on_admitted_job: Callable[[dict[str, Any]], None],
    reused_ids: set[int],
    should_stop: Callable[[], bool],
    http_session: Optional[requests.Session] = None,
) -> dict[str, int]:
    sess = http_session or requests.Session()
    queries = search_keywords if (site.get("useDirectionKeywords", True) and search_keywords) else [""]
    max_items = int(site.get("maxItemsPerSync") or 30)
    enforce_cities = bool(site.get("useDirectionCities", True))

    discovered = admitted = filtered = 0
    filter_reasons = {"title": 0, "city": 0, "blacklist": 0}
    seen_post_ids: set[str] = set()
    seen_keys: set[str] = set()

    for kw in queries:
        if should_stop() or admitted >= max_items:
            break
        for page_idx in (1, 2):
            if should_stop() or admitted >= max_items:
                break
            resp = sess.get(
                "https://careers.tencent.com/tencentcareer/api/post/Query",
                params={
                    "timestamp": int(time.time() * 1000),
                    "keyword": kw,
                    "pageIndex": page_idx,
                    "pageSize": 20,
                    "language": "zh-cn",
                    "area": "cn",
                },
                headers=_HTTP_HEADERS,
                timeout=15,
            )
            resp.raise_for_status()
            payload = resp.json()
            posts = ((payload.get("Data") or {}).get("Posts")) or []
            if not posts:
                break
            for post in posts:
                if should_stop() or admitted >= max_items:
                    break
                post_id = str(post.get("PostId") or "").strip()
                if not post_id or post_id in seen_post_ids:
                    continue
                seen_post_ids.add(post_id)
                discovered += 1
                title = str(post.get("RecruitPostName") or "").strip()
                city = str(post.get("LocationName") or "").strip()
                ok, reason_code = matches_direction_filters(
                    title,
                    city,
                    keywords=search_keywords,
                    allowed_cities=allowed_cities,
                    relevance_keywords=relevance_keywords,
                    blacklist_keywords=blacklist_keywords,
                    enforce_cities=enforce_cities,
                )
                if not ok:
                    filtered += 1
                    if reason_code == "city_mismatch":
                        filter_reasons["city"] += 1
                    elif reason_code == "blacklist_hit":
                        filter_reasons["blacklist"] += 1
                    else:
                        filter_reasons["title"] += 1
                    continue

                job_key = f"official:{site['id']}:{post_id}"
                seen_keys.add(job_key)
                if job_key in existing_by_key and job_key not in keys_needing_backfill:
                    reused_ids.add(int(existing_by_key[job_key]))
                    admitted += 1
                    continue

                detail_data: dict[str, Any] = {}
                try:
                    d_resp = sess.get(
                        "https://careers.tencent.com/tencentcareer/api/post/ByPostId",
                        params={"timestamp": int(time.time() * 1000), "postId": post_id, "language": "zh-cn"},
                        headers=_HTTP_HEADERS,
                        timeout=12,
                    )
                    if d_resp.ok:
                        detail_data = (d_resp.json() or {}).get("Data") or {}
                except Exception:
                    detail_data = {}

                desc = _compose_jd(
                    detail_data.get("Responsibility") or post.get("Responsibility"),
                    detail_data.get("Requirement") or "",
                    bonus=detail_data.get("ImportantItem") or "",
                    highlights=detail_data.get("PostLightItem") or "",
                )
                exp = str(detail_data.get("RequireWorkYearsName") or post.get("RequireWorkYearsName") or "").strip()
                post_url = (
                    str(detail_data.get("PostURL") or post.get("PostURL") or "").strip()
                    or f"https://careers.tencent.com/jobdesc.html?postId={post_id}"
                )
                posted_at = _normalize_posted_at(
                    detail_data.get("LastUpdateTime") or post.get("LastUpdateTime")
                )
                admitted += 1
                on_admitted_job(
                    {
                        "title": title,
                        "company": site.get("company") or "腾讯",
                        "city": norm_city(city),
                        "salary": "薪资面议",
                        "exp": exp,
                        "edu": "",
                        "desc": desc or title,
                        "url": post_url,
                        "posted_at": posted_at,
                        "_key": job_key,
                        "_source": f"official:{site['id']}",
                    }
                )
            if len(posts) < 20:
                break

    return {"discovered": discovered, "admitted": admitted, "filtered": filtered, "filterReasons": filter_reasons, "seenKeys": seen_keys}


def _sync_feishu_site(
    site: dict[str, Any],
    *,
    search_keywords: list[str],
    allowed_cities: list[str],
    relevance_keywords: Optional[list[str]],
    blacklist_keywords: Optional[list[str]],
    existing_by_key: dict[str, int],
    on_admitted_job: Callable[[dict[str, Any]], None],
    reused_ids: set[int],
    should_stop: Callable[[], bool],
    project_dir: Path,
    headless: bool = True,
    http_session: Optional[requests.Session] = None,
) -> dict[str, int]:
    parsed = urllib.parse.urlparse(site["listUrl"])
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path_parts = [p for p in (parsed.path or "").split("/") if p]
    website_path = path_parts[0] if path_parts else "index"

    sess = http_session or requests.Session()
    headers = {
        **_HTTP_HEADERS,
        "Origin": origin,
        "Referer": site["listUrl"],
        "website-path": website_path,
        "Content-Type": "application/json",
    }

    try:
        csrf_resp = sess.post(f"{origin}/api/v1/csrf/token", json={}, headers=headers, timeout=12)
        csrf_json = csrf_resp.json() if csrf_resp.ok else {}
        csrf_token = str(((csrf_json.get("data") or {}).get("token")) or "").strip()
        if not csrf_resp.ok or csrf_json.get("code") not in (0, "0", None) or not csrf_token:
            raise RuntimeError(f"feishu_csrf_unavailable:{csrf_resp.status_code}")
    except Exception:
        print(f"  [INFO] {site['name']} 直连飞书接口受限，切换至浏览器页面提取...")
        return _sync_browser_site(
            site,
            search_keywords=search_keywords,
            allowed_cities=allowed_cities,
            relevance_keywords=relevance_keywords,
            blacklist_keywords=blacklist_keywords,
            existing_by_key=existing_by_key,
            on_admitted_job=on_admitted_job,
            reused_ids=reused_ids,
            should_stop=should_stop,
            project_dir=project_dir,
            headless=headless,
        )

    headers["x-csrf-token"] = csrf_token
    queries = search_keywords if (site.get("useDirectionKeywords", True) and search_keywords) else [""]
    max_items = int(site.get("maxItemsPerSync") or 30)
    enforce_cities = bool(site.get("useDirectionCities", True))

    discovered = admitted = filtered = 0
    filter_reasons = {"title": 0, "city": 0, "blacklist": 0}
    seen_ids: set[str] = set()
    seen_keys: set[str] = set()

    for kw in queries:
        if should_stop() or admitted >= max_items:
            break
        resp = sess.post(
            f"{origin}/api/v1/search/job/posts",
            json={
                "keyword": kw,
                "limit": 30,
                "offset": 0,
                "job_category_id_list": [],
                "tag_id_list": [],
                "location_code_list": [],
                "subject_id_list": [],
                "recruitment_type_id_list": [],
                "portal_type": 6,
                "portal_entrance": 1,
            },
            headers=headers,
            timeout=15,
        )
        if not resp.ok:
            continue
        data = (resp.json() or {}).get("data") or {}
        posts = data.get("job_post_list") or []
        for post in posts:
            if should_stop() or admitted >= max_items:
                break
            post_id = str(post.get("id") or post.get("code") or "").strip()
            if not post_id or post_id in seen_ids:
                continue
            seen_ids.add(post_id)
            discovered += 1
            title = str(post.get("title") or "").strip()
            city_info = post.get("city_info") or {}
            city_list = post.get("city_list") or []
            city = str(city_info.get("name") or "").strip()
            if not city and isinstance(city_list, list) and city_list:
                city = ",".join(str(c.get("name") or "") for c in city_list if isinstance(c, dict) and c.get("name"))

            ok, reason_code = matches_direction_filters(
                title,
                city,
                keywords=search_keywords,
                allowed_cities=allowed_cities,
                relevance_keywords=relevance_keywords,
                blacklist_keywords=blacklist_keywords,
                enforce_cities=enforce_cities,
            )
            if not ok:
                filtered += 1
                if reason_code == "city_mismatch":
                    filter_reasons["city"] += 1
                elif reason_code == "blacklist_hit":
                    filter_reasons["blacklist"] += 1
                else:
                    filter_reasons["title"] += 1
                continue

            job_key = f"official:{site['id']}:{post_id}"
            seen_keys.add(job_key)
            if job_key in existing_by_key:
                reused_ids.add(int(existing_by_key[job_key]))
                admitted += 1
                continue

            desc = _compose_jd(post.get("description"), post.get("requirement"))
            detail_url = f"{origin}/{website_path}/position/{post_id}/detail"
            posted_at = _normalize_posted_at(
                post.get("publish_time") or post.get("modify_time") or post.get("create_time")
            )
            admitted += 1
            on_admitted_job(
                {
                    "title": title,
                    "company": site.get("company") or site.get("name") or "招聘官网",
                    "city": norm_city(city.split(",")[0] if city else ""),
                    "salary": "薪资面议",
                    "exp": "",
                    "edu": "",
                    "desc": desc or title,
                    "url": detail_url,
                    "posted_at": posted_at,
                    "_key": job_key,
                    "_source": f"official:{site['id']}",
                }
            )

    return {"discovered": discovered, "admitted": admitted, "filtered": filtered, "filterReasons": filter_reasons, "seenKeys": seen_keys}


_JSON_TITLE_KEYS = ("title", "jobName", "jobNameNew", "recruitPostName", "positionName", "positionTitle", "postName", "postTitle", "job_title", "name")
_JSON_ID_KEYS = ("id", "postId", "jobId", "positionId", "advertisementsIntegrationId", "job_id", "positionCode", "code", "reqId", "publishId")
_JSON_CITY_KEYS = ("city", "cityName", "locationName", "workLocation", "workCity", "workPlace", "workPlaceStr", "workplaceName", "workArea", "workAddress", "place", "address")
_JSON_RESP_KEYS = ("description", "responsibility", "mainBusiness", "duty", "workContent", "jobDuty", "jobContent", "jobDesc", "desc")
_JSON_REQ_KEYS = ("requirement", "jobRequire", "serviceCondition", "qualification", "jobRequirement", "demand", "condition")
_JSON_URL_KEYS = ("postUrl", "PostURL", "detailUrl", "jobUrl", "applyUrl", "url")
_JSON_DATE_KEYS = (
    "publish_time",
    "publishTime",
    "publishDate",
    "formatPublishTime",
    "releaseDate",
    "releaseTime",
    "update_time",
    "updateTime",
    "LastUpdateTime",
    "lastUpdateTime",
    "modify_time",
    "modifyTime",
    "postDate",
    "create_time",
    "createTime",
)


def _extract_jobs_from_json_payload(node: Any, base_url: str, out: list[dict[str, Any]], depth: int = 0) -> None:
    if depth > 8 or len(out) > 250:
        return
    if isinstance(node, list):
        for elem in node[:120]:
            _extract_jobs_from_json_payload(elem, base_url, out, depth + 1)
        return
    if not isinstance(node, dict):
        return

    title_val = ""
    for k in _JSON_TITLE_KEYS:
        v = node.get(k)
        if isinstance(v, str) and 2 <= len(v.strip()) <= 90:
            title_val = v.strip()
            break

    has_job_signal = any(
        k in node
        for k in (
            "requirement",
            "Requirement",
            "responsibility",
            "Responsibility",
            "mainBusiness",
            "jobRequire",
            "advertisementsIntegrationId",
            "job_category",
            "city_info",
            "workLocation",
            "recruitPostName",
            "RecruitPostName",
            "positionName",
            "positionCode",
            "positionDeptName",
            "formatPublishTime",
            "jobDuty",
            "jobRequirement",
            "workContent",
            "serviceCondition",
            "postId",
            "postType",
            "addressDetailList",
            "competencyType",
            "jobNature",
            "workplaceIds",
            "fatherOrgAliasName",
            "salaryMin",
            "workYears",
        )
    )
    if title_val and has_job_signal:
        post_id = ""
        for k in _JSON_ID_KEYS:
            v = node.get(k)
            if isinstance(v, (str, int)) and str(v).strip():
                post_id = str(v).strip()
                break
        city = ""
        for k in _JSON_CITY_KEYS:
            v = node.get(k)
            if isinstance(v, str) and v.strip():
                city = v.strip()
                break
        if not city and isinstance(node.get("city_info"), dict):
            city = str(node["city_info"].get("name") or "").strip()
        if not city and isinstance(node.get("addressDetailList"), list) and node["addressDetailList"]:
            first_addr = node["addressDetailList"][0]
            if isinstance(first_addr, dict):
                city = str(first_addr.get("addressDetail") or first_addr.get("cityName") or "").strip()
        if not city and isinstance(node.get("LocationName"), str):
            city = node["LocationName"].strip()

        resp_txt = ""
        for k in (*_JSON_RESP_KEYS, "Responsibility"):
            if isinstance(node.get(k), str) and node[k].strip():
                resp_txt = node[k].strip()
                break
        req_txt = ""
        for k in (*_JSON_REQ_KEYS, "Requirement"):
            if isinstance(node.get(k), str) and node[k].strip():
                req_txt = node[k].strip()
                break

        item_url = ""
        for k in _JSON_URL_KEYS:
            if isinstance(node.get(k), str) and node[k].strip():
                item_url = urllib.parse.urljoin(base_url, node[k].strip())
                break
        if not item_url and post_id:
            parsed = urllib.parse.urlparse(base_url)
            origin = f"{parsed.scheme}://{parsed.netloc}"
            host = (parsed.hostname or "").lower()
            if ".jobs.feishu.cn" in host or ".jobs.f.mioffice.cn" in host or "bytedance.com" in host:
                seg = next((p for p in (parsed.path or "").split("/") if p), "index")
                item_url = f"{origin}/{seg}/position/{post_id}/detail"
            elif "jobs.mihoyo.com" in host:
                item_url = f"https://jobs.mihoyo.com/#/position/{post_id}"
            elif "job.xiaohongshu.com" in host:
                item_url = f"https://job.xiaohongshu.com/social/position/{post_id}"
            elif "talent.baidu.com" in host:
                item_url = f"https://talent.baidu.com/jobs/detail/SOCIAL/{post_id}"
            elif "career.huawei.com" in host:
                item_url = f"https://career.huawei.com/cn/social-recruitment-job-detail?jobId={post_id}"

        posted_at = ""
        for k in _JSON_DATE_KEYS:
            if node.get(k) not in (None, ""):
                posted_at = _normalize_posted_at(node.get(k))
                if posted_at:
                    break

        bonus_txt = ""
        for k in ("ImportantItem", "bonus", "plus", "prefer", "preferred"):
            if isinstance(node.get(k), str) and node[k].strip():
                bonus_txt = node[k].strip()
                break
        hl_txt = ""
        for k in ("PostLightItem", "highlights", "highlight", "welfare"):
            if isinstance(node.get(k), str) and node[k].strip():
                hl_txt = node[k].strip()
                break

        out.append(
            {
                "id": post_id,
                "title": title_val,
                "city": city,
                "desc": _compose_jd(resp_txt, req_txt, bonus=bonus_txt, highlights=hl_txt),
                "url": item_url or base_url,
                "posted_at": posted_at,
            }
        )
        return

    for v in node.values():
        if isinstance(v, (dict, list)):
            _extract_jobs_from_json_payload(v, base_url, out, depth + 1)


def _build_monitor_browser(profile_dir: Path, port: int, headless: bool = True):
    from DrissionPage import ChromiumOptions, ChromiumPage
    from DrissionPage.common import Settings

    Settings.set_singleton_tab_obj(False)
    co = ChromiumOptions()
    # auto_port(True) allocates an isolated temp profile + free DevTools port,
    # avoiding Windows Chrome SingletonLock / port bind conflicts.
    co.auto_port(True)
    co.headless(bool(headless))
    co.set_argument("--disable-blink-features=AutomationControlled")
    co.set_argument("--window-size=1440,920")
    co.set_argument("--lang=zh-CN")
    page = ChromiumPage(addr_or_opts=co)
    try:
        page.set.timeouts(base=20, page_load=25, script=15)
    except Exception:
        pass
    return page


def _sync_browser_site(
    site: dict[str, Any],
    *,
    search_keywords: list[str],
    allowed_cities: list[str],
    relevance_keywords: Optional[list[str]],
    blacklist_keywords: Optional[list[str]],
    existing_by_key: dict[str, int],
    on_admitted_job: Callable[[dict[str, Any]], None],
    reused_ids: set[int],
    should_stop: Callable[[], bool],
    project_dir: Path,
    headless: bool = True,
) -> dict[str, int]:
    profile_dir = project_dir / ".career_monitor_profile"
    port = find_free_port(9330 + random.randint(1, 50))
    page = _build_monitor_browser(profile_dir, port, headless=headless)
    list_url = str(site["listUrl"]).strip()
    use_kw = bool(site.get("useDirectionKeywords", True)) and bool(search_keywords)
    max_items = int(site.get("maxItemsPerSync") or 30)
    enforce_cities = bool(site.get("useDirectionCities", True))

    candidates: list[dict[str, Any]] = []
    try:
        try:
            page.listen.start(r"(?i)(api|post|job|position|recruit|search|query|list|httservice)", is_regex=True)
        except Exception:
            pass

        if use_kw and "{keyword}" in list_url:
            for kw in search_keywords:
                if should_stop():
                    break
                target_url = list_url.replace("{keyword}", urllib.parse.quote(kw))
                page.get(target_url)
                time.sleep(2.5)
                _harvest_browser_candidates(page, target_url, candidates)
        else:
            page.get(list_url)
            time.sleep(2.8)

            any_typed = False
            if use_kw:
                for kw in search_keywords[:5]:
                    if should_stop():
                        break
                    typed = _try_type_search_keyword_in_page(page, kw)
                    if not typed:
                        break
                    any_typed = True
                    time.sleep(2.5)
                    _harvest_browser_candidates(page, str(getattr(page, "url", "") or list_url), candidates)

            if not any_typed:
                _harvest_browser_candidates(page, str(getattr(page, "url", "") or list_url), candidates)

        discovered = 0
        admitted = 0
        filtered = 0
        filter_reasons = {"title": 0, "city": 0, "blacklist": 0}
        seen_identities: set[str] = set()
        seen_keys: set[str] = set()

        for cand in candidates:
            if should_stop() or admitted >= max_items:
                break
            title = str(cand.get("title") or "").strip()
            if not title:
                continue
            cand_url = str(cand.get("url") or list_url).strip()
            cand_id = str(cand.get("id") or "").strip()
            identity = cand_id or hashlib.md5(f"{title}:{cand_url}".encode("utf-8")).hexdigest()[:12]
            if identity in seen_identities:
                continue
            seen_identities.add(identity)
            discovered += 1

            city = str(cand.get("city") or "").strip()
            ok, reason_code = matches_direction_filters(
                title,
                city,
                keywords=search_keywords,
                allowed_cities=allowed_cities,
                relevance_keywords=relevance_keywords,
                blacklist_keywords=blacklist_keywords,
                enforce_cities=enforce_cities,
            )
            if not ok:
                filtered += 1
                if reason_code == "city_mismatch":
                    filter_reasons["city"] += 1
                elif reason_code == "blacklist_hit":
                    filter_reasons["blacklist"] += 1
                else:
                    filter_reasons["title"] += 1
                continue

            job_key = f"official:{site['id']}:{identity}"
            seen_keys.add(job_key)
            if job_key in existing_by_key:
                reused_ids.add(int(existing_by_key[job_key]))
                admitted += 1
                continue

            desc = str(cand.get("desc") or "").strip()
            needs_detail = (
                len(desc) < 120
                or desc.endswith(("...", "…"))
                or (
                    not cand.get("id")
                    and not any(k in desc for k in ("任职要求", "岗位要求", "任职资格", "职位要求"))
                )
            )
            if needs_detail and cand_url and cand_url != list_url:
                detail_text = _fetch_detail_text_in_tab(page, cand_url)
                if detail_text and len(detail_text) >= len(desc) * 0.6:
                    desc = detail_text

            admitted += 1
            on_admitted_job(
                {
                    "title": title,
                    "company": site.get("company") or site.get("name") or "招聘官网",
                    "city": norm_city(city),
                    "salary": "薪资面议",
                    "exp": "",
                    "edu": "",
                    "desc": desc or title,
                    "url": cand_url,
                    "posted_at": _normalize_posted_at(cand.get("posted_at")),
                    "_key": job_key,
                    "_source": f"official:{site['id']}",
                }
            )

        return {"discovered": discovered, "admitted": admitted, "filtered": filtered, "filterReasons": filter_reasons, "seenKeys": seen_keys}
    finally:
        try:
            page.quit()
        except Exception:
            pass


def _harvest_browser_candidates(page: Any, current_url: str, out: list[dict[str, Any]]) -> None:
    try:
        for packet in page.listen.steps(timeout=0.4):
            body = getattr(getattr(packet, "response", None), "body", None)
            if isinstance(body, (dict, list)):
                _extract_jobs_from_json_payload(body, current_url, out)
            elif isinstance(body, str) and body.strip().startswith(("{", "[")):
                try:
                    _extract_jobs_from_json_payload(json.loads(body), current_url, out)
                except Exception:
                    pass
    except Exception:
        pass

    try:
        dom_items = page.run_js(
            r"""
            const results = [];
            const anchors = Array.from(document.querySelectorAll('a[href]'));
            const badgeRe = /^(热招|急招|急聘|新|新岗位|推荐|置顶|校招|社招|实习|全职|兼职|内推|hot|new|urgent|top)$/i;
            const navRe = /^(首页|社会招聘|校园招聘|登录|注册|关于我们|投递记录|个人中心|立即申请|查看详情|常见问题|人在大疆|更多|联系我们|加入我们|隐私协议|用户协议)$/;
            for (const a of anchors) {
              const href = a.href || '';
              if (!href || href.startsWith('javascript:')) continue;
              const lower = href.toLowerCase();
              if (/#\/page\/|\/better-us\b|\/campus\/?$|\/social\/?$|#\/jobs\/?$/.test(lower)) continue;
              const looksLikeJob = /job|position|post|detail|career|apply|recruit|jd/.test(lower);
              if (!looksLikeJob) continue;
              const rawText = (a.innerText || a.textContent || '').trim();
              if (!rawText || rawText.length < 3 || rawText.length > 4000) continue;
              const lines = rawText.split(/\n+/).map(s => s.trim()).filter(Boolean);
              let titleIdx = 0;
              while (titleIdx < lines.length && (badgeRe.test(lines[titleIdx]) || lines[titleIdx].length < 2)) {
                titleIdx++;
              }
              const title = lines[titleIdx] || '';
              if (!title || title.length < 2 || title.length > 90) continue;
              if (navRe.test(title)) continue;
              const cityMatch = rawText.match(/(北京|上海|广州|深圳|杭州|成都|武汉|南京|苏州|西安|长沙|重庆|厦门|天津|珠海|东莞|合肥|郑州)/);
              const dateMatch = rawText.match(/(?:发布于|更新于|发布时间|更新时间)?\s*(20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2})/);
              const bodyLines = lines.slice(titleIdx + 1).filter(l => l !== '|' && !/^发布于/.test(l));
              results.push({
                title,
                city: cityMatch ? cityMatch[1] : '',
                url: href,
                posted_at: dateMatch ? dateMatch[1] : '',
                desc: bodyLines.join('\n')
              });
              if (results.length >= 80) break;
            }
            return results;
            """
        )
        if isinstance(dom_items, list):
            for item in dom_items:
                if isinstance(item, dict) and item.get("title"):
                    out.append(item)
    except Exception:
        pass


def _try_type_search_keyword_in_page(page: Any, keyword: str) -> bool:
    try:
        inp = page.ele(
            "xpath://input[not(@type='hidden') and not(@type='password') and not(@type='checkbox') and not(@type='radio') and "
            "(contains(@placeholder, '搜索') or contains(@placeholder, '职位') or "
            "contains(@placeholder, '岗位') or contains(@placeholder, '关键词') or "
            "contains(@placeholder, '关键字') or @type='search' or "
            "contains(@class, 'search-ipt') or contains(@class, 'search-input'))]",
            timeout=4.0,
        )
        if not inp:
            return False
        inp.input(f"{keyword}\n", clear=True)
        try:
            page.run_js(
                """
                const btn = document.querySelector(
                  '.search-btn, .btn-search, button[class*="search"], [class*="search-btn"], [class*="searchBtn"]'
                );
                if (btn && btn.offsetParent !== null) btn.click();
                """
            )
        except Exception:
            pass
        return True
    except Exception:
        return False


def _fetch_detail_text_in_tab(page: Any, detail_url: str) -> str:
    tab = None
    try:
        tab = page.new_tab(detail_url)
        try:
            tab.set.timeouts(base=8, page_load=12, script=8)
        except Exception:
            pass
        time.sleep(1.5)
        text = str(
            tab.run_js(
                """
                const selectors = [
                  '[class*="job-detail"]', '[class*="position-detail"]', '[class*="post-detail"]',
                  '[class*="jd-content"]', '[class*="description"]', 'article', 'main'
                ];
                for (const sel of selectors) {
                  const node = document.querySelector(sel);
                  if (node && (node.innerText || '').trim().length >= 60) {
                    return node.innerText.trim().slice(0, 6000);
                  }
                }
                return (document.body?.innerText || '').trim().slice(0, 5000);
                """
            )
            or ""
        ).strip()
        if text:
            m = re.search(r"(职位描述|岗位职责|工作职责|职位介绍)\s*[:：]?", text)
            if m and 0 < m.start() < 600:
                text = text[m.start():].strip()
        return text
    except Exception:
        return ""
    finally:
        if tab is not None:
            try:
                tab.close()
            except Exception:
                pass


def _resolve_target_sites(project_dir: Path, site_ids: Optional[list[str]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    all_sites = _load_sites_raw(project_dir)
    existing_by_id = {str(s.get("id") or ""): s for s in all_sites}
    requested_ids = [str(s).strip() for s in (site_ids or []) if str(s).strip()]

    if requested_ids:
        preset_by_id = {str(p["id"]): p for p in PRESET_CAREER_SITES}
        changed = False
        for req_id in requested_ids:
            if req_id not in existing_by_id and req_id in preset_by_id:
                p = preset_by_id[req_id]
                new_rec: dict[str, Any] = {
                    "id": p["id"],
                    "name": p["name"],
                    "company": p["company"],
                    "connector": p["connector"],
                    "resolvedConnector": resolve_connector(p["connector"], p["listUrl"]),
                    "listUrl": p["listUrl"],
                    "enabled": True,
                    "useDirectionKeywords": True,
                    "useDirectionCities": True,
                    "maxItemsPerSync": 30,
                    "lastSyncAt": "",
                    "lastDiscoveredCount": 0,
                    "lastAdmittedCount": 0,
                    "lastFilteredCount": 0,
                    "lastInsertedCount": 0,
                    "lastError": "",
                }
                all_sites.append(new_rec)
                existing_by_id[req_id] = new_rec
                changed = True
        if changed:
            _save_sites_raw(project_dir, all_sites)
        req_set = set(requested_ids)
        target_sites = [s for s in all_sites if s.get("id") in req_set]
    else:
        target_sites = [s for s in all_sites if bool(s.get("enabled", True))]

    return all_sites, target_sites


_OFFICIAL_CLOSED_MARKERS = (
    "该职位已停止招聘",
    "该岗位已停止招聘",
    "职位已关闭",
    "岗位已关闭",
    "职位已下线",
    "岗位已下线",
    "职位不存在",
    "岗位不存在",
    "该职位已招满",
    "招聘已结束",
    "职位已失效",
    "position is closed",
    "no longer available",
)


def _check_official_job_still_open(
    connector: str,
    site: dict[str, Any],
    job_key: str,
    url: str,
    http_session: Optional[requests.Session] = None,
) -> str:
    """Confirm whether a previously-stored official job missing from latest list is truly closed."""
    sess = http_session or requests.Session()
    post_id = job_key.split(":", 2)[2] if job_key.count(":") >= 2 else ""
    try:
        if connector == "tencent" and post_id:
            resp = sess.get(
                "https://careers.tencent.com/tencentcareer/api/post/ByPostId",
                params={"timestamp": int(time.time() * 1000), "postId": post_id, "language": "zh-cn"},
                headers=_HTTP_HEADERS,
                timeout=10,
            )
            if not resp.ok:
                return "unknown"
            data = (resp.json() or {}).get("Data")
            if not data or not str(data.get("RecruitPostName") or "").strip():
                return "closed"
            return "open"
        if connector == "feishu" and post_id and url:
            parsed = urllib.parse.urlparse(url)
            origin = f"{parsed.scheme}://{parsed.netloc}"
            path_parts = [p for p in (parsed.path or "").split("/") if p]
            website_path = path_parts[0] if path_parts else "index"
            resp = sess.get(
                f"{origin}/api/v1/job/posts/{post_id}",
                headers={**_HTTP_HEADERS, "website-path": website_path, "Referer": url},
                timeout=10,
            )
            if resp.status_code in (404, 410):
                return "closed"
            if resp.ok:
                payload = resp.json() if "json" in (resp.headers.get("content-type") or "").lower() else {}
                if isinstance(payload, dict) and payload.get("code") not in (0, "0", None):
                    return "closed"
                if isinstance(payload, dict) and payload.get("data"):
                    return "open"
        if url.startswith(("http://", "https://")):
            resp = sess.get(url, headers=_HTTP_HEADERS, timeout=10, allow_redirects=True)
            if resp.status_code in (404, 410):
                return "closed"
            if resp.ok:
                body = (resp.text or "")[:12000].lower()
                if any(m in body for m in _OFFICIAL_CLOSED_MARKERS):
                    return "closed"
    except Exception:
        return "unknown"
    return "unknown"


def _verify_missing_official_jobs(
    project_dir: Path,
    site: dict[str, Any],
    connector: str,
    seen_keys: set[str],
    *,
    http_session: Optional[requests.Session] = None,
    max_checks: int = 12,
) -> int:
    """Verify official jobs from this site that disappeared from the latest sync list."""
    db_path = project_dir / "jobs_data.db"
    if not db_path.is_file():
        return 0
    source_tag = f"official:{site['id']}"
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        has_live = "live_status" in cols
        where_open = "AND COALESCE(live_status, '') != 'closed'" if has_live else ""
        rows = conn.execute(
            f"SELECT id, job_key, title, url FROM jobs WHERE source = ? {where_open} ORDER BY last_seen ASC LIMIT 200",
            (source_tag,),
        ).fetchall()
    finally:
        conn.close()

    missing_rows = [r for r in rows if str(r["job_key"] or "") not in seen_keys]
    closed_count = 0
    for row in missing_rows[:max_checks]:
        status = _check_official_job_still_open(
            connector,
            site,
            str(row["job_key"] or ""),
            str(row["url"] or ""),
            http_session=http_session,
        )
        if status == "closed":
            jid = int(row["id"])
            mark_job_closed_in_db(project_dir, jid, str(row["url"] or ""))
            sk = f"{project_dir.name}:{jid}"
            try:
                if find_pipeline_item(sk):
                    update_pipeline_item_metadata(sk, {"liveStatus": "closed"})
            except Exception:
                pass
            closed_count += 1
            print(f"  [CLOSED] 官网岗位已下线/关闭: [{site.get('company')}] {row['title']}")
    return closed_count


def sync_career_sites_now(
    project_name: Optional[str],
    site_ids: Optional[list[str]] = None,
    *,
    headless: bool = True,
    task_manager: Optional[TaskManager] = None,
    http_session: Optional[requests.Session] = None,
) -> dict[str, Any]:
    project_dir = resolve_project(project_name)
    config = load_config(str(project_dir))
    db_path = str(project_dir / "jobs_data.db")
    all_sites, target_sites = _resolve_target_sites(project_dir, site_ids)
    if not target_sites:
        raise HTTPException(status_code=400, detail="请先开启至少一个要监测的大厂或自定义招聘官网卡片")

    keywords = [str(k).strip() for k in (config.get("keywords") or []) if str(k).strip()]
    allowed_cities = [str(c).strip() for c in (config.get("cities") or {}).keys() if str(c).strip()]
    relevance_keywords = config.get("relevance_keywords")
    blacklist_keywords = config.get("blacklist_keywords")
    cat_rules = config.get("cat_rules")
    min_salary = float(config.get("min_salary", MIN_AVG_SALARY_K))
    auto_shortlist = bool(config.get("auto_shortlist", True))

    existing_index = load_existing_job_index(db_path)
    existing_by_key: dict[str, int] = dict(existing_index.get("by_job_key") or {})
    keys_needing_backfill: set[str] = set()
    if Path(db_path).is_file():
        try:
            conn_bf = sqlite3.connect(db_path, timeout=5.0)
            cols_bf = {str(r[1]) for r in conn_bf.execute("PRAGMA table_info(jobs)").fetchall()}
            if "posted_at" in cols_bf:
                for row_bf in conn_bf.execute(
                    "SELECT job_key FROM jobs WHERE source LIKE 'official:%' AND COALESCE(posted_at, '') = ''"
                ).fetchall():
                    if row_bf[0]:
                        keys_needing_backfill.add(str(row_bf[0]))
            conn_bf.close()
        except Exception:
            pass

    total_discovered = 0
    total_admitted = 0
    total_filtered = 0
    total_inserted = 0
    total_updated = 0
    total_shortlisted = 0
    reused_ids: set[int] = set()
    persisted_keys: set[str] = set()
    run_started_at = dt.datetime.now()

    print(
        f"[INFO] 招聘官网新岗位巡检启动：共 {len(target_sites)} 个官网，"
        f"复用求职方向关键词 {keywords or ['(全部)']} / 城市 {allowed_cities or ['(不限)']}"
    )

    def should_stop() -> bool:
        return bool(task_manager and task_manager.stop_requested)

    for idx, site in enumerate(target_sites, 1):
        if should_stop():
            break
        site_id = str(site.get("id") or "")
        connector = resolve_connector(str(site.get("connector") or "auto"), str(site.get("listUrl") or ""))
        print(f"[{idx}/{len(target_sites)}] 正在巡检 {site.get('name')} ({connector}) -> {site.get('listUrl')}")

        site_inserted = 0

        def on_admitted_job(raw_job: dict[str, Any]) -> None:
            nonlocal total_inserted, total_updated, total_shortlisted, site_inserted
            cleaned = process_one(
                raw_job,
                cat_rules=cat_rules,
                min_salary=min_salary,
                relevance_keywords=relevance_keywords,
                blacklist_keywords=blacklist_keywords,
                target_keywords=keywords,
            )
            if not cleaned:
                return
            jkey = cleaned["_key"]
            if jkey in persisted_keys:
                return
            persisted_keys.add(jkey)
            st = upsert_jobs([cleaned], db_path)
            total_inserted += st["inserted"]
            total_updated += st["updated"]
            site_inserted += st["inserted"]
            row_id = st["id_by_key"].get(jkey, 0)
            if row_id:
                existing_by_key[jkey] = int(row_id)
                added_short = _auto_score_and_shortlist(
                    project_dir.name,
                    [int(row_id)],
                    auto_shortlist=auto_shortlist,
                    task_manager=task_manager,
                )
                total_shortlisted += added_short
                tag = " [高匹配自动入候选]" if added_short else ""
                print(f"  [LIVE] 官网新岗位入库: [{site.get('company')}] {cleaned['title']} ({cleaned['city'] or '不限'}){tag}")

        try:
            if connector == "tencent":
                stats = _sync_tencent_site(
                    site,
                    search_keywords=keywords,
                    allowed_cities=allowed_cities,
                    relevance_keywords=relevance_keywords,
                    blacklist_keywords=blacklist_keywords,
                    existing_by_key=existing_by_key,
                    keys_needing_backfill=keys_needing_backfill,
                    on_admitted_job=on_admitted_job,
                    reused_ids=reused_ids,
                    should_stop=should_stop,
                    http_session=http_session,
                )
            elif connector == "feishu":
                stats = _sync_feishu_site(
                    site,
                    search_keywords=keywords,
                    allowed_cities=allowed_cities,
                    relevance_keywords=relevance_keywords,
                    blacklist_keywords=blacklist_keywords,
                    existing_by_key=existing_by_key,
                    on_admitted_job=on_admitted_job,
                    reused_ids=reused_ids,
                    should_stop=should_stop,
                    project_dir=project_dir,
                    headless=headless,
                    http_session=http_session,
                )
            else:
                stats = _sync_browser_site(
                    site,
                    search_keywords=keywords,
                    allowed_cities=allowed_cities,
                    relevance_keywords=relevance_keywords,
                    blacklist_keywords=blacklist_keywords,
                    existing_by_key=existing_by_key,
                    on_admitted_job=on_admitted_job,
                    reused_ids=reused_ids,
                    should_stop=should_stop,
                    project_dir=project_dir,
                    headless=headless,
                )

            total_discovered += stats["discovered"]
            total_admitted += stats["admitted"]
            total_filtered += stats["filtered"]
            site["lastSyncAt"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            site["lastDiscoveredCount"] = stats["discovered"]
            site["lastAdmittedCount"] = stats["admitted"]
            site["lastFilteredCount"] = stats["filtered"]
            site["lastInsertedCount"] = site_inserted
            site["lastError"] = ""
            seen_keys = set(stats.get("seenKeys") or set())
            site_closed = 0
            if stats["discovered"] > 0 and not should_stop():
                site_closed = _verify_missing_official_jobs(
                    project_dir,
                    site,
                    connector,
                    seen_keys,
                    http_session=http_session,
                )
            site["lastClosedCount"] = site_closed
            reasons = stats.get("filterReasons") or {}
            reason_parts = []
            if reasons.get("title"):
                reason_parts.append(f"标题未命中目标词 {reasons['title']}")
            if reasons.get("city"):
                reason_parts.append(f"城市不符 {reasons['city']}")
            if reasons.get("blacklist"):
                reason_parts.append(f"命中排除词 {reasons['blacklist']}")
            reason_suffix = f"（{' / '.join(reason_parts)}）" if reason_parts else ""
            closed_suffix = f"，核验已关闭 {site_closed} 条" if site_closed else ""
            print(
                f"  [OK] {site.get('name')} 巡检完成：扫描 {stats['discovered']} 条，"
                f"过滤排除 {stats['filtered']} 条{reason_suffix}，命中 {stats['admitted']} 条，新增入库 {site_inserted} 条{closed_suffix}"
            )
        except Exception as exc:
            site["lastSyncAt"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            site["lastError"] = str(exc)[:300]
            print(f"  [WARN] {site.get('name')} 巡检异常: {exc}")

    if reused_ids:
        touch_existing_jobs(reused_ids, db_path)

    site_map = {s.get("id"): s for s in target_sites}
    merged_sites = [site_map.get(s.get("id"), s) for s in all_sites]
    _save_sites_raw(project_dir, merged_sites)

    save_run(
        db_path,
        started_at=run_started_at.strftime("%Y-%m-%d %H:%M:%S"),
        keywords=keywords,
        cities=allowed_cities,
        mode="official_monitor",
        raw_count=total_discovered,
        cleaned_count=total_admitted,
        added_count=total_inserted,
        note=f"sites={len(target_sites)}, filtered={total_filtered}, shortlisted={total_shortlisted}",
    )

    summary = {
        "ok": True,
        "sitesChecked": len(target_sites),
        "discovered": total_discovered,
        "admitted": total_admitted,
        "filteredOut": total_filtered,
        "inserted": total_inserted,
        "updated": total_updated,
        "reused": len(reused_ids),
        "shortlisted": total_shortlisted,
    }
    print(
        f"[OK] 招聘官网巡检汇总：共新增 {total_inserted} 条，刷新已有 {len(reused_ids)} 条，"
        f"按当前方向过滤无关岗位 {total_filtered} 条，高匹配自动入候选 {total_shortlisted} 条"
    )
    return summary


def start_career_site_sync_task(payload: CareerSiteSyncRequest, task_manager: TaskManager) -> dict[str, Any]:
    project_dir = resolve_project(payload.project)
    _, target_sites = _resolve_target_sites(project_dir, payload.siteIds)
    if not target_sites:
        raise HTTPException(status_code=400, detail="请先开启至少一个要监测的大厂或自定义招聘官网卡片")

    def worker() -> None:
        with project_workspace(project_dir.name), capture_task_output(task_manager):
            sync_career_sites_now(
                project_dir.name,
                payload.siteIds,
                headless=bool(payload.headless),
                task_manager=task_manager,
            )

    task_manager.start("career-sync", worker)
    return {"ok": True, "status": "career-sync", "siteCount": len(target_sites)}


class CareerSiteScheduler:
    """Lightweight background scheduler for periodic official career-site checks."""

    def __init__(self, task_manager: TaskManager, poll_seconds: int = 60):
        self._task_manager = task_manager
        self._poll_seconds = max(15, int(poll_seconds))
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="bossflow-career-site-scheduler",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)

    def _loop(self) -> None:
        while not self._stop_event.wait(self._poll_seconds):
            try:
                self._tick()
            except Exception:
                continue

    def _tick(self) -> None:
        if self._task_manager.snapshot().get("running"):
            return
        now = dt.datetime.now()
        for proj_name in project_names():
            if self._task_manager.snapshot().get("running"):
                return
            try:
                project_dir = resolve_project(proj_name)
                doc = _load_sites_doc(project_dir)
                sched = doc.get("schedule") or {}
                if not sched.get("enabled"):
                    continue
                enabled_sites = [s for s in (doc.get("sites") or []) if s.get("enabled", True)]
                if not enabled_sites:
                    continue
                mode = str(sched.get("mode") or "daily_time")
                time_of_day = str(sched.get("timeOfDay") or "09:00")
                interval_hours = max(1, int(sched.get("intervalHours") or 12))
                next_run_str = str(sched.get("nextAutoRunAt") or "").strip()
                due = True
                if next_run_str:
                    try:
                        due = now >= dt.datetime.strptime(next_run_str, "%Y-%m-%d %H:%M:%S")
                    except ValueError:
                        due = True
                if not due:
                    continue

                doc["schedule"]["lastAutoRunAt"] = now.strftime("%Y-%m-%d %H:%M:%S")
                doc["schedule"]["nextAutoRunAt"] = _compute_next_auto_run(
                    now + dt.timedelta(seconds=2),
                    mode,
                    time_of_day,
                    interval_hours,
                )
                _save_sites_doc(project_dir, doc)
                start_career_site_sync_task(
                    CareerSiteSyncRequest(project=proj_name, siteIds=[], headless=True),
                    self._task_manager,
                )
                return
            except Exception:
                continue

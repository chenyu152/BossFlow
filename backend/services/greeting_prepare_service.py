from __future__ import annotations

import random
import re
import threading
import time
from typing import Any, Callable

from fastapi import HTTPException

from backend.schemas.greeting import BatchAutoGreetingRequest, GreetingAutoSendRequest, GreetingPrepareRequest
from backend.services.greeting_service import (
    _validated_job_url,
    load_communicated_lookup,
    preflight_greeting,
    read_greeting_draft,
    record_auto_greeting_result,
    save_greeting_draft,
    update_greeting_prepare_result,
    validate_greeting_message,
)
from backend.services.job_service import mark_job_closed_in_db
from backend.services.pipeline_service import add_jobs_to_pipeline, find_pipeline_item, read_pipeline, update_pipeline_item_metadata
from backend.services.project_service import find_free_port, paths_for_project, resolve_project
from backend.services.task_service import TaskManager, capture_task_output
from backend.services.workspace_service import project_workspace
from crawler.boss import BossCrawler


BrowserRunner = Callable[[dict[str, Any], str, dict[str, str], TaskManager], None]

CHAT_ENTRY_XPATH = (
    "xpath://a[contains(normalize-space(.), '立即沟通') or "
    "contains(normalize-space(.), '继续沟通')] | "
    "//button[contains(normalize-space(.), '立即沟通') or "
    "contains(normalize-space(.), '继续沟通')] | "
    "//*[@role='button' and (contains(normalize-space(.), '立即沟通') or "
    "contains(normalize-space(.), '继续沟通'))]"
)


def _normalize_button_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or ""))


def _open_chat_window(page: Any) -> str:
    """Open the BOSS chat panel with a real browser click.

    ``立即沟通`` sends BOSS's platform-defined greeting before the panel opens.
    ``继续沟通`` only reopens an existing conversation. Neither branch sends the
    BossFlow custom message.
    """
    entries = list(page.eles(CHAT_ENTRY_XPATH, timeout=8) or [])
    visible_entries = []
    for entry in entries:
        try:
            if entry.states.is_displayed:
                visible_entries.append(entry)
        except Exception:
            visible_entries.append(entry)

    if not visible_entries:
        raise RuntimeError("页面上未找到“立即沟通”或“继续沟通”入口，可能岗位已关闭或页面结构已变化")

    entry = next(
        (
            candidate
            for candidate in visible_entries
            if _normalize_button_text(candidate.text) in {"立即沟通", "继续沟通"}
        ),
        visible_entries[0],
    )
    label = _normalize_button_text(entry.text)
    if "立即沟通" in label:
        mode = "initial"
    elif "继续沟通" in label:
        mode = "existing"
    else:
        raise RuntimeError(f"无法识别沟通入口状态：{entry.text}")

    clicked = entry.click(timeout=5)
    if clicked is False:
        raise RuntimeError(f"未能点击“{entry.text}”入口，请在浏览器中手动重试")
    return mode


def _fill_chat_input(page: Any, message: str, timeout: float = 45) -> bool:
    deadline = time.monotonic() + timeout
    chat_input = None
    while time.monotonic() < deadline:
        chat_input = page.ele("#chat-input", timeout=0.5)
        if chat_input:
            try:
                if chat_input.states.is_displayed:
                    break
            except Exception:
                break
        chat_input = None
        time.sleep(0.5)
    if not chat_input:
        return False

    # DrissionPage uses CDP Input.insertText for a normal string. The message is
    # stripped before this point, so this never emits a trailing Enter key.
    chat_input.input(message, clear=True)
    actual = str(
        page.run_js(
            """
            const node = document.querySelector('#chat-input');
            if (!node) return '';
            return ('value' in node ? node.value : node.innerText || node.textContent || '').trim();
            """
        )
        or ""
    ).strip()
    return actual == message.strip()


def _expected_job_token(url: str) -> str:
    match = re.search(r"/job_detail/([^/?#]+)", url)
    return match.group(1) if match else ""


def _prepare_greeting_in_browser(
    item: dict[str, Any],
    message: str,
    paths: dict[str, str],
    task_manager: TaskManager,
) -> None:
    crawler = BossCrawler(
        profile_dir=paths["profilePath"],
        chrome_port=find_free_port(9222),
        config_file=paths["configPath"],
        partial_file=paths["partialPath"],
    )
    task_manager.current_crawler = crawler
    crawler.start_browser(headless=False)
    page = crawler.page
    job_url = str(item.get("url") or "")
    print(f"[INFO] 正在打开目标岗位：{item.get('company', '')} · {item.get('title', '')}")
    page.get(job_url)
    time.sleep(2)

    current_url = str(getattr(page, "url", "") or "")
    body_text = str(page.run_js("return document.body?.innerText || ''") or "")
    if any(m in body_text for m in _JOB_CLOSED_MARKERS):
        project_name = str(item.get("project") or str(item.get("sourceKey") or "").partition(":")[0]).strip()
        if project_name:
            try:
                mark_job_closed_in_db(resolve_project(project_name), item.get("jobId"), job_url)
                if item.get("sourceKey"):
                    update_pipeline_item_metadata(str(item["sourceKey"]), {"liveStatus": "closed"})
            except Exception:
                pass
        raise RuntimeError("该岗位已停止招聘或关闭，已自动标记为已关闭")
    title = str(item.get("title") or "").strip()
    company = str(item.get("company") or "").strip()
    token = _expected_job_token(job_url)
    identity_matches = bool(token and token in current_url) or bool(
        title and title in body_text and (not company or company in body_text)
    )
    if not identity_matches:
        if "登录" in body_text or "/login" in current_url:
            raise RuntimeError("BOSS 登录状态已失效，请先完成登录后重试")
        raise RuntimeError("无法确认当前页面是所选岗位，已停止填入消息")

    chat_mode = _open_chat_window(page)
    if chat_mode == "initial":
        print("[INFO] 已点击“立即沟通”；BOSS 将先发送平台预设问候，正在等待沟通框")
    else:
        print("[INFO] 已点击“继续沟通”；正在打开已有会话")

    if not _fill_chat_input(page, message):
        if chat_mode == "initial":
            raise RuntimeError("已触发 BOSS 预设问候，但未能安全填入 BossFlow 话术；请在浏览器中手动粘贴")
        raise RuntimeError("已有沟通窗口已打开，但未能安全填入 BossFlow 话术；请在浏览器中手动粘贴")

    try:
        from crawler.platform_utils import activate_chrome

        activate_chrome()
    except Exception:
        pass
    print("[OK] BossFlow 话术已填入沟通框但未发送；请在可见浏览器中检查并亲自发送")


def start_greeting_prepare_task(
    payload: GreetingPrepareRequest,
    task_manager: TaskManager,
    *,
    browser_runner: BrowserRunner | None = None,
) -> dict[str, Any]:
    project_name = str(payload.sourceKey or "").partition(":")[0]
    project_dir = resolve_project(project_name)
    with project_workspace(project_name):
        preflight = preflight_greeting(payload.sourceKey, payload.message, task_manager.snapshot())
        if not preflight["canProceed"]:
            raise HTTPException(status_code=400, detail="；".join(preflight["errors"]))
        if not payload.confirmed:
            raise HTTPException(status_code=400, detail="请先在确认窗口核对岗位与沟通内容")
        item = find_pipeline_item(payload.sourceKey)
        if not item:
            raise HTTPException(status_code=404, detail=f"Pipeline item not found: {payload.sourceKey}")

    paths = paths_for_project(project_dir)
    runner = browser_runner or _prepare_greeting_in_browser
    start_gate = threading.Event()
    cancelled_before_start = threading.Event()

    def worker() -> None:
        start_gate.wait()
        if cancelled_before_start.is_set():
            return
        with project_workspace(project_name), capture_task_output(task_manager):
            try:
                runner(item, payload.message.strip(), paths, task_manager)
                update_greeting_prepare_result(payload.sourceKey, payload.message.strip(), "prepared")
            except Exception as exc:
                update_greeting_prepare_result(
                    payload.sourceKey,
                    payload.message.strip(),
                    "prepare_failed",
                    error=str(exc),
                )
                raise

    task_manager.start("greeting-prepare", worker)
    try:
        with project_workspace(project_name):
            draft = save_greeting_draft(payload.sourceKey, payload.message.strip(), "preparing")["draft"]
    except Exception:
        cancelled_before_start.set()
        start_gate.set()
        raise
    start_gate.set()
    return {
        "ok": True,
        "status": "preparing",
        "message": "正在准备沟通；首次联系会触发 BOSS 预设问候，BossFlow 话术只填入、不发送",
        "draft": draft,
        "preview": preflight["preview"],
    }


CHAT_SEND_BTN_XPATH = (
    "xpath://button[contains(@class, 'btn-send') or normalize-space(.)='发送'] | "
    "//div[contains(@class, 'chat-op') or contains(@class, 'submit-content')]//*[self::button or self::a or @role='button'][normalize-space(.)='发送']"
)

_DAILY_LIMIT_MARKERS = (
    "今日沟通人数已达上限",
    "主动沟通达上限",
    "沟通次数已达上限",
    "开聊人数已达上限",
    "今日主动沟通次数已用完",
)

_SECURITY_CHALLENGE_MARKERS = (
    "安全验证",
    "滑动验证",
    "请完成安全验证",
    "点击按钮进行验证",
    "访问异常",
)

_JOB_CLOSED_MARKERS = (
    "职位已关闭",
    "岗位已关闭",
    "停止招聘",
    "已停止招聘",
    "该职位已下线",
    "职位已下线",
    "职位不存在",
    "该职位不存在",
)


class GreetingCircuitBreakerError(RuntimeError):
    """Raised when batch greeting must halt immediately for account safety or verification."""


def _is_page_job_closed(page: Any, body_text: str = "") -> bool:
    text = body_text or str(page.run_js("return document.body?.innerText || ''") or "")
    if any(m in text for m in _JOB_CLOSED_MARKERS):
        return True
    try:
        op_text = str(
            page.run_js(
                "return Array.from(document.querySelectorAll('.btn-startchat, .job-op, .op-btn-chat, .info-primary')).map(n => n.innerText || '').join(' ')"
            )
            or ""
        )
        if any(m in op_text for m in _JOB_CLOSED_MARKERS):
            return True
    except Exception:
        pass
    return False


def _inspect_page_safety(page: Any) -> str | None:
    """Check for anti-bot verification, login loss, daily quota limit, or closed job.

    Never attempts to bypass or click through verification gates.
    """
    current_url = str(getattr(page, "url", "") or "").lower()
    body_text = str(page.run_js("return document.body?.innerText || ''") or "")

    if "verify-slider" in current_url or "captcha" in current_url or any(m in body_text for m in _SECURITY_CHALLENGE_MARKERS):
        raise GreetingCircuitBreakerError("检测到 BOSS 安全验证页面，已立即暂停自动打招呼；请在打开的浏览器窗口人工完成验证后再试")
    if "/user/login" in current_url or ("扫码登录" in body_text and "验证码登录" in body_text):
        raise GreetingCircuitBreakerError("BOSS 登录状态已失效，已暂停自动打招呼；请先完成登录")
    if any(m in body_text for m in _DAILY_LIMIT_MARKERS):
        raise GreetingCircuitBreakerError("已达到 BOSS 直聘今日主动沟通人数上限，批量任务已安全停止")
    if _is_page_job_closed(page, body_text):
        return "closed"
    return None


def _inspect_chat_entry(page: Any) -> tuple[Any | None, str]:
    entries = list(page.eles(CHAT_ENTRY_XPATH, timeout=6) or [])
    visible_entries = []
    for entry in entries:
        try:
            if entry.states.is_displayed:
                visible_entries.append(entry)
        except Exception:
            visible_entries.append(entry)
    if not visible_entries:
        return None, "missing"
    entry = next(
        (
            c
            for c in visible_entries
            if _normalize_button_text(c.text) in {"立即沟通", "继续沟通"}
        ),
        visible_entries[0],
    )
    label = _normalize_button_text(entry.text)
    if "立即沟通" in label:
        return entry, "initial"
    if "继续沟通" in label:
        return entry, "existing"
    return entry, "unknown"


def _click_chat_send_button(page: Any, timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        buttons = list(page.eles(CHAT_SEND_BTN_XPATH, timeout=0.8) or [])
        for btn in buttons:
            try:
                if hasattr(btn, "states") and not btn.states.is_displayed:
                    continue
                clicked = btn.click(timeout=3)
                if clicked is False:
                    continue
                time.sleep(0.8)
                remaining = str(
                    page.run_js(
                        """
                        const node = document.querySelector('#chat-input');
                        if (!node) return '';
                        return ('value' in node ? node.value : node.innerText || node.textContent || '').trim();
                        """
                    )
                    or ""
                ).strip()
                if not remaining:
                    return True
            except Exception:
                continue
        time.sleep(0.4)
    return False


def _auto_greet_single_job_on_page(
    page: Any,
    item: dict[str, Any],
    *,
    custom_message: str = "",
    skip_if_existing: bool = True,
) -> dict[str, str]:
    """Execute auto-greeting on one job using an already-open DrissionPage instance."""
    job_url = str(item.get("url") or "").strip()
    company = str(item.get("company") or "").strip()
    title = str(item.get("title") or "").strip()

    page.get(job_url)
    time.sleep(random.uniform(0.9, 1.4))

    page_state = _inspect_page_safety(page)
    if page_state == "closed":
        return {"status": "job_closed", "method": "none", "sentMessage": "", "reason": "岗位已停止招聘或关闭，已自动标记为已关闭"}

    current_url = str(getattr(page, "url", "") or "")
    body_text = str(page.run_js("return document.body?.innerText || ''") or "")
    token = _expected_job_token(job_url)
    identity_matches = bool(token and token in current_url) or bool(
        title and title in body_text and (not company or company in body_text)
    )
    if not identity_matches:
        _inspect_page_safety(page)
        if _is_page_job_closed(page, body_text):
            return {"status": "job_closed", "method": "none", "sentMessage": "", "reason": "岗位已停止招聘或关闭，已自动标记为已关闭"}
        return {"status": "prepare_failed", "method": "none", "sentMessage": "", "reason": "页面身份与目标岗位不匹配"}

    entry, mode = _inspect_chat_entry(page)
    if mode == "missing" or entry is None:
        if _is_page_job_closed(page, body_text):
            return {"status": "job_closed", "method": "none", "sentMessage": "", "reason": "岗位已关闭，已自动标记为已关闭"}
        return {"status": "prepare_failed", "method": "none", "sentMessage": "", "reason": "未找到“立即沟通/继续沟通”按钮"}

    if mode == "existing":
        if skip_if_existing:
            return {
                "status": "already_communicated",
                "method": "platform_existing",
                "sentMessage": "",
                "reason": "页面显示“继续沟通”，此前已沟通过，自动跳过并同步状态",
            }

    clicked = entry.click(timeout=5)
    if clicked is False:
        return {"status": "prepare_failed", "method": "none", "sentMessage": "", "reason": "点击沟通按钮失败"}

    time.sleep(0.8)
    _inspect_page_safety(page)

    msg = str(custom_message or "").strip()
    if not msg:
        # Un-evaluated job or platform-default mode: clicking `立即沟通` already sent BOSS's default greeting!
        return {
            "status": "platform_greeted",
            "method": "platform_default",
            "sentMessage": "",
            "reason": "已触发“立即沟通”，由 BOSS 直聘发送平台默认打招呼语",
        }

    # Custom evaluated greeting mode: fill `#chat-input` and click Send
    if not _fill_chat_input(page, msg, timeout=15):
        if mode == "initial":
            return {
                "status": "platform_greeted",
                "method": "platform_default",
                "sentMessage": "",
                "reason": "已触发 BOSS 默认问候（页面未弹出聊天输入框，未追加定制话术）",
            }
        return {"status": "prepare_failed", "method": "none", "sentMessage": "", "reason": "聊天输入框未就绪"}

    if not _click_chat_send_button(page, timeout=6):
        return {
            "status": "prepared",
            "method": "prefilled_only",
            "sentMessage": msg,
            "reason": "定制话术已填入但未定位到发送按钮，请在浏览器确认发送",
        }

    time.sleep(0.3)
    _inspect_page_safety(page)
    return {
        "status": "auto_sent",
        "method": "custom_auto",
        "sentMessage": msg,
        "reason": "已自动发送定制对位话术",
    }


def _resolve_custom_message_for_item(source_key: str, *, send_custom: bool) -> str:
    if not send_custom:
        return ""
    try:
        draft_resp = read_greeting_draft(source_key)
        draft = draft_resp.get("draft") or {}
        candidate = str(draft.get("editedText") or draft.get("draftText") or "").strip()
        if candidate and not validate_greeting_message(candidate):
            return candidate
    except Exception:
        pass
    return ""


def start_auto_greeting_task(
    payload: GreetingAutoSendRequest,
    task_manager: TaskManager,
) -> dict[str, Any]:
    """One-click auto-send greeting for a single pipeline item."""
    project_name = str(payload.sourceKey or "").partition(":")[0]
    project_dir = resolve_project(project_name)
    if task_manager.snapshot().get("running"):
        raise HTTPException(status_code=409, detail="当前有其他浏览器任务正在运行，请等待结束后再试")

    with project_workspace(project_name):
        item = find_pipeline_item(payload.sourceKey)
        if not item:
            raise HTTPException(status_code=404, detail=f"Pipeline item not found: {payload.sourceKey}")
        _validated_job_url(str(item.get("url") or ""))
        msg = str(payload.message or "").strip()
        if msg:
            errs = validate_greeting_message(msg)
            if errs:
                raise HTTPException(status_code=400, detail="；".join(errs))
        elif not payload.usePlatformDefaultIfEmpty:
            raise HTTPException(status_code=400, detail="沟通话术为空")

    paths = paths_for_project(project_dir)

    def worker() -> None:
        with project_workspace(project_name), capture_task_output(task_manager):
            crawler = BossCrawler(
                profile_dir=paths["profilePath"],
                chrome_port=find_free_port(9222),
                config_file=paths["configPath"],
                partial_file=paths["partialPath"],
            )
            task_manager.current_crawler = crawler
            crawler.start_browser(headless=False)
            try:
                print(f"[INFO] 正在自动打招呼：{item.get('company', '')} · {item.get('title', '')}")
                outcome = _auto_greet_single_job_on_page(
                    crawler.page,
                    item,
                    custom_message=msg,
                    skip_if_existing=not payload.allowExistingConversation,
                )
                if outcome["status"] == "job_closed":
                    mark_job_closed_in_db(project_dir, item.get("jobId"), str(item.get("url") or ""))
                record_auto_greeting_result(
                    payload.sourceKey,
                    status=outcome["status"],
                    method=outcome["method"],
                    sent_message=outcome["sentMessage"],
                    error="" if outcome["status"] not in {"prepare_failed", "job_closed"} else outcome["reason"],
                )
                print(f"[OK] {item.get('company', '')} · {item.get('title', '')}：{outcome['reason']}")
                if outcome["status"] in {"prepare_failed", "job_closed"}:
                    raise RuntimeError(outcome["reason"])
            except GreetingCircuitBreakerError as cb_err:
                print(f"[WARN] {cb_err}")
                record_auto_greeting_result(
                    payload.sourceKey,
                    status="prepare_failed",
                    method="none",
                    error=str(cb_err),
                )
                raise

    task_manager.start("auto-greeting", worker)
    return {
        "ok": True,
        "status": "auto-greeting",
        "sourceKey": payload.sourceKey,
        "mode": "custom" if msg else "platform_default",
    }


def start_batch_auto_greeting_task(
    payload: BatchAutoGreetingRequest,
    task_manager: TaskManager,
) -> dict[str, Any]:
    """Batch auto-greeting queue supporting both Jobs library sea-applying and Pipeline items."""
    project_dir = resolve_project(payload.project)
    project_name = project_dir.name
    if task_manager.snapshot().get("running"):
        raise HTTPException(status_code=409, detail="当前有其他浏览器任务正在运行，请等待结束后再试")

    lo_delay = min(payload.minDelaySeconds, payload.maxDelaySeconds)
    hi_delay = max(payload.minDelaySeconds, payload.maxDelaySeconds)

    with project_workspace(project_name):
        comm_lookup = load_communicated_lookup(project_name)
        by_jid = comm_lookup["by_job_id"]
        by_url = comm_lookup["by_url"]

        # 1. If launched from Jobs page with jobIds, ensure uncommunicated eligible jobs are in pipeline
        target_keys: list[str] = list(dict.fromkeys(k for k in payload.sourceKeys if k))
        skipped_precheck = 0
        skipped_closed_precheck = 0

        if payload.jobIds:
            from backend.services.job_service import get_jobs_by_ids

            jobs = get_jobs_by_ids(project_dir, payload.jobIds)
            from backend.services.score_store import apply_scores_to_jobs

            jobs = apply_scores_to_jobs(project_name, jobs)
            eligible_job_ids: list[int] = []
            for j in jobs:
                jid = int(j["id"])
                jurl = str(j.get("url") or "").strip()
                if j.get("isOfficial"):
                    continue
                if j.get("liveStatus") == "closed":
                    skipped_closed_precheck += 1
                    continue
                if payload.skipCommunicated and (jid in by_jid or (jurl and jurl in by_url)):
                    skipped_precheck += 1
                    continue
                if payload.minScore is not None and (j.get("score") is None or float(j["score"]) < float(payload.minScore)):
                    continue
                eligible_job_ids.append(jid)
            if eligible_job_ids:
                add_jobs_to_pipeline(project_name, eligible_job_ids)
                for jid in eligible_job_ids:
                    sk = f"{project_name}:{jid}"
                    if sk not in target_keys:
                        target_keys.append(sk)

        # 2. Filter candidate pipeline items
        pipe = read_pipeline()
        items_by_key = {
            str(it.get("sourceKey") or ""): it
            for it in [*(pipe.get("pending") or []), *(pipe.get("processed") or [])]
        }
        queue_items: list[dict[str, Any]] = []
        for sk in target_keys:
            it = items_by_key.get(sk)
            if not it:
                continue
            if it.get("liveStatus") == "closed":
                skipped_closed_precheck += 1
                continue
            jid = it.get("jobId")
            jurl = str(it.get("url") or "").strip()
            if payload.skipCommunicated and (
                it.get("communicated")
                or (jid is not None and int(jid) in by_jid)
                or (jurl and jurl in by_url)
            ):
                skipped_precheck += 1
                continue
            if payload.minScore is not None:
                eff_score = it.get("llmScore") if it.get("llmScore") is not None else it.get("score")
                if eff_score is not None and float(eff_score) < float(payload.minScore):
                    continue
            try:
                _validated_job_url(jurl)
            except HTTPException:
                continue
            queue_items.append(it)

        queue_items = queue_items[: payload.maxBatchSize]
        if not queue_items:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"没有可执行的未沟通岗位（预检已自动排除已沟通岗位 {skipped_precheck} 个）"
                    if skipped_precheck
                    else "没有符合条件且包含有效 BOSS 岗位链接的待沟通岗位"
                ),
            )

    paths = paths_for_project(project_dir)
    stop_flag = threading.Event()

    def request_batch_stop() -> None:
        stop_flag.set()

    def worker() -> None:
        with project_workspace(project_name), capture_task_output(task_manager):
            total = len(queue_items)
            print(
                f"[STATS] 批量自动打招呼启动：待处理 {total} 个岗位"
                f"（预检已过滤已沟通 {skipped_precheck} 个，间隔 {lo_delay}~{hi_delay}s）"
            )
            crawler = BossCrawler(
                profile_dir=paths["profilePath"],
                chrome_port=find_free_port(9222),
                config_file=paths["configPath"],
                partial_file=paths["partialPath"],
            )
            task_manager.current_crawler = crawler
            crawler.start_browser(headless=bool(payload.headless))

            sent_custom = 0
            sent_default = 0
            skipped_existing = 0
            marked_closed = 0
            failed = 0
            paused_by_circuit_breaker = False

            try:
                for idx, it in enumerate(queue_items, 1):
                    if stop_flag.is_set() or task_manager.stop_requested:
                        print(f"[STOP] 收到停止请求，已完成 {idx - 1}/{total}")
                        break

                    sk = str(it["sourceKey"])
                    label = f"{it.get('company') or '-'} · {it.get('title') or '-'}"
                    custom_msg = _resolve_custom_message_for_item(
                        sk,
                        send_custom=bool(payload.sendCustomIfAvailable),
                    )
                    mode_hint = "精评定制话术" if custom_msg else "BOSS默认打招呼"
                    print(f"[{idx}/{total}] 正在处理：{label}（策略：{mode_hint}）")

                    try:
                        outcome = _auto_greet_single_job_on_page(
                            crawler.page,
                            it,
                            custom_message=custom_msg,
                            skip_if_existing=bool(payload.skipCommunicated),
                        )
                    except GreetingCircuitBreakerError as cb_err:
                        paused_by_circuit_breaker = True
                        print(f"[WARN] 安全熔断暂停：{cb_err}")
                        break
                    except Exception as exc:
                        failed += 1
                        record_auto_greeting_result(
                            sk,
                            status="prepare_failed",
                            method="none",
                            error=str(exc),
                        )
                        print(f"  [WARN] 失败：{exc}")
                        continue

                    st = outcome["status"]
                    if st == "job_closed":
                        mark_job_closed_in_db(project_dir, it.get("jobId"), str(it.get("url") or ""))
                    record_auto_greeting_result(
                        sk,
                        status=st,
                        method=outcome["method"],
                        sent_message=outcome["sentMessage"],
                        error="" if st not in {"prepare_failed", "job_closed"} else outcome["reason"],
                    )
                    if st == "auto_sent":
                        sent_custom += 1
                        print(f"  [OK] {outcome['reason']}")
                    elif st == "platform_greeted":
                        sent_default += 1
                        print(f"  [OK] {outcome['reason']}")
                    elif st == "already_communicated":
                        skipped_existing += 1
                        print(f"  [SKIP] {outcome['reason']}")
                    elif st == "job_closed":
                        marked_closed += 1
                        print(f"  [CLOSED] {outcome['reason']}")
                    else:
                        failed += 1
                        print(f"  [WARN] {outcome['reason']}")

                    if idx < total and not stop_flag.is_set() and not task_manager.stop_requested:
                        wait_s = random.uniform(lo_delay, hi_delay)
                        print(f"  ☕ 拟人间隔等待 {wait_s:.1f}s...")
                        end_wait = time.monotonic() + wait_s
                        while time.monotonic() < end_wait:
                            if stop_flag.is_set() or task_manager.stop_requested:
                                break
                            time.sleep(0.5)
            finally:
                print(
                    f"\n[OK] 批量打招呼结束：定制发送 {sent_custom} | 默认招呼 {sent_default}"
                    f" | 已聊过跳过 {skipped_existing + skipped_precheck}"
                    f" | 已关闭自动标记/跳过 {marked_closed + skipped_closed_precheck}"
                    f" | 失败 {failed}"
                )
                if not paused_by_circuit_breaker and crawler.page:
                    try:
                        crawler.page.quit()
                    except Exception:
                        pass

    task_manager.start("auto-greeting", worker, stop_handler=request_batch_stop)
    return {
        "ok": True,
        "status": "auto-greeting",
        "queued": len(queue_items),
        "skippedCommunicated": skipped_precheck,
    }

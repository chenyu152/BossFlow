from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

import requests
from fastapi import HTTPException

from backend.schemas.career_sites import OfficialApplyAiFillRequest, OfficialApplyOpenRequest
from backend.services.job_service import get_job_by_id
from backend.services.pipeline_service import find_pipeline_item
from backend.services.project_service import find_free_port, resolve_project
from backend.services.resume_service import read_resume_draft
from backend.services.system_settings_service import resolve_active_llm_config, resolve_extraction_llm_config
from backend.services.workspace_service import project_from_source_key, project_workspace, workspace_path
from backend.storage.paths import BASE_DIR
from crawler.platform_utils import activate_chrome

_BROWSER_LOCK = threading.Lock()
_ACTIVE_PAGE: Any = None
_ACTIVE_TAB: Any = None

_INSPECT_PAGE_JS = """
(() => {
  const url = location.href || '';
  const title = document.title || '';
  const bodyText = (document.body?.innerText || '').slice(0, 8000);

  const isVisible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 8 && rect.height > 8;
  };

  const lowerUrl = url.toLowerCase();
  const urlLooksLogin = /\\/(login|passport|sso|signin|auth)(\\b|\\/|\\?)/.test(lowerUrl);
  const hasPasswordInput = Array.from(document.querySelectorAll('input[type="password"]')).some(isVisible);
  const loginModalVisible = Array.from(
    document.querySelectorAll('[class*="login"], [class*="passport"], [id*="login"], [role="dialog"]')
  ).some((node) => {
    if (!isVisible(node)) return false;
    const txt = (node.innerText || '').trim();
    return txt.length > 0 && txt.length < 800 && /(扫码登录|验证码登录|手机号登录|密码登录|账号登录|请先登录|立即登录)/.test(txt);
  });

  const controls = Array.from(
    document.querySelectorAll(
      'input:not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="reset"]):not([type="checkbox"]):not([type="radio"]):not([type="file"]):not([type="password"]), textarea, [contenteditable="true"]'
    )
  ).filter(isVisible);

  const getFieldLabel = (el) => {
    if (el.id) {
      const explicit = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (explicit && explicit.innerText.trim()) return explicit.innerText.trim();
    }
    const wrapper = el.closest(
      '.el-form-item, .ant-form-item, .atsx-form-item, .moka-form-item, [class*="form-item"], [class*="field-item"], label'
    );
    if (wrapper) {
      const lbl = wrapper.querySelector(
        '.el-form-item__label, .ant-form-item-label, [class*="label"], label'
      );
      if (lbl && lbl.innerText.trim()) return lbl.innerText.trim().replace(/[*:：\\s]+$/g, '');
    }
    return (
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.getAttribute('name') ||
      ''
    ).trim();
  };

  const fields = [];
  let idx = 0;
  for (const el of controls) {
    if (el.disabled || el.readOnly) continue;
    const placeholder = (el.getAttribute('placeholder') || '').trim();
    const label = getFieldLabel(el);
    const combined = `${label} ${placeholder}`.toLowerCase();
    // Skip global job search boxes or captcha/sms verification inputs
    if (/(搜索职位|搜索岗位|搜索关键词|search job|验证码|短信码|captcha)/.test(combined)) continue;
    if (el.getAttribute('type') === 'search') continue;

    el.setAttribute('data-bossflow-field-idx', String(idx));
    const rawVal = 'value' in el ? (el.value || '') : (el.innerText || el.textContent || '');
    const hasValue = rawVal.trim().length > 0;
    fields.push({
      idx,
      label: label.slice(0, 60),
      placeholder: placeholder.slice(0, 60),
      tagName: (el.tagName || '').toLowerCase(),
      type: (el.getAttribute('type') || 'text').toLowerCase(),
      hasValue,
    });
    idx += 1;
  }

  const applyButtons = Array.from(document.querySelectorAll('button, a, [role="button"]')).filter((btn) => {
    if (!isVisible(btn)) return false;
    const t = (btn.innerText || btn.textContent || '').replace(/\\s+/g, '');
    return /^(投递简历|立即投递|申请职位|立即申请|投递岗位|申请该职位|Apply|ApplyNow)$/i.test(t);
  });

  const headerLoginButtons = Array.from(document.querySelectorAll('button, a, [role="button"]')).filter((btn) => {
    if (!isVisible(btn)) return false;
    const t = (btn.innerText || btn.textContent || '').replace(/\\s+/g, '');
    return /^(登录|立即登录|登录\\/注册|SignIn|LogIn)$/i.test(t);
  });

  const loginDetected = Boolean(
    urlLooksLogin ||
    hasPasswordInput ||
    loginModalVisible ||
    (fields.length === 0 && headerLoginButtons.length > 0 && /登录/.test(bodyText))
  );

  return {
    currentUrl: url,
    pageTitle: title,
    loginDetected,
    applyButtonVisible: applyButtons.length > 0,
    fields,
  };
})();
"""

_FILL_EMPTY_FIELDS_JS = """
((fills) => {
  let filledCount = 0;
  let skippedPreFilled = 0;
  const filledLabels = [];

  const setNativeValue = (el, val) => {
    if (el.isContentEditable && !('value' in el)) {
      el.focus();
      el.innerText = val;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      el.blur();
      return;
    }
    const proto = el.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype
      : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
    el.focus();
    if (setter) {
      setter.call(el, val);
    } else {
      el.value = val;
    }
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.blur();
  };

  for (const item of (fills || [])) {
    const el = document.querySelector(`[data-bossflow-field-idx="${item.idx}"]`);
    if (!el || el.disabled || el.readOnly) continue;
    const current = ('value' in el ? (el.value || '') : (el.innerText || el.textContent || '')).trim();
    if (current.length > 0) {
      skippedPreFilled += 1;
      continue;
    }
    const nextVal = String(item.value || '').trim();
    if (!nextVal) continue;
    setNativeValue(el, nextVal);
    filledCount += 1;
    if (item.label) filledLabels.push(item.label);
  }

  return { filledCount, skippedPreFilled, filledLabels };
})
"""


def _resolve_target_job_info(
    project: Optional[str],
    job_id: Optional[int],
    source_key: str,
    explicit_url: str = "",
) -> dict[str, Any]:
    project_name = project_from_source_key(source_key) if source_key else (project or "")
    title = ""
    company = ""
    url = str(explicit_url or "").strip()

    if source_key:
        with project_workspace(project_name):
            p_item = find_pipeline_item(source_key)
            if p_item:
                url = url or str(p_item.get("url") or "").strip()
                title = str(p_item.get("title") or "")
                company = str(p_item.get("company") or "")
                if job_id is None and p_item.get("jobId") is not None:
                    job_id = int(p_item["jobId"])

    if job_id is not None and project_name:
        project_dir = resolve_project(project_name)
        job = get_job_by_id(project_dir, int(job_id))
        url = url or str(job.get("url") or "").strip()
        title = title or str(job.get("title") or "")
        company = company or str(job.get("company") or "")

    return {
        "project": project_name,
        "jobId": job_id,
        "sourceKey": source_key,
        "title": title,
        "company": company,
        "url": url,
    }


def _ensure_official_apply_browser() -> Any:
    global _ACTIVE_PAGE
    if _ACTIVE_PAGE is not None:
        try:
            _ = _ACTIVE_PAGE.url
            return _ACTIVE_PAGE
        except Exception:
            _ACTIVE_PAGE = None

    from DrissionPage import ChromiumOptions, ChromiumPage
    from DrissionPage.common import Settings

    Settings.set_singleton_tab_obj(False)
    profile_dir = BASE_DIR / ".official_apply_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    co = ChromiumOptions()
    co.set_argument("--disable-blink-features=AutomationControlled")
    co.set_pref("excludeSwitches", ["enable-automation"])
    co.set_pref("useAutomationExtension", False)
    co.set_argument("--window-size=1440,940")
    co.set_argument("--lang=zh-CN")
    co.set_user_data_path(str(profile_dir))
    co.set_local_port(find_free_port(9388))
    page = ChromiumPage(addr_or_opts=co)
    try:
        page.set.timeouts(base=20, page_load=25, script=15)
    except Exception:
        pass
    _ACTIVE_PAGE = page
    return page


def _load_candidate_resume_text(project_name: str, source_key: str = "") -> str:
    with project_workspace(project_name):
        if source_key:
            try:
                draft = read_resume_draft(source_key)
                draft_md = str(draft.get("markdown") or draft.get("content") or "").strip()
                if len(draft_md) >= 80:
                    return draft_md[:10000]
            except Exception:
                pass
        cv_path: Path = workspace_path("cv.md")
        if cv_path.is_file():
            txt = cv_path.read_text(encoding="utf-8").strip()
            if txt:
                return txt[:10000]
        from backend.services.cv_service import read_effective_cv

        eff, _ = read_effective_cv(cv_path, 10000)
        return eff or ""


def _summarize_inspection(raw_inspection: dict[str, Any], info: dict[str, Any]) -> dict[str, Any]:
    fields = [f for f in (raw_inspection.get("fields") or []) if isinstance(f, dict)]
    empty_fields = [f for f in fields if not f.get("hasValue")]
    filled_fields = [f for f in fields if f.get("hasValue")]
    login_detected = bool(raw_inspection.get("loginDetected"))

    if login_detected and len(empty_fields) == 0:
        state = "login_required"
        prompt_ai_fill = False
        message = (
            "检测到官网尚未登录，请在打开的浏览器中自行登录账号。"
            "登录后如官网已有你的在线简历可直接确认提交；若进入填表页有空白项，可点击「重新检测」按需使用 AI 辅助填写。"
        )
    elif len(empty_fields) > 0:
        state = "has_empty_fields"
        prompt_ai_fill = True
        sample_labels = [f.get("label") or f.get("placeholder") or "未命名字段" for f in empty_fields[:5]]
        sample_txt = "、".join(sample_labels)
        message = (
            f"检测到当前页面有 {len(empty_fields)} 项未填写内容（如：{sample_txt}），"
            "是否使用 AI 根据你的个人简历辅助填写空白项？已有内容不会被覆盖，确认与提交完全由你本人执行。"
        )
    else:
        state = "ready_for_human"
        prompt_ai_fill = False
        if len(filled_fields) > 0:
            message = f"官网投递页已就绪（已识别到 {len(filled_fields)} 项已填简历信息，无空白项），请在浏览器中自行核对并点击提交。"
        else:
            message = (
                "已在浏览器打开该官网岗位。若你之前已在该官网保存过简历，在网页点击投递并确认提交即可；"
                "若点击投递后出现空白简历表单，可点「重新检测」让我帮你识别并辅助填写。"
            )

    return {
        "ok": True,
        "state": state,
        "promptAiFill": prompt_ai_fill,
        "loginRequired": login_detected,
        "applyButtonVisible": bool(raw_inspection.get("applyButtonVisible")),
        "currentUrl": str(raw_inspection.get("currentUrl") or info.get("url") or ""),
        "pageTitle": str(raw_inspection.get("pageTitle") or ""),
        "emptyFieldCount": len(empty_fields),
        "filledFieldCount": len(filled_fields),
        "emptyFieldLabels": [f.get("label") or f.get("placeholder") or f"字段#{f.get('idx')}" for f in empty_fields[:12]],
        "message": message,
        "job": info,
    }


def open_official_apply_session(
    payload: OfficialApplyOpenRequest,
    *,
    tab_provider: Optional[Callable[[str, bool], Any]] = None,
) -> dict[str, Any]:
    global _ACTIVE_TAB
    info = _resolve_target_job_info(payload.project, payload.jobId, payload.sourceKey, payload.url)
    target_url = info["url"]
    if not payload.recheckOnly:
        parsed = urllib.parse.urlparse(target_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise HTTPException(status_code=400, detail="该岗位缺少有效的官网投递链接")

    with _BROWSER_LOCK:
        if tab_provider is not None:
            tab = tab_provider(target_url, bool(payload.recheckOnly))
        else:
            page = _ensure_official_apply_browser()
            if payload.recheckOnly and _ACTIVE_TAB is not None:
                try:
                    _ = _ACTIVE_TAB.url
                    tab = _ACTIVE_TAB
                except Exception:
                    tab = page.latest_tab
            elif payload.recheckOnly:
                tab = page.latest_tab
            else:
                try:
                    tab = page.latest_tab
                    current = str(getattr(tab, "url", "") or "")
                    if not current or current in {"about:blank", "chrome://newtab/"}:
                        tab.get(target_url)
                    else:
                        tab = page.new_tab(target_url)
                except Exception:
                    page.get(target_url)
                    tab = page
                time.sleep(2.2)
            _ACTIVE_TAB = tab
            try:
                activate_chrome()
            except Exception:
                pass

        raw_inspection = tab.run_js(_INSPECT_PAGE_JS)
        if not isinstance(raw_inspection, dict):
            raw_inspection = {"currentUrl": target_url, "fields": [], "loginDetected": False}

    return _summarize_inspection(raw_inspection, info)


def _heuristic_extract_fills(cv_text: str, empty_fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    phone_m = re.search(r"(?<!\d)(1[3-9]\d{9})(?!\d)", cv_text)
    email_m = re.search(r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})", cv_text)
    github_m = re.search(r"(https?://github\.com/[A-Za-z0-9_.-]+)", cv_text, flags=re.IGNORECASE)
    lines = [ln.strip("#* \t") for ln in cv_text.splitlines() if ln.strip("#* \t")]
    first_heading = lines[0] if lines else ""
    name_guess = first_heading.split("|")[0].split("·")[0].split("-")[0].strip()
    if len(name_guess) > 10 or any(ch.isdigit() for ch in name_guess) or "简历" in name_guess:
        name_guess = ""

    fills: list[dict[str, Any]] = []
    for f in empty_fields:
        label = f"{f.get('label') or ''} {f.get('placeholder') or ''}".lower()
        val = ""
        if any(k in label for k in ("手机", "电话", "mobile", "phone")) and phone_m:
            val = phone_m.group(1)
        elif any(k in label for k in ("邮箱", "邮件", "email", "mail")) and email_m:
            val = email_m.group(1)
        elif any(k in label for k in ("姓名", "真实姓名", "full name")) and name_guess:
            val = name_guess
        elif any(k in label for k in ("github", "个人主页", "作品链接", "博客")) and github_m:
            val = github_m.group(1)
        if val:
            fills.append({"idx": f["idx"], "label": f.get("label") or f.get("placeholder") or "", "value": val})
    return fills


def _llm_map_resume_to_fields(
    cv_text: str,
    empty_fields: list[dict[str, Any]],
    job_info: dict[str, Any],
) -> list[dict[str, Any]]:
    api_key, api_base, model = resolve_extraction_llm_config()
    if not api_key:
        api_key, api_base, model = resolve_active_llm_config()
    if not api_key:
        return _heuristic_extract_fills(cv_text, empty_fields)

    compact_fields = [
        {
            "idx": f["idx"],
            "label": f.get("label") or "",
            "placeholder": f.get("placeholder") or "",
            "tagName": f.get("tagName") or "input",
            "type": f.get("type") or "text",
        }
        for f in empty_fields[:35]
    ]
    system_prompt = (
        "你是招聘官网简历表单辅助填写助手。"
        "请严格依据候选人的真实简历内容，将匹配的字段填入空白表单项。\n"
        "硬性规则：\n"
        "1. 只能使用简历中明确存在的真实事实，严禁编造身份证号、绩点、薪资、未提及的经历或任何虚假信息。\n"
        "2. 如果简历中没有对应字段的信息，必须直接跳过该字段（不要输出该 idx，更不要填“无”或“未知”）。\n"
        "3. textarea 多行文本框可填入简洁清晰的经历/项目/自我评价摘要；普通 input 单行框必须填简短精确值。\n"
        '4. 只输出合法 JSON 对象：{"fills": [{"idx": 数字, "value": "填入文本"}]}。'
    )
    user_prompt = (
        f"应聘岗位：{job_info.get('company') or ''} · {job_info.get('title') or ''}\n\n"
        f"待填写空白字段列表：\n{json.dumps(compact_fields, ensure_ascii=False)}\n\n"
        f"候选人简历内容：\n{cv_text[:9000]}"
    )

    endpoint = f"{api_base.rstrip('/')}/chat/completions"
    resp = requests.post(
        endpoint,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=45,
    )
    resp.raise_for_status()
    content = str(((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE | re.DOTALL).strip()
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    parsed = json.loads(m.group(0) if m else cleaned)
    raw_fills = parsed.get("fills") if isinstance(parsed, dict) else []
    label_by_idx = {int(f["idx"]): (f.get("label") or f.get("placeholder") or "") for f in empty_fields}

    valid: list[dict[str, Any]] = []
    for entry in raw_fills or []:
        if not isinstance(entry, dict) or "idx" not in entry:
            continue
        try:
            idx_int = int(entry["idx"])
        except (TypeError, ValueError):
            continue
        val = str(entry.get("value") or "").strip()
        if idx_int in label_by_idx and val:
            valid.append({"idx": idx_int, "label": label_by_idx[idx_int], "value": val})
    return valid


def ai_assist_fill_official_form(
    payload: OfficialApplyAiFillRequest,
    *,
    tab_getter: Optional[Callable[[], Any]] = None,
    field_mapper: Optional[Callable[[str, list[dict[str, Any]], dict[str, Any]], list[dict[str, Any]]]] = None,
) -> dict[str, Any]:
    info = _resolve_target_job_info(payload.project, payload.jobId, payload.sourceKey)
    project_name = info["project"]
    if not project_name:
        from backend.services.project_service import default_project_name

        project_name = default_project_name()

    cv_text = _load_candidate_resume_text(project_name, payload.sourceKey)
    if not cv_text.strip():
        raise HTTPException(status_code=400, detail="当前方向尚未填写个人简历（cv.md），请先在「个人简历」页面完善后再使用 AI 辅助填写")

    with _BROWSER_LOCK:
        tab = tab_getter() if tab_getter is not None else _ACTIVE_TAB
        if tab is None and _ACTIVE_PAGE is not None:
            try:
                tab = _ACTIVE_PAGE.latest_tab
            except Exception:
                tab = None
        if tab is None:
            raise HTTPException(status_code=400, detail="未找到已打开的官网投递窗口，请先点击「投递简历」打开官网页面")

        raw_inspection = tab.run_js(_INSPECT_PAGE_JS)
        if not isinstance(raw_inspection, dict):
            raise HTTPException(status_code=400, detail="无法读取当前官网页面表单状态，请确认浏览器窗口未关闭")

        fields = [f for f in (raw_inspection.get("fields") or []) if isinstance(f, dict)]
        empty_fields = [f for f in fields if not f.get("hasValue")]
        if not empty_fields:
            return {
                "ok": True,
                "filledCount": 0,
                "remainingEmptyCount": 0,
                "filledLabels": [],
                "message": "当前页面没有未填写的空白项，请直接在浏览器中核对并点击提交。",
            }

        mapper = field_mapper or _llm_map_resume_to_fields
        fills = mapper(cv_text, empty_fields, info)
        if not fills:
            return {
                "ok": True,
                "filledCount": 0,
                "remainingEmptyCount": len(empty_fields),
                "filledLabels": [],
                "message": "未在个人简历中找到与这些空白项直接对应的信息，为避免填入不实内容已保持空白，请手动补充后提交。",
            }

        fill_result = tab.run_js(f"{_FILL_EMPTY_FIELDS_JS.strip()}({json.dumps(fills, ensure_ascii=False)})") or {}
        try:
            activate_chrome()
        except Exception:
            pass

    filled_count = int(fill_result.get("filledCount") or 0)
    filled_labels = list(fill_result.get("filledLabels") or [])
    remaining = max(0, len(empty_fields) - filled_count)
    return {
        "ok": True,
        "filledCount": filled_count,
        "remainingEmptyCount": remaining,
        "filledLabels": filled_labels,
        "message": (
            f"AI 已根据你的简历辅助填入 {filled_count} 项空白内容"
            + (f"（另有 {remaining} 项简历未提及，留空交由你补充）" if remaining else "")
            + "。请在浏览器中核对无误后自行点击提交。"
        ),
    }

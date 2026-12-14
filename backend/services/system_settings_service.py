import datetime as dt
import json
import os
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from backend.storage.paths import BASE_DIR


ENV_PATH = BASE_DIR / ".env"
PROFILES_PATH: Path | None = None
DEFAULT_API_BASE = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-v4-flash"
_MANAGED_KEYS = {"BOSSSPIDER_LLM_API_KEY", "BOSSSPIDER_LLM_API_BASE", "BOSSSPIDER_LLM_MODEL"}
_MANAGED_COMMENT = "# BossFlow system LLM settings"


def _profiles_path() -> Path:
    if PROFILES_PATH is not None:
        return PROFILES_PATH
    return ENV_PATH.with_name(".llm-profiles.json")


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _mask_api_key(api_key: str) -> str:
    return f"{'*' * max(8, len(api_key) - 4)}{api_key[-4:]}" if api_key else ""


def _file_values() -> dict[str, str]:
    if not ENV_PATH.exists():
        return {}
    values: dict[str, str] = {}
    for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _default_profile_name(
    name: str,
    model: str,
    api_base: str,
    existing_names: set[str] | None = None,
) -> str:
    cleaned = name.strip()
    if cleaned:
        return cleaned
    host = ""
    try:
        host = (urlparse(api_base).hostname or "").strip()
    except ValueError:
        host = ""
    base_label = f"{model} ({host})" if host and model else (model or host or "LLM Profile")
    if not existing_names or base_label not in existing_names:
        return base_label
    suffix = 2
    while f"{base_label} #{suffix}" in existing_names:
        suffix += 1
    return f"{base_label} #{suffix}"


def _legacy_env_profile() -> dict[str, str] | None:
    values = _file_values()
    api_key = (
        values.get("BOSSSPIDER_LLM_API_KEY")
        or values.get("DEEPSEEK_API_KEY")
        or values.get("OPENAI_API_KEY")
        or ""
    ).strip()
    if not api_key:
        return None
    api_base = (
        values.get("BOSSSPIDER_LLM_API_BASE")
        or values.get("DEEPSEEK_API_BASE")
        or values.get("DEEPSEEK_BASE_URL")
        or DEFAULT_API_BASE
    ).strip()
    model = (
        values.get("BOSSSPIDER_LLM_MODEL")
        or values.get("DEEPSEEK_MODEL")
        or DEFAULT_MODEL
    ).strip()
    return {
        "id": "default",
        "name": _default_profile_name("", model, api_base),
        "apiKey": api_key,
        "apiBase": api_base,
        "model": model,
        "updatedAt": "",
    }


def _load_profile_store() -> dict[str, Any]:
    path = _profiles_path()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
        raw_profiles = raw.get("profiles") if isinstance(raw, dict) else []
        profiles: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        if isinstance(raw_profiles, list):
            for item in raw_profiles:
                if not isinstance(item, dict):
                    continue
                profile_id = str(item.get("id") or "").strip() or f"llm-{uuid.uuid4().hex[:10]}"
                if profile_id in seen_ids:
                    continue
                api_key = str(item.get("apiKey") or "").strip()
                if not api_key:
                    continue
                seen_ids.add(profile_id)
                api_base = str(item.get("apiBase") or DEFAULT_API_BASE).strip() or DEFAULT_API_BASE
                model = str(item.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
                name = _default_profile_name(str(item.get("name") or ""), model, api_base)
                profiles.append(
                    {
                        "id": profile_id,
                        "name": name,
                        "apiKey": api_key,
                        "apiBase": api_base,
                        "model": model,
                        "updatedAt": str(item.get("updatedAt") or ""),
                    }
                )
        active_id = str(raw.get("activeProfileId") or "").strip() if isinstance(raw, dict) else ""
        if profiles and not any(item["id"] == active_id for item in profiles):
            active_id = profiles[0]["id"]
        elif not profiles:
            active_id = ""
        extraction_id = str(raw.get("extractionProfileId") or "").strip() if isinstance(raw, dict) else ""
        if extraction_id and not any(item["id"] == extraction_id for item in profiles):
            extraction_id = ""
        return {
            "version": 1,
            "activeProfileId": active_id,
            "extractionProfileId": extraction_id,
            "profiles": profiles,
        }

    legacy = _legacy_env_profile()
    if legacy:
        return {"version": 1, "activeProfileId": legacy["id"], "extractionProfileId": "", "profiles": [legacy]}
    return {"version": 1, "activeProfileId": "", "extractionProfileId": "", "profiles": []}


def _save_profile_store(store: dict[str, Any]) -> None:
    path = _profiles_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "activeProfileId": store.get("activeProfileId") or "",
        "extractionProfileId": store.get("extractionProfileId") or "",
        "profiles": store.get("profiles") or [],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _active_profile_from_store(store: dict[str, Any]) -> dict[str, str] | None:
    active_id = store.get("activeProfileId") or ""
    profiles: list[dict[str, str]] = store.get("profiles") or []
    for item in profiles:
        if item["id"] == active_id:
            return item
    return profiles[0] if profiles else None


def _sync_active_to_env(active_profile: dict[str, str] | None) -> None:
    existing_lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    retained = [
        line
        for line in existing_lines
        if not (
            line.strip() == _MANAGED_COMMENT
            or (
                line.strip()
                and not line.lstrip().startswith("#")
                and line.split("=", 1)[0].strip() in _MANAGED_KEYS
            )
        )
    ]
    while retained and not retained[-1].strip():
        retained.pop()

    if active_profile is None:
        if ENV_PATH.exists():
            content = ("\n".join(retained).rstrip() + "\n") if retained else ""
            ENV_PATH.write_text(content, encoding="utf-8")
        return

    next_lines = list(retained)
    if next_lines:
        next_lines.append("")
    next_lines.extend(
        [
            _MANAGED_COMMENT,
            f"BOSSSPIDER_LLM_API_KEY={active_profile['apiKey']}",
            f"BOSSSPIDER_LLM_API_BASE={active_profile['apiBase'] or DEFAULT_API_BASE}",
            f"BOSSSPIDER_LLM_MODEL={active_profile['model']}",
        ]
    )
    ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    ENV_PATH.write_text("\n".join(next_lines).rstrip() + "\n", encoding="utf-8")


def _validate_endpoint_and_model(api_base: str, model: str) -> tuple[str, str]:
    cleaned_base = api_base.strip()
    cleaned_model = model.strip()
    if cleaned_base and not cleaned_base.startswith(("https://", "http://")):
        raise ValueError("LLM API Base must start with http:// or https://")
    if not cleaned_model:
        raise ValueError("LLM model is required")
    return cleaned_base or DEFAULT_API_BASE, cleaned_model


def _resolved_llm_values() -> tuple[str, str, str, bool, dict[str, Any]]:
    store = _load_profile_store()
    active_profile = _active_profile_from_store(store)
    env_key = (
        os.getenv("BOSSSPIDER_LLM_API_KEY")
        or os.getenv("DEEPSEEK_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or ""
    ).strip()
    if env_key:
        values = _file_values()
        api_base = (
            os.getenv("BOSSSPIDER_LLM_API_BASE")
            or os.getenv("DEEPSEEK_API_BASE")
            or os.getenv("DEEPSEEK_BASE_URL")
            or (active_profile["apiBase"] if active_profile else "")
            or values.get("BOSSSPIDER_LLM_API_BASE")
            or values.get("DEEPSEEK_API_BASE")
            or values.get("DEEPSEEK_BASE_URL")
            or DEFAULT_API_BASE
        )
        model = (
            os.getenv("BOSSSPIDER_LLM_MODEL")
            or os.getenv("DEEPSEEK_MODEL")
            or (active_profile["model"] if active_profile else "")
            or values.get("BOSSSPIDER_LLM_MODEL")
            or values.get("DEEPSEEK_MODEL")
            or DEFAULT_MODEL
        )
        return env_key, api_base, model, True, store

    if active_profile:
        return (
            active_profile["apiKey"],
            active_profile["apiBase"],
            active_profile["model"],
            False,
            store,
        )
    return "", DEFAULT_API_BASE, DEFAULT_MODEL, False, store


def resolve_active_llm_config() -> tuple[str, str, str]:
    api_key, api_base, model, _, _ = _resolved_llm_values()
    return api_key, api_base, model


def resolve_extraction_llm_config() -> tuple[str, str, str]:
    """Resolve the model config for structured extraction and resume parsing.

    Falls back to the active evaluation/writing profile when no dedicated
    extraction profile is selected.
    """
    env_extract_key = (os.getenv("BOSSSPIDER_EXTRACTION_LLM_API_KEY") or "").strip()
    if env_extract_key:
        active_key, active_base, active_model = resolve_active_llm_config()
        return (
            env_extract_key,
            (os.getenv("BOSSSPIDER_EXTRACTION_LLM_API_BASE") or active_base or DEFAULT_API_BASE).strip(),
            (os.getenv("BOSSSPIDER_EXTRACTION_LLM_MODEL") or active_model or DEFAULT_MODEL).strip(),
        )
    store = _load_profile_store()
    extraction_id = str(store.get("extractionProfileId") or "").strip()
    if extraction_id:
        for item in store.get("profiles") or []:
            if item["id"] == extraction_id and item.get("apiKey"):
                return item["apiKey"], item["apiBase"], item["model"]
    return resolve_active_llm_config()


def has_dedicated_extraction_profile() -> bool:
    if (os.getenv("BOSSSPIDER_EXTRACTION_LLM_API_KEY") or "").strip():
        return True
    store = _load_profile_store()
    extraction_id = str(store.get("extractionProfileId") or "").strip()
    active_id = str(store.get("activeProfileId") or "").strip()
    if not extraction_id or extraction_id == active_id:
        return False
    return any(item["id"] == extraction_id for item in (store.get("profiles") or []))


def llm_settings_status() -> dict[str, object]:
    api_key, api_base, model, environment_configured, store = _resolved_llm_values()
    active_id = str(store.get("activeProfileId") or "")
    extraction_id = str(store.get("extractionProfileId") or "")
    profiles_raw: list[dict[str, str]] = store.get("profiles") or []
    active_name = ""
    extraction_profile: dict[str, str] | None = None
    serialized_profiles: list[dict[str, object]] = []
    for item in profiles_raw:
        is_active = item["id"] == active_id
        is_extraction = item["id"] == extraction_id
        if is_active:
            active_name = item["name"]
        if is_extraction:
            extraction_profile = item
        serialized_profiles.append(
            {
                "id": item["id"],
                "name": item["name"],
                "configured": bool(item["apiKey"]),
                "apiKeyMasked": _mask_api_key(item["apiKey"]),
                "apiBase": item["apiBase"],
                "model": item["model"],
                "isActive": is_active,
                "isExtraction": is_extraction,
                "updatedAt": item.get("updatedAt") or "",
            }
        )
    effective_extraction_id = extraction_profile["id"] if extraction_profile else active_id
    effective_extraction_name = extraction_profile["name"] if extraction_profile else active_name
    effective_extraction_model = extraction_profile["model"] if extraction_profile else model
    return {
        "configured": bool(api_key),
        "apiKeyMasked": _mask_api_key(api_key),
        "apiBase": api_base,
        "model": model,
        "source": "environment" if environment_configured else "settings-file",
        "activeProfileId": active_id,
        "activeProfileName": active_name,
        "extractionProfileId": extraction_profile["id"] if extraction_profile else "",
        "effectiveExtractionProfileId": effective_extraction_id,
        "effectiveExtractionProfileName": effective_extraction_name,
        "extractionModel": effective_extraction_model,
        "profiles": serialized_profiles,
    }


def reveal_llm_api_key(profile_id: str | None = None) -> str:
    if profile_id:
        store = _load_profile_store()
        for item in store.get("profiles") or []:
            if item["id"] == profile_id:
                return item["apiKey"]
        raise ValueError("LLM profile not found")
    return _resolved_llm_values()[0]


def test_llm_connection(
    api_key: str,
    api_base: str,
    model: str,
    profile_id: str | None = None,
) -> dict[str, str]:
    fallback_key = ""
    fallback_base = DEFAULT_API_BASE
    fallback_model = DEFAULT_MODEL
    if profile_id == "__new__":
        fallback_key = ""
    elif profile_id:
        store = _load_profile_store()
        matched = next((item for item in (store.get("profiles") or []) if item["id"] == profile_id), None)
        if matched is None:
            raise ValueError("LLM profile not found")
        fallback_key = matched["apiKey"]
        fallback_base = matched["apiBase"]
        fallback_model = matched["model"]
    else:
        fallback_key, fallback_base, fallback_model, _, _ = _resolved_llm_values()

    resolved_key = api_key.strip() or fallback_key
    resolved_base = api_base.strip() or fallback_base
    resolved_model = model.strip() or fallback_model
    if not resolved_key:
        raise ValueError("LLM API key is required")
    if not resolved_base.startswith(("https://", "http://")):
        raise ValueError("LLM API Base must start with http:// or https://")
    if not resolved_model:
        raise ValueError("LLM model is required")
    try:
        response = requests.post(
            f"{resolved_base.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {resolved_key}", "Content-Type": "application/json"},
            json={
                "model": resolved_model,
                "messages": [{"role": "user", "content": "Reply with OK."}],
                "max_tokens": 8,
                "temperature": 0,
            },
            timeout=20,
        )
    except requests.RequestException as error:
        raise ValueError(f"LLM API request failed: {error}") from error
    if not response.ok:
        raise ValueError(f"LLM API failed ({response.status_code}): {response.text[:300]}")
    return {"ok": "true", "model": resolved_model}


def create_llm_profile(
    name: str,
    api_key: str,
    api_base: str,
    model: str,
    *,
    activate: bool = True,
) -> dict[str, object]:
    resolved_key = api_key.strip()
    if not resolved_key:
        raise ValueError("LLM API key is required")
    resolved_base, resolved_model = _validate_endpoint_and_model(api_base, model)

    store = _load_profile_store()
    profiles: list[dict[str, str]] = list(store.get("profiles") or [])
    existing_names = {item["name"] for item in profiles}
    profile_id = f"llm-{uuid.uuid4().hex[:10]}"
    new_profile = {
        "id": profile_id,
        "name": _default_profile_name(name, resolved_model, resolved_base, existing_names),
        "apiKey": resolved_key,
        "apiBase": resolved_base,
        "model": resolved_model,
        "updatedAt": _now_iso(),
    }
    profiles.append(new_profile)
    store["profiles"] = profiles
    if activate or not store.get("activeProfileId"):
        store["activeProfileId"] = profile_id

    _save_profile_store(store)
    _sync_active_to_env(_active_profile_from_store(store))
    return llm_settings_status()


def save_llm_settings(
    api_key: str,
    api_base: str,
    model: str,
    *,
    profile_id: str | None = None,
    name: str = "",
    activate: bool | None = None,
) -> dict[str, object]:
    resolved_base, resolved_model = _validate_endpoint_and_model(api_base, model)
    cleaned_key = api_key.strip()
    cleaned_name = name.strip()

    store = _load_profile_store()
    profiles: list[dict[str, str]] = list(store.get("profiles") or [])

    target: dict[str, str] | None = None
    if profile_id:
        target = next((item for item in profiles if item["id"] == profile_id), None)
        if target is None:
            raise ValueError("LLM profile not found")
    else:
        target = _active_profile_from_store(store)

    if target is None:
        legacy = _legacy_env_profile()
        resolved_key = cleaned_key or (legacy["apiKey"] if legacy else "")
        if not resolved_key:
            raise ValueError("LLM API key is required")
        return create_llm_profile(
            cleaned_name,
            resolved_key,
            resolved_base,
            resolved_model,
            activate=True if activate is None else bool(activate),
        )

    final_key = cleaned_key or target["apiKey"]
    if not final_key:
        raise ValueError("LLM API key is required")
    other_names = {item["name"] for item in profiles if item["id"] != target["id"]}
    target["apiKey"] = final_key
    target["apiBase"] = resolved_base
    target["model"] = resolved_model
    if cleaned_name:
        target["name"] = cleaned_name
    elif not target.get("name"):
        target["name"] = _default_profile_name("", resolved_model, resolved_base, other_names)
    target["updatedAt"] = _now_iso()

    if activate is True or (profile_id is None and activate is None) or not store.get("activeProfileId"):
        store["activeProfileId"] = target["id"]

    store["profiles"] = profiles
    _save_profile_store(store)
    _sync_active_to_env(_active_profile_from_store(store))
    return llm_settings_status()


def activate_llm_profile(profile_id: str) -> dict[str, object]:
    store = _load_profile_store()
    profiles: list[dict[str, str]] = list(store.get("profiles") or [])
    target = next((item for item in profiles if item["id"] == profile_id), None)
    if target is None:
        raise ValueError("LLM profile not found")
    store["activeProfileId"] = target["id"]
    _save_profile_store(store)
    _sync_active_to_env(target)
    return llm_settings_status()


def set_llm_role_profiles(
    *,
    active_profile_id: str | None = None,
    extraction_profile_id: str | None = None,
) -> dict[str, object]:
    store = _load_profile_store()
    profiles: list[dict[str, str]] = list(store.get("profiles") or [])
    by_id = {item["id"]: item for item in profiles}

    if active_profile_id is not None:
        cleaned_active = active_profile_id.strip()
        if cleaned_active not in by_id:
            raise ValueError("LLM profile not found")
        store["activeProfileId"] = cleaned_active

    if extraction_profile_id is not None:
        cleaned_extract = extraction_profile_id.strip()
        if cleaned_extract and cleaned_extract not in by_id:
            raise ValueError("Extraction LLM profile not found")
        store["extractionProfileId"] = cleaned_extract

    _save_profile_store(store)
    _sync_active_to_env(_active_profile_from_store(store))
    return llm_settings_status()


def delete_llm_profile(profile_id: str) -> dict[str, object]:
    store = _load_profile_store()
    profiles: list[dict[str, str]] = list(store.get("profiles") or [])
    remaining = [item for item in profiles if item["id"] != profile_id]
    if len(remaining) == len(profiles):
        raise ValueError("LLM profile not found")
    store["profiles"] = remaining
    if store.get("activeProfileId") == profile_id:
        store["activeProfileId"] = remaining[0]["id"] if remaining else ""
    if store.get("extractionProfileId") == profile_id:
        store["extractionProfileId"] = ""
    _save_profile_store(store)
    _sync_active_to_env(_active_profile_from_store(store))
    return llm_settings_status()

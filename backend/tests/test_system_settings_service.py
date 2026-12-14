import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import app
from backend.services import system_settings_service


def _clean_env():
    return patch.dict(
        os.environ,
        {
            "BOSSSPIDER_LLM_API_KEY": "",
            "BOSSSPIDER_LLM_API_BASE": "",
            "BOSSSPIDER_LLM_MODEL": "",
            "DEEPSEEK_API_KEY": "",
            "OPENAI_API_KEY": "",
        },
        clear=False,
    )


class SystemSettingsServiceTest(unittest.TestCase):
    def test_saves_llm_settings_without_exposing_api_key(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            system_settings_service, "ENV_PATH", Path(temp_dir) / ".env"
        ), _clean_env():
            response = system_settings_service.save_llm_settings(
                "test-secret", "https://api.example.com/v1", "example-model"
            )
            content = system_settings_service.ENV_PATH.read_text(encoding="utf-8")

        self.assertTrue(response["configured"])
        self.assertEqual(response["apiBase"], "https://api.example.com/v1")
        self.assertEqual(response["model"], "example-model")
        self.assertIn("BOSSSPIDER_LLM_API_KEY=test-secret", content)
        self.assertNotIn("test-secret", json.dumps(response, ensure_ascii=False))
        self.assertEqual(len(response["profiles"]), 1)
        self.assertTrue(response["profiles"][0]["isActive"])

    def test_rejects_invalid_api_base(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            system_settings_service, "ENV_PATH", Path(temp_dir) / ".env"
        ):
            with self.assertRaises(ValueError):
                system_settings_service.save_llm_settings("key", "api.example.com", "example-model")

    def test_tests_current_input_without_saving(self):
        class Response:
            ok = True
            status_code = 200
            text = ""

        with patch.object(system_settings_service.requests, "post", return_value=Response()) as post:
            result = system_settings_service.test_llm_connection(
                "temporary-key", "https://api.example.com/v1", "example-model"
            )

        self.assertEqual(result, {"ok": "true", "model": "example-model"})
        self.assertEqual(post.call_args.kwargs["json"]["model"], "example-model")

    def test_migrates_legacy_env_and_supports_multiple_profiles_switching_and_deletion(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text(
                "CUSTOM_VAR=keep-me\n"
                "BOSSSPIDER_LLM_API_KEY=legacy-secret-1111\n"
                "BOSSSPIDER_LLM_API_BASE=https://api.deepseek.com/v1\n"
                "BOSSSPIDER_LLM_MODEL=deepseek-chat\n",
                encoding="utf-8",
            )
            with patch.object(system_settings_service, "ENV_PATH", env_path), _clean_env():
                initial = system_settings_service.llm_settings_status()
                self.assertTrue(initial["configured"])
                self.assertEqual(len(initial["profiles"]), 1)
                first_id = initial["profiles"][0]["id"]
                self.assertEqual(initial["activeProfileId"], first_id)

                # Add a second profile without activating it yet
                after_second = system_settings_service.create_llm_profile(
                    "通义千问备用",
                    "qwen-secret-2222",
                    "https://dashscope.aliyuncs.com/compatible-mode/v1",
                    "qwen-plus",
                    activate=False,
                )
                self.assertEqual(len(after_second["profiles"]), 2)
                self.assertEqual(after_second["activeProfileId"], first_id)
                second_id = next(p["id"] for p in after_second["profiles"] if p["id"] != first_id)
                self.assertEqual(
                    system_settings_service.resolve_active_llm_config(),
                    ("legacy-secret-1111", "https://api.deepseek.com/v1", "deepseek-chat"),
                )

                # Reveal each profile's own key independently
                self.assertEqual(system_settings_service.reveal_llm_api_key(first_id), "legacy-secret-1111")
                self.assertEqual(system_settings_service.reveal_llm_api_key(second_id), "qwen-secret-2222")

                # Switch active profile to second_id
                switched = system_settings_service.activate_llm_profile(second_id)
                self.assertEqual(switched["activeProfileId"], second_id)
                self.assertEqual(switched["activeProfileName"], "通义千问备用")
                self.assertEqual(switched["model"], "qwen-plus")
                self.assertEqual(
                    system_settings_service.resolve_active_llm_config(),
                    ("qwen-secret-2222", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
                )
                env_text = env_path.read_text(encoding="utf-8")
                self.assertIn("CUSTOM_VAR=keep-me", env_text)
                self.assertIn("BOSSSPIDER_LLM_API_KEY=qwen-secret-2222", env_text)
                self.assertEqual(env_text.count("# BossFlow system LLM settings"), 1)

                # Update inactive profile without overwriting its stored API key or changing active profile
                updated = system_settings_service.save_llm_settings(
                    "",
                    "https://api.deepseek.com/v1",
                    "deepseek-reasoner",
                    profile_id=first_id,
                    name="DeepSeek R1",
                    activate=False,
                )
                self.assertEqual(updated["activeProfileId"], second_id)
                self.assertEqual(system_settings_service.reveal_llm_api_key(first_id), "legacy-secret-1111")
                first_summary = next(p for p in updated["profiles"] if p["id"] == first_id)
                self.assertEqual(first_summary["name"], "DeepSeek R1")
                self.assertEqual(first_summary["model"], "deepseek-reasoner")

                # New draft test requires explicit API key even when active profile exists
                with self.assertRaises(ValueError):
                    system_settings_service.test_llm_connection(
                        "",
                        "https://api.openai.com/v1",
                        "gpt-4.1-mini",
                        profile_id="__new__",
                    )

                # Delete active profile -> falls back to remaining profile
                after_delete_active = system_settings_service.delete_llm_profile(second_id)
                self.assertEqual(after_delete_active["activeProfileId"], first_id)
                self.assertEqual(after_delete_active["model"], "deepseek-reasoner")
                self.assertIn("BOSSSPIDER_LLM_API_KEY=legacy-secret-1111", env_path.read_text(encoding="utf-8"))

                # Delete last profile -> clears managed env keys
                after_delete_all = system_settings_service.delete_llm_profile(first_id)
                self.assertFalse(after_delete_all["configured"])
                self.assertEqual(after_delete_all["profiles"], [])
                final_env = env_path.read_text(encoding="utf-8")
                self.assertIn("CUSTOM_VAR=keep-me", final_env)
                self.assertNotIn("BOSSSPIDER_LLM_API_KEY", final_env)

    def test_llm_profile_http_routes(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            system_settings_service, "ENV_PATH", Path(temp_dir) / ".env"
        ), _clean_env():
            client = TestClient(app)
            r1 = client.post(
                "/api/system/llm-settings/profiles",
                json={
                    "name": "主力 DeepSeek",
                    "apiKey": "sk-deepseek-1234",
                    "apiBase": "https://api.deepseek.com/v1",
                    "model": "deepseek-chat",
                    "activate": True,
                },
            )
            self.assertEqual(r1.status_code, 200)
            p1_id = r1.json()["activeProfileId"]

            r2 = client.post(
                "/api/system/llm-settings/profiles",
                json={
                    "name": "OpenAI 备用",
                    "apiKey": "sk-openai-5678",
                    "apiBase": "https://api.openai.com/v1",
                    "model": "gpt-4.1-mini",
                    "activate": False,
                },
            )
            self.assertEqual(r2.status_code, 200)
            data2 = r2.json()
            self.assertEqual(data2["activeProfileId"], p1_id)
            p2_id = next(item["id"] for item in data2["profiles"] if item["id"] != p1_id)

            key_resp = client.get(f"/api/system/llm-settings/api-key?profileId={p2_id}")
            self.assertEqual(key_resp.status_code, 200)
            self.assertEqual(key_resp.json()["apiKey"], "sk-openai-5678")

            act_resp = client.post(f"/api/system/llm-settings/profiles/{p2_id}/activate")
            self.assertEqual(act_resp.status_code, 200)
            self.assertEqual(act_resp.json()["activeProfileId"], p2_id)
            self.assertEqual(act_resp.json()["model"], "gpt-4.1-mini")
            # By default extraction follows active profile
            self.assertFalse(system_settings_service.has_dedicated_extraction_profile())
            self.assertEqual(system_settings_service.resolve_extraction_llm_config()[2], "gpt-4.1-mini")

            # Assign p1 as dedicated extraction/parsing model
            role_resp = client.put(
                "/api/system/llm-settings/roles",
                json={"extractionProfileId": p1_id},
            )
            self.assertEqual(role_resp.status_code, 200)
            self.assertEqual(role_resp.json()["extractionProfileId"], p1_id)
            self.assertEqual(role_resp.json()["extractionModel"], "deepseek-chat")
            self.assertTrue(system_settings_service.has_dedicated_extraction_profile())
            self.assertEqual(system_settings_service.resolve_active_llm_config()[2], "gpt-4.1-mini")
            self.assertEqual(system_settings_service.resolve_extraction_llm_config()[2], "deepseek-chat")

            # Deleting dedicated extraction profile resets extraction back to active profile
            del_resp = client.delete(f"/api/system/llm-settings/profiles/{p1_id}")
            self.assertEqual(del_resp.status_code, 200)
            self.assertEqual(len(del_resp.json()["profiles"]), 1)
            self.assertEqual(del_resp.json()["extractionProfileId"], "")
            self.assertFalse(system_settings_service.has_dedicated_extraction_profile())
            self.assertEqual(system_settings_service.resolve_extraction_llm_config()[2], "gpt-4.1-mini")


if __name__ == "__main__":
    unittest.main()

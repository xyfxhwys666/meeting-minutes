import asyncio
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import ANY, AsyncMock, patch

import numpy as np
from docx import Document
from fastapi.testclient import TestClient

import app as meeting_app


class StubResponse:
    def __init__(self, status_code, payload, text=""):
        self.status_code = status_code
        self.payload = payload
        self.text = text

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise meeting_app.httpx.HTTPStatusError("request failed", request=None, response=None)


class StubAsyncClient:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return next(self.responses)


class MeetingFlowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(meeting_app, "DB_PATH", Path(self.directory.name) / "test.db")
        self.db_patch.start()
        self.settings_patch = patch.object(meeting_app, "SETTINGS_PATH", Path(self.directory.name) / "settings.json")
        self.settings_patch.start()
        self.client = TestClient(meeting_app.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.settings_patch.stop()
        self.db_patch.stop()
        self.directory.cleanup()

    def test_generate_history_and_word_export(self):
        transcript = (
            "今天讨论产品进度。产品页面已经完成初稿。"
            "大家决定周五发布测试版。由张敏负责交互稿，周五前提交。"
            "李强负责接口联调，下周一完成。测试组准备回归用例。"
        )
        response = self.client.post("/api/meetings", json={
            "topic": "产品周会", "date": "2026-12-15 14:00",
            "participants": "张敏、李强", "transcript": transcript,
        })
        self.assertEqual(response.status_code, 200)
        minutes = response.json()
        self.assertEqual(minutes["decisions"], ["大家决定周五发布测试版"])
        self.assertIn("大家决定周五发布测试版", minutes["summary"])
        self.assertEqual(minutes["points"], ["今天讨论产品进度", "产品页面已经完成初稿"])
        self.assertEqual([a["owner"] for a in minutes["actions"]], ["张敏", "李强", "测试组"])
        self.assertEqual(minutes["actions"][0]["deadline"], "周五前")
        meeting_id = self.client.get("/api/meetings").json()[0]["id"]
        self.assertEqual(self.client.get(f"/api/meetings/{meeting_id}").json(), minutes)

        export = self.client.post("/api/export/docx", json=minutes)
        self.assertEqual(export.status_code, 200)
        document = Document(io.BytesIO(export.content))
        self.assertIn("产品周会", [p.text for p in document.paragraphs])
        self.assertNotIn("原始转写", [p.text for p in document.paragraphs])
        self.assertNotIn(transcript, [p.text for p in document.paragraphs])
        self.assertEqual(document.tables[0].rows[1].cells[1].text, "张敏")

    def test_empty_transcript_rejected(self):
        response = self.client.post("/api/meetings", json={"transcript": "   "})
        self.assertEqual(response.status_code, 422)

    def test_draft_is_saved_updated_and_promoted_without_duplicate_history(self):
        first = self.client.post("/api/meetings/draft", json={
            "topic": "草稿会议", "date": "2026-12-16 10:00", "transcript": "讨论登录流程。"
        })
        self.assertEqual(first.status_code, 200)
        meeting_id = first.json()["id"]
        self.assertEqual(self.client.get("/api/meetings").json()[0]["status"], "draft")

        updated = self.client.post("/api/meetings/draft", json={
            "meeting_id": meeting_id, "topic": "草稿会议更新", "transcript": "讨论登录流程。周五提交。"
        })
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["id"], meeting_id)

        generated = self.client.post("/api/meetings", json={
            "meeting_id": meeting_id, "topic": "草稿会议更新", "transcript": "讨论登录流程。大家决定周五提交。"
        })
        self.assertEqual(generated.status_code, 200)
        history = self.client.get("/api/meetings").json()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "ready")
        self.assertEqual(self.client.get(f"/api/meetings/{meeting_id}").json()["topic"], "草稿会议更新")

    def test_draft_update_rejects_unknown_meeting_id(self):
        response = self.client.post("/api/meetings/draft", json={
            "meeting_id": 999, "topic": "无效记录", "transcript": "测试"
        })
        self.assertEqual(response.status_code, 404)

    def test_model_settings_save_key_without_returning_it(self):
        response = self.client.put("/api/settings/models", json={
            "asr_provider": "cloud", "minutes_provider": "cloud", "local_model": "small",
            "cloud_provider": "deepseek",
            "api_key": "sk-test-secret", "base_url": "https://example.test/v1",
            "asr_model": "whisper-1", "minutes_model": "gpt-4o-mini",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["api_key_configured"])
        self.assertEqual(response.json()["cloud_provider"], "deepseek")
        self.assertNotIn("sk-test-secret", response.text)
        self.assertEqual(meeting_app.load_model_settings()["api_key"], "sk-test-secret")

    def test_provider_keys_are_saved_independently(self):
        for provider, key, base_url, model in (
            ("openai", "openai-secret", "https://api.openai.com/v1", "gpt-4o-mini"),
            ("deepseek", "deepseek-secret", "https://api.deepseek.com/v1", "deepseek-chat"),
            ("aliyun", "aliyun-secret", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
        ):
            response = self.client.put("/api/settings/models", json={
                "asr_provider": "local", "minutes_provider": "cloud", "local_model": "small",
                "cloud_provider": provider, "api_key": key, "base_url": base_url,
                "asr_model": "whisper-1", "minutes_model": model,
            })
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(key, response.text)

        settings = meeting_app.load_model_settings()
        self.assertEqual(settings["cloud_provider"], "aliyun")
        self.assertEqual(settings["providers"]["openai"]["api_key"], "openai-secret")
        self.assertEqual(settings["providers"]["openai"]["asr_model"], "whisper-1")
        self.assertEqual(settings["providers"]["deepseek"]["api_key"], "deepseek-secret")
        self.assertEqual(settings["providers"]["aliyun"]["api_key"], "aliyun-secret")
        self.assertTrue(settings["providers"]["deepseek"]["base_url"].startswith("https://api.deepseek.com"))

    def test_cloud_provider_requires_an_api_key(self):
        response = self.client.put("/api/settings/models", json={
            "asr_provider": "local", "minutes_provider": "cloud", "local_model": "small",
            "base_url": "https://example.test/v1", "asr_model": "whisper-1", "minutes_model": "test-model",
        })
        self.assertEqual(response.status_code, 422)

    def test_settings_endpoint_never_returns_saved_key(self):
        meeting_app.save_model_settings({
            "asr_provider": "local", "minutes_provider": "local", "local_model": "small",
            "api_key": "sk-private", "base_url": "https://example.test/v1",
            "asr_model": "whisper-1", "minutes_model": "test-model",
        })
        response = self.client.get("/api/settings/models")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["api_key_configured"])
        self.assertNotIn("sk-private", response.text)

    def test_cloud_minutes_retries_without_unsupported_json_mode(self):
        meeting_app.save_model_settings({
            "asr_provider": "local", "minutes_provider": "cloud", "local_model": "small",
            "api_key": "sk-test", "base_url": "https://example.test/v1",
            "asr_model": "whisper-1", "minutes_model": "test-model",
        })
        client = StubAsyncClient([
            StubResponse(400, {}, "response_format is not supported"),
            StubResponse(200, {"choices": [{"message": {"content": (
                '```json\n{"summary":"确认周五发布","points":[],"decisions":["周五发布"],"actions":[]}\n```'
            )}}]}),
        ])
        with patch.object(meeting_app.httpx, "AsyncClient", return_value=client):
            minutes = asyncio.run(meeting_app.generate_minutes(meeting_app.MeetingInput(transcript="大家决定周五发布。")))
        self.assertEqual(len(client.calls), 2)
        self.assertIn("response_format", client.calls[0][1]["json"])
        self.assertNotIn("response_format", client.calls[1][1]["json"])
        self.assertEqual(minutes.decisions, ["周五发布"])

    def test_large_v3_turbo_model_can_be_selected(self):
        response = self.client.put("/api/settings/models", json={
            "asr_provider": "local", "minutes_provider": "local", "local_model": "large-v3-turbo",
            "base_url": "https://example.test/v1", "asr_model": "whisper-1", "minutes_model": "test-model",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["local_model"], "large-v3-turbo")

    def test_audio_websocket_returns_final_transcript(self):
        with patch.object(meeting_app, "get_model", new=AsyncMock(return_value=object())), \
             patch.object(meeting_app, "transcribe_sync", return_value="测试转写") as transcribe:
            with self.client.websocket_connect("/api/live") as websocket:
                websocket.send_text('{"type":"context","hotwords":"产品周会 张敏"}')
                websocket.send_bytes(bytes(16_000 * 2))
                websocket.send_text('{"type":"stop"}')
                self.assertEqual(websocket.receive_json()["type"], "status")
                self.assertEqual(websocket.receive_json(), {"type": "transcript", "transcript": "测试转写"})
                self.assertEqual(websocket.receive_json(), {"type": "final", "transcript": "测试转写"})
        transcribe.assert_called_once_with(ANY, ANY, "产品周会 张敏")

    def test_local_transcription_uses_higher_accuracy_decoding_and_hotwords(self):
        class StubModel:
            def transcribe(self, samples, **kwargs):
                self.options = kwargs
                return iter([]), None

        model = StubModel()
        meeting_app.transcribe_sync(model, np.zeros(16000, dtype=np.float32), "产品周会 张敏")
        self.assertEqual(model.options["beam_size"], 8)
        self.assertEqual(model.options["temperature"], (0.0, 0.2, 0.4))
        self.assertEqual(model.options["hotwords"], "产品周会 张敏")

    def test_audio_websocket_merges_overlapping_windows(self):
        with patch.object(meeting_app, "get_model", new=AsyncMock(return_value=object())), \
             patch.object(meeting_app, "transcribe_sync", side_effect=["项目计划明天提交", "明天提交报告"]):
            with self.client.websocket_connect("/api/live") as websocket:
                websocket.send_bytes(bytes(16_000 * 16 * 2))
                websocket.send_text('{"type":"stop"}')
                final = None
                while final is None:
                    message = websocket.receive_json()
                    if message["type"] == "final":
                        final = message["transcript"]
                self.assertEqual(final, "项目计划明天提交报告")

    def test_audio_websocket_finishes_with_partial_transcript_after_asr_error(self):
        with patch.object(meeting_app, "get_model", new=AsyncMock(return_value=object())), \
             patch.object(meeting_app, "transcribe_sync", side_effect=RuntimeError("模型加载失败")):
            with self.client.websocket_connect("/api/live") as websocket:
                websocket.send_bytes(bytes(16_000 * 2))
                websocket.send_text('{"type":"stop"}')
                messages = []
                while not any(message["type"] == "final" for message in messages):
                    messages.append(websocket.receive_json())
                self.assertTrue(any(message["type"] == "error" for message in messages))
                self.assertEqual(messages[-1], {"type": "final", "transcript": ""})

    def test_asr_prompt_leak_is_removed_before_minutes(self):
        response = self.client.post("/api/meetings", json={
            "transcript": "请使用简体中文和标点符号转写。请使用简体中文和标点符号转写。我们讨论产品进度。"
        })
        self.assertEqual(response.status_code, 200)
        minutes = response.json()
        self.assertEqual(minutes["transcript"], "我们讨论产品进度。")
        self.assertEqual(minutes["points"], ["我们讨论产品进度"])

    def test_transcript_chunks_are_joined_at_their_shared_words(self):
        merged = meeting_app.append_transcript("产品计划明天提交", "明天提交测试报告")
        self.assertEqual(merged, "产品计划明天提交测试报告")

    def test_transcript_chunks_merge_when_boundary_punctuation_differs(self):
        merged = meeting_app.append_transcript("明天提交测试报告，研发确认", "测试报告研发确认后发布")
        self.assertEqual(merged, "明天提交测试报告，研发确认后发布")

    def test_adjacent_duplicate_sentences_are_removed(self):
        cleaned = meeting_app.clean_transcript("明天提交测试报告。明天提交测试报告！")
        self.assertEqual(cleaned, "明天提交测试报告。")

    def test_ai_transcript_refinement_uses_configured_cloud_model(self):
        meeting_app.save_model_settings({
            "asr_provider": "local", "minutes_provider": "local", "local_model": "small",
            "api_key": "sk-test", "base_url": "https://example.test/v1",
            "asr_model": "whisper-1", "minutes_model": "deepseek-chat",
        })
        client = StubAsyncClient([StubResponse(200, {"choices": [{"message": {"content": "明天提交测试报告。"}}]})])
        with patch.object(meeting_app.httpx, "AsyncClient", return_value=client):
            response = self.client.post("/api/transcript/refine", json={"transcript": "明天提郊测试报告"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"transcript": "明天提交测试报告。"})
        self.assertEqual(client.calls[0][1]["json"]["model"], "deepseek-chat")
        self.assertIn("不补充任何原文没有的信息", client.calls[0][1]["json"]["messages"][1]["content"])

    def test_ai_transcript_refinement_requires_cloud_key(self):
        response = self.client.post("/api/transcript/refine", json={"transcript": "测试内容"})
        self.assertEqual(response.status_code, 400)

    def test_long_unpunctuated_speech_is_not_copied_into_minutes(self):
        transcript = "所以我可能是我的理由是大叔的手指控理部的所以我在最终点是我们的整体力度" * 12
        response = self.client.post("/api/meetings", json={"transcript": transcript})
        self.assertEqual(response.status_code, 200)
        minutes = response.json()
        self.assertLess(len(minutes["summary"]), 80)
        self.assertEqual(minutes["points"], [])
        self.assertEqual(minutes["actions"], [])

    def test_long_sentence_is_split_into_readable_points(self):
        transcript = "我们讨论了登录流程步骤偏多，用户经常在验证码页面退出，建议减少不必要的确认步骤，设计团队会评估短信登录入口，研发需要核对现有接口，测试也会补充回归用例。"
        minutes = meeting_app.local_minutes(meeting_app.MeetingInput(transcript=transcript))
        self.assertTrue(minutes.points)
        self.assertTrue(all(len(point) <= 90 for point in minutes.points))

    def test_traditional_chinese_is_normalized(self):
        self.assertEqual(meeting_app.SIMPLIFIED.convert("今天討論項目進度"), "今天讨论项目进度")


if __name__ == "__main__":
    unittest.main()

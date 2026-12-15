import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from docx import Document
from fastapi.testclient import TestClient

import app as meeting_app


class MeetingFlowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(meeting_app, "DB_PATH", Path(self.directory.name) / "test.db")
        self.db_patch.start()
        self.client = TestClient(meeting_app.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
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
        self.assertEqual(document.tables[0].rows[1].cells[1].text, "张敏")

    def test_empty_transcript_rejected(self):
        response = self.client.post("/api/meetings", json={"transcript": "   "})
        self.assertEqual(response.status_code, 422)

    def test_audio_websocket_returns_final_transcript(self):
        with patch.object(meeting_app, "get_model", new=AsyncMock(return_value=object())), \
             patch.object(meeting_app, "transcribe_sync", return_value="测试转写"):
            with self.client.websocket_connect("/api/live") as websocket:
                websocket.send_bytes(bytes(16_000 * 2))
                websocket.send_text('{"type":"stop"}')
                self.assertEqual(websocket.receive_json()["type"], "status")
                self.assertEqual(websocket.receive_json(), {"type": "final", "transcript": "测试转写"})


if __name__ == "__main__":
    unittest.main()

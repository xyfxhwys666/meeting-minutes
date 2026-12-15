"""Meeting notes API and real-time PCM transcription service."""

import asyncio
import io
import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

import httpx
import numpy as np
from docx import Document
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).parent
DB_PATH = ROOT / "meetings.db"
MODEL_NAME = os.getenv("WHISPER_MODEL", "base")
MAX_SAMPLES = 16_000 * 60 * 30
_model = None
_model_lock = asyncio.Lock()

app = FastAPI(title="智能会议纪要")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


class MeetingInput(BaseModel):
    topic: str = Field(default="未命名会议", max_length=120)
    date: str = Field(default="", max_length=50)
    participants: str = Field(default="", max_length=500)
    transcript: str = Field(min_length=1, max_length=100_000)


class Action(BaseModel):
    task: str
    owner: str = "待确认"
    deadline: str = "待确认"


class Minutes(BaseModel):
    topic: str
    date: str
    participants: str
    summary: str
    points: list[str]
    decisions: list[str]
    actions: list[Action]
    transcript: str


@contextmanager
def database():
    with closing(sqlite3.connect(DB_PATH)) as db:
        with db:
            yield db


def init_db():
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS meetings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            topic TEXT NOT NULL,
            minutes TEXT NOT NULL
        )""")


@app.on_event("startup")
def startup():
    init_db()


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/health")
def health():
    return {"ok": True, "asr_model": MODEL_NAME, "ai_summary": bool(os.getenv("OPENAI_API_KEY"))}


async def get_model():
    global _model
    async with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel
            _model = await asyncio.to_thread(WhisperModel, MODEL_NAME, device="cpu", compute_type="int8")
    return _model


def transcribe_sync(model, samples: np.ndarray) -> str:
    segments, _ = model.transcribe(samples, beam_size=2, vad_filter=True)
    return "".join(segment.text.strip() for segment in segments).strip()


@app.websocket("/api/live")
async def live(websocket: WebSocket):
    await websocket.accept()
    pieces: list[np.ndarray] = []
    sample_count = 0
    last_processed = 0
    last_transcript = ""
    working = False
    closed = False

    async def process(final=False):
        nonlocal working, last_processed, last_transcript
        if working or sample_count == 0:
            if final and sample_count == 0:
                await websocket.send_json({"type": "final", "transcript": ""})
            return
        if final and last_processed == sample_count:
            await websocket.send_json({"type": "final", "transcript": last_transcript})
            return
        working = True
        try:
            await websocket.send_json({"type": "status", "message": "正在识别语音…"})
            model = await get_model()
            snapshot = np.concatenate(pieces).astype(np.float32) / 32768.0
            transcript = await asyncio.to_thread(transcribe_sync, model, snapshot)
            last_processed = len(snapshot)
            last_transcript = transcript
            await websocket.send_json({"type": "final" if final else "transcript", "transcript": transcript})
        except Exception as exc:
            await websocket.send_json({"type": "error", "message": f"语音识别失败：{exc}"})
        finally:
            working = False

    try:
        while not closed:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            if message.get("bytes") is not None:
                chunk = np.frombuffer(message["bytes"], dtype="<i2").copy()
                if sample_count + len(chunk) > MAX_SAMPLES:
                    await websocket.send_json({"type": "error", "message": "单次录音最多 30 分钟，请结束并生成纪要。"})
                    continue
                pieces.append(chunk)
                sample_count += len(chunk)
                if sample_count - last_processed >= 16_000 * 6 and not working:
                    asyncio.create_task(process())
            elif message.get("text"):
                data = json.loads(message["text"])
                if data.get("type") == "stop":
                    while working:
                        await asyncio.sleep(0.1)
                    await process(final=True)
                    closed = True
    except WebSocketDisconnect:
        pass
    finally:
        try:
            await websocket.close()
        except RuntimeError:
            pass


def split_sentences(text: str) -> list[str]:
    return [s.strip(" \n\t-•") for s in re.split(r"[。！？!?\n]+", text) if s.strip(" \n\t-•")]


def local_minutes(data: MeetingInput) -> Minutes:
    sentences = split_sentences(data.transcript)
    decisions, points, actions = [], [], []
    decision_words = ("决定", "确定", "同意", "通过", "定下来", "达成一致")
    action_words = ("负责", "完成", "跟进", "提交", "准备", "安排", "落实", "验证")
    for sentence in sentences:
        has_action = any(word in sentence for word in action_words)
        only_completed_work = "已经完成" in sentence and not any(
            word in sentence for word in ("负责", "跟进", "提交", "准备", "安排", "落实", "验证")
        )
        if any(word in sentence for word in decision_words):
            decisions.append(sentence)
        elif has_action and not only_completed_work:
            owner_match = re.search(r"(?:由|让|请)([\u4e00-\u9fa5]{2,4})(?:负责|来|在)", sentence)
            if not owner_match:
                owner_match = re.search(r"([\u4e00-\u9fa5]{2,4})负责", sentence)
            if not owner_match:
                owner_match = re.search(r"^([\u4e00-\u9fa5]{2,4})(?:准备|跟进|提交|安排|完成|验证)", sentence)
            deadline_match = re.search(r"(今天|明天|后天|本周[一二三四五六日末]?|下周[一二三四五六日末]?|周[一二三四五六日末]|月底|\d{1,2}月\d{1,2}日)\s*(?:前|之前|内)?", sentence)
            actions.append(Action(task=sentence, owner=owner_match.group(1) if owner_match else "待确认", deadline=deadline_match.group(0) if deadline_match else "待确认"))
        else:
            points.append(sentence)
    if not points:
        points = [s for s in sentences if s not in decisions][:5]
    summary_parts = (points[:1] + decisions[:1]) if decisions else (points or sentences)[:2]
    return Minutes(
        topic=data.topic.strip() or "未命名会议",
        date=data.date.strip() or datetime.now().strftime("%Y-%m-%d %H:%M"),
        participants=data.participants.strip() or "待补充",
        summary="；".join(summary_parts)[:180] or "暂无可提取内容",
        points=points[:8], decisions=decisions[:8], actions=actions[:12],
        transcript=data.transcript.strip(),
    )


async def generate_minutes(data: MeetingInput) -> Minutes:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        return local_minutes(data)
    base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    prompt = (
        "根据会议转写生成准确的中文纪要。只返回 JSON 对象，字段必须是 summary 字符串、"
        "points 字符串数组、decisions 字符串数组、actions 对象数组（task、owner、deadline 字符串）。"
        "不要编造转写中未出现的人名、决定或期限；无法确定时写待确认。\n转写：" + data.transcript
    )
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "response_format": {"type": "json_object"}, "messages": [
                    {"role": "system", "content": "你是严谨的会议纪要助手。"},
                    {"role": "user", "content": prompt},
                ]},
            )
            response.raise_for_status()
            result = json.loads(response.json()["choices"][0]["message"]["content"])
        return Minutes(topic=data.topic.strip() or "未命名会议", date=data.date.strip() or datetime.now().strftime("%Y-%m-%d %H:%M"), participants=data.participants.strip() or "待补充", transcript=data.transcript.strip(), **result)
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(502, f"AI 纪要生成失败：{exc}") from exc


@app.post("/api/meetings", response_model=Minutes)
async def create_meeting(data: MeetingInput):
    if not data.transcript.strip():
        raise HTTPException(422, "转写内容不能为空")
    minutes = await generate_minutes(data)
    with database() as db:
        db.execute("INSERT INTO meetings(created_at, topic, minutes) VALUES (?, ?, ?)",
                   (datetime.now().isoformat(timespec="seconds"), minutes.topic, minutes.model_dump_json()))
    return minutes


@app.get("/api/meetings")
def list_meetings():
    with database() as db:
        rows = db.execute("SELECT id, created_at, topic FROM meetings ORDER BY id DESC LIMIT 30").fetchall()
    return [{"id": row[0], "created_at": row[1], "topic": row[2]} for row in rows]


@app.get("/api/meetings/{meeting_id}", response_model=Minutes)
def get_meeting(meeting_id: int):
    with database() as db:
        row = db.execute("SELECT minutes FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
    if not row:
        raise HTTPException(404, "会议不存在")
    return Minutes.model_validate_json(row[0])


@app.post("/api/export/docx")
def export_docx(minutes: Minutes):
    doc = Document()
    doc.add_heading(minutes.topic, 0)
    doc.add_paragraph(f"会议时间：{minutes.date}")
    doc.add_paragraph(f"参与人：{minutes.participants}")
    doc.add_heading("会议摘要", level=1)
    doc.add_paragraph(minutes.summary)
    for title, values in (("讨论要点", minutes.points), ("决策事项", minutes.decisions)):
        doc.add_heading(title, level=1)
        for value in values:
            doc.add_paragraph(value, style="List Bullet")
    doc.add_heading("行动项", level=1)
    if minutes.actions:
        table = doc.add_table(rows=1, cols=3)
        table.style = "Table Grid"
        for cell, title in zip(table.rows[0].cells, ("任务", "负责人", "期限")):
            cell.text = title
        for action in minutes.actions:
            for cell, value in zip(table.add_row().cells, (action.task, action.owner, action.deadline)):
                cell.text = value
    doc.add_heading("原始转写", level=1)
    doc.add_paragraph(minutes.transcript)
    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return StreamingResponse(buffer, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document", headers={"Content-Disposition": "attachment; filename=meeting-minutes.docx"})

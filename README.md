# 会记：智能会议纪要生成工具

一个可本地演示的 Web 应用。浏览器采集麦克风音频并发送 16 kHz PCM，后端使用 faster-whisper 分段转写，固定中文并转为简体；纪要可在无密钥时由本地结构化提取生成，也可配置兼容 OpenAI 的接口生成。支持历史记录、复制和 Word 导出。

## 运行

需要 Python 3.10+、Chrome/Edge，以及首次下载语音模型的网络连接。

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app:app --host 127.0.0.1 --port 8000
```

浏览器打开 <http://127.0.0.1:8000>。首次录音识别时，默认 `small` 模型会自动下载并缓存，可能需要等待。麦克风权限仅在点击“开始录音”后申请。录音每约 15 秒更新一段转写，结束后再识别最后不足 15 秒的音频。可先点“载入示例记录”演示纪要生成和导出。

## 可选配置

```powershell
$env:WHISPER_MODEL="base"           # 速度优先；默认 small 准确度更高
$env:OPENAI_API_KEY="你的密钥"       # 不配置时使用本地纪要提取
$env:OPENAI_BASE_URL="https://api.openai.com/v1"
$env:OPENAI_MODEL="gpt-4o-mini"
```

兼容 OpenAI Chat Completions 的服务可通过 `OPENAI_BASE_URL` 和 `OPENAI_MODEL` 接入。密钥只保存在服务端环境变量中，不会传到浏览器。

## 演示步骤

1. 填写会议主题、时间和参会人员。
2. 点击“开始录音”，允许麦克风；讲话数秒后观察实时转写。结束录音后等待最终转写。
3. 校正转写文本，点击“生成纪要”。
4. 查看讨论要点、决策事项、行动项；复制或导出 Word。刷新页面后可从最近会议打开记录。

录音最长 30 分钟。转写按音频段增量生成，长会议不重复识别已完成的片段。历史记录保存在本地 `meetings.db`。本地规则纪要只提取较明确的讨论、决定和行动；噪音较多、无清晰断句或复杂语义的会议建议校对转写后再生成，或配置 AI 纪要服务。

界面按钮图标来自 [Lucide](https://lucide.dev)，许可证见 `static/icons/LICENSE`。

## 文档

- [产品需求文档](docs/PRD.md)
- [流程与原型设计](docs/流程与原型设计.md)
- [系统架构与技术设计](docs/系统架构与技术设计.md)

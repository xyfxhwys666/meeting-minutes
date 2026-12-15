# 会记：智能会议纪要生成工具

一个可本地演示的 Web 应用。浏览器采集麦克风音频并发送 16 kHz PCM，后端使用 faster-whisper 转写；纪要可在无密钥时由本地结构化提取生成，也可配置兼容 OpenAI 的接口生成。支持历史记录、复制和 Word 导出。

## 运行

需要 Python 3.10+、Chrome/Edge，以及首次下载语音模型的网络连接。

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app:app --host 127.0.0.1 --port 8000
```

浏览器打开 <http://127.0.0.1:8000>。首次录音识别时，默认 `base` 模型会自动下载并缓存，可能需要等待。麦克风权限仅在点击“开始录音”后申请。可先点“载入示例记录”演示纪要生成和导出。

## 可选配置

```powershell
$env:WHISPER_MODEL="tiny"           # 首次体验速度更快；正式演示建议 base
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

录音最长 30 分钟。转写为持续更新的整段文本，短会议体验更好；长会议识别耗时会随录音增长。历史记录保存在本地 `meetings.db`。

界面按钮图标来自 [Lucide](https://lucide.dev)，许可证见 `static/icons/LICENSE`。

## 文档

- [产品需求文档](docs/PRD.md)
- [流程与原型设计](docs/流程与原型设计.md)
- [系统架构与技术设计](docs/系统架构与技术设计.md)

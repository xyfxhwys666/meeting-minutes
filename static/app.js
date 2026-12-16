const $ = id => document.getElementById(id);
const state = { ws: null, streams: [], context: null, node: null, sources: [], mixer: null, started: 0, interval: null, finalizationTimer: null, draftTimer: null, draftSave: Promise.resolve(), draftRevision: 0, workspaceVersion: 0, dirty: false, meetingId: null, recording: false, finalizing: false, refining: false, transcriptPrefix: '', minutes: null, settings: null };
const sample = "主持人：今天讨论新版移动端上线安排。产品页面已经完成初稿，用户测试反馈登录流程步骤偏多。张敏建议保留短信登录，并在首页增加最近使用入口。大家同意优先解决登录流程，决定本周五前完成新版交互稿。由张敏负责交互稿，周五前提交给研发。李强负责接口联调，下周一完成。测试组准备回归用例，下周二开始验证。下次会议再确认正式上线日期。";
let toastTimer;

function toast(message) {
  $('toast').textContent = message;
  $('toast').classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('toast').classList.remove('show'), 3500);
}

function escapeHTML(value) {
  return String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
}

function dateValue() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function setTranscript(value) {
  $('transcript').value = value;
  $('charCount').textContent = `${value.length} 字`;
  markDraftDirty();
}

function draftPayload() {
  return { meeting_id: state.meetingId, topic: $('topic').value, date: $('date').value.replace('T', ' '), participants: $('participants').value, transcript: $('transcript').value };
}

async function persistDraft() {
  clearTimeout(state.draftTimer);
  const version = state.workspaceVersion;
  if (!state.dirty) return state.draftSave;
  state.draftSave = state.draftSave.catch(() => {}).then(async () => {
    while (state.workspaceVersion === version && state.dirty) {
      const revision = state.draftRevision;
      const payload = draftPayload();
      if (!payload.topic.trim() && !payload.participants.trim() && !payload.transcript.trim()) return;
      const response = await fetch('/api/meetings/draft', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(payload) });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || '草稿保存失败');
      if (state.workspaceVersion !== version) return;
      state.meetingId = result.id;
      if (state.draftRevision === revision) state.dirty = false;
      refreshHistory();
    }
  });
  await state.draftSave;
}

function markDraftDirty() {
  state.dirty = true;
  state.draftRevision += 1;
  scheduleDraftSave();
}

function scheduleDraftSave() {
  clearTimeout(state.draftTimer);
  if (!state.dirty) return;
  if (!state.meetingId && !$('topic').value.trim() && !$('participants').value.trim() && !$('transcript').value.trim()) return;
  state.draftTimer = setTimeout(() => persistDraft().catch(() => {}), 900);
}

function showDialog(id) {
  $(id).hidden = false;
  document.body.classList.add('dialog-open');
  $(id).querySelector('input,button')?.focus();
}

function hideDialog(id) {
  $(id).hidden = true;
  if (![...document.querySelectorAll('.dialog-backdrop')].some(dialog => !dialog.hidden)) document.body.classList.remove('dialog-open');
}

function updateModeLabels() {
  if (!state.settings) return;
  const asr = state.settings.asr_provider === 'cloud' ? '云端转写' : `本地 ${state.settings.local_model}`;
  const summary = state.settings.minutes_provider === 'cloud' ? '云端纪要' : '本地纪要';
  $('modeLabel').textContent = `${asr} · ${summary}`;
  $('serviceStatus').textContent = state.settings.api_key_configured ? '云端密钥已配置' : '仅本地处理';
}

function syncSettingsVisibility() {
  const asrCloud = $('asrProvider').value === 'cloud';
  const minutesCloud = $('minutesProvider').value === 'cloud';
  $('localModelRow').hidden = asrCloud;
  $('cloudSettings').hidden = !(asrCloud || minutesCloud || state.settings?.api_key_configured);
}

function applyProviderProfile(provider) {
  const profile = state.settings?.providers?.[provider];
  if (!profile) return;
  $('baseUrl').value = profile.base_url;
  $('asrModel').value = profile.asr_model;
  $('minutesModel').value = profile.minutes_model;
  $('apiKey').value = '';
  $('apiKey').placeholder = profile.api_key_configured ? '已保存密钥；留空则保持不变' : '粘贴服务商提供的密钥';
  $('keyStatus').textContent = profile.api_key_configured ? '已在本机配置' : '尚未配置';
}

async function loadSettings() {
  const response = await fetch('/api/settings/models');
  if (!response.ok) throw new Error('读取模型配置失败');
  const settings = await response.json();
  state.settings = settings;
  $('asrProvider').value = settings.asr_provider;
  $('minutesProvider').value = settings.minutes_provider;
  $('localModel').value = settings.local_model;
  $('cloudProvider').value = settings.cloud_provider;
  applyProviderProfile(settings.cloud_provider);
  $('removeKey').checked = false;
  syncSettingsVisibility();
  updateModeLabels();
}

function renderMinutes(minutes) {
  state.minutes = minutes;
  $('copyButton').disabled = false;
  $('exportButton').disabled = false;
  $('resultStatus').textContent = '已生成';
  const items = values => values.length ? `<ul>${values.map(v => `<li>${escapeHTML(v)}</li>`).join('')}</ul>` : '<p class="none">暂无</p>';
  $('minutesContent').innerHTML = `
    <h3>${escapeHTML(minutes.topic)}</h3><p class="meta-line">${escapeHTML(minutes.date)} · ${escapeHTML(minutes.participants)}</p>
    <h3>会议摘要</h3><p>${escapeHTML(minutes.summary)}</p>
    <h3>讨论要点</h3>${items(minutes.points)}
    <h3>决策事项</h3>${items(minutes.decisions)}
    <h3>行动项</h3>${minutes.actions.length ? `<table><thead><tr><th>任务</th><th>负责人</th><th>期限</th></tr></thead><tbody>${minutes.actions.map(a => `<tr><td>${escapeHTML(a.task)}</td><td>${escapeHTML(a.owner)}</td><td>${escapeHTML(a.deadline)}</td></tr>`).join('')}</tbody></table>` : '<p class="none">暂无</p>'}`;
}

function minutesText(m) {
  return `${m.topic}\n会议时间：${m.date}\n参与人：${m.participants}\n\n会议摘要\n${m.summary}\n\n讨论要点\n${m.points.map(x => `• ${x}`).join('\n') || '暂无'}\n\n决策事项\n${m.decisions.map(x => `• ${x}`).join('\n') || '暂无'}\n\n行动项\n${m.actions.map(a => `• ${a.task}｜负责人：${a.owner}｜期限：${a.deadline}`).join('\n') || '暂无'}`;
}

async function refreshHistory() {
  try {
    const response = await fetch('/api/meetings');
    const history = await response.json();
    const items = history.length ? history.map(m => `<button class="history-item" type="button" data-id="${m.id}" data-status="${m.status}"><strong>${escapeHTML(m.topic)}${m.status === 'draft' ? ' · 草稿' : ''}</strong><small>${escapeHTML(m.created_at.replace('T', ' '))}</small></button>`).join('') : '<span class="history-empty">暂无会议记录</span>';
    $('history').innerHTML = items;
    $('historyDialogList').innerHTML = items;
  } catch {
    const error = '<span class="history-empty">历史记录暂不可用</span>';
    $('history').innerHTML = error;
    $('historyDialogList').innerHTML = error;
  }
}

async function startRecording() {
  if (state.refining) { toast('请等待 AI 校正完成'); return; }
  if (state.finalizing) return;
  if (!state.recording && !state.confirmedStart) {
    $('recordTitle').value = $('topic').value.trim();
    showDialog('recordDialog');
    return;
  }
  state.confirmedStart = false;
  const useMicrophone = $('microphoneSource').checked;
  const useSystemAudio = $('systemAudioSource').checked;
  if (!useMicrophone && !useSystemAudio) { toast('请至少选择一种声音来源'); return; }
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode || (useSystemAudio && !navigator.mediaDevices?.getDisplayMedia)) { toast('当前浏览器不支持所选音频采集，请使用最新版桌面版 Chrome 或 Edge'); return; }
  try {
    state.transcriptPrefix = $('transcript').value.trim();
    clearTimeout(state.finalizationTimer);
    // Request screen sharing before the first await so the browser preserves the user's click gesture.
    state.context = new AudioContext();
    if (useSystemAudio) {
      const systemStream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
      state.streams.push(systemStream);
      if (!systemStream.getAudioTracks().length) throw new Error('没有收到系统音频。请在共享窗口中开启“共享音频”后重试');
    }
    if (useMicrophone) {
      const microphoneStream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: { ideal: 1 }, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      state.streams.push(microphoneStream);
    }
    state.streams.forEach(stream => stream.getTracks().forEach(track => { track.onended = () => { if (state.recording) stopRecording(); }; }));
    const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
    state.ws = new WebSocket(`${scheme}//${location.host}/api/live`);
    state.ws.binaryType = 'arraybuffer';
    await new Promise((resolve, reject) => { state.ws.onopen = resolve; state.ws.onerror = () => reject(new Error('无法连接转写服务')); });
    state.ws.onmessage = event => {
      const message = JSON.parse(event.data);
      if (message.type === 'transcript' || message.type === 'final') {
        setTranscript([state.transcriptPrefix, message.transcript].filter(Boolean).join('\n'));
        $('liveStatus').textContent = message.type === 'final' ? '转写完成' : '转写已更新';
        if (message.type === 'final') {
          clearTimeout(state.finalizationTimer);
          state.finalizing = false;
          $('transcript').readOnly = false;
          $('recordButton').disabled = false;
          state.ws?.close();
          void autoRefineTranscript();
        }
      } else if (message.type === 'status') $('liveStatus').textContent = message.message;
      else if (message.type === 'error') { toast(message.message); $('liveStatus').textContent = '转写出错'; }
    };
    state.ws.onclose = () => {
      const wasFinalizing = state.finalizing;
      const wasRecording = state.recording;
      clearTimeout(state.finalizationTimer);
      if (wasRecording) stopRecording(false);
      state.finalizing = false;
      $('transcript').readOnly = false;
      $('recordButton').disabled = false;
      if (wasFinalizing) $('liveStatus').textContent = '转写连接中断，已有内容已保留，请重试';
      else if (wasRecording) $('liveStatus').textContent = '转写连接已断开，请重新开始';
    };
    const hotwords = [$('topic').value, $('participants').value]
      .flatMap(value => value.split(/[、，,;；\s]+/))
      .map(value => value.trim())
      .filter(value => value.length > 1)
      .join(' ')
      .slice(0, 120);
    state.ws.send(JSON.stringify({ type: 'context', hotwords }));
    await state.context.audioWorklet.addModule('/static/audio-worklet.js?v=20261216.4');
    state.node = new AudioWorkletNode(state.context, 'pcm-processor');
    state.node.port.onmessage = event => { if (state.ws?.readyState === WebSocket.OPEN) state.ws.send(event.data); };
    state.mixer = state.context.createGain();
    state.mixer.gain.value = 1 / state.streams.length;
    state.streams.forEach(stream => {
      const source = state.context.createMediaStreamSource(stream);
      state.sources.push(source);
      source.connect(state.mixer);
    });
    state.mixer.connect(state.node);
    const muteMonitor = state.context.createGain();
    muteMonitor.gain.value = 0;
    state.node.connect(muteMonitor).connect(state.context.destination);
    state.started = Date.now();
    state.recording = true;
    $('transcript').readOnly = true;
    $('recordButton').classList.add('active');
    $('recordingBadge').classList.add('active');
    $('recordingBadge').textContent = '录音中';
    $('recordText').textContent = '结束录音';
    $('liveStatus').textContent = `正在接收${useMicrophone && useSystemAudio ? '麦克风与系统音频' : useMicrophone ? '麦克风' : '系统音频'}`;
    state.interval = setInterval(() => { const s = Math.floor((Date.now() - state.started) / 1000); $('timer').textContent = `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`; }, 1000);
  } catch (error) {
    toast(error.name === 'NotAllowedError' ? '录音权限已取消或被拒绝，请允许浏览器使用所选音频来源' : error.message);
    await stopRecording(false);
    $('transcript').readOnly = false;
  }
}

async function stopRecording(sendStop = true) {
  state.recording = false;
  clearInterval(state.interval);
  state.node?.disconnect();
  state.sources.forEach(source => source.disconnect());
  state.mixer?.disconnect();
  state.streams.forEach(stream => stream.getTracks().forEach(track => { track.onended = null; track.stop(); }));
  await state.context?.close().catch(() => {});
  state.node = state.mixer = state.context = null;
  state.sources = [];
  state.streams = [];
  if (state.ws?.readyState === WebSocket.OPEN && sendStop) {
    state.finalizing = true;
    $('recordButton').disabled = true;
    state.ws.send(JSON.stringify({ type: 'stop' }));
    $('liveStatus').textContent = '正在完成转写';
    state.finalizationTimer = setTimeout(() => {
      if (!state.finalizing) return;
      state.finalizing = false;
      $('transcript').readOnly = false;
      $('recordButton').disabled = false;
      $('liveStatus').textContent = '转写等待超时，已有内容已保留，请重试';
      state.ws?.close();
    }, 300000);
  } else state.ws?.close();
  $('recordButton').classList.remove('active');
  $('recordingBadge').classList.remove('active');
  $('recordingBadge').textContent = '已结束';
  $('recordText').textContent = '开始录音';
}

async function generate() {
  if (state.recording || state.finalizing) { toast('请等待录音转写完成'); return; }
  const transcript = $('transcript').value.trim();
  if (!transcript) { toast('请先录音或输入会议记录'); return; }
  const button = $('generateButton');
  button.disabled = true;
  button.textContent = '生成中…';
  try {
    await persistDraft();
    const response = await fetch('/api/meetings', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ ...draftPayload(), meeting_id: state.meetingId, transcript }) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '生成失败');
    renderMinutes(data);
    state.dirty = false;
    refreshHistory();
    toast('纪要已生成并保存');
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; button.textContent = '生成纪要'; }
}

async function refineTranscript({ automatic = false } = {}) {
  if (state.recording || state.finalizing) { toast('请等待录音转写完成'); return; }
  if (state.refining) return;
  const transcript = $('transcript').value.trim();
  if (!transcript) { toast('请先录音或输入转写文本'); return; }
  const providerNames = { deepseek: 'DeepSeek', openai: 'OpenAI', aliyun: '阿里云百炼', custom: '云端模型' };
  const providerName = providerNames[state.settings?.cloud_provider] || '云端 AI';
  const button = $('refineTranscript');
  state.refining = true;
  button.disabled = true;
  button.textContent = 'AI 校正中…';
  if (automatic) $('recordButton').disabled = true;
  $('transcript').readOnly = true;
  try {
    const response = await fetch('/api/transcript/refine', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({ transcript }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'AI 校正失败');
    if ($('transcript').value.trim() !== transcript) throw new Error('转写内容已变化，请重新校正');
    setTranscript(result.transcript);
    $('liveStatus').textContent = 'AI 校正完成，请核对专有名词和数字';
    toast(automatic ? `转写完成，${providerName} 已校正，请核对专有名词和数字` : 'AI 校正完成，请核对专有名词和数字');
  } catch (error) {
    $('liveStatus').textContent = automatic ? 'AI 校正失败，已保留原始转写' : $('liveStatus').textContent;
    toast(automatic ? `${providerName} 校正失败，已保留原文：${error.message}` : error.message);
  }
  finally {
    $('transcript').readOnly = false;
    button.disabled = false;
    button.textContent = 'AI 校正转写';
    state.refining = false;
    if (automatic) $('recordButton').disabled = false;
  }
}

async function autoRefineTranscript() {
  $('recordButton').disabled = true;
  try {
    if (!state.settings) await loadSettings();
    if (state.settings?.minutes_provider === 'cloud' && state.settings.api_key_configured) {
      await refineTranscript({ automatic: true });
      $('recordButton').disabled = false;
    } else {
      $('recordButton').disabled = false;
    }
  } catch (error) {
    $('liveStatus').textContent = 'AI 校正失败，已保留原始转写';
    toast(`自动 AI 校正失败，已保留原文：${error.message}`);
    $('recordButton').disabled = false;
  }
}

$('recordButton').addEventListener('click', () => state.recording ? stopRecording() : startRecording());
$('startNow').addEventListener('click', () => {
  const title = $('recordTitle').value.trim();
  if (title) { $('topic').value = title; markDraftDirty(); }
  hideDialog('recordDialog');
  state.confirmedStart = true;
  startRecording();
});
function updateSourceSelection() {
  document.querySelectorAll('.source-option').forEach(option => {
    const input = option.querySelector('.source-toggle');
    option.classList.toggle('selected', input.checked);
  });
}
$('microphoneSource').addEventListener('change', updateSourceSelection);
$('systemAudioSource').addEventListener('change', updateSourceSelection);
$('openSettings').addEventListener('click', async () => { try { await loadSettings(); showDialog('settingsDialog'); } catch (error) { toast(error.message); } });
$('openSettingsTop').addEventListener('click', () => $('openSettings').click());
$('recordDialogSettings').addEventListener('click', async () => { hideDialog('recordDialog'); try { await loadSettings(); showDialog('settingsDialog'); } catch (error) { toast(error.message); } });
document.querySelector('[data-view="workspace"]').addEventListener('click', () => { document.querySelector('[data-view="history"]').classList.remove('active'); document.querySelector('[data-view="workspace"]').classList.add('active'); $('topic').focus({ preventScroll: true }); });
document.querySelector('[data-view="history"]').addEventListener('click', () => { document.querySelector('[data-view="workspace"]').classList.remove('active'); document.querySelector('[data-view="history"]').classList.add('active'); $('history').scrollIntoView({ behavior: 'smooth', block: 'start' }); });
$('asrProvider').addEventListener('change', syncSettingsVisibility);
$('minutesProvider').addEventListener('change', syncSettingsVisibility);
$('cloudProvider').addEventListener('change', event => applyProviderProfile(event.target.value));
document.querySelectorAll('[data-close]').forEach(button => button.addEventListener('click', () => hideDialog(button.dataset.close)));
document.querySelectorAll('.dialog-backdrop').forEach(backdrop => backdrop.addEventListener('click', event => { if (event.target === backdrop) hideDialog(backdrop.id); }));
document.addEventListener('keydown', event => { if (event.key === 'Escape') document.querySelectorAll('.dialog-backdrop:not([hidden])').forEach(dialog => hideDialog(dialog.id)); });
$('settingsForm').addEventListener('submit', async event => {
  event.preventDefault();
  const button = $('saveSettings');
  const message = $('settingsMessage');
  button.disabled = true;
  message.textContent = '正在保存…';
  const payload = {
    asr_provider: $('asrProvider').value,
    minutes_provider: $('minutesProvider').value,
    local_model: $('localModel').value,
    cloud_provider: $('cloudProvider').value,
    base_url: $('baseUrl').value.trim() || 'https://api.openai.com/v1',
    asr_model: $('asrModel').value.trim() || 'whisper-1',
    minutes_model: $('minutesModel').value.trim() || 'gpt-4o-mini',
    api_key: $('apiKey').value.trim() || null,
    remove_api_key: $('removeKey').checked,
  };
  try {
    const response = await fetch('/api/settings/models', { method: 'PUT', headers: {'Content-Type':'application/json'}, body: JSON.stringify(payload) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || '保存失败');
    state.settings = result;
    $('apiKey').value = '';
    $('apiKey').placeholder = result.api_key_configured ? '已保存密钥；留空则保持不变' : '粘贴服务商提供的密钥';
    $('keyStatus').textContent = result.api_key_configured ? '已在本机配置' : '尚未配置';
    $('removeKey').checked = false;
    syncSettingsVisibility();
    updateModeLabels();
    message.textContent = '设置已保存';
    toast('模型设置已保存');
    setTimeout(() => hideDialog('settingsDialog'), 500);
  } catch (error) {
    message.textContent = error.message;
  } finally { button.disabled = false; }
});
$('transcript').addEventListener('input', () => { $('charCount').textContent = `${$('transcript').value.length} 字`; markDraftDirty(); });
$('topic').addEventListener('input', markDraftDirty);
$('date').addEventListener('change', markDraftDirty);
$('participants').addEventListener('input', markDraftDirty);
$('sampleButton').addEventListener('click', () => { if (state.recording || state.finalizing) return toast('请先等待转写完成'); $('topic').value = '移动端产品迭代周会'; $('participants').value = '张敏、李强、测试组'; setTranscript(sample); toast('已载入示例会议记录'); });
$('generateButton').addEventListener('click', generate);
$('refineTranscript').addEventListener('click', refineTranscript);
$('copyButton').addEventListener('click', async () => { try { await navigator.clipboard.writeText(minutesText(state.minutes)); toast('纪要已复制'); } catch { toast('复制失败，请检查浏览器权限'); } });
$('exportButton').addEventListener('click', async () => {
  try {
    const format = $('exportFormat').value;
    const baseName = state.minutes.topic.replace(/[\\/:*?"<>|]/g, '_') || '会议纪要';
    if (format === 'pdf') { window.print(); return; }
    if (format === 'txt' || format === 'md') {
      const m = state.minutes;
      const text = format === 'md'
        ? `# ${m.topic}\n\n- 会议时间：${m.date}\n- 参与人：${m.participants}\n\n## 会议摘要\n\n${m.summary}\n\n## 讨论要点\n\n${m.points.map(x => `- ${x}`).join('\n') || '暂无'}\n\n## 决策事项\n\n${m.decisions.map(x => `- ${x}`).join('\n') || '暂无'}\n\n## 行动项\n\n| 任务 | 负责人 | 期限 |\n| --- | --- | --- |\n${m.actions.map(a => `| ${a.task.replaceAll('|', '\\|')} | ${a.owner.replaceAll('|', '\\|')} | ${a.deadline.replaceAll('|', '\\|')} |`).join('\n') || '| 暂无 | | |'}`
        : minutesText(m);
      const url = URL.createObjectURL(new Blob(['\ufeff', text], { type: `text/${format};charset=utf-8` }));
      const a = document.createElement('a'); a.href = url; a.download = `${baseName}.${format}`; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      return;
    }
    const response = await fetch('/api/export/docx', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(state.minutes) });
    if (!response.ok) throw new Error('导出失败');
    const url = URL.createObjectURL(await response.blob());
    const a = document.createElement('a'); a.href = url; a.download = `${baseName}.docx`; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { toast(error.message); }
});
$('newMeeting').addEventListener('click', async () => {
  if (state.recording || state.finalizing) return toast('请先结束录音并等待转写完成');
  try { await persistDraft(); } catch (error) { toast(error.message); return; }
  state.workspaceVersion += 1;
  state.meetingId = null;
  state.dirty = false;
  $('topic').value = '';
  $('date').value = dateValue();
  $('participants').value = '';
  setTranscript('');
  state.dirty = false;
  state.minutes = null;
  $('copyButton').disabled = $('exportButton').disabled = true;
  $('resultStatus').textContent = '尚未生成';
  $('minutesContent').innerHTML = '<div class="empty-state"><div class="empty-symbol">≡</div><strong>纪要将在这里呈现</strong><p>完成录音或粘贴转写文本后，即可生成讨论要点、决策和行动项。</p></div>';
  $('timer').textContent = '00:00';
});
$('history').addEventListener('click', loadHistoryItem);
$('historyDialogList').addEventListener('click', loadHistoryItem);
$('openHistoryMobile').addEventListener('click', () => { refreshHistory(); showDialog('historyDialog'); });
async function loadHistoryItem(event) {
  const button = event.target.closest('[data-id]');
  if (!button || state.recording || state.finalizing) return;
  try {
    const response = await fetch(`/api/meetings/${button.dataset.id}`);
    if (!response.ok) throw new Error('加载失败');
    const data = await response.json();
    state.workspaceVersion += 1;
    state.meetingId = Number(button.dataset.id);
    state.dirty = false;
    $('topic').value = data.topic;
    $('date').value = data.date.replace(' ', 'T').slice(0, 16);
    $('participants').value = data.participants;
    $('transcript').value = data.transcript;
    $('transcript').readOnly = false;
    $('charCount').textContent = `${data.transcript.length} 字`;
    state.minutes = button.dataset.status === 'draft' ? null : data;
    $('generateButton').disabled = false;
    if (button.dataset.status === 'draft') {
      state.minutes = null;
      $('copyButton').disabled = $('exportButton').disabled = true;
      $('resultStatus').textContent = '草稿';
      $('minutesContent').innerHTML = '<div class="empty-state"><div class="empty-symbol">≡</div><strong>草稿尚未生成纪要</strong><p>校对转写内容后点击“生成纪要”。</p></div>';
    } else renderMinutes(data);
    hideDialog('historyDialog');
  } catch (error) { toast(error.message); }
}
$('date').value = dateValue();
refreshHistory();
loadSettings().catch(() => { $('serviceStatus').textContent = '服务异常'; });

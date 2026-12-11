"""Single-page HTML/CSS/JS frontend for the modelhub local web dashboard."""

from __future__ import annotations

DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>modelhub — Cross-Model Session Hub</title>
  <style>
    :root {
      --bg: #0b0f17;
      --panel: #121826;
      --panel-2: #182133;
      --border: #263248;
      --text: #e6edf7;
      --muted: #93a4bd;
      --accent: #5b9cff;
      --accent-2: #22d3ee;
      --ok: #34d399;
      --warn: #fbbf24;
      --danger: #f87171;
      --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      --sans: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: var(--sans);
      background: radial-gradient(circle at top right, #162238 0%, var(--bg) 55%);
      color: var(--text);
      min-height: 100vh;
    }
    header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 14px 22px;
      border-bottom: 1px solid var(--border);
      background: rgba(18, 24, 38, 0.9);
      backdrop-filter: blur(8px);
      position: sticky;
      top: 0;
      z-index: 10;
    }
    .brand { display: flex; align-items: center; gap: 10px; }
    .logo {
      width: 32px; height: 32px; border-radius: 8px;
      background: linear-gradient(135deg, var(--accent), var(--accent-2));
      display: grid; place-items: center; font-weight: 800; color: #07101d;
    }
    .brand h1 { font-size: 16px; margin: 0; letter-spacing: 0.2px; }
    .brand span { font-size: 12px; color: var(--muted); }
    .project-bar {
      display: flex; flex: 1; max-width: 780px; gap: 8px; align-items: center;
    }
    input, select, textarea {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px 10px;
      font-family: inherit;
      font-size: 13px;
      outline: none;
    }
    input:focus, select:focus, textarea:focus { border-color: var(--accent); }
    .project-bar input { flex: 1; font-family: var(--mono); font-size: 12.5px; }
    button {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px 13px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      transition: 0.15s ease;
      white-space: nowrap;
    }
    button:hover { border-color: var(--accent); background: #1e2940; }
    button.primary {
      background: linear-gradient(135deg, #3b82f6, #06b6d4);
      border: none; color: #04101d;
    }
    button.primary:hover { filter: brightness(1.08); }
    button.danger { border-color: rgba(248, 113, 113, 0.5); color: var(--danger); }
    button.ok { border-color: rgba(52, 211, 153, 0.5); color: var(--ok); }
    button:disabled { opacity: 0.5; cursor: not-allowed; }
    main {
      max-width: 1360px;
      margin: 0 auto;
      padding: 18px 22px 32px;
      display: grid;
      grid-template-columns: 380px 1fr;
      gap: 18px;
    }
    @media (max-width: 980px) { main { grid-template-columns: 1fr; } }
    .stack { display: flex; flex-direction: column; gap: 16px; }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 15px;
    }
    .card-header {
      display: flex; align-items: center; justify-content: space-between;
      gap: 8px; margin-bottom: 12px;
    }
    .card-title { font-size: 13px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.6px; color: var(--muted); margin: 0; }
    .pill {
      display: inline-flex; align-items: center; gap: 6px;
      font-size: 11.5px; font-weight: 600; padding: 3px 9px; border-radius: 999px;
      background: var(--panel-2); border: 1px solid var(--border); color: var(--muted);
    }
    .pill.ok { color: var(--ok); border-color: rgba(52, 211, 153, 0.4); background: rgba(52, 211, 153, 0.08); }
    .pill.warn { color: var(--warn); border-color: rgba(251, 191, 36, 0.4); background: rgba(251, 191, 36, 0.08); }
    .pill.danger { color: var(--danger); border-color: rgba(248, 113, 113, 0.45); background: rgba(248, 113, 113, 0.1); }
    .chain {
      display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 10px;
    }
    .chain-node {
      padding: 5px 10px; border-radius: 8px; font-size: 12.5px; font-weight: 600;
      background: var(--panel-2); border: 1px solid var(--border); color: var(--muted);
    }
    .chain-node.active {
      color: #061322; background: var(--accent-2); border-color: var(--accent-2);
    }
    .arrow { color: var(--muted); font-size: 12px; }
    .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    .field { display: flex; flex-direction: column; gap: 5px; margin-bottom: 10px; }
    .field label { font-size: 12px; color: var(--muted); }
    .transcript-list { display: flex; flex-direction: column; gap: 8px; max-height: 280px; overflow-y: auto; }
    .transcript-item {
      padding: 10px; border-radius: 9px; border: 1px solid var(--border);
      background: var(--panel-2); cursor: pointer; transition: 0.12s;
    }
    .transcript-item:hover, .transcript-item.selected { border-color: var(--accent); background: #1d283d; }
    .transcript-meta { display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 12px; margin-bottom: 4px; }
    .transcript-path { font-family: var(--mono); font-size: 11px; color: var(--muted); word-break: break-all; }
    textarea.code {
      width: 100%; font-family: var(--mono); font-size: 12.5px; line-height: 1.5;
      resize: vertical;
    }
    .banner {
      display: none;
      max-width: 1360px; margin: 14px auto 0; padding: 11px 16px;
      border-radius: 10px; font-size: 13px; font-weight: 600;
      border: 1px solid rgba(52, 211, 153, 0.45);
      background: rgba(52, 211, 153, 0.1); color: var(--ok);
    }
    .banner.danger { border-color: rgba(248, 113, 113, 0.5); background: rgba(248, 113, 113, 0.12); color: var(--danger); }
    .banner.show { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
    .history-list { display: flex; flex-direction: column; gap: 8px; max-height: 220px; overflow-y: auto; }
    .history-item {
      font-size: 12px; padding: 8px 10px; border-radius: 8px;
      background: var(--panel-2); border: 1px solid var(--border);
    }
    .muted { color: var(--muted); font-size: 12px; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <div class="logo">H</div>
      <div>
        <h1>modelhub</h1>
        <span>Cross-Model Handoff &amp; Rolling Checkpoint Hub</span>
      </div>
    </div>
    <div class="project-bar">
      <input id="projectInput" type="text" placeholder="Project directory path..." />
      <button onclick="loadState()">Load</button>
      <button class="ok" onclick="initProject()">Init .hub</button>
    </div>
  </header>

  <div id="banner" class="banner">
    <span id="bannerText"></span>
    <button onclick="hideBanner()">Dismiss</button>
  </div>

  <main>
    <div class="stack">
      <section class="card">
        <div class="card-header">
          <h2 class="card-title">Model Chain &amp; Status</h2>
          <span id="hubBadge" class="pill">Checking...</span>
        </div>
        <div id="chainBox" class="chain"></div>
        <div class="muted" id="statusMeta"></div>
        <div class="field" style="margin-top:12px;">
          <label for="chainInput">Model Fallback Chain (comma-separated)</label>
          <div class="row">
            <input id="chainInput" style="flex:1" placeholder="claude-code, antigravity-gemini, codex" />
            <button onclick="initProject()">Save Chain</button>
          </div>
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <h2 class="card-title">Capture &amp; Live Watch</h2>
          <span id="watchBadge" class="pill">Watcher Off</span>
        </div>
        <div class="field">
          <label for="targetModel">Target Next Model (optional override)</label>
          <input id="targetModel" type="text" placeholder="Auto-pick next in chain" />
        </div>
        <div class="row" style="margin-bottom:10px;">
          <div class="field" style="flex:1; margin-bottom:0;">
            <label for="summarizeWith">Tail Summarizer</label>
            <select id="summarizeWith">
              <option value="none">Deterministic (Offline / $0)</option>
              <option value="auto">Auto Fallback LLM API</option>
              <option value="gemini">Gemini API</option>
              <option value="openai">OpenAI API</option>
              <option value="anthropic">Anthropic API</option>
            </select>
          </div>
          <div class="field" style="width:95px; margin-bottom:0;">
            <label for="pollInterval">Poll (sec)</label>
            <input id="pollInterval" type="number" min="1" max="120" value="4" />
          </div>
        </div>
        <div class="row">
          <button class="primary" onclick="captureNow(false)">Capture Handoff</button>
          <button onclick="captureNow(true)">Full Re-Capture</button>
          <button id="watchBtn" class="ok" onclick="toggleWatch()">Start Watch</button>
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <h2 class="card-title">Sessions / Transcripts</h2>
          <button onclick="loadState()">Refresh</button>
        </div>
        <div class="field">
          <label for="manualTranscript">Selected Transcript JSONL (auto or paste path)</label>
          <input id="manualTranscript" class="code" type="text" placeholder="Auto-discovered or paste .jsonl path" />
        </div>
        <div id="transcriptList" class="transcript-list"></div>
      </section>

      <section class="card">
        <div class="card-header">
          <h2 class="card-title">Handoff History</h2>
          <span id="historyCount" class="pill">0</span>
        </div>
        <div id="historyList" class="history-list"></div>
      </section>
    </div>

    <div class="stack">
      <section class="card">
        <div class="card-header">
          <h2 class="card-title">1-Click Resume Prompt (.hub/NEXT_PROMPT.txt)</h2>
          <div class="row">
            <button class="primary" onclick="copyNextPrompt()">Copy Prompt</button>
          </div>
        </div>
        <textarea id="nextPrompt" class="code" rows="8" readonly placeholder="Run Capture Handoff to generate a ready-to-paste resume prompt..."></textarea>
      </section>

      <section class="card" style="flex:1;">
        <div class="card-header">
          <h2 class="card-title">Shared Memory (.hub/HANDOFF.md)</h2>
          <div class="row">
            <button onclick="saveHandoffMd()">Save Edits</button>
          </div>
        </div>
        <textarea id="handoffMd" class="code" rows="24" placeholder=".hub/HANDOFF.md content..."></textarea>
      </section>
    </div>
  </main>

  <script>
    let currentState = null;
    let lastHistoryCount = 0;

    function showBanner(text, isDanger = false) {
      const b = document.getElementById('banner');
      document.getElementById('bannerText').textContent = text;
      b.className = 'banner show' + (isDanger ? ' danger' : '');
    }
    function hideBanner() {
      document.getElementById('banner').className = 'banner';
    }

    async function api(path, method = 'GET', body = null) {
      const opts = { method, headers: {} };
      if (body !== null) {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(body);
      }
      const res = await fetch(path, opts);
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
      return data;
    }

    async function loadState(preserveEdits = false) {
      const proj = document.getElementById('projectInput').value.trim();
      const qs = proj ? '?project=' + encodeURIComponent(proj) : '';
      try {
        const data = await api('/api/state' + qs);
        currentState = data;
        document.getElementById('projectInput').value = data.project_dir;

        const hubBadge = document.getElementById('hubBadge');
        hubBadge.textContent = data.hub_initialized ? '.hub Ready' : 'Not Initialized';
        hubBadge.className = 'pill ' + (data.hub_initialized ? 'ok' : 'warn');

        const st = data.state || {};
        const chain = st.model_chain || ['claude-code', 'antigravity-gemini', 'codex'];
        if (!preserveEdits) {
          document.getElementById('chainInput').value = chain.join(', ');
        }

        const chainBox = document.getElementById('chainBox');
        chainBox.innerHTML = '';
        chain.forEach((m, idx) => {
          const node = document.createElement('span');
          const active = (st.active_model || st.active_provider || '') === m;
          node.className = 'chain-node' + (active ? ' active' : '');
          node.textContent = m;
          chainBox.appendChild(node);
          if (idx < chain.length - 1) {
            const arr = document.createElement('span');
            arr.className = 'arrow';
            arr.textContent = '→';
            chainBox.appendChild(arr);
          }
        });

        document.getElementById('statusMeta').textContent =
          `Project: ${st.project_name || '-'} | Active: ${st.active_model || st.active_provider || '-'} | Updated: ${st.last_updated || 'never'}`;

        // Watcher badge
        const w = data.watcher || {};
        const wBadge = document.getElementById('watchBadge');
        const wBtn = document.getElementById('watchBtn');
        if (w.running) {
          wBadge.textContent = 'Watching...';
          wBadge.className = 'pill ok';
          wBtn.textContent = 'Stop Watch';
          wBtn.className = 'danger';
        } else {
          wBadge.textContent = w.last_trigger ? 'Limit Captured!' : 'Watcher Off';
          wBadge.className = 'pill' + (w.last_trigger ? ' warn' : '');
          wBtn.textContent = 'Start Watch';
          wBtn.className = 'ok';
        }
        if (w.last_error) {
          showBanner('Watcher error: ' + w.last_error, true);
        }

        // Transcripts
        const tList = document.getElementById('transcriptList');
        const selectedPath = document.getElementById('manualTranscript').value.trim();
        tList.innerHTML = '';
        if (!data.discovered || data.discovered.length === 0) {
          tList.innerHTML = '<div class="muted">No transcripts auto-discovered for this path yet. You can paste any .jsonl path above.</div>';
        } else {
          if (!selectedPath) {
            document.getElementById('manualTranscript').value = data.discovered[0].path;
          }
          data.discovered.forEach((item) => {
            const div = document.createElement('div');
            const isSel = document.getElementById('manualTranscript').value.trim() === item.path;
            div.className = 'transcript-item' + (isSel ? ' selected' : '');
            div.onclick = () => {
              document.getElementById('manualTranscript').value = item.path;
              loadState(true);
            };
            const limitPill = item.hit_limit
              ? '<span class="pill danger">LIMIT HIT</span>'
              : '<span class="pill">' + (item.model || item.provider) + '</span>';
            div.innerHTML =
              `<div class="transcript-meta"><strong>[${item.provider}] ${item.title || 'Session'}</strong>${limitPill}</div>` +
              `<div class="transcript-path">${item.path}</div>`;
            tList.appendChild(div);
          });
        }

        // History
        const hist = (st.handoff_history || []).slice().reverse();
        document.getElementById('historyCount').textContent = String(hist.length);
        if (lastHistoryCount > 0 && hist.length > lastHistoryCount && hist[0].hit_limit) {
          showBanner(`Quota limit detected on ${hist[0].from_model}! Switched -> ${hist[0].to_model} & updated HANDOFF.md.`, true);
        }
        lastHistoryCount = hist.length;
        const hList = document.getElementById('historyList');
        hList.innerHTML = hist.length === 0
          ? '<div class="muted">No handoffs recorded yet.</div>'
          : hist.map(h =>
              `<div class="history-item"><strong>${h.from_model} → ${h.to_model}</strong><br><span class="muted">${h.reason} · ${h.at}</span></div>`
            ).join('');

        if (!preserveEdits || document.activeElement !== document.getElementById('handoffMd')) {
          document.getElementById('handoffMd').value = data.handoff_md || '';
        }
        document.getElementById('nextPrompt').value = data.next_prompt || '';
      } catch (err) {
        showBanner(err.message, true);
      }
    }

    async function initProject() {
      const project_dir = document.getElementById('projectInput').value.trim() || '.';
      const chainRaw = document.getElementById('chainInput').value.trim();
      const model_chain = chainRaw ? chainRaw.split(',').map(s => s.trim()).filter(Boolean) : null;
      try {
        await api('/api/init', 'POST', { project_dir, model_chain });
        showBanner('Initialized .hub/ and updated CLAUDE.md, AGENTS.md, and .agent/rules/modelhub.md.');
        await loadState();
      } catch (err) {
        showBanner(err.message, true);
      }
    }

    async function captureNow(full) {
      const project_dir = document.getElementById('projectInput').value.trim() || '.';
      const transcript_path = document.getElementById('manualTranscript').value.trim() || null;
      const target_model = document.getElementById('targetModel').value.trim() || null;
      const summarize_with = document.getElementById('summarizeWith').value;
      try {
        const res = await api('/api/capture', 'POST', {
          project_dir, transcript_path, target_model, full, copy: true, summarize_with
        });
        showBanner(`Captured ${res.from_model} → ${res.to_model}` + (res.copied ? ' (prompt copied to clipboard)' : ''));
        await loadState();
      } catch (err) {
        showBanner(err.message, true);
      }
    }

    async function saveHandoffMd() {
      const project_dir = document.getElementById('projectInput').value.trim() || '.';
      const content = document.getElementById('handoffMd').value;
      try {
        await api('/api/handoff', 'POST', { project_dir, content });
        showBanner('Saved .hub/HANDOFF.md');
      } catch (err) {
        showBanner(err.message, true);
      }
    }

    async function copyNextPrompt() {
      const text = document.getElementById('nextPrompt').value;
      if (!text) return;
      let ok = false;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        try { await navigator.clipboard.writeText(text); ok = true; } catch (_) {}
      }
      if (!ok) {
        const res = await api('/api/copy', 'POST', { text });
        ok = !!res.copied;
      }
      showBanner(ok ? 'Resume prompt copied to clipboard!' : 'Select and copy the prompt manually.', !ok);
    }

    async function toggleWatch() {
      const running = currentState && currentState.watcher && currentState.watcher.running;
      try {
        if (running) {
          await api('/api/watch/stop', 'POST', {});
          showBanner('Stopped live watcher.');
        } else {
          const project_dir = document.getElementById('projectInput').value.trim() || '.';
          const transcript_path = document.getElementById('manualTranscript').value.trim() || null;
          const target_model = document.getElementById('targetModel').value.trim() || null;
          const summarize_with = document.getElementById('summarizeWith').value;
          const interval = parseFloat(document.getElementById('pollInterval').value || '4');
          await api('/api/watch/start', 'POST', {
            project_dir, transcript_path, target_model, summarize_with, interval
          });
          showBanner('Live watcher started — will auto-capture when a quota/rate limit occurs.');
        }
        await loadState(true);
      } catch (err) {
        showBanner(err.message, true);
      }
    }

    loadState();
    setInterval(() => loadState(true), 4000);
  </script>
</body>
</html>
"""

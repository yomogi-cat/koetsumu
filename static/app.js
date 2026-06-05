// フロント制御（設計書 §3 / §9 / §10 / §13）。
// 画面遷移: 開始フォーム → 面接（質問→録音→回答→評価→深掘り→FB）→ サマリ。
// 音声は /ws/asr 経由で AmiVoice に中継し、ライブ字幕を表示する。マイクが使えない/
// 認識が失敗した場合は回答テキストの手入力にフォールバックできる。
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);

  // --- アプリ状態 ---
  const state = {
    session: null, // { id, max_turns }
    turnIdx: 0,
  };
  // 録音リソース
  const rec = { ws: null, ctx: null, node: null, stream: null, active: false };

  // --- 小さなユーティリティ ---
  function showScreen(name) {
    for (const id of ["start", "interview", "summary"]) {
      $(`#screen-${id}`).hidden = id !== name;
    }
  }

  function showError(message) {
    const banner = $("#error-banner");
    banner.textContent = message;
    banner.hidden = false;
  }

  function clearError() {
    $("#error-banner").hidden = true;
  }

  // --- ローディング表示（AI 処理中は操作不可にする） ---
  // 二重送信・操作の競合を防ぐため、AI レスポンス待ちの間はオーバーレイを出し、
  // 主要ボタンを無効化する。busy 中は録音開始もできない。
  function setBusy(busy, message) {
    const overlay = $("#loading-overlay");
    if (message) $("#loading-text").textContent = message;
    overlay.hidden = !busy;
    for (const sel of ["#btn-submit", "#btn-record", "#btn-stop"]) {
      const el = $(sel);
      if (el) el.disabled = busy;
    }
  }

  async function postJSON(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      throw new Error(`${res.status} ${await res.text()}`);
    }
    return res.json();
  }

  // --- セッション開始 ---
  async function startSession(profile, maxTurns) {
    clearError();
    setBusy(true, "面接の準備をしています…");
    try {
      const url = maxTurns ? `/api/sessions?max_turns=${encodeURIComponent(maxTurns)}` : "/api/sessions";
      const created = await postJSON(url, profile);
      state.session = { id: created.session_id, max_turns: created.max_turns };
      state.turnIdx = created.turn.turn_idx;
      showScreen("interview");
      renderQuestion(created.turn, false);
    } catch (e) {
      showError("セッションを開始できませんでした: " + e.message);
    } finally {
      setBusy(false);
    }
  }

  // --- 質問の描画 ---
  function renderQuestion(turn, isFollowup) {
    $("#turn-counter").textContent = `ターン ${turn.turn_idx + 1} / ${state.session.max_turns}`;
    $("#theme-label").textContent = turn.theme.label || "";
    $("#question-text").textContent = (isFollowup ? "（深掘り）" : "") + turn.question.text;
    const dims = turn.question.evaluation_dimensions || [];
    $("#dimensions").textContent = dims.length ? "評価観点: " + dims.join(" / ") : "";
    resetAnswerUI();
  }

  function showFollowup(question) {
    $("#question-text").textContent = "（深掘り）" + question;
    $("#dimensions").textContent = "";
    $("#caption-live").textContent = "";
    $("#transcript").value = "";
    $("#feedback").hidden = true;
    setRecording(false);
    $("#btn-submit").disabled = false;
  }

  function resetAnswerUI() {
    $("#caption-live").textContent = "";
    $("#transcript").value = "";
    $("#evaluation").hidden = true;
    $("#feedback").hidden = true;
    setRecording(false);
    $("#btn-submit").disabled = false;
  }

  // --- 録音（/ws/asr + AudioWorklet） ---
  function setRecording(active) {
    rec.active = active;
    $("#btn-record").disabled = active;
    $("#btn-stop").disabled = !active;
    $("#rec-status").textContent = active ? "● 録音中…" : "";
  }

  function wsUrl() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    return `${proto}://${location.host}/ws/asr`;
  }

  function startRecording() {
    clearError();
    const ws = new WebSocket(wsUrl());
    ws.binaryType = "arraybuffer";
    rec.ws = ws;

    ws.onopen = async () => {
      ws.send(JSON.stringify({ type: "start" }));
      try {
        await startMic(ws);
        setRecording(true);
      } catch (e) {
        showError("マイクを開始できませんでした。手入力で回答できます。（" + e.message + "）");
        teardownRecording();
      }
    };
    ws.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg.type === "interim") {
        $("#caption-live").textContent = msg.text;
      } else if (msg.type === "final") {
        appendFinal(msg.text);
        $("#caption-live").textContent = "";
      } else if (msg.type === "error") {
        showError("音声認識エラー: " + msg.message + "（手入力で回答できます）");
      }
    };
    ws.onerror = () => {
      showError("音声認識サーバに接続できませんでした。手入力で回答できます。");
    };
    ws.onclose = () => {
      stopMic();
      setRecording(false);
    };
  }

  function appendFinal(text) {
    if (!text) return;
    $("#transcript").value += text;
  }

  async function startMic(ws) {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
    rec.stream = stream;
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx();
    rec.ctx = ctx;
    await ctx.audioWorklet.addModule("/audio-worklet.js");
    const source = ctx.createMediaStreamSource(stream);
    const node = new AudioWorkletNode(ctx, "downsampler");
    rec.node = node;
    node.port.onmessage = (e) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(e.data);
      }
    };
    // 出力は鳴らさない（gain 0）が、グラフを destination まで繋いで process() を駆動する。
    const sink = ctx.createGain();
    sink.gain.value = 0;
    source.connect(node);
    node.connect(sink);
    sink.connect(ctx.destination);
  }

  function stopRecording() {
    if (rec.ws && rec.ws.readyState === WebSocket.OPEN) {
      rec.ws.send(JSON.stringify({ type: "stop" }));
    }
    stopMic();
    setRecording(false);
  }

  function stopMic() {
    if (rec.node) {
      rec.node.port.onmessage = null;
      try {
        rec.node.disconnect();
      } catch {
        /* noop */
      }
      rec.node = null;
    }
    if (rec.ctx) {
      try {
        rec.ctx.close();
      } catch {
        /* noop */
      }
      rec.ctx = null;
    }
    if (rec.stream) {
      rec.stream.getTracks().forEach((t) => t.stop());
      rec.stream = null;
    }
  }

  function teardownRecording() {
    stopMic();
    if (rec.ws && rec.ws.readyState === WebSocket.OPEN) {
      rec.ws.close();
    }
    setRecording(false);
  }

  // --- 回答提出 → 評価 → 深掘り or フィードバック ---
  async function submitAnswer() {
    const transcript = $("#transcript").value.trim();
    if (!transcript) {
      showError("回答テキストが空です。話すか、手入力してください。");
      return;
    }
    if (rec.active) {
      stopRecording();
    }
    clearError();
    setBusy(true, "回答を評価しています…");
    try {
      const ans = await postJSON(`/api/sessions/${state.session.id}/answer`, {
        turn_idx: state.turnIdx,
        transcript,
      });
      renderEvaluation(ans.evaluation);
      if (ans.next === "followup") {
        showFollowup(ans.followup_question);
        $("#evaluation").hidden = false; // 評価は残して深掘りへ
        setBusy(false);
      } else {
        // フィードバックはストリーミング。最初のトークンが来たらオーバーレイを外し、
        // 逐次表示を見せる。次の質問生成中は再びオーバーレイを出す。
        setBusy(true, "フィードバックを書いています…");
        const done = await streamFeedback(state.turnIdx, () => setBusy(false));
        if (done && done.has_next && done.next_turn) {
          state.turnIdx = done.next_turn.turn_idx;
          renderQuestion(done.next_turn, false);
        } else {
          // 最終ターン: フィードバック表示後、結果サマリの集計中も待機表示を出す。
          setBusy(true, "面接の結果をまとめています…");
          await loadSummary();
        }
        setBusy(false);
      }
    } catch (e) {
      showError("回答の処理に失敗しました: " + e.message);
      setBusy(false);
    }
  }

  function renderEvaluation(ev) {
    const box = $("#evaluation");
    const rows = (ev.axes || [])
      .map((a) => {
        const frame = a.frame === "thinking" ? "思考" : "表現";
        const mark = a.achieved ? "✅" : "⚠️";
        return `<li>${mark} <b>[${frame}]</b> ${escapeHtml(a.name)} — ${escapeHtml(a.comment)}</li>`;
      })
      .join("");
    const labels = (ev.weak_pattern_labels || []).map(escapeHtml).join("、");
    box.innerHTML =
      `<h3>評価</h3><ul class="axes">${rows}</ul>` +
      (labels ? `<p class="muted small">気をつけたい点: ${labels}</p>` : "");
    box.hidden = false;
  }

  // --- フィードバック（SSE） ---
  // onFirstToken: 最初の本文トークンが届いた時に1回だけ呼ぶ（ローディング解除用）。
  async function streamFeedback(turnIdx, onFirstToken) {
    const fb = $("#feedback");
    fb.hidden = false;
    fb.textContent = "";
    let acc = "";
    let firstSeen = false;
    let donePayload = null;
    let res;
    try {
      res = await fetch(`/api/sessions/${state.session.id}/feedback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ turn_idx: turnIdx }),
      });
    } catch (e) {
      showError("フィードバック取得に失敗しました: " + e.message);
      return null;
    }
    if (!res.ok || !res.body) {
      showError("フィードバック取得に失敗しました（" + res.status + "）");
      return null;
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sep;
      while ((sep = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        const isDone = frame.includes("event: done");
        const isErr = frame.includes("event: error");
        const dataLine = frame.split("\n").find((l) => l.startsWith("data: "));
        if (!dataLine) continue;
        let payload;
        try {
          payload = JSON.parse(dataLine.slice(6));
        } catch {
          continue;
        }
        if (isErr) {
          showError("フィードバック生成に失敗しました: " + (payload.message || ""));
          return null;
        } else if (isDone) {
          donePayload = payload;
        } else if (payload.text) {
          if (!firstSeen) {
            firstSeen = true;
            if (typeof onFirstToken === "function") onFirstToken();
          }
          acc += payload.text;
          fb.textContent = acc;
        }
      }
    }
    return donePayload;
  }

  // --- サマリ ---
  async function loadSummary() {
    try {
      const res = await fetch(`/api/sessions/${state.session.id}`);
      const detail = await res.json();
      const turns = (detail.session.turns || [])
        .map((t, i) => {
          return (
            `<div class="card"><h3>ターン ${i + 1}: ${escapeHtml(t.theme)}</h3>` +
            `<p class="q">Q. ${escapeHtml(t.question)}</p>` +
            `<p class="a">A. ${escapeHtml(t.transcript)}</p>` +
            `<div class="markdown">${escapeHtml(t.feedback)}</div></div>`
          );
        })
        .join("");
      $("#summary-body").innerHTML = turns || "<p>記録がありません。</p>";
      showScreen("summary");
    } catch (e) {
      showError("サマリの取得に失敗しました: " + e.message);
    }
  }

  function escapeHtml(s) {
    return String(s == null ? "" : s)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");
  }

  // --- 履歴閲覧（過去セッション一覧 → 閲覧） ---
  const STAGE_LABEL = { first: "一次", second: "二次", final: "最終" };

  async function loadHistory() {
    const list = $("#history-list");
    try {
      const res = await fetch("/api/sessions");
      const sessions = await res.json();
      if (!Array.isArray(sessions) || sessions.length === 0) {
        list.innerHTML = '<li class="muted small">まだ履歴はありません。</li>';
        return;
      }
      list.innerHTML = "";
      for (const s of sessions) {
        const stage = STAGE_LABEL[s.profile.interview_stage] || s.profile.interview_stage;
        const status = s.status === "completed" ? "完了" : "進行中";
        const when = (s.created_at || "").slice(0, 16).replace("T", " ");
        const li = document.createElement("li");
        li.className = "history-item";
        li.innerHTML =
          `<button class="link" type="button">${escapeHtml(s.profile.job_category)}` +
          ` / ${escapeHtml(stage)}面接 · ${s.turns.length}ターン · ${status}` +
          `<span class="muted small"> ${escapeHtml(when)}</span></button>`;
        li.querySelector("button").addEventListener("click", () => viewSession(s.id));
        list.appendChild(li);
      }
    } catch {
      list.innerHTML = '<li class="muted small">履歴を読み込めませんでした。</li>';
    }
  }

  function viewSession(id) {
    state.session = { id, max_turns: 0 };
    loadSummary();
  }

  // --- イベント配線 ---
  function wire() {
    $("#start-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const profile = {
        job_category: (fd.get("job_category") || "").trim(),
        target_job_category: (fd.get("target_job_category") || "").trim() || null,
        age_range: (fd.get("age_range") || "").trim() || null,
        interview_stage: fd.get("interview_stage"),
      };
      const maxTurns = parseInt(fd.get("max_turns"), 10) || null;
      startSession(profile, maxTurns);
    });
    $("#btn-record").addEventListener("click", startRecording);
    $("#btn-stop").addEventListener("click", stopRecording);
    $("#btn-submit").addEventListener("click", submitAnswer);
    $("#btn-restart").addEventListener("click", () => {
      state.session = null;
      state.turnIdx = 0;
      showScreen("start");
      loadHistory();
    });
    loadHistory();
  }

  document.addEventListener("DOMContentLoaded", wire);
})();

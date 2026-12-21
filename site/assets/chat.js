// ShackGPT chat page. The conversation lives only in this browser tab.
(() => {
  const MAX_CHARS = 1000;
  const messagesEl = document.getElementById("messages");
  const form = document.getElementById("chat-form");
  const input = document.getElementById("input");
  const sendBtn = document.getElementById("send");
  const newChatBtn = document.getElementById("new-chat");
  const counter = document.getElementById("counter");
  const statusEl = document.getElementById("status");
  const metaEl = document.getElementById("meta");
  const defaultMeta = metaEl.textContent;

  let history = [];          // [{role: "user" | "assistant", content: "..."}]
  let controller = null;     // AbortController for the reply being streamed

  function addMessage(kind, text) {
    const div = document.createElement("div");
    div.className = "msg msg-" + kind;
    div.textContent = text;
    messagesEl.appendChild(div);
    div.scrollIntoView({ block: "end" });
    return div;
  }

  function setStatus(state, label) {
    statusEl.className = "status status-" + state;
    statusEl.textContent = label;
  }

  async function refreshStatus() {
    try {
      const res = await fetch("/api/status", { cache: "no-store" });
      if (!res.ok) throw new Error();
      const s = await res.json();
      if (s.status === "online") setStatus("online", "Online");
      else if (s.status === "busy") setStatus("busy", "Busy, " + s.in_line + " in line");
      else setStatus("napping", "Napping");
    } catch {
      setStatus("napping", "Napping");
    }
  }

  function setStreaming(on) {
    sendBtn.textContent = on ? "Stop" : "Send";
    sendBtn.classList.toggle("stop", on);
    input.disabled = on;
    newChatBtn.disabled = on;
  }

  async function send(text) {
    history.push({ role: "user", content: text });
    addMessage("user", text);
    const botDiv = addMessage("bot thinking", "");
    controller = new AbortController();
    setStreaming(true);
    let reply = "";

    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: history }),
        signal: controller.signal,
      });

      if (!res.ok) {
        let msg = "ShackGPT is napping right now. Try again later.";
        try { msg = (await res.json()).message || msg; } catch {}
        botDiv.remove();
        history.pop();
        addMessage("note", msg);
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop();
        for (const line of lines) {
          if (!line.trim()) continue;
          const event = JSON.parse(line);
          if (event.type === "queued") {
            botDiv.textContent = "Waiting in line (" + event.position + " ahead of you)";
          } else if (event.type === "thinking") {
            botDiv.textContent = "Thinking";
          } else if (event.type === "token") {
            if (!reply) { botDiv.classList.remove("thinking"); botDiv.textContent = ""; }
            reply += event.text;
            botDiv.textContent = reply;
            botDiv.scrollIntoView({ block: "end" });
          } else if (event.type === "done") {
            metaEl.textContent = event.model + " \u00b7 " + event.tps + " tokens/s \u00b7 Chats aren't saved.";
          } else if (event.type === "error") {
            addMessage("note", event.message);
          }
        }
      }
    } catch (err) {
      if (err.name !== "AbortError") addMessage("note", "Lost connection to the shack. Try again.");
    } finally {
      botDiv.classList.remove("thinking");
      if (reply) {
        history.push({ role: "assistant", content: reply });
      } else {
        botDiv.remove();
        if (history.length && history[history.length - 1].role === "user") history.pop();
      }
      controller = null;
      setStreaming(false);
      input.focus();
      refreshStatus();
    }
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (controller) { controller.abort(); return; }   // Stop button
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    counter.textContent = "0 / " + MAX_CHARS;
    send(text.slice(0, MAX_CHARS));
  });

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      form.requestSubmit();
    }
  });

  input.addEventListener("input", () => {
    counter.textContent = input.value.length + " / " + MAX_CHARS;
  });

  newChatBtn.addEventListener("click", () => {
    history = [];
    messagesEl.replaceChildren();
    addMessage("bot", "Fresh start. What's up?");
    metaEl.textContent = defaultMeta;
    input.focus();
  });

  refreshStatus();
  setInterval(refreshStatus, 30000);
})();

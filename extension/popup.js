chrome.storage.local.get("jq_stats").then(({ jq_stats: s }) => {
  const status = document.getElementById("status");
  if (!s) {
    status.textContent = "no data yet";
    return;
  }
  status.textContent = s.ok ? "connected" : "unreachable";
  status.className = s.ok ? "ok" : "bad";
  document.getElementById("last").textContent = (s.lastAttempt || "—").replace("T", " ").slice(5, 16);
  document.getElementById("pending").textContent = s.pending || 0;
});

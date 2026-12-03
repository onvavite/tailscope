"use strict";

/* TailScope frontend: talks only to the local TailScope server (/api/*),
   which proxies CoinGecko with caching and a soft rate limit. */

const $ = (id) => document.getElementById(id);

function fmtUsd(value) {
  if (value === null || value === undefined) return "—";
  if (Math.abs(value) >= 1_000_000) return "$" + (value / 1_000_000).toFixed(2) + "M";
  if (Math.abs(value) >= 1_000) return "$" + (value / 1_000).toFixed(1) + "k";
  return "$" + Number(value).toFixed(2);
}

function fmtPrice(value) {
  if (value === null || value === undefined) return "—";
  if (value === 0) return "$0";
  if (Math.abs(value) < 0.0001) return "$" + value.toExponential(2);
  return "$" + Number(value).toFixed(4);
}

function poolAge(createdAt) {
  if (!createdAt) return "unknown";
  const ms = Date.now() - Date.parse(createdAt);
  if (Number.isNaN(ms) || ms < 0) return "unknown";
  const hours = ms / 3_600_000;
  if (hours < 24) return hours.toFixed(1) + "h";
  return (hours / 24).toFixed(1) + "d";
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function verdictHtml(report) {
  const snap = report.snapshot;
  const rules = report.triggered.map((r) =>
    `<li><strong>${escapeHtml(r.rule_id)}</strong> (+${r.points}): ${escapeHtml(r.explanation)}</li>`
  ).join("");
  return `
    <h3>${escapeHtml(snap.symbol)} — ${escapeHtml(snap.name)}</h3>
    <p>Score <span class="score">${report.score}</span> / 100
       <span class="badge ${report.decision}">${report.decision}</span></p>
    <p class="muted">${escapeHtml(report.unverified_summary)}</p>
    ${rules ? `<ul>${rules}</ul>` : "<p>No rule fired: every verified check looks healthy.</p>"}
    <p class="muted">Evaluated ${escapeHtml(report.evaluated_at)} · Source: ${escapeHtml(snap.source)}</p>`;
}

function renderRows(results) {
  const body = $("results-body");
  if (!results.length) {
    body.innerHTML = `<tr><td colspan="8" class="muted">Scan returned no pools.</td></tr>`;
    return;
  }
  body.innerHTML = results.map((r) => {
    const s = r.snapshot;
    return `<tr>
      <td><strong>${escapeHtml(s.symbol)}</strong><br><span class="muted">${escapeHtml(s.dex || "")}</span></td>
      <td class="num">${fmtPrice(s.price_usd)}</td>
      <td class="num">${fmtUsd(s.liquidity_usd)}</td>
      <td class="num">${fmtUsd(s.volume_24h_usd)}</td>
      <td>${poolAge(s.pool_created_at)}</td>
      <td class="num score">${r.score}</td>
      <td><span class="badge ${r.decision}">${r.decision}</span></td>
      <td><details><summary>Why?</summary><div>${verdictHtml(r)}</div></details></td>
    </tr>`;
  }).join("");
}

function renderLog(entries) {
  const log = $("log");
  if (!entries.length) {
    log.innerHTML = `<p class="muted">Empty — run a scan or a pre-swap check.</p>`;
    return;
  }
  log.innerHTML = entries.slice(-20).reverse().map((e) => {
    const rules = e.rules.map((r) =>
      `<li><strong>${escapeHtml(r.rule_id)}</strong> (+${r.points}): ${escapeHtml(r.explanation)}</li>`
    ).join("");
    return `<div class="entry">
      <div class="head"><strong>${escapeHtml(e.symbol)}</strong>
        <span class="badge ${e.decision}">${e.decision}</span>
        <span class="score">${e.score}/100</span>
        <span class="muted">${escapeHtml(e.evaluated_at)}</span></div>
      ${rules ? `<ul>${rules}</ul>` : "<p>No rule fired.</p>"}
      <p class="unverified">${escapeHtml(e.unverified_summary)}</p>
    </div>`;
  }).join("");
}

async function refreshLog() {
  try {
    const res = await fetch("/api/decision-log");
    if (res.ok) renderLog((await res.json()).entries || []);
  } catch (e) { /* log is best-effort */ }
}

async function runScan() {
  const btn = $("scan-btn");
  const status = $("scan-status");
  btn.disabled = true;
  status.textContent = "Scanning CoinGecko trending + new Solana pools…";
  try {
    const res = await fetch("/api/scan");
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "scan failed");
    renderRows(data.results || []);
    status.textContent = `${(data.results || []).length} pools scored · ${new Date().toLocaleTimeString()}`;
    await refreshLog();
  } catch (e) {
    status.textContent = "Scan failed: " + e.message;
  } finally {
    btn.disabled = false;
  }
}

$("scan-btn").addEventListener("click", runScan);

$("export-btn").addEventListener("click", () => {
  window.location.href = "/api/decision-log.csv";
});

$("check-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const address = $("token-address").value.trim();
  const box = $("check-result");
  if (!address) return;
  box.hidden = false;
  box.innerHTML = `<p class="muted">Checking ${escapeHtml(address)}…</p>`;
  try {
    const res = await fetch("/api/token/" + encodeURIComponent(address));
    const data = await res.json();
    if (!res.ok) {
      box.innerHTML = `<p><strong>Not found.</strong> ${escapeHtml(data.error || "")}</p>
        <p class="muted">On the free public plan TailScope only sees tokens in the
        trending / new pool lists. With an Analyst key (COINGECKO_API_KEY) any
        Solana mint can be checked directly.</p>`;
      return;
    }
    box.innerHTML = verdictHtml(data);
    await refreshLog();
  } catch (e) {
    box.innerHTML = `<p><strong>Check failed:</strong> ${escapeHtml(e.message)}</p>`;
  }
});

refreshLog();

// Deep link: /?scan=1 runs a scan immediately (handy for demos and judges).
if (new URLSearchParams(window.location.search).get("scan") === "1") {
  runScan();
}

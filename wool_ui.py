"""Dual-mode interactive dark-theme workbench UI for Wool Radar v2.

- Live mode (static_mode=False): talks to /api/items, /api/items/<id>/mark, /api/refresh.
- Static mode (static_mode=True): loads ./data.json and stores triage state & block words in localStorage.
- Strict XSS safety: every dynamic feed field is rendered with DOM textContent, and URLs are checked for http(s)://.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>全品类羊毛收集站 · Wool Radar</title>
  <style>
    :root {
      --bg: #080d1a;
      --bg-grad: #111d3a;
      --panel: #10182b;
      --panel-2: #152038;
      --panel-3: #1b2845;
      --border: #243354;
      --text: #e7eef9;
      --muted: #90a3c5;
      --accent: #60a5fa;
      --accent-soft: rgba(96, 165, 250, 0.14);
      --freebie: #34d399;
      --freebie-soft: rgba(52, 211, 153, 0.14);
      --deal: #fbbf24;
      --deal-soft: rgba(251, 191, 36, 0.14);
      --trial: #c084fc;
      --trial-soft: rgba(192, 132, 252, 0.14);
      --release: #38bdf8;
      --release-soft: rgba(56, 189, 248, 0.14);
      --info: #94a3b8;
      --info-soft: rgba(148, 163, 184, 0.14);
      --err: #f87171;
      --err-soft: rgba(248, 113, 113, 0.13);
      --star: #facc15;
      --watch: #2dd4bf;
      --watch-soft: rgba(45, 212, 191, 0.14);
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif;
      background: radial-gradient(1200px 520px at 8% -8%, var(--bg-grad) 0%, var(--bg) 58%);
      color: var(--text);
      line-height: 1.5;
      min-height: 100vh;
    }
    .wrap {
      max-width: 1240px;
      margin: 0 auto;
      padding: 20px 16px 56px;
    }
    .topbar {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      margin-bottom: 16px;
      padding-bottom: 14px;
      border-bottom: 1px solid var(--border);
    }
    .brand h1 {
      margin: 0;
      font-size: clamp(1.25rem, 2.5vw, 1.7rem);
      letter-spacing: -0.01em;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .brand-sub {
      margin: 4px 0 0;
      font-size: 0.85rem;
      color: var(--muted);
    }
    .top-actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }
    .btn {
      appearance: none;
      border: 1px solid var(--border);
      background: var(--panel-2);
      color: var(--text);
      border-radius: 10px;
      padding: 7px 12px;
      font-size: 0.84rem;
      font-weight: 600;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      text-decoration: none;
      transition: background 0.15s, border-color 0.15s, transform 0.08s;
      white-space: nowrap;
    }
    .btn:hover { background: var(--panel-3); border-color: #364b78; }
    .btn:active { transform: translateY(1px); }
    .btn:disabled { opacity: 0.55; cursor: not-allowed; }
    .btn-primary {
      background: rgba(96, 165, 250, 0.18);
      border-color: rgba(96, 165, 250, 0.48);
      color: #dbeafe;
    }
    .btn-primary:hover { background: rgba(96, 165, 250, 0.28); }
    .mode-pill {
      font-size: 0.75rem;
      font-weight: 600;
      padding: 3px 9px;
      border-radius: 999px;
      background: var(--freebie-soft);
      color: var(--freebie);
      border: 1px solid rgba(52, 211, 153, 0.35);
    }
    .mode-pill.static {
      background: var(--accent-soft);
      color: var(--accent);
      border-color: rgba(96, 165, 250, 0.35);
    }
    .stats {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 10px;
      margin-bottom: 14px;
    }
    .stat {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 11px 14px;
    }
    .stat.is-clickable {
      cursor: pointer;
      transition: border-color 0.15s, background 0.15s;
    }
    .stat.is-clickable:hover { border-color: rgba(96, 165, 250, 0.55); background: var(--panel-2); }
    .stat.is-clickable.is-active { border-color: var(--accent); background: var(--accent-soft); }
    .stat-label { font-size: 0.76rem; color: var(--muted); }
    .stat-value {
      font-size: 1.3rem;
      font-weight: 700;
      font-variant-numeric: tabular-nums;
      margin-top: 2px;
    }
    .stat-value.time { font-size: 0.96rem; padding-top: 4px; }
    .stat-value.ok { color: var(--freebie); }
    .stat-value.new { color: var(--accent); }
    .stat-value.star { color: var(--star); }
    .xbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 10px 12px;
      margin-bottom: 14px;
    }
    .xbar-label {
      font-size: 0.8rem;
      font-weight: 700;
      color: #cbd5e1;
      margin-right: 4px;
      white-space: nowrap;
    }
    .xchip {
      font-size: 0.78rem;
      color: #dbeafe;
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 4px 10px;
      text-decoration: none;
      white-space: nowrap;
    }
    .xchip:hover { border-color: var(--accent); background: var(--accent-soft); }
    .controls {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 12px;
      margin-bottom: 16px;
      display: grid;
      gap: 10px;
    }
    .row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 7px;
    }
    .row-search {
      display: grid;
      grid-template-columns: 1fr 220px auto;
      gap: 8px;
    }
    .row-watch {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }
    .row-watch input[type="text"] {
      flex: 1 1 280px;
      min-width: 220px;
    }
    .watch-presets {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
    }
    .watch-label {
      font-size: 0.76rem;
      color: var(--muted);
      white-space: nowrap;
    }
    .preset-chip {
      appearance: none;
      border: 1px dashed rgba(45, 212, 191, 0.45);
      background: var(--watch-soft);
      color: #ccfbf1;
      border-radius: 999px;
      padding: 4px 10px;
      font-size: 0.75rem;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
    }
    .preset-chip:hover { border-style: solid; border-color: var(--watch); }
    .chip.quick-on {
      background: var(--watch-soft);
      border-color: rgba(45, 212, 191, 0.55);
      color: #ccfbf1;
    }
    @media (max-width: 720px) {
      .row-search { grid-template-columns: 1fr; }
    }
    input[type="search"], input[type="text"] {
      width: 100%;
      background: var(--bg);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 10px;
      padding: 8px 12px;
      font-size: 0.88rem;
      outline: none;
    }
    input:focus { border-color: var(--accent); }
    .tab, .chip {
      appearance: none;
      border: 1px solid var(--border);
      background: var(--panel-2);
      color: var(--muted);
      border-radius: 999px;
      padding: 5px 11px;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      display: inline-flex;
      align-items: center;
      gap: 5px;
    }
    .tab:hover, .chip:hover { color: var(--text); border-color: #364b78; }
    .tab.active, .chip.active {
      background: var(--accent-soft);
      border-color: rgba(96, 165, 250, 0.55);
      color: #eff6ff;
    }
    .count {
      font-size: 0.72rem;
      opacity: 0.82;
      font-variant-numeric: tabular-nums;
    }
    .seg {
      display: inline-flex;
      border: 1px solid var(--border);
      border-radius: 10px;
      overflow: hidden;
      background: var(--panel-2);
    }
    .seg button {
      border: 0;
      background: transparent;
      color: var(--muted);
      padding: 6px 11px;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
    }
    .seg button.active { background: var(--accent-soft); color: #eff6ff; }
    .health-panel {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px;
      margin-bottom: 16px;
      display: none;
    }
    .health-panel.open { display: block; }
    .health-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
      gap: 8px;
      margin-top: 8px;
    }
    .h-item {
      padding: 8px 10px;
      border-radius: 9px;
      background: var(--panel-2);
      border: 1px solid var(--border);
      font-size: 0.78rem;
    }
    .h-item.err { border-color: rgba(248, 113, 113, 0.45); background: var(--err-soft); }
    .h-name { font-weight: 700; display: flex; justify-content: space-between; gap: 6px; }
    .h-ok { color: var(--freebie); }
    .h-err { color: var(--err); }
    .h-meta { color: var(--muted); margin-top: 2px; word-break: break-word; }
    .items-list { display: grid; gap: 10px; }
    .items-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(330px, 1fr));
      gap: 12px;
    }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 14px 16px;
      display: flex;
      flex-direction: column;
      gap: 8px;
      transition: border-color 0.15s;
    }
    .card:hover { border-color: #364b78; }
    .card.is-new { border-color: rgba(96, 165, 250, 0.45); }
    .card.is-read { opacity: 0.72; }
    .card.is-ignored { opacity: 0.48; }
    .card.is-starred { border-color: rgba(250, 204, 21, 0.45); }
    .card.is-watched {
      border-color: rgba(45, 212, 191, 0.58);
      background: linear-gradient(135deg, rgba(45, 212, 191, 0.08), var(--panel) 46%);
    }
    .badges {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
    }
    .badge {
      font-size: 0.7rem;
      font-weight: 700;
      padding: 2px 7px;
      border-radius: 6px;
      white-space: nowrap;
    }
    .b-new { background: var(--accent); color: #080d1a; }
    .b-chan { background: var(--panel-3); color: #cbd5e1; border: 1px solid var(--border); }
    .b-freebie { background: var(--freebie-soft); color: var(--freebie); }
    .b-deal { background: var(--deal-soft); color: var(--deal); }
    .b-trial { background: var(--trial-soft); color: var(--trial); }
    .b-release { background: var(--release-soft); color: var(--release); }
    .b-info { background: var(--info-soft); color: var(--info); }
    .b-worth { background: rgba(250, 204, 21, 0.14); color: #fde68a; }
    .b-watch { background: var(--watch-soft); color: #99f6e4; border: 1px solid rgba(45, 212, 191, 0.4); }
    .b-code {
      background: rgba(56, 189, 248, 0.14);
      color: #bae6fd;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      cursor: pointer;
    }
    .card-title {
      font-size: 0.98rem;
      font-weight: 650;
      margin: 0;
      word-break: break-word;
    }
    .card-title a { color: #e2eeff; text-decoration: none; }
    .card-title a:hover { color: #ffffff; text-decoration: underline; }
    .orig-title {
      font-size: 0.78rem;
      color: var(--muted);
      margin-top: -4px;
      word-break: break-word;
    }
    .card-summary {
      margin: 0;
      color: #b7c6df;
      font-size: 0.84rem;
      word-break: break-word;
    }
    .card-foot {
      margin-top: auto;
      padding-top: 6px;
      border-top: 1px solid rgba(36, 51, 84, 0.65);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      font-size: 0.78rem;
      color: var(--muted);
    }
    .srcs {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
    }
    .src-tag {
      padding: 1px 6px;
      border-radius: 5px;
      background: var(--panel-2);
      border: 1px solid var(--border);
      color: #cbd5e1;
      text-decoration: none;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
    }
    .act {
      appearance: none;
      border: 1px solid var(--border);
      background: var(--panel-2);
      color: var(--muted);
      border-radius: 8px;
      padding: 4px 8px;
      font-size: 0.75rem;
      font-weight: 600;
      cursor: pointer;
      text-decoration: none;
    }
    .act:hover { color: var(--text); border-color: #3a5285; }
    .act.on-star { color: var(--star); border-color: rgba(250, 204, 21, 0.5); background: rgba(250, 204, 21, 0.1); }
    .act.on-read { color: var(--freebie); border-color: rgba(52, 211, 153, 0.45); background: var(--freebie-soft); }
    .act.on-ignore { color: var(--err); border-color: rgba(248, 113, 113, 0.45); background: var(--err-soft); }
    .empty-state {
      text-align: center;
      color: var(--muted);
      padding: 40px 16px;
      background: var(--panel);
      border: 1px dashed var(--border);
      border-radius: 14px;
    }
    .toast {
      position: fixed;
      right: 16px;
      bottom: 16px;
      background: #17233f;
      border: 1px solid #38528a;
      color: #eff6ff;
      padding: 10px 14px;
      border-radius: 10px;
      font-size: 0.84rem;
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.45);
      opacity: 0;
      pointer-events: none;
      transform: translateY(8px);
      transition: opacity 0.2s, transform 0.2s;
      z-index: 99;
    }
    .toast.show { opacity: 1; transform: translateY(0); }
    footer {
      margin-top: 28px;
      padding-top: 14px;
      border-top: 1px solid var(--border);
      color: var(--muted);
      font-size: 0.78rem;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 8px;
    }
  </style>
</head>
<body>
  <main class="wrap">
    <header class="topbar">
      <div class="brand">
        <h1>
          <span>全品类羊毛收集站</span>
          <span id="modePill" class="mode-pill">实时工作台</span>
        </h1>
        <p class="brand-sub">灵感源自 GitHub freebie-radar / free-llm-intel · 全量收录不做审查，真假自判 · 零密钥零依赖</p>
      </div>
      <div class="top-actions">
        <a id="digestLink" class="btn" href="/api/digest" target="_blank" rel="noopener noreferrer">📄 今日日报</a>
        <button id="exportStarBtn" class="btn" type="button">📋 导出收藏</button>
        <button id="healthBtn" class="btn" type="button">源状态 (<span id="healthBadge">--/--</span>)</button>
        <button id="refreshBtn" class="btn btn-primary" type="button">↻ 立即刷新</button>
      </div>
    </header>

    <section class="stats" aria-label="统计概览">
      <div class="stat"><div class="stat-label">库内总收录</div><div id="statTotal" class="stat-value">-</div></div>
      <div id="statNewCard" class="stat is-clickable" role="button" tabindex="0" title="点击切换仅看本轮新增"><div class="stat-label">最新一轮新增</div><div id="statNew" class="stat-value new">-</div></div>
      <div class="stat"><div class="stat-label">我的收藏</div><div id="statStar" class="stat-value star">-</div></div>
      <div class="stat"><div class="stat-label">正常公开源</div><div id="statSources" class="stat-value ok">-</div></div>
      <div class="stat"><div class="stat-label">更新时间（CST）</div><div id="statTime" class="stat-value time">-</div></div>
    </section>

    <section class="xbar" aria-label="X 实时羊毛直搜">
      <span class="xbar-label">X (Twitter) 快捷直搜：</span>
      <a class="xchip" target="_blank" rel="noopener noreferrer" href="https://x.com/search?q=(free%20credits%20OR%20free%20tier)%20(AI%20OR%20API%20OR%20LLM)&amp;f=live">AI 免费额度 ↗</a>
      <a class="xchip" target="_blank" rel="noopener noreferrer" href="https://x.com/search?q=(free%20OR%20cheap)%20(VPS%20OR%20cloud%20credit)&amp;f=live">免费/特价 VPS ↗</a>
      <a class="xchip" target="_blank" rel="noopener noreferrer" href="https://x.com/search?q=%22100%25%20off%22%20OR%20%22giveaway%22%20OR%20%22free%20for%20limited%22&amp;f=live">100% OFF 限免 ↗</a>
      <a class="xchip" target="_blank" rel="noopener noreferrer" href="https://x.com/search?q=%E7%BE%8A%E6%AF%9B%20OR%20%E7%99%BD%E5%AB%96%20OR%20%E9%99%90%E5%85%8D&amp;f=live">中文羊毛/白嫖 ↗</a>
      <a class="xchip" target="_blank" rel="noopener noreferrer" href="https://x.com/search?q=(promo%20code%20OR%20coupon%20OR%20discount%20code)%20AI&amp;f=live">AI 兑换码/优惠码 ↗</a>
    </section>

    <section id="healthPanel" class="health-panel" aria-label="采集源健康状态">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
        <strong id="healthTitle" style="font-size:0.9rem;">公开采集源运行状态</strong>
        <button id="healthClose" class="act" type="button">收起</button>
      </div>
      <div id="healthGrid" class="health-grid"></div>
    </section>

    <section class="controls" aria-label="筛选与搜索">
      <div id="channelRow" class="row"></div>
      <div id="kindRow" class="row"></div>
      <div id="statusRow" class="row"></div>
      <div id="quickRow" class="row"></div>
      <div class="row-search">
        <input id="searchInput" type="search" placeholder="搜索标题、摘要、价格、兑换码、来源...">
        <input id="blockInput" type="text" placeholder="屏蔽词（逗号分隔，存本地）">
        <div class="seg" role="group" aria-label="视图切换">
          <button id="viewList" class="active" type="button">列表</button>
          <button id="viewGrid" type="button">卡片</button>
        </div>
      </div>
      <div class="row-watch">
        <input id="watchInput" type="text" placeholder="订阅高亮词（逗号分隔，存本地，如 AI, VPS, 免费, Steam）">
        <div id="watchPresets" class="watch-presets">
          <span class="watch-label">预设：</span>
        </div>
      </div>
    </section>

    <div id="resultMeta" style="font-size:0.8rem;color:var(--muted);margin-bottom:8px;"></div>
    <section id="itemsContainer" class="items-list"></section>

    <footer>
      <span id="footerInfo">全量收集 · 零 Cookie 零代理 · 每 4 小时自动更新</span>
      <span id="footerHint"></span>
    </footer>
  </main>
  <div id="toast" class="toast" role="status" aria-live="polite"></div>

  <script>
    const STATIC_MODE = __STATIC_MODE__;
    const DEFAULT_CHANNELS = [
      { id: "all", label: "全部频道" },
      { id: "ai", label: "AI/算力" },
      { id: "vps", label: "VPS/云" },
      { id: "community", label: "社区线报" },
      { id: "apps", label: "App/软件" },
      { id: "games", label: "游戏喜加一" },
      { id: "edu", label: "书/课限免" },
      { id: "deals", label: "数码日用" }
    ];
    const DEFAULT_KINDS = [
      { id: "all", label: "全部形态" },
      { id: "freebie", label: "直领白嫖" },
      { id: "deal", label: "好价折扣" },
      { id: "trial", label: "试用/抽奖" },
      { id: "release", label: "版本/额度" },
      { id: "info", label: "社区线报" }
    ];
    const STATUS_TABS = [
      { id: "unread", label: "未看" },
      { id: "all", label: "全部" },
      { id: "starred", label: "⭐ 收藏" },
      { id: "read", label: "✓ 已看" },
      { id: "ignored", label: "✕ 已忽略" }
    ];
    const CHANNEL_LABELS = Object.fromEntries(DEFAULT_CHANNELS.map(c => [c.id, c.label]));
    const KIND_LABELS = Object.fromEntries(DEFAULT_KINDS.map(k => [k.id, k.label]));

    const LS_BLOCK = "wool_block_words_v2";
    const LS_WATCH = "wool_watch_words_v2";
    const LS_VIEW = "wool_view_mode_v2";
    const LS_STATUS = "wool_static_status_v2";
    const WATCH_PRESETS = [
      { label: "AI/API", words: "AI,API,LLM,Claude,Gemini" },
      { label: "VPS/云", words: "VPS,Cloudflare,免费,credit" },
      { label: "游戏喜加一", words: "Steam,Epic,Giveaway,itch" },
      { label: "100% 限免", words: "100%,限免,免费领,freebie" }
    ];

    const state = {
      channel: "all",
      kind: "all",
      status: "all",
      onlyNew: false,
      hasCode: false,
      onlyWatch: false,
      q: "",
      blockWords: localStorage.getItem(LS_BLOCK) || "",
      watchWords: localStorage.getItem(LS_WATCH) || "",
      view: localStorage.getItem(LS_VIEW) === "grid" ? "grid" : "list",
      data: { items: [], total: 0, counts: {}, sources: [] },
      staticSnapshot: null,
      staticMarks: loadStaticMarks()
    };

    function loadStaticMarks() {
      try { return JSON.parse(localStorage.getItem(LS_STATUS) || "{}") || {}; }
      catch { return {}; }
    }
    function saveStaticMarks() {
      try { localStorage.setItem(LS_STATUS, JSON.stringify(state.staticMarks)); } catch {}
    }

    function safeUrl(raw) {
      if (typeof raw !== "string") return "";
      const s = raw.trim();
      try {
        const u = new URL(s);
        return (u.protocol === "http:" || u.protocol === "https:") ? u.href : "";
      } catch {
        return "";
      }
    }

    let toastTimer = null;
    function showToast(msg) {
      const el = document.getElementById("toast");
      el.textContent = msg;
      el.classList.add("show");
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => el.classList.remove("show"), 2600);
    }

    function parseWordList(raw) {
      return raw.split(/[,，\\n]+/).map(s => s.trim()).filter(Boolean);
    }

    function parseBlockList(raw) {
      return parseWordList(raw);
    }

    function matchedWatchWords(item, words) {
      if (!words.length) return [];
      const srcNames = Array.isArray(item.sources)
        ? item.sources.map(s => (s.name || s.id || "")).join(" ")
        : "";
      const hay = [
        item.title || "",
        item.title_zh || "",
        item.summary || "",
        item.summary_zh || "",
        item.worth || "",
        item.promo_code || "",
        srcNames
      ].join(" ").toLowerCase();
      const hits = [];
      for (const word of words) {
        const lw = word.toLowerCase();
        if (lw && hay.includes(lw) && !hits.includes(word)) hits.push(word);
      }
      return hits;
    }

    function itemStatus(item) {
      if (!STATIC_MODE) return item.status || "unread";
      return state.staticMarks[item.fingerprint || String(item.id)] || "unread";
    }

    function computeStaticView() {
      const snap = state.staticSnapshot || { items: [], sources: [] };
      const allItems = snap.items || [];
      const counts = { all: 0, unread: 0, read: 0, starred: 0, ignored: 0, new: 0, with_code: 0, by_channel: {}, by_kind: {} };
      const q = state.q.trim().toLowerCase();
      const blocks = parseBlockList(state.blockWords).map(w => w.toLowerCase());
      const watches = parseWordList(state.watchWords);
      const filtered = [];

      for (const item of allItems) {
        const st = itemStatus(item);
        counts.all += 1;
        if (counts[st] !== undefined) counts[st] += 1;
        if (item.is_new) counts.new += 1;
        if (item.promo_code) counts.with_code += 1;
        counts.by_channel[item.channel] = (counts.by_channel[item.channel] || 0) + 1;
        counts.by_kind[item.kind] = (counts.by_kind[item.kind] || 0) + 1;

        if (state.channel !== "all" && item.channel !== state.channel) continue;
        if (state.kind !== "all" && item.kind !== state.kind) continue;
        if (state.status !== "all" && st !== state.status) continue;
        if (state.onlyNew && !item.is_new) continue;
        if (state.hasCode && !item.promo_code) continue;
        if (state.onlyWatch && watches.length && !matchedWatchWords(item, watches).length) continue;
        if (blocks.length && st !== "starred") {
          const hayBlock = ((item.title || "") + " " + (item.title_zh || "") + " " + (item.summary || "") + " " + (item.summary_zh || "")).toLowerCase();
          if (blocks.some(w => hayBlock.includes(w))) continue;
        }
        if (q) {
          const srcText = JSON.stringify(item.sources || []).toLowerCase();
          const hay = ((item.title || "") + " " + (item.title_zh || "") + " " + (item.summary || "") + " " + (item.summary_zh || "") + " " + (item.worth || "") + " " + (item.promo_code || "") + " " + srcText).toLowerCase();
          if (!hay.includes(q)) continue;
        }
        filtered.push(item);
      }

      return {
        items: filtered.slice(0, 300),
        total: filtered.length,
        counts,
        sources: snap.sources || [],
        generated_at_cst: snap.generated_at_cst || ""
      };
    }

    async function fetchData() {
      if (STATIC_MODE) {
        if (!state.staticSnapshot) {
          const res = await fetch("./data.json", { cache: "no-store" });
          if (!res.ok) throw new Error("无法加载 ./data.json");
          state.staticSnapshot = await res.json();
        }
        state.data = computeStaticView();
        renderAll();
        return;
      }

      const params = new URLSearchParams({
        channel: state.channel,
        kind: state.kind,
        status: state.status,
        q: state.q.trim(),
        block: parseBlockList(state.blockWords).join(","),
        limit: "250"
      });
      if (state.onlyNew) params.set("only_new", "1");
      if (state.hasCode) params.set("has_code", "1");
      const watches = parseWordList(state.watchWords);
      if (state.onlyWatch && watches.length) params.set("watch", watches.join(","));
      const res = await fetch("/api/items?" + params.toString(), { cache: "no-store" });
      if (!res.ok) throw new Error("接口请求失败: HTTP " + res.status);
      state.data = await res.json();
      renderAll();
    }

    async function markItem(item, nextStatus) {
      const current = itemStatus(item);
      const target = (current === nextStatus && nextStatus !== "unread") ? "unread" : nextStatus;

      if (STATIC_MODE) {
        const key = item.fingerprint || String(item.id);
        if (target === "unread") delete state.staticMarks[key];
        else state.staticMarks[key] = target;
        saveStaticMarks();
        state.data = computeStaticView();
        renderAll();
        return;
      }

      const res = await fetch("/api/items/" + encodeURIComponent(String(item.id)) + "/mark", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: target })
      });
      if (!res.ok) {
        showToast("更新状态失败（HTTP " + res.status + "）");
        return;
      }
      await fetchData();
    }

    function renderFilterButtons(container, items, activeId, countMap, onSelect, clsName) {
      container.replaceChildren();
      for (const it of items) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = clsName + (it.id === activeId ? " active" : "");
        const label = document.createElement("span");
        label.textContent = it.label;
        btn.appendChild(label);
        if (countMap) {
          const cnt = document.createElement("span");
          cnt.className = "count";
          const val = countMap[it.id] ?? 0;
          cnt.textContent = String(val);
          btn.appendChild(cnt);
        }
        btn.addEventListener("click", () => onSelect(it.id));
        container.appendChild(btn);
      }
    }

    function renderStats() {
      const counts = state.data.counts || {};
      const sources = state.data.sources || [];
      const okCount = sources.filter(s => s.status === "ok").length;
      const totalSrc = sources.length;

      document.getElementById("statTotal").textContent = String(counts.all ?? 0);
      document.getElementById("statNew").textContent = String(counts.new ?? 0);
      const statNewCard = document.getElementById("statNewCard");
      if (statNewCard) statNewCard.classList.toggle("is-active", state.onlyNew);
      document.getElementById("statStar").textContent = String(counts.starred ?? 0);
      document.getElementById("statSources").textContent = totalSrc ? (okCount + "/" + totalSrc) : "-";
      document.getElementById("healthBadge").textContent = totalSrc ? (okCount + "/" + totalSrc) : "--/--";

      const latestRun = state.data.generated_at_cst ||
        (sources.length ? formatUtcToCst(sources.map(s => s.last_run_utc || "").sort().pop()) : "-");
      document.getElementById("statTime").textContent = latestRun || "-";
    }

    function formatUtcToCst(iso) {
      if (!iso) return "-";
      const d = new Date(iso);
      if (isNaN(d.getTime())) return iso;
      const cst = new Date(d.getTime() + 8 * 3600 * 1000);
      const pad = n => String(n).padStart(2, "0");
      return cst.getUTCFullYear() + "-" + pad(cst.getUTCMonth() + 1) + "-" + pad(cst.getUTCDate()) + " " +
        pad(cst.getUTCHours()) + ":" + pad(cst.getUTCMinutes()) + " CST";
    }

    function renderHealth() {
      const srcList = state.data.sources || [];
      const ht = document.getElementById("healthTitle");
      if (ht) ht.textContent = srcList.length + " 个公开采集源运行状态";
      const grid = document.getElementById("healthGrid");
      grid.replaceChildren();
      for (const s of srcList) {
        const box = document.createElement("div");
        box.className = "h-item" + (s.status === "ok" ? "" : " err");
        const head = document.createElement("div");
        head.className = "h-name";
        const nm = document.createElement("span");
        nm.textContent = s.source_name || s.source_id;
        const st = document.createElement("span");
        st.className = s.status === "ok" ? "h-ok" : "h-err";
        st.textContent = s.status === "ok" ? ("OK · " + (s.item_count ?? 0) + " 条") : "异常";
        head.append(nm, st);
        const meta = document.createElement("div");
        meta.className = "h-meta";
        const ch = CHANNEL_LABELS[s.channel] || s.channel;
        meta.textContent = s.status === "ok"
          ? (ch + " · 新增 " + (s.new_count ?? 0) + " 条")
          : (ch + " · " + (s.error || "抓取失败"));
        box.append(head, meta);
        grid.appendChild(box);
      }
    }

    function renderItemCard(item, watchList) {
      const st = itemStatus(item);
      const hits = matchedWatchWords(item, watchList || []);
      const card = document.createElement("article");
      card.className = "card" +
        (item.is_new ? " is-new" : "") +
        (hits.length ? " is-watched" : "") +
        (st === "read" ? " is-read" : "") +
        (st === "ignored" ? " is-ignored" : "") +
        (st === "starred" ? " is-starred" : "");

      const badges = document.createElement("div");
      badges.className = "badges";
      if (item.is_new) {
        const b = document.createElement("span");
        b.className = "badge b-new";
        b.textContent = "NEW";
        badges.appendChild(b);
      }
      if (hits.length) {
        const wb = document.createElement("span");
        wb.className = "badge b-watch";
        wb.textContent = "🎯 命中: " + hits.slice(0, 2).join(" / ");
        badges.appendChild(wb);
      }
      const chBadge = document.createElement("span");
      chBadge.className = "badge b-chan";
      chBadge.textContent = CHANNEL_LABELS[item.channel] || item.channel;
      badges.appendChild(chBadge);

      const kindBadge = document.createElement("span");
      const k = item.kind || "info";
      kindBadge.className = "badge b-" + (["freebie","deal","trial","release","info"].includes(k) ? k : "info");
      kindBadge.textContent = KIND_LABELS[k] || k;
      badges.appendChild(kindBadge);

      if (item.worth) {
        const w = document.createElement("span");
        w.className = "badge b-worth";
        w.textContent = item.worth;
        badges.appendChild(w);
      }
      if (item.promo_code) {
        const code = document.createElement("button");
        code.type = "button";
        code.className = "badge b-code";
        code.title = "点击复制兑换码/优惠码";
        code.textContent = "码: " + item.promo_code;
        code.style.border = "none";
        code.addEventListener("click", () => {
          navigator.clipboard?.writeText(item.promo_code).then(
            () => showToast("已复制: " + item.promo_code),
            () => showToast("请手动复制: " + item.promo_code)
          );
        });
        badges.appendChild(code);
      }
      card.appendChild(badges);

      const displayTitle = item.title_zh || item.title || "无标题";
      const h3 = document.createElement("h3");
      h3.className = "card-title";
      const href = safeUrl(item.link);
      if (href) {
        const a = document.createElement("a");
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = displayTitle;
        h3.appendChild(a);
      } else {
        h3.textContent = displayTitle;
      }
      card.appendChild(h3);

      if (item.title_zh && item.title && item.title_zh !== item.title) {
        const orig = document.createElement("div");
        orig.className = "orig-title";
        orig.textContent = "原文：" + item.title;
        card.appendChild(orig);
      }

      const displaySummary = item.summary_zh || item.summary || "";
      if (displaySummary) {
        const p = document.createElement("p");
        p.className = "card-summary";
        p.textContent = displaySummary;
        card.appendChild(p);
      }

      const foot = document.createElement("div");
      foot.className = "card-foot";

      const srcs = document.createElement("div");
      srcs.className = "srcs";
      const srcList = Array.isArray(item.sources) ? item.sources : [];
      for (const s of srcList) {
        const sUrl = safeUrl(s.link);
        if (sUrl) {
          const sa = document.createElement("a");
          sa.className = "src-tag";
          sa.href = sUrl;
          sa.target = "_blank";
          sa.rel = "noopener noreferrer";
          sa.textContent = s.name || s.id || "来源";
          srcs.appendChild(sa);
        } else {
          const sp = document.createElement("span");
          sp.className = "src-tag";
          sp.textContent = s.name || s.id || "来源";
          srcs.appendChild(sp);
        }
      }
      const dateSpan = document.createElement("span");
      const metaBits = [];
      if (item.end_date) metaBits.push("截止 " + item.end_date.slice(0, 16));
      else if (item.published) metaBits.push(item.published.slice(0, 22));
      else if (item.first_seen_utc) metaBits.push(formatUtcToCst(item.first_seen_utc));
      dateSpan.textContent = metaBits.join(" · ");
      srcs.appendChild(dateSpan);

      const actions = document.createElement("div");
      actions.className = "actions";
      if (href) {
        const open = document.createElement("a");
        open.className = "act";
        open.href = href;
        open.target = "_blank";
        open.rel = "noopener noreferrer";
        open.textContent = "直达 ↗";
        actions.appendChild(open);
      }

      const btnStar = document.createElement("button");
      btnStar.type = "button";
      btnStar.className = "act" + (st === "starred" ? " on-star" : "");
      btnStar.textContent = st === "starred" ? "★ 已藏" : "☆ 收藏";
      btnStar.addEventListener("click", () => markItem(item, "starred"));

      const btnRead = document.createElement("button");
      btnRead.type = "button";
      btnRead.className = "act" + (st === "read" ? " on-read" : "");
      btnRead.textContent = st === "read" ? "✓ 已看" : "已看";
      btnRead.addEventListener("click", () => markItem(item, "read"));

      const btnIgn = document.createElement("button");
      btnIgn.type = "button";
      btnIgn.className = "act" + (st === "ignored" ? " on-ignore" : "");
      btnIgn.textContent = st === "ignored" ? "↺ 恢复" : "忽略";
      btnIgn.addEventListener("click", () => markItem(item, "ignored"));

      actions.append(btnStar, btnRead, btnIgn);
      foot.append(srcs, actions);
      card.appendChild(foot);
      return card;
    }

    function renderAll() {
      renderStats();
      renderHealth();

      const counts = state.data.counts || {};
      const chCounts = Object.assign({ all: counts.all ?? 0 }, counts.by_channel || {});
      const kCounts = Object.assign({ all: counts.all ?? 0 }, counts.by_kind || {});
      const stCounts = {
        all: counts.all ?? 0,
        unread: counts.unread ?? 0,
        read: counts.read ?? 0,
        starred: counts.starred ?? 0,
        ignored: counts.ignored ?? 0
      };

      renderFilterButtons(document.getElementById("channelRow"), DEFAULT_CHANNELS, state.channel, chCounts, id => {
        state.channel = id;
        fetchData();
      }, "tab");
      renderFilterButtons(document.getElementById("kindRow"), DEFAULT_KINDS, state.kind, kCounts, id => {
        state.kind = id;
        fetchData();
      }, "chip");
      renderFilterButtons(document.getElementById("statusRow"), STATUS_TABS, state.status, stCounts, id => {
        state.status = id;
        fetchData();
      }, "chip");

      const watchList = parseWordList(state.watchWords);
      const quickRow = document.getElementById("quickRow");
      if (quickRow) {
        quickRow.replaceChildren();
        const mkQuick = (label, active, countVal, onClick) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "chip" + (active ? " quick-on" : "");
          const sp = document.createElement("span");
          sp.textContent = label;
          btn.appendChild(sp);
          if (countVal !== null && countVal !== undefined) {
            const cnt = document.createElement("span");
            cnt.className = "count";
            cnt.textContent = String(countVal);
            btn.appendChild(cnt);
          }
          btn.addEventListener("click", onClick);
          quickRow.appendChild(btn);
        };
        mkQuick("🔥 仅看本轮新增", state.onlyNew, counts.new ?? 0, () => {
          state.onlyNew = !state.onlyNew;
          fetchData().catch(err => showToast(err.message));
        });
        mkQuick("🏷️ 仅看有码", state.hasCode, counts.with_code ?? 0, () => {
          state.hasCode = !state.hasCode;
          fetchData().catch(err => showToast(err.message));
        });
        mkQuick("🎯 仅看命中订阅", state.onlyWatch, null, () => {
          if (!state.onlyWatch && !parseWordList(state.watchWords).length) {
            showToast("请先输入订阅高亮词");
            return;
          }
          state.onlyWatch = !state.onlyWatch;
          fetchData().catch(err => showToast(err.message));
        });
      }

      const container = document.getElementById("itemsContainer");
      container.className = state.view === "grid" ? "items-grid" : "items-list";
      container.replaceChildren();

      const items = state.data.items || [];
      document.getElementById("resultMeta").textContent =
        "当前匹配 " + (state.data.total ?? items.length) + " 条 · 展示 " + items.length + " 条";

      if (!items.length) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        empty.textContent = "当前筛选条件下暂无条目，试着切换频道/状态或清空搜索词。";
        container.appendChild(empty);
        return;
      }

      const frag = document.createDocumentFragment();
      for (const item of items) frag.appendChild(renderItemCard(item, watchList));
      container.appendChild(frag);
    }

    async function exportStarredMarkdown() {
      let starred = [];
      if (STATIC_MODE) {
        const all = (state.staticSnapshot && state.staticSnapshot.items) || [];
        starred = all.filter(it => itemStatus(it) === "starred");
      } else {
        const res = await fetch("/api/items?status=starred&limit=400", { cache: "no-store" });
        if (!res.ok) throw new Error("读取收藏失败: HTTP " + res.status);
        const body = await res.json();
        starred = body.items || [];
      }
      if (!starred.length) {
        showToast("暂无收藏条目可导出");
        return;
      }
      const lines = starred.map(it => {
        const title = (it.title_zh || it.title || "无标题").replace(/[\\r\\n]+/g, " ").trim();
        const url = safeUrl(it.link);
        const src = (Array.isArray(it.sources) && it.sources.length)
          ? (it.sources[0].name || it.sources[0].id || "")
          : "";
        const head = url ? ("[" + title + "](" + url + ")") : title;
        return "- " + head + (src ? (" · " + src) : "");
      });
      const md = lines.join("\\n");
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(md);
          showToast("已复制 " + starred.length + " 条收藏（Markdown）");
          return;
        }
      } catch {}
      showToast("剪贴板不可用，已弹出导出内容");
      window.prompt("复制以下收藏 Markdown：", md);
    }

    function wireUI() {
      const modePill = document.getElementById("modePill");
      const refreshBtn = document.getElementById("refreshBtn");
      const digestLink = document.getElementById("digestLink");
      const footerHint = document.getElementById("footerHint");
      if (digestLink) digestLink.href = STATIC_MODE ? "./latest.md" : "/api/digest";
      if (STATIC_MODE) {
        modePill.textContent = "静态快照版";
        modePill.classList.add("static");
        refreshBtn.style.display = "none";
        footerHint.textContent = "收藏 / 已看 / 订阅词 / 屏蔽词保存在当前浏览器本地";
      } else {
        footerHint.textContent = "收藏 / 已看保存在 first-box SQLite · 终端速览：cat ~/radar/reports/latest.md";
      }

      const exportStarBtn = document.getElementById("exportStarBtn");
      if (exportStarBtn) {
        exportStarBtn.addEventListener("click", () => {
          exportStarredMarkdown().catch(err => showToast("导出失败：" + err.message));
        });
      }

      const statNewCard = document.getElementById("statNewCard");
      if (statNewCard) {
        const toggleNew = () => {
          state.onlyNew = !state.onlyNew;
          fetchData().catch(err => showToast(err.message));
        };
        statNewCard.addEventListener("click", toggleNew);
        statNewCard.addEventListener("keydown", e => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            toggleNew();
          }
        });
      }

      const searchInput = document.getElementById("searchInput");
      let searchTimer = null;
      searchInput.addEventListener("input", () => {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => {
          state.q = searchInput.value;
          fetchData().catch(err => showToast(err.message));
        }, 200);
      });

      const blockInput = document.getElementById("blockInput");
      let blockTimer = null;
      blockInput.value = state.blockWords;
      blockInput.addEventListener("input", () => {
        clearTimeout(blockTimer);
        blockTimer = setTimeout(() => {
          state.blockWords = blockInput.value;
          try { localStorage.setItem(LS_BLOCK, state.blockWords); } catch {}
          fetchData().catch(err => showToast(err.message));
        }, 250);
      });

      const watchInput = document.getElementById("watchInput");
      let watchTimer = null;
      watchInput.value = state.watchWords;
      const applyWatchWords = raw => {
        state.watchWords = raw;
        try { localStorage.setItem(LS_WATCH, state.watchWords); } catch {}
        if (!parseWordList(state.watchWords).length) state.onlyWatch = false;
        fetchData().catch(err => showToast(err.message));
      };
      watchInput.addEventListener("input", () => {
        clearTimeout(watchTimer);
        watchTimer = setTimeout(() => applyWatchWords(watchInput.value), 250);
      });

      const watchPresets = document.getElementById("watchPresets");
      if (watchPresets) {
        for (const preset of WATCH_PRESETS) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "preset-chip";
          btn.textContent = preset.label;
          btn.title = "填入订阅词: " + preset.words;
          btn.addEventListener("click", () => {
            watchInput.value = preset.words;
            applyWatchWords(preset.words);
            showToast("已应用订阅预设：" + preset.label);
          });
          watchPresets.appendChild(btn);
        }
      }

      const viewList = document.getElementById("viewList");
      const viewGrid = document.getElementById("viewGrid");
      const syncViewButtons = () => {
        viewList.classList.toggle("active", state.view === "list");
        viewGrid.classList.toggle("active", state.view === "grid");
      };
      syncViewButtons();
      viewList.addEventListener("click", () => {
        state.view = "list";
        try { localStorage.setItem(LS_VIEW, "list"); } catch {}
        syncViewButtons();
        renderAll();
      });
      viewGrid.addEventListener("click", () => {
        state.view = "grid";
        try { localStorage.setItem(LS_VIEW, "grid"); } catch {}
        syncViewButtons();
        renderAll();
      });

      const healthPanel = document.getElementById("healthPanel");
      document.getElementById("healthBtn").addEventListener("click", () => {
        healthPanel.classList.toggle("open");
      });
      document.getElementById("healthClose").addEventListener("click", () => {
        healthPanel.classList.remove("open");
      });

      refreshBtn.addEventListener("click", async () => {
        refreshBtn.disabled = true;
        const oldText = refreshBtn.textContent;
        refreshBtn.textContent = "↻ 抓取中...";
        try {
          const res = await fetch("/api/refresh", { method: "POST" });
          const body = await res.json().catch(() => ({}));
          if (res.status === 429) {
            showToast(body.message || "刚刷新过，请稍等片刻再试");
          } else if (!res.ok) {
            showToast(body.message || ("刷新失败 HTTP " + res.status));
          } else {
            showToast("刷新完成：成功 " + body.ok_sources + "/" + body.total_sources + "，新增 " + body.new_items + " 条");
            await fetchData();
          }
        } catch (err) {
          showToast("刷新出错：" + err.message);
        } finally {
          refreshBtn.disabled = false;
          refreshBtn.textContent = oldText;
        }
      });
    }

    wireUI();
    fetchData().catch(err => showToast("加载失败：" + err.message));
  </script>
</body>
</html>
"""


def render_workbench_html(static_mode: bool = False) -> str:
    """Return the complete standalone HTML workbench string."""
    flag = "true" if static_mode else "false"
    return _HTML_TEMPLATE.replace("__STATIC_MODE__", flag)


def write_static_index(site_dir: Path) -> Path:
    """Atomically write static-mode index.html into site_dir."""
    site_dir.mkdir(parents=True, exist_ok=True)
    target = site_dir / "index.html"
    temp_path: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=site_dir,
            suffix=".tmp",
            delete=False,
        ) as fh:
            temp_path = Path(fh.name)
            fh.write(render_workbench_html(static_mode=True))
        os.replace(temp_path, target)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    return target

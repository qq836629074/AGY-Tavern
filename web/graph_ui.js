/* AGY-Tavern v0.3.0 — Ethereal 3-Tier Constellation Relationship Star Graph */

let GRAPH_SELECTED_ID = null; // null = clean overview; entityId = Spotlight Focus mode
let GRAPH_FILTER = "all";     // all | core | high_aff
let GRAPH_VIEW = { zoom: 1, panX: 0, panY: 0 };
let GRAPH_LAST_SIZE = { w: 1000, h: 700 };

function _parseOtherRelEntry(raw) {
  const s = String(raw || "").trim();
  if (!s) return null;
  const m = s.match(/^([^\s:：\-—()（）\[\]【】]+)\s*[:：\-—]\s*(.+)$/);
  return m ? { targetName: m[1].trim(), label: m[2].trim() } : null;
}

function _affectionColor(ent) {
  const rel = ent.relations || {};
  if (rel.married) return "#f3c572";
  const aff = Number(ent.affection ?? 0);
  if (aff >= 60) return "#f278a8";
  if (aff >= 20) return "#5ad29d";
  if (aff <= -20) return "#f26d7d";
  return "#8f98be";
}

function _nodeRingColor(ent) {
  const rel = ent.relations || {};
  if (rel.married) return "#f3c572";
  if (ent.tier === "companion") return "#f278a8";
  if (ent.tier === "offspring") return "#f5cf7a";
  const aff = Number(ent.affection ?? 0);
  if (aff >= 60) return "#c78dff";
  if (aff <= -20) return "#f26d7d";
  return "#8c96c9";
}

function _shortText(str, maxLen) {
  const s = String(str || "");
  return s.length > maxLen ? s.slice(0, maxLen) + "…" : s;
}

function _buildStarfieldSvg(W, H) {
  let out = "";
  let seed = 1337;
  const rand = () => {
    seed = (seed * 16807) % 2147483647;
    return (seed - 1) / 2147483646;
  };
  for (let i = 0; i < 95; i++) {
    const x = (rand() * W).toFixed(1);
    const y = (rand() * H).toFixed(1);
    const r = (0.5 + rand() * 1.4).toFixed(2);
    const op = (0.14 + rand() * 0.48).toFixed(2);
    const fill = i % 7 === 0 ? "#f5d491" : (i % 5 === 0 ? "#a9b7ff" : "#ffffff");
    out += `<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}" opacity="${op}" />`;
  }
  return out;
}

function _computeStarGraphLayout(filtered) {
  const entById = {};
  const entByName = {};
  filtered.forEach(e => {
    entById[e.id] = e;
    if (e.name) entByName[String(e.name).trim()] = e;
  });

  // Extract deduplicated inter-character links
  const interEdges = [];
  const adjacency = {};
  const seenPairs = new Set();
  filtered.forEach(src => {
    const others = (src.relations && Array.isArray(src.relations.others)) ? src.relations.others : [];
    others.forEach(raw => {
      const parsed = _parseOtherRelEntry(raw);
      if (!parsed) return;
      let dst = entByName[parsed.targetName];
      if (!dst) {
        dst = filtered.find(x => x.id !== src.id && x.name && (x.name.includes(parsed.targetName) || parsed.targetName.includes(x.name)));
      }
      if (!dst || dst.id === src.id) return;
      const pairKey = [src.id, dst.id].sort().join("|");
      if (seenPairs.has(pairKey)) return;
      seenPairs.add(pairKey);
      interEdges.push({ src, dst, label: parsed.label });
      (adjacency[src.id] = adjacency[src.id] || new Set()).add(dst.id);
      (adjacency[dst.id] = adjacency[dst.id] || new Set()).add(src.id);
    });
  });

  // 3-tier orbital classification
  const ring1 = filtered
    .filter(e => e.tier === "companion" || e.tier === "offspring")
    .sort((a, b) => Number(b.affection ?? 0) - Number(a.affection ?? 0));
  const ring1Ids = new Set(ring1.map(e => e.id));

  const rest = filtered.filter(e => !ring1Ids.has(e.id));
  const ring2 = [];
  const ring3 = [];
  rest.forEach(e => {
    const aff = Number(e.affection ?? 0);
    const linkedCore = adjacency[e.id] && Array.from(adjacency[e.id]).some(id => ring1Ids.has(id));
    if (aff >= 40 || linkedCore || rest.length <= 10) {
      ring2.push(e);
    } else {
      ring3.push(e);
    }
  });
  ring2.sort((a, b) => Number(b.affection ?? 0) - Number(a.affection ?? 0));
  ring3.sort((a, b) => Number(b.affection ?? 0) - Number(a.affection ?? 0));

  // Build non-empty active rings with collision-free dynamic radii
  const rawRings = [
    { key: "core", list: ring1, minR: 155, arc: 108, nodeR: 25 },
    { key: "mid", list: ring2, minR: 270, arc: 96, nodeR: 20 },
    { key: "outer", list: ring3, minR: 380, arc: 88, nodeR: 17 },
  ].filter(r => r.list.length > 0);

  let prevR = 54;
  rawRings.forEach((rg, idx) => {
    const hasStagger = (rg.key === "mid" || rg.key === "outer") && rg.list.length > 8;
    rg.stagger = hasStagger ? 14 : 0;
    const minFromPrev = idx === 0 ? 150 : prevR + 108 + (hasStagger ? 16 : 0);
    const minFromCirc = rg.list.length > 1 ? Math.ceil((rg.list.length * rg.arc) / (2 * Math.PI)) : 0;
    rg.radius = Math.max(rg.minR, minFromPrev, minFromCirc);
    prevR = rg.radius + rg.stagger;
  });

  const maxR = rawRings.length
    ? rawRings[rawRings.length - 1].radius + (rawRings[rawRings.length - 1].stagger || 0)
    : 220;
  const pad = 122;
  const H = Math.max(660, Math.round((maxR + pad) * 2));
  const W = Math.max(960, Math.round(H * 1.28));
  const CX = W / 2;
  const CY = H / 2;

  // Assign angles: sort outer rings toward the angle of their inner connected partners
  const angleMap = {};
  const posMap = {};
  rawRings.forEach((rg, rIdx) => {
    if (rIdx > 0 && rg.list.length > 2) {
      rg.list.sort((a, b) => {
        const pull = ent => {
          const nbs = adjacency[ent.id] ? Array.from(adjacency[ent.id]).filter(id => angleMap[id] != null) : [];
          if (!nbs.length) return 99 + (100 - Number(ent.affection ?? 0)) / 1000;
          let sx = 0, sy = 0;
          nbs.forEach(id => { sx += Math.cos(angleMap[id]); sy += Math.sin(angleMap[id]); });
          let ang = Math.atan2(sy, sx);
          if (ang < -Math.PI / 2) ang += Math.PI * 2;
          return ang;
        };
        return pull(a) - pull(b);
      });
    }
    const step = (2 * Math.PI) / Math.max(1, rg.list.length);
    const phase = rIdx === 0 ? -Math.PI / 2 : -Math.PI / 2 + step * (rIdx * 0.5);
    const stagger = rg.stagger || 0;
    rg.list.forEach((e, i) => {
      const ang = phase + i * step;
      const radialOffset = stagger ? (i % 2 === 0 ? -stagger : stagger) : 0;
      const nodeOrbitR = rg.radius + radialOffset;
      angleMap[e.id] = ang;
      posMap[e.id] = {
        x: CX + Math.cos(ang) * nodeOrbitR,
        y: CY + Math.sin(ang) * nodeOrbitR,
        r: rg.nodeR,
        ring: rg.key,
        angle: ang,
      };
    });
  });

  return { W, H, CX, CY, rings: rawRings, posMap, entById, entByName, interEdges, adjacency };
}

function renderCodexStarGraph(sess, subtabsHtml) {
  const body = document.getElementById("viewBody");
  const allEnts = (sess.entities || []).filter(e => (e.kind || "NPC") === "NPC");
  const playerName = (sess.player_profile && sess.player_profile.basic && sess.player_profile.basic.name) || sess.persona_name || "主角";

  const filtered = allEnts.filter(e => {
    if (GRAPH_FILTER === "core") return e.tier === "companion" || e.tier === "offspring";
    if (GRAPH_FILTER === "high_aff") return Number(e.affection ?? 0) >= 40 || (e.relations && e.relations.married);
    return true;
  });

  if (!allEnts.length) {
    body.innerHTML = `${subtabsHtml}<div class="empty-state"><h2>🕸️ 关系星图尚未点亮</h2><p>推进剧情或手动收录登场人物后，主角与群像角色之间的羁绊星网会自动在这里浮现～</p></div>`;
    return;
  }

  const lay = _computeStarGraphLayout(filtered);
  const { W, H, CX, CY, rings, posMap, entById, interEdges, adjacency } = lay;
  GRAPH_LAST_SIZE = { w: W, h: H };

  if (GRAPH_SELECTED_ID && !entById[GRAPH_SELECTED_ID]) {
    GRAPH_SELECTED_ID = null;
  }
  const hasFocus = Boolean(GRAPH_SELECTED_ID);
  const focusNeighbors = hasFocus ? (adjacency[GRAPH_SELECTED_ID] || new Set()) : new Set();

  // Orbit rings & subtle astrolabe compass lines
  const orbitsSvg = rings.map((rg, idx) => {
    const strokeOp = idx === 0 ? 0.22 : (idx === 1 ? 0.14 : 0.09);
    const dash = idx === 0 ? "6 6" : "3 8";
    return `<circle cx="${CX}" cy="${CY}" r="${rg.radius}" fill="none" stroke="rgba(167,155,255,${strokeOp})" stroke-width="1" stroke-dasharray="${dash}" />`;
  }).join("") + `
    <line x1="${CX}" y1="${CY - (rings.length ? rings[rings.length - 1].radius + 24 : 200)}" x2="${CX}" y2="${CY + (rings.length ? rings[rings.length - 1].radius + 24 : 200)}" stroke="rgba(155,135,245,0.06)" stroke-width="1" />
    <line x1="${CX - (rings.length ? rings[rings.length - 1].radius + 24 : 200)}" y1="${CY}" x2="${CX + (rings.length ? rings[rings.length - 1].radius + 24 : 200)}" y2="${CY}" stroke="rgba(155,135,245,0.06)" stroke-width="1" />
  `;

  // Protagonist -> Character luminous star beams (labels ONLY shown in Spotlight focus)
  const focusLabels = [];
  const playerEdgesSvg = filtered.map(e => {
    const p = posMap[e.id];
    const rel = e.relations || {};
    const aff = Number(e.affection ?? 0);
    const col = _affectionColor(e);
    const isSel = e.id === GRAPH_SELECTED_ID;
    const isCore = e.tier === "companion" || e.tier === "offspring" || rel.married;

    let op = isCore ? 0.52 : (aff >= 40 ? 0.24 : 0.11);
    let sw = rel.married ? 2.4 : (isCore ? 1.8 : 1.0);
    if (hasFocus) {
      if (isSel) { op = 0.96; sw = 2.8; }
      else if (focusNeighbors.has(e.id)) { op = 0.26; sw = 1.1; }
      else { op = 0.04; sw = 0.8; }
    }
    const dash = (aff < 20 && !rel.married) ? `stroke-dasharray="4 5"` : "";
    if (isSel) {
      const mx = (CX + p.x) / 2;
      const my = (CY + p.y) / 2;
      const tagText = rel.married ? `💍 誓约 · ♥${aff}` : `${rel.bond ? _shortText(rel.bond, 7) + " · " : ""}♥${aff}`;
      const bw = Math.max(66, tagText.length * 10 + 18);
      focusLabels.push(
        `<g><rect x="${(mx - bw / 2).toFixed(1)}" y="${(my - 11).toFixed(1)}" width="${bw}" height="22" rx="11" fill="#12162b" stroke="${col}" stroke-width="1.2" />` +
        `<text x="${mx.toFixed(1)}" y="${(my + 4).toFixed(1)}" text-anchor="middle" fill="${col}" font-size="11" font-weight="600">${esc(tagText)}</text></g>`
      );
    }
    return `<line x1="${CX}" y1="${CY}" x2="${p.x.toFixed(1)}" y2="${p.y.toFixed(1)}" stroke="${col}" stroke-width="${sw}" stroke-opacity="${op}" ${dash} ${isSel ? 'filter="url(#sgGlow)"' : ""} />`;
  }).join("");

  // Inter-character curved constellation arcs (labels ONLY for focused character's connections!)
  const interEdgesSvg = interEdges.map(edge => {
    const p1 = posMap[edge.src.id];
    const p2 = posMap[edge.dst.id];
    const mx = (p1.x + p2.x) / 2;
    const my = (p1.y + p2.y) / 2;
    const dx = mx - CX;
    const dy = my - CY;
    const len = Math.hypot(dx, dy) || 1;
    const bend = Math.min(72, Math.hypot(p2.x - p1.x, p2.y - p1.y) * 0.22);
    const qx = mx + (dx / len) * bend;
    const qy = my + (dy / len) * bend;

    const isHl = hasFocus && (edge.src.id === GRAPH_SELECTED_ID || edge.dst.id === GRAPH_SELECTED_ID);
    const op = hasFocus ? (isHl ? 0.92 : 0.05) : 0.34;
    const sw = isHl ? 2.2 : 1.15;

    if (isHl) {
      const lx = (p1.x + 2 * qx + p2.x) / 4;
      const ly = (p1.y + 2 * qy + p2.y) / 4;
      const lbl = _shortText(edge.label, 10);
      const bw = Math.max(54, lbl.length * 10.5 + 16);
      focusLabels.push(
        `<g><rect x="${(lx - bw / 2).toFixed(1)}" y="${(ly - 10).toFixed(1)}" width="${bw}" height="20" rx="10" fill="#101a2e" stroke="#6ec6ff" stroke-width="1.1" />` +
        `<text x="${lx.toFixed(1)}" y="${(ly + 3.5).toFixed(1)}" text-anchor="middle" fill="#a8e0ff" font-size="10.5" font-weight="600">${esc(lbl)}</text></g>`
      );
    }
    return `<path d="M ${p1.x.toFixed(1)} ${p1.y.toFixed(1)} Q ${qx.toFixed(1)} ${qy.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}" fill="none" stroke="#6ec6ff" stroke-width="${sw}" stroke-opacity="${op}" stroke-dasharray="${isHl ? "none" : "4 4"}" ${isHl ? 'filter="url(#sgGlow)"' : ""} />`;
  }).join("");

  // Character star nodes (clean halo-stroked typography, zero overlapping black boxes!)
  const avatarClips = [];
  const nodesSvg = filtered.map((e, idx) => {
    const p = posMap[e.id];
    const r = p.r;
    const col = _nodeRingColor(e);
    const aff = Number(e.affection ?? 0);
    const isSel = e.id === GRAPH_SELECTED_ID;
    const isNb = hasFocus && focusNeighbors.has(e.id);
    const dimmed = hasFocus && !isSel && !isNb;
    const nodeOp = dimmed ? 0.2 : 1;
    const badge = (e.relations && e.relations.married) ? "💍" : (e.tier === "companion" ? "💞" : (e.tier === "offspring" ? "👶" : ""));
    const initial = String(e.name || "?").trim().slice(0, 1);

    let innerVisual = `<text x="${p.x.toFixed(1)}" y="${(p.y + Math.round(r * 0.26)).toFixed(1)}" text-anchor="middle" fill="#f3f4fb" font-size="${r >= 24 ? 15 : 12.5}" font-weight="700">${esc(initial)}</text>`;
    if (e.avatar) {
      const clipId = `sg-av-clip-${idx}`;
      avatarClips.push(`<clipPath id="${clipId}"><circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${(r - 1.5).toFixed(1)}" /></clipPath>`);
      innerVisual = `<image href="${esc(e.avatar)}" x="${(p.x - r).toFixed(1)}" y="${(p.y - r).toFixed(1)}" width="${(r * 2).toFixed(1)}" height="${(r * 2).toFixed(1)}" clip-path="url(#${clipId})" preserveAspectRatio="xMidYMid slice" />`;
    }
    const showAff = !dimmed && (isSel || isNb || p.ring === "core" || aff !== 0);
    return `
      <g class="sg-node" opacity="${nodeOp}" style="cursor:pointer;" onclick="event.stopPropagation();selectStarGraphNode('${escJs(e.id)}')">
        <title>${esc(`${e.name} · ${e.role || e.tier || "角色"} · 好感 ${aff}`)}</title>
        ${isSel ? `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r + 9}" fill="none" stroke="#f3c572" stroke-width="2" stroke-dasharray="4 3" filter="url(#sgGlow)" />` : ""}
        ${isNb ? `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r + 5}" fill="none" stroke="#6ec6ff" stroke-width="1.4" stroke-opacity="0.8" />` : ""}
        <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r}" fill="url(#sgNodeFill)" stroke="${col}" stroke-width="${isSel ? 3 : (p.ring === "core" ? 2.2 : 1.6)}" />
        ${innerVisual}
        <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r}" fill="none" stroke="${col}" stroke-width="${isSel ? 3 : (p.ring === "core" ? 2.2 : 1.6)}" />
        ${badge ? `<text x="${(p.x + r * 0.78).toFixed(1)}" y="${(p.y - r * 0.65).toFixed(1)}" text-anchor="middle" font-size="12">${badge}</text>` : ""}
        <text class="sg-node-label" x="${p.x.toFixed(1)}" y="${(p.y + r + 15).toFixed(1)}" text-anchor="middle" fill="${isSel ? "#ffe5a8" : "#edf0ff"}" font-size="${p.ring === "core" ? 12 : 11}" font-weight="${isSel || p.ring === "core" ? 700 : 500}">${esc(_shortText(e.name, 6))}</text>
        ${showAff ? `<text class="sg-node-sub" x="${p.x.toFixed(1)}" y="${(p.y + r + 28).toFixed(1)}" text-anchor="middle" fill="${_affectionColor(e)}" font-size="9.5" font-weight="600">♥ ${aff}</text>` : ""}
      </g>
    `;
  }).join("");

  // Center Protagonist Star
  let playerVisual = `
    <text x="${CX}" y="${CY - 1}" text-anchor="middle" fill="#fff" font-size="13.5" font-weight="700">${esc(_shortText(playerName, 5))}</text>
    <text x="${CX}" y="${CY + 14}" text-anchor="middle" fill="#f7deb0" font-size="9.5">✦ 主角</text>
  `;
  if (sess.persona_avatar) {
    avatarClips.push(`<clipPath id="sg-av-player"><circle cx="${CX}" cy="${CY}" r="31.5" /></clipPath>`);
    playerVisual = `
      <image href="${esc(sess.persona_avatar)}" x="${CX - 33}" y="${CY - 33}" width="66" height="66" clip-path="url(#sg-av-player)" preserveAspectRatio="xMidYMid slice" />
      <text class="sg-node-label" x="${CX}" y="${CY + 49}" text-anchor="middle" fill="#fae2b2" font-size="11.5" font-weight="700">✦ ${esc(_shortText(playerName, 6))}</text>
    `;
  }
  const playerSvg = `
    <g style="cursor:pointer;" onclick="event.stopPropagation();clearStarGraphFocus()">
      <title>主角中心：${esc(playerName)}（点击恢复星图全景）</title>
      <circle cx="${CX}" cy="${CY}" r="48" fill="rgba(155,135,245,0.09)" stroke="rgba(243,197,114,0.28)" stroke-width="1" stroke-dasharray="3 4" />
      <circle cx="${CX}" cy="${CY}" r="33" fill="url(#sgPlayerGrad)" stroke="#f3c572" stroke-width="2.6" filter="url(#sgGlow)" />
      ${playerVisual}
      <circle cx="${CX}" cy="${CY}" r="33" fill="none" stroke="#f3c572" stroke-width="2.6" />
    </g>
  `;

  // Right detail card (with rich schema fields & clickable neighbor links!)
  const sel = GRAPH_SELECTED_ID ? entById[GRAPH_SELECTED_ID] : null;
  const selRel = (sel && sel.relations) || {};
  const selEvents = (sel && Array.isArray(sel.events)) ? sel.events.slice(-4).reverse() : [];
  const detailHtml = sel ? `
    <div class="sg-detail-card">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
        <div style="display:flex;gap:10px;align-items:center;min-width:0;">
          ${sel.avatar
            ? `<img class="avatar" style="width:48px;height:48px;border-radius:12px;cursor:pointer;flex-shrink:0;" title="点击更换或 AI 生成头像" onclick="openAvatarStudio('entity','${escJs(sel.id)}','${escJs(sel.name)}','${escJs(sel.avatar)}')" src="${esc(sel.avatar)}" />`
            : `<div class="avatar" style="width:48px;height:48px;border-radius:12px;font-size:18px;cursor:pointer;flex-shrink:0;" title="点击上传或 AI 生成头像" onclick="openAvatarStudio('entity','${escJs(sel.id)}','${escJs(sel.name)}','')">${esc(String(sel.name || "?").trim().slice(0, 1))}</div>`}
          <div style="min-width:0;">
            <div style="font-size:16px;font-weight:700;">${selRel.married ? "💍 " : ""}${esc(sel.name)}</div>
            <div style="font-size:12px;color:var(--text-muted);margin-top:2px;">${esc(sel.role || "登场人物")}${sel.race && sel.race !== "未知" ? ` · ${esc(sel.race)}` : ""}</div>
          </div>
        </div>
        <div style="display:flex;gap:4px;flex-shrink:0;">
          <button class="btn sm" title="编辑人物档案" onclick="openEntityEditModal('${escJs(sel.id)}')">✏️</button>
          <button class="btn sm" title="退出聚光灯回到全景" onclick="clearStarGraphFocus()">✕</button>
        </div>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:6px;margin:4px 0;">
        <span class="tag" style="color:${_affectionColor(sel)};border-color:${_affectionColor(sel)};">♥ 好感 ${Number(sel.affection ?? 0)}</span>
        <span class="tag accent">${sel.tier === "companion" ? "💞 同行伙伴" : (sel.tier === "offspring" ? "👶 子嗣" : "👥 角色")}</span>
        ${selRel.bond ? `<span class="tag gold">羁绊：${esc(selRel.bond)}</span>` : ""}
        ${sel.attitude ? `<span class="tag">${esc(sel.attitude)}</span>` : ""}
      </div>
      ${sel.summary ? `<div class="sg-kv"><span>印象与设定</span><div>${esc(sel.summary)}</div></div>` : ""}
      ${selRel.to_player ? `<div class="sg-kv"><span>对主角心声</span><div>${esc(selRel.to_player)}</div></div>` : ""}
      ${sel.status ? `<div class="sg-kv"><span>当前动向</span><div>${esc(sel.status)}</div></div>` : ""}
      ${(selRel.others && selRel.others.length) ? `
        <div class="sg-kv">
          <span>人际关系网（点击可跳转聚焦）</span>
          <div style="display:flex;flex-wrap:wrap;gap:5px;margin-top:4px;">
            ${selRel.others.map(o => {
              const p = _parseOtherRelEntry(o);
              return p
                ? `<button class="btn sm" style="font-size:11px;padding:2px 8px;" onclick="focusStarGraphByName('${escJs(p.targetName)}')">🔗 ${esc(o)}</button>`
                : `<span class="tag">${esc(o)}</span>`;
            }).join("")}
          </div>
        </div>
      ` : ""}
      ${selEvents.length ? `
        <div class="sg-kv">
          <span>近期经历</span>
          <ul class="event-list" style="margin-top:3px;">${selEvents.map(ev => `<li>${esc(ev)}</li>`).join("")}</ul>
        </div>
      ` : ""}
    </div>
  ` : `
    <div class="sg-detail-card">
      <div style="font-weight:700;font-size:14px;color:var(--text);">🌌 星图全景模式</div>
      <div style="font-size:12px;color:var(--text-muted);line-height:1.65;">
        当前按 <strong>内环伙伴 · 中环熟识 · 外环群像</strong> 自动分层排布，共 <strong>${filtered.length}</strong> 位角色、<strong>${interEdges.length}</strong> 条人物间关系连线。
      </div>
      <div class="sg-kv">
        <span>✨ 交互技巧</span>
        <div style="color:var(--text-muted);line-height:1.65;">
          • <strong>点击任意角色</strong>：开启聚光灯，高亮 TA 的全部羁绊与关系标签<br/>
          • <strong>点击空白星空 / 主角</strong>：一键回到全景视图<br/>
          • <strong>滚轮缩放 / 拖拽平移</strong>：自由漫游大型群像星网
        </div>
      </div>
      <div class="sg-kv">
        <span>⚡ 快速定位核心人物</span>
        <div style="display:flex;flex-wrap:wrap;gap:5px;margin-top:5px;">
          ${filtered.slice(0, 12).map(e => `<button class="btn sm" style="font-size:11px;padding:2px 8px;" onclick="selectStarGraphNode('${escJs(e.id)}')">${esc(e.name)}</button>`).join("")}
        </div>
      </div>
    </div>
  `;

  const tf = `translate(${GRAPH_VIEW.panX.toFixed(1)}, ${GRAPH_VIEW.panY.toFixed(1)}) scale(${GRAPH_VIEW.zoom.toFixed(3)})`;

  body.innerHTML = `
    ${subtabsHtml}
    <div class="sg-toolbar">
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
        <button class="btn sm ${GRAPH_FILTER === "all" ? "primary" : ""}" onclick="GRAPH_FILTER='all';GRAPH_SELECTED_ID=null;resetStarGraphView();renderCodex()">全部 (${allEnts.length})</button>
        <button class="btn sm ${GRAPH_FILTER === "core" ? "primary" : ""}" onclick="GRAPH_FILTER='core';GRAPH_SELECTED_ID=null;resetStarGraphView();renderCodex()">💞 伙伴与子嗣</button>
        <button class="btn sm ${GRAPH_FILTER === "high_aff" ? "primary" : ""}" onclick="GRAPH_FILTER='high_aff';GRAPH_SELECTED_ID=null;resetStarGraphView();renderCodex()">💖 高好感 (≥40)</button>
        ${hasFocus ? `<button class="btn sm" style="border-color:var(--gold);color:var(--gold);" onclick="clearStarGraphFocus()">🌌 返回全景（当前聚焦：${esc(sel.name)}）</button>` : `<span class="tag">🕸️ 人物连线 ${interEdges.length} 条 · 点击节点开启聚光灯</span>`}
      </div>
      <div style="display:flex;gap:6px;align-items:center;">
        <button class="btn sm" onclick="zoomStarGraph(1.2)" title="放大">＋</button>
        <button class="btn sm" onclick="zoomStarGraph(0.84)" title="缩小">－</button>
        <button class="btn sm" onclick="resetStarGraphView()">重置视野</button>
        <button class="btn sm primary" onclick="exportStarGraphPng()">📸 导出星图 PNG</button>
      </div>
    </div>
    <div class="sg-layout">
      <div class="sg-canvas-wrap" id="starGraphWrap">
        <svg id="starGraphSvg" viewBox="0 0 ${W} ${H}" width="100%" height="100%" xmlns="http://www.w3.org/2000/svg">
          <defs>
            <radialGradient id="sgBgGrad" cx="50%" cy="50%" r="62%">
              <stop offset="0%" stop-color="#191f3d" />
              <stop offset="55%" stop-color="#111529" />
              <stop offset="100%" stop-color="#090b16" />
            </radialGradient>
            <radialGradient id="sgNodeFill" cx="35%" cy="30%" r="70%">
              <stop offset="0%" stop-color="#293056" />
              <stop offset="100%" stop-color="#15192e" />
            </radialGradient>
            <linearGradient id="sgPlayerGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#9685ff" />
              <stop offset="100%" stop-color="#5d42b8" />
            </linearGradient>
            <filter id="sgGlow" x="-30%" y="-30%" width="160%" height="160%">
              <feGaussianBlur stdDeviation="3.2" result="blur" />
              <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
            </filter>
            ${avatarClips.join("\n            ")}
          </defs>
          <rect x="0" y="0" width="${W}" height="${H}" fill="url(#sgBgGrad)" />
          ${_buildStarfieldSvg(W, H)}
          <g id="starGraphViewport" transform="${tf}">
            ${orbitsSvg}
            ${interEdgesSvg}
            ${playerEdgesSvg}
            ${playerSvg}
            ${nodesSvg}
            ${focusLabels.join("")}
          </g>
        </svg>
        <div class="sg-legend">
          <span><i style="background:#f3c572"></i>誓约</span>
          <span><i style="background:#f278a8"></i>心动(≥60)</span>
          <span><i style="background:#5ad29d"></i>友善(≥20)</span>
          <span><i style="background:#8f98be"></i>中立</span>
          <span><i style="background:#f26d7d"></i>敌意(≤-20)</span>
          <span><i style="background:#6ec6ff"></i>人物间关系</span>
        </div>
      </div>
      ${detailHtml}
    </div>
  `;

  _bindStarGraphPanZoom();
}

function selectStarGraphNode(eid) {
  GRAPH_SELECTED_ID = (GRAPH_SELECTED_ID === eid) ? null : eid;
  renderCodex();
}

function clearStarGraphFocus() {
  if (!GRAPH_SELECTED_ID) return;
  GRAPH_SELECTED_ID = null;
  renderCodex();
}

function focusStarGraphByName(targetName) {
  const sess = DATA && DATA.active_session;
  if (!sess) return;
  const t = String(targetName || "").trim();
  const ents = (sess.entities || []).filter(e => (e.kind || "NPC") === "NPC");
  const hit = ents.find(e => e.name === t) || ents.find(e => e.name && (e.name.includes(t) || t.includes(e.name)));
  if (!hit) return toast(`当前星图中未找到「${t}」`);
  GRAPH_FILTER = "all";
  GRAPH_SELECTED_ID = hit.id;
  renderCodex();
}

function _applyStarGraphTransform() {
  const vp = document.getElementById("starGraphViewport");
  if (vp) {
    vp.setAttribute(
      "transform",
      `translate(${GRAPH_VIEW.panX.toFixed(1)}, ${GRAPH_VIEW.panY.toFixed(1)}) scale(${GRAPH_VIEW.zoom.toFixed(3)})`
    );
  }
}

function zoomStarGraph(factor) {
  const oldZ = GRAPH_VIEW.zoom;
  const newZ = Math.max(0.55, Math.min(2.8, oldZ * factor));
  const cx = (GRAPH_LAST_SIZE.w || 1000) / 2;
  const cy = (GRAPH_LAST_SIZE.h || 700) / 2;
  // Keep canvas center anchored during zoom
  GRAPH_VIEW.panX = cx - ((cx - GRAPH_VIEW.panX) / oldZ) * newZ;
  GRAPH_VIEW.panY = cy - ((cy - GRAPH_VIEW.panY) / oldZ) * newZ;
  GRAPH_VIEW.zoom = newZ;
  _applyStarGraphTransform();
}

function resetStarGraphView() {
  GRAPH_VIEW = { zoom: 1, panX: 0, panY: 0 };
  _applyStarGraphTransform();
}

const GRAPH_DRAG = { dragging: false, moved: false, startX: 0, startY: 0, origPanX: 0, origPanY: 0 };
let GRAPH_WINDOW_BOUND = false;

function _bindStarGraphPanZoom() {
  const wrap = document.getElementById("starGraphWrap");
  if (!wrap || wrap.dataset.bound) return;
  wrap.dataset.bound = "1";

  wrap.addEventListener("wheel", e => {
    e.preventDefault();
    zoomStarGraph(e.deltaY < 0 ? 1.12 : 0.89);
  }, { passive: false });

  wrap.addEventListener("mousedown", e => {
    if (e.target.closest && e.target.closest(".sg-node")) return;
    GRAPH_DRAG.dragging = true;
    GRAPH_DRAG.moved = false;
    GRAPH_DRAG.startX = e.clientX;
    GRAPH_DRAG.startY = e.clientY;
    GRAPH_DRAG.origPanX = GRAPH_VIEW.panX;
    GRAPH_DRAG.origPanY = GRAPH_VIEW.panY;
  });

  if (!GRAPH_WINDOW_BOUND) {
    GRAPH_WINDOW_BOUND = true;
    window.addEventListener("mousemove", e => {
      if (!GRAPH_DRAG.dragging) return;
      const dx = e.clientX - GRAPH_DRAG.startX;
      const dy = e.clientY - GRAPH_DRAG.startY;
      if (Math.abs(dx) > 4 || Math.abs(dy) > 4) GRAPH_DRAG.moved = true;
      GRAPH_VIEW.panX = GRAPH_DRAG.origPanX + dx;
      GRAPH_VIEW.panY = GRAPH_DRAG.origPanY + dy;
      _applyStarGraphTransform();
    });

    window.addEventListener("mouseup", () => {
      if (GRAPH_DRAG.dragging && !GRAPH_DRAG.moved && GRAPH_SELECTED_ID) {
        clearStarGraphFocus();
      }
      GRAPH_DRAG.dragging = false;
    });
  }
}

async function exportStarGraphPng() {
  const svg = document.getElementById("starGraphSvg");
  if (!svg) return toast("当前未显示星图");
  try {
    const outW = 1920;
    const aspect = (GRAPH_LAST_SIZE.h || 700) / Math.max(1, GRAPH_LAST_SIZE.w || 1000);
    const outH = Math.round(outW * aspect);
    const clone = svg.cloneNode(true);
    clone.setAttribute("width", String(outW));
    clone.setAttribute("height", String(outH));
    // Inline stroke halo styles for standalone SVG rendering
    const styleEl = document.createElementNS("http://www.w3.org/2000/svg", "style");
    styleEl.textContent = `.sg-node-label,.sg-node-sub{paint-order:stroke;stroke:#0a0d1b;stroke-width:4px;stroke-linejoin:round;}`;
    clone.insertBefore(styleEl, clone.firstChild);

    const imgs = Array.from(clone.querySelectorAll("image"));
    await Promise.all(
      imgs.map(async imgEl => {
        const href = imgEl.getAttribute("href") || imgEl.getAttribute("xlink:href") || "";
        if (!href || href.startsWith("data:")) return;
        try {
          const resp = await fetch(href);
          if (!resp.ok) return;
          const b = await resp.blob();
          const dataUrl = await new Promise((res, rej) => {
            const fr = new FileReader();
            fr.onload = () => res(fr.result);
            fr.onerror = rej;
            fr.readAsDataURL(b);
          });
          imgEl.setAttribute("href", dataUrl);
        } catch {}
      })
    );
    const svgStr = new XMLSerializer().serializeToString(clone);
    const blob = new Blob([svgStr], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement("canvas");
      canvas.width = outW;
      canvas.height = outH;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#090b16";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      const sess = DATA && DATA.active_session;
      const title = (sess && sess.scenario && sess.scenario.name) || (sess && sess.character_name) || "AGY-Tavern";
      ctx.fillStyle = "rgba(243,197,114,0.92)";
      ctx.font = "600 26px 'Microsoft YaHei', sans-serif";
      ctx.fillText(`✦ ${title} · 人物关系星图`, 38, 54);
      ctx.fillStyle = "rgba(180,186,216,0.62)";
      ctx.font = "400 18px system-ui, sans-serif";
      ctx.fillText("Generated by AGY-Tavern v0.3.0", 38, outH - 28);

      URL.revokeObjectURL(url);
      canvas.toBlob(pngBlob => {
        if (!pngBlob) return toast("导出 PNG 失败");
        const fname = `${title.replace(/[^\w\u4e00-\u9fff\-]+/g, "_")}_关系星图.png`;
        if (window.AgyAndroid && typeof window.AgyAndroid.saveBase64File === "function") {
          const reader = new FileReader();
          reader.onload = () => {
            try {
              const dataUrl = String(reader.result || "");
              const idx = dataUrl.indexOf(",");
              const b64 = idx >= 0 ? dataUrl.slice(idx + 1) : dataUrl;
              const ok = window.AgyAndroid.saveBase64File(fname, "image/png", b64);
              if (ok) {
                toast(`📱 高清关系星图已存入系统「下载/AGY-Tavern」目录：${fname}`);
              } else {
                toast("导出 PNG 保存失败");
              }
            } catch (err) {
              toast("导出 PNG 异常：" + (err && err.message ? err.message : err));
            }
          };
          reader.onerror = () => toast("导出 PNG 编码失败");
          reader.readAsDataURL(pngBlob);
          return;
        }
        const pngUrl = URL.createObjectURL(pngBlob);
        const a = document.createElement("a");
        a.href = pngUrl;
        a.download = fname;
        document.body.appendChild(a);
        a.click();
        setTimeout(() => {
          URL.revokeObjectURL(pngUrl);
          a.remove();
        }, 400);
        toast("📸 高清关系星图 PNG 已导出！");
      }, "image/png");
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      toast("导出星图失败");
    };
    img.src = url;
  } catch (e) {
    toast("导出星图失败：" + e.message);
  }
}


/* ==========================================================================
 * AGY-Tavern v0.5.0 — World Tree Node Title/Prose Editor & Safe Branch Ops
 * Exposes `window.WorldTreeUI` + global callbacks for `app.js` integration.
 * ========================================================================== */
(function () {
  "use strict";

  var WT_STYLE_ID = "agyWorldTreeEditStyles";
  var WT_MODAL_ID = "worldTreeActionModal";

  var WT_STATE = {
    inlineNodeId: null,
    inlineLoading: false,
    inlineSaving: false,
    inlineData: null,
    modalOpen: false,
    modalKind: "", // "edit_node" | "rename_branch" | "delete_branch"
    modalSaving: false,
    modalPayload: null,
  };

  function _wtEsc(s) {
    if (typeof esc === "function") return esc(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function _wtEscJs(s) {
    if (typeof escJs === "function") return escJs(String(s == null ? "" : s));
    return String(s == null ? "" : s).replace(/\\/g, "\\\\").replace(/'/g, "\\'");
  }

  function _wtToast(msg) {
    if (typeof toast === "function") toast(msg);
  }

  function _injectWtStyles() {
    if (typeof document === "undefined" || document.getElementById(WT_STYLE_ID)) return;
    var st = document.createElement("style");
    st.id = WT_STYLE_ID;
    st.textContent = [
      ".wt-branch-bar{display:flex;flex-wrap:wrap;gap:7px;align-items:center;margin-bottom:10px;padding:8px 10px;background:var(--bg-sub);border:1px solid var(--border);border-radius:12px;}",
      ".wt-bchip{display:inline-flex;align-items:center;gap:5px;padding:4px 9px;border-radius:9px;font-size:12px;background:var(--bg-elev);border:1px solid var(--border);color:var(--text);}",
      ".wt-bchip.active{border-color:var(--accent);background:var(--accent-soft);font-weight:700;}",
      ".wt-bchip-name{cursor:pointer;background:none;border:none;color:inherit;font:inherit;padding:0;}",
      ".wt-bchip-btn{cursor:pointer;background:none;border:none;color:var(--text-muted);font-size:11.5px;padding:1px 3px;border-radius:5px;}",
      ".wt-bchip-btn:hover{color:var(--text-strong);background:var(--bg-surface-soft);}",
      ".wt-bchip-btn.danger:hover{color:var(--badge-red-fg);background:var(--badge-red-bg);}",
      ".wt-rec-banner{font-size:11.5px;line-height:1.5;padding:7px 10px;border-radius:10px;background:var(--badge-green-bg);border:1px solid var(--badge-green-bd);color:var(--badge-green-fg);}",
      ".wt-inline-box{display:flex;flex-direction:column;gap:8px;padding:10px;border-radius:12px;background:var(--bg-sub);border:1px solid var(--border-strong);}",
      ".wt-inline-box input,.wt-inline-box textarea,.wt-modal-dialog input[type='text'],.wt-modal-dialog textarea{width:100%;box-sizing:border-box;background:var(--bg-input,var(--bg-elev));color:var(--text);border:1px solid var(--border);border-radius:var(--radius-input,12px);padding:8px 11px;font-size:12.5px;font-family:inherit;}",
      ".wt-inline-box textarea,.wt-modal-dialog textarea{resize:vertical;line-height:1.6;}",
      ".wt-modal-backdrop{position:fixed;top:0;right:0;bottom:0;left:0;inset:0;z-index:var(--z-modal,1450);background:var(--bg-backdrop);backdrop-filter:blur(6px);display:none;align-items:center;justify-content:center;padding:16px;}",
      ".wt-modal-backdrop.open{display:flex;}",
      ".wt-modal-dialog{width:min(780px,95vw);max-height:88vh;display:flex;flex-direction:column;background:var(--bg-elev);color:var(--text);border:1px solid var(--border-strong);border-radius:var(--radius-modal,18px);box-shadow:var(--shadow-modal);overflow:hidden;}",
      ".wt-modal-dialog.compact{width:min(460px,94vw);}",
      ".wt-modal-head{min-height:54px;display:flex;align-items:center;justify-content:space-between;gap:10px;padding:14px 20px;border-bottom:1px solid var(--border);background:var(--bg-card);font-weight:700;font-size:15.5px;color:var(--text-strong);}",
      ".wt-modal-body{padding:16px 20px;overflow-y:auto;display:flex;flex-direction:column;gap:11px;font-size:13px;line-height:1.6;}",
      ".wt-modal-foot{display:flex;align-items:center;justify-content:flex-end;gap:8px;padding:12px 20px;border-top:1px solid var(--border);background:var(--bg-card);}",
      ".wt-warn-box{padding:9px 11px;border-radius:10px;background:var(--badge-gold-bg);border:1px solid var(--badge-gold-bd);color:var(--badge-gold-fg);font-size:12px;line-height:1.55;}",
      ".wt-safe-box{padding:8px 11px;border-radius:10px;background:var(--badge-accent-bg);border:1px solid var(--badge-accent-bd);color:var(--text-muted);font-size:12px;line-height:1.55;}",
    ].join("\n");
    document.head.appendChild(st);
  }

  function _ensureWtModal() {
    _injectWtStyles();
    var el = document.getElementById(WT_MODAL_ID);
    if (el) return el;
    el = document.createElement("div");
    el.id = WT_MODAL_ID;
    el.className = "wt-modal-backdrop";
    el.addEventListener("mousedown", function (ev) {
      if (ev.target === el) closeWtModal();
    });
    document.body.appendChild(el);
    return el;
  }

  async function _wtApiPost(url, body) {
    if (typeof api === "function") return await api(url, body);
    var r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    var data = await r.json();
    if (!r.ok || (data && data.error)) throw new Error((data && data.error) || ("HTTP " + r.status));
    return data;
  }

  async function _fetchTreeNodeForEdit(nodeId) {
    try {
      var r = await fetch("/api/session/tree/node?node_id=" + encodeURIComponent(nodeId), { cache: "no-store" });
      if (r.ok) {
        var data = await r.json();
        if (data && data.node) return data.node;
      }
    } catch (_e) {}
    var sess = (typeof DATA !== "undefined" && DATA && DATA.active_session) ? DATA.active_session : null;
    if (sess) {
      var msgHit = (sess.messages || []).find(function (m) { return m.id === nodeId; });
      var tHit = (sess.tree_nodes || []).find(function (n) { return n.id === nodeId; });
      if (tHit || msgHit) {
        return {
          node_id: nodeId,
          floor: (tHit && tHit.floor) || (msgHit && msgHit.floor) || 0,
          role: (tHit && tHit.role) || (msgHit && msgHit.role) || "assistant",
          speaker: (tHit && tHit.speaker) || (msgHit && msgHit.speaker) || "",
          title: (tHit && tHit.title) || (msgHit && msgHit.title) || "",
          content: (msgHit && msgHit.content) || (tHit && tHit.snippet) || "",
          recovered_from_transcript: Boolean(msgHit && msgHit.recovered_prose),
          summary_only: Boolean(msgHit && msgHit.summary_only),
        };
      }
    }
    throw new Error("无法读取节点详情：" + nodeId);
  }

  function closeWtModal() {
    WT_STATE.modalOpen = false;
    WT_STATE.modalKind = "";
    WT_STATE.modalPayload = null;
    WT_STATE.modalSaving = false;
    var el = document.getElementById(WT_MODAL_ID);
    if (el) {
      el.classList.remove("open");
      el.innerHTML = "";
    }
  }

  async function openNodeEditModal(nodeId) {
    var modal = _ensureWtModal();
    var nodeData = await _fetchTreeNodeForEdit(nodeId);
    WT_STATE.modalOpen = true;
    WT_STATE.modalKind = "edit_node";
    WT_STATE.modalPayload = nodeData;
    WT_STATE.modalSaving = false;
    modal.classList.add("open");
    _renderWtModal();
  }

  function openBranchRenameModal(branchName) {
    var b = String(branchName || "").trim();
    if (!b) return;
    if (b === "main") {
      _wtToast("主世界线 (main) 为系统保留根分支，不可重命名");
      return;
    }
    var modal = _ensureWtModal();
    WT_STATE.modalOpen = true;
    WT_STATE.modalKind = "rename_branch";
    WT_STATE.modalPayload = { old_name: b, new_name: b };
    WT_STATE.modalSaving = false;
    modal.classList.add("open");
    _renderWtModal();
    setTimeout(function () {
      var inp = document.getElementById("wtBranchRenameInput");
      if (inp) { inp.focus(); inp.select(); }
    }, 30);
  }

  function openBranchDeleteModal(branchName) {
    var b = String(branchName || "").trim();
    if (!b) return;
    if (b === "main") {
      _wtToast("主世界线 (main) 不可删除");
      return;
    }
    var sess = (typeof DATA !== "undefined" && DATA && DATA.active_session) ? DATA.active_session : null;
    var isActive = Boolean(sess && sess.active_branch === b);
    var modal = _ensureWtModal();
    WT_STATE.modalOpen = true;
    WT_STATE.modalKind = "delete_branch";
    WT_STATE.modalPayload = { branch: b, is_active: isActive, switch_to_main: false };
    WT_STATE.modalSaving = false;
    modal.classList.add("open");
    _renderWtModal();
  }

  async function submitNodeEditModal() {
    if (WT_STATE.modalSaving || !WT_STATE.modalPayload) return;
    var nid = WT_STATE.modalPayload.node_id;
    var tEl = document.getElementById("wtModalNodeTitle");
    var cEl = document.getElementById("wtModalNodeContent");
    var nextTitle = tEl ? tEl.value.trim() : "";
    var nextContent = cEl ? cEl.value : "";
    WT_STATE.modalSaving = true;
    _renderWtModal();
    try {
      await _wtApiPost("/api/session/tree/edit", {
        node_id: nid,
        title: nextTitle,
        content: nextContent,
      });
      if (WT_STATE.inlineNodeId === nid) {
        WT_STATE.inlineNodeId = null;
        WT_STATE.inlineData = null;
      }
      closeWtModal();
      _wtToast("💾 节点标题与正文已永久保存！");
      if (typeof refresh === "function") await refresh(true);
    } catch (err) {
      WT_STATE.modalSaving = false;
      _renderWtModal();
      _wtToast("❌ 保存节点失败：" + (err && err.message ? err.message : err));
    }
  }

  async function submitBranchRenameModal() {
    if (WT_STATE.modalSaving || !WT_STATE.modalPayload) return;
    var oldName = WT_STATE.modalPayload.old_name;
    var inp = document.getElementById("wtBranchRenameInput");
    var newName = inp ? inp.value.trim() : "";
    if (!newName) {
      _wtToast("请输入新的分支名称");
      return;
    }
    WT_STATE.modalSaving = true;
    _renderWtModal();
    try {
      var res = await _wtApiPost("/api/session/branch/rename", {
        old_name: oldName,
        new_name: newName,
      });
      closeWtModal();
      _wtToast("🌿 分支已重命名为：" + (res.branch || newName));
      if (typeof refresh === "function") await refresh(true);
    } catch (err) {
      WT_STATE.modalSaving = false;
      _renderWtModal();
      _wtToast("❌ 重命名分支失败：" + (err && err.message ? err.message : err));
    }
  }

  function toggleDeleteSwitchMain(checked) {
    if (!WT_STATE.modalPayload) return;
    WT_STATE.modalPayload.switch_to_main = Boolean(checked);
    var btn = document.getElementById("wtConfirmDeleteBranchBtn");
    if (btn && WT_STATE.modalPayload.is_active) {
      btn.disabled = !WT_STATE.modalPayload.switch_to_main;
    }
  }

  async function submitBranchDeleteModal() {
    if (WT_STATE.modalSaving || !WT_STATE.modalPayload) return;
    var p = WT_STATE.modalPayload;
    if (p.is_active && !p.switch_to_main) {
      _wtToast("请先勾选「自动切回主世界线 (main)」或先切换到其他分支后再删除");
      return;
    }
    WT_STATE.modalSaving = true;
    _renderWtModal();
    try {
      var res = await _wtApiPost("/api/session/branch/delete", {
        branch: p.branch,
        switch_to_main: Boolean(p.switch_to_main),
      });
      if (typeof SELECTED_TREE_NODE !== "undefined" && res && res.head_id) {
        SELECTED_TREE_NODE = res.head_id;
      }
      closeWtModal();
      _wtToast("🌿 已安全删除分支「" + p.branch + "」（清理独有节点 " + (res.pruned_count || 0) + " 个，共享祖先已完整保留）");
      if (typeof refresh === "function") await refresh(true);
    } catch (err) {
      WT_STATE.modalSaving = false;
      _renderWtModal();
      _wtToast("❌ 删除分支失败：" + (err && err.message ? err.message : err));
    }
  }

  function _renderWtModal() {
    var modal = document.getElementById(WT_MODAL_ID);
    if (!modal || !WT_STATE.modalOpen) return;

    if (WT_STATE.modalKind === "edit_node") {
      var nd = WT_STATE.modalPayload || {};
      var recBanner = nd.recovered_from_transcript
        ? '<div class="wt-rec-banner">✨ 已自动从 Antigravity 对话日志恢复完整长文正文（原节点为摘要/空置快玩模式）。点击保存后将永久固化至当前存档节点并解除 summary_only 占位！</div>'
        : "";
      modal.innerHTML =
        '<div class="wt-modal-dialog" onmousedown="event.stopPropagation()">' +
        '  <div class="wt-modal-head"><span>✏️ 编辑世界树节点 · F' + Number(nd.floor || 0) + " (" + _wtEsc(nd.speaker || nd.role || "") + ')</span><button class="btn sm" type="button" onclick="WorldTreeUI.closeModal()">✕</button></div>' +
        '  <div class="wt-modal-body">' +
        recBanner +
        '    <div style="display:flex;flex-direction:column;gap:4px;">' +
        '      <label style="font-size:11.5px;font-weight:600;color:var(--text-muted);">节点标题（显示在世界树图谱卡片上）</label>' +
        '      <input id="wtModalNodeTitle" type="text" value="' + _wtEsc(nd.title || "") + '" placeholder="输入 4~14 字本楼章节短标题…" />' +
        "    </div>" +
        '    <div style="display:flex;flex-direction:column;gap:4px;">' +
        '      <div style="display:flex;justify-content:space-between;align-items:center;">' +
        '        <label style="font-size:11.5px;font-weight:600;color:var(--text-muted);">完整剧情正文（Active Swipe #' + (Number(nd.active_swipe || 0) + 1) + "/" + Number(nd.swipe_count || 1) + "）</label>" +
        '        <span style="font-size:11px;color:var(--text-muted);">节点 ID: ' + _wtEsc(nd.node_id || "") + "</span>" +
        "      </div>" +
        '      <textarea id="wtModalNodeContent" rows="15" placeholder="输入或修订本楼完整剧情正文…">' + _wtEsc(nd.content || "") + "</textarea>" +
        "    </div>" +
        "  </div>" +
        '  <div class="wt-modal-foot">' +
        '    <button class="btn" type="button" onclick="WorldTreeUI.closeModal()" ' + (WT_STATE.modalSaving ? "disabled" : "") + ">取消</button>" +
        '    <button class="btn primary" type="button" onclick="WorldTreeUI.submitNodeEdit()" ' + (WT_STATE.modalSaving ? "disabled" : "") + ">" + (WT_STATE.modalSaving ? "⏳ 保存中…" : "💾 永久保存修改") + "</button>" +
        "  </div>" +
        "</div>";
      return;
    }

    if (WT_STATE.modalKind === "rename_branch") {
      var rp = WT_STATE.modalPayload || {};
      modal.innerHTML =
        '<div class="wt-modal-dialog compact" onmousedown="event.stopPropagation()">' +
        '  <div class="wt-modal-head"><span>🌿 重命名世界线分支</span><button class="btn sm" type="button" onclick="WorldTreeUI.closeModal()">✕</button></div>' +
        '  <div class="wt-modal-body">' +
        '    <div style="font-size:12px;color:var(--text-muted);">原分支名：<strong>' + _wtEsc(rp.old_name) + "</strong></div>" +
        '    <input id="wtBranchRenameInput" type="text" value="' + _wtEsc(rp.new_name) + '" placeholder="输入新分支名称（支持中文、字母、数字与下划线）…" onkeydown="if(event.key===\'Enter\'){event.preventDefault();WorldTreeUI.submitBranchRename();}" />' +
        "  </div>" +
        '  <div class="wt-modal-foot">' +
        '    <button class="btn" type="button" onclick="WorldTreeUI.closeModal()" ' + (WT_STATE.modalSaving ? "disabled" : "") + ">取消</button>" +
        '    <button class="btn primary" type="button" onclick="WorldTreeUI.submitBranchRename()" ' + (WT_STATE.modalSaving ? "disabled" : "") + ">" + (WT_STATE.modalSaving ? "⏳ 提交中…" : "确认重命名") + "</button>" +
        "  </div>" +
        "</div>";
      return;
    }

    if (WT_STATE.modalKind === "delete_branch") {
      var dp = WT_STATE.modalPayload || {};
      var activeWarn = dp.is_active
        ? '<div class="wt-warn-box">⚠️ <strong>「' + _wtEsc(dp.branch) + '」是当前正在游玩的激活分支！</strong><br/>为防止当前时间线悬空，系统默认拒绝直接删除激活分支。请勾选下方安全切换确认项后继续：' +
          '<label style="display:flex;align-items:center;gap:6px;margin-top:7px;cursor:pointer;color:var(--text);font-weight:600;">' +
          '<input type="checkbox" ' + (dp.switch_to_main ? "checked" : "") + ' onchange="WorldTreeUI.toggleDeleteSwitchMain(this.checked)" /> ☑️ 先自动切回主世界线 (main)，再安全删除此分支</label></div>'
        : "";
      var disableConfirm = WT_STATE.modalSaving || (dp.is_active && !dp.switch_to_main);
      modal.innerHTML =
        '<div class="wt-modal-dialog compact" onmousedown="event.stopPropagation()">' +
        '  <div class="wt-modal-head"><span>🗑️ 安全删除世界线分支</span><button class="btn sm" type="button" onclick="WorldTreeUI.closeModal()">✕</button></div>' +
        '  <div class="wt-modal-body">' +
        '    <div>确定要删除分支 <strong>「' + _wtEsc(dp.branch) + "」</strong> 吗？</div>" +
        '    <div class="wt-safe-box">🔒 <strong>共享祖先无损保护：</strong>仅清理专属于「' + _wtEsc(dp.branch) + '」的独有分叉节点；与 <code>main</code> 主线或任何其他分支共享的公共历史节点绝不会被删除。</div>' +
        activeWarn +
        "  </div>" +
        '  <div class="wt-modal-foot">' +
        '    <button class="btn" type="button" onclick="WorldTreeUI.closeModal()" ' + (WT_STATE.modalSaving ? "disabled" : "") + ">取消</button>" +
        '    <button id="wtConfirmDeleteBranchBtn" class="btn danger" type="button" onclick="WorldTreeUI.submitBranchDelete()" ' + (disableConfirm ? "disabled" : "") + ">" + (WT_STATE.modalSaving ? "⏳ 删除中…" : "🗑️ 确认安全删除") + "</button>" +
        "  </div>" +
        "</div>";
    }
  }

  async function startInlineNodeEdit(nodeId) {
    _injectWtStyles();
    WT_STATE.inlineNodeId = nodeId;
    WT_STATE.inlineLoading = true;
    WT_STATE.inlineData = null;
    if (typeof renderWorldTree === "function") renderWorldTree();
    try {
      WT_STATE.inlineData = await _fetchTreeNodeForEdit(nodeId);
    } catch (err) {
      WT_STATE.inlineNodeId = null;
      _wtToast("❌ 读取节点内容失败：" + (err && err.message ? err.message : err));
    } finally {
      WT_STATE.inlineLoading = false;
      if (typeof renderWorldTree === "function") renderWorldTree();
    }
  }

  function cancelInlineNodeEdit() {
    WT_STATE.inlineNodeId = null;
    WT_STATE.inlineData = null;
    WT_STATE.inlineSaving = false;
    if (typeof renderWorldTree === "function") renderWorldTree();
  }

  async function saveInlineNodeEdit(nodeId) {
    if (WT_STATE.inlineSaving) return;
    var tEl = document.getElementById("wtInlineTitle");
    var cEl = document.getElementById("wtInlineContent");
    var nextTitle = tEl ? tEl.value.trim() : "";
    var nextContent = cEl ? cEl.value : "";
    WT_STATE.inlineSaving = true;
    try {
      await _wtApiPost("/api/session/tree/edit", {
        node_id: nodeId,
        title: nextTitle,
        content: nextContent,
      });
      WT_STATE.inlineNodeId = null;
      WT_STATE.inlineData = null;
      WT_STATE.inlineSaving = false;
      _wtToast("💾 已保存节点修改！");
      if (typeof refresh === "function") await refresh(true);
    } catch (err) {
      WT_STATE.inlineSaving = false;
      _wtToast("❌ 保存失败：" + (err && err.message ? err.message : err));
    }
  }

  async function checkoutTreeBranch(branchName) {
    var b = String(branchName || "").trim();
    if (!b) return;
    if (typeof _guardStreamingSwitch === "function" && _guardStreamingSwitch()) return;
    var curBranch = (window.DATA && DATA.active_session && DATA.active_session.active_branch) || "";
    if (curBranch && curBranch === b) {
      _wtToast("🌿 当前已处于世界线：" + b);
      return;
    }
    if (!window.confirm("确定切换到世界线「" + b + "」吗？\n切换后状态栏与记忆会自动同步为该分支的时间线状态。")) {
      return;
    }
    await _wtApiPost("/api/session/checkout", { branch: b });
    _wtToast("🌿 已切换至世界线：" + b);
    if (typeof refresh === "function") await refresh(true);
  }

  function renderBranchBarHtml(sess) {
    _injectWtStyles();
    var branches = (sess && sess.branches) ? sess.branches : {};
    var names = Object.keys(branches);
    if (!names.length) return "";
    var active = sess.active_branch || "main";
    var chips = names.map(function (bname) {
      var isAct = bname === active;
      var safeJs = _wtEscJs(bname);
      var editBtns = bname !== "main"
        ? '<button class="wt-bchip-btn" type="button" title="重命名此分支" onclick="event.stopPropagation();WorldTreeUI.openBranchRenameModal(\'' + safeJs + '\')">✏️</button>' +
          '<button class="wt-bchip-btn danger" type="button" title="安全删除此分支（保留共享祖先）" onclick="event.stopPropagation();WorldTreeUI.openBranchDeleteModal(\'' + safeJs + '\')">🗑️</button>'
        : "";
      return (
        '<span class="wt-bchip' + (isAct ? " active" : "") + '">' +
        '  <button class="wt-bchip-name" type="button" title="' + (isAct ? "当前激活世界线" : "点击切换到此世界线") + '" onclick="WorldTreeUI.checkoutBranch(\'' + safeJs + '\')">🌿 ' + _wtEsc(bname) + (isAct ? " · 当前" : "") + "</button>" +
        editBtns +
        "</span>"
      );
    }).join("");
    return '<div class="wt-branch-bar"><span style="font-size:11.5px;color:var(--text-muted);font-weight:600;">时间线分支：</span>' + chips + "</div>";
  }

  function renderDetailCardInnerHtml(sel, sess) {
    _injectWtStyles();
    if (!sel) return "";
    var selIdJs = _wtEscJs(sel.id);
    var selCheck = sel.check_result
      ? '<div class="dice-banner">🎲 ' + _wtEsc(sel.check_result.emoji) + " " + _wtEsc(sel.check_result.label) + " (" + sel.check_result.total + "/" + sel.check_result.difficulty + ")</div>"
      : "";
    var bHeads = Array.isArray(sel.branch_heads) ? sel.branch_heads : [];
    var bHeadsHtml = bHeads.length
      ? '<div style="display:flex;flex-wrap:wrap;gap:5px;">' + bHeads.map(function (b) {
          var bJs = _wtEscJs(b);
          var actMark = (sess && sess.active_branch === b) ? " (当前)" : "";
          var ops = b !== "main"
            ? ' <button class="wt-bchip-btn" type="button" title="重命名分支" onclick="WorldTreeUI.openBranchRenameModal(\'' + bJs + '\')">✏️</button>' +
              '<button class="wt-bchip-btn danger" type="button" title="安全删除分支" onclick="WorldTreeUI.openBranchDeleteModal(\'' + bJs + '\')">🗑️</button>'
            : "";
          return '<span class="wt-bchip' + ((sess && sess.active_branch === b) ? " active" : "") + '">🌿 ' + _wtEsc(b + actMark) + ops + "</span>";
        }).join("") + "</div>"
      : "";

    var isInline = WT_STATE.inlineNodeId === sel.id;
    var contentBlock = "";
    if (isInline) {
      if (WT_STATE.inlineLoading) {
        contentBlock = '<div class="wt-inline-box"><div style="font-size:12px;color:var(--text-muted);">⏳ 正在读取完整正文（含 Antigravity 日志恢复检查）…</div></div>';
      } else {
        var nd = WT_STATE.inlineData || { title: sel.title || "", content: sel.snippet || "" };
        contentBlock =
          '<div class="wt-inline-box">' +
          (nd.recovered_from_transcript ? '<div class="wt-rec-banner">✨ 已预填 Antigravity 恢复的完整正文，保存后将永久写入节点！</div>' : "") +
          '  <input id="wtInlineTitle" type="text" value="' + _wtEsc(nd.title || "") + '" placeholder="节点短标题…" />' +
          '  <textarea id="wtInlineContent" rows="8" placeholder="节点完整正文…">' + _wtEsc(nd.content || "") + "</textarea>" +
          '  <div style="display:flex;gap:6px;justify-content:flex-end;">' +
          '    <button class="btn sm" type="button" onclick="WorldTreeUI.cancelInlineEdit()">取消</button>' +
          '    <button class="btn sm" type="button" onclick="WorldTreeUI.openNodeEditModal(\'' + selIdJs + '\')">⛶ 大窗编辑</button>' +
          '    <button class="btn sm primary" type="button" onclick="WorldTreeUI.saveInlineEdit(\'' + selIdJs + '\')">💾 保存</button>' +
          "  </div>" +
          "</div>";
      }
    } else {
      contentBlock =
        (sel.title ? '<div style="font-size:12.5px;font-weight:600;color:var(--gold,#eab96d);">📖 ' + _wtEsc(sel.title) + "</div>" : "") +
        '<div class="tree-snippet">' + _wtEsc(sel.snippet || "（点击「编辑标题与正文」可查看或恢复完整段落）") + "</div>";
    }

    return (
      "<div>" +
      '  <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:6px;">' +
      '    <div style="font-size:15px;font-weight:700;overflow-wrap:anywhere;word-break:break-word;">F' + sel.floor + " · " + _wtEsc(sel.speaker) + "</div>" +
      '    <div style="display:flex;gap:4px;flex-shrink:0;">' +
      '      <button class="btn sm" type="button" title="内联快速编辑标题与正文" onclick="WorldTreeUI.startInlineEdit(\'' + selIdJs + '\')">✏️ 快编</button>' +
      '      <button class="btn sm" type="button" title="打开宽屏弹窗编辑完整长文（自动预填 Antigravity 恢复正文）" onclick="WorldTreeUI.openNodeEditModal(\'' + selIdJs + '\')">📝 全文编辑</button>' +
      "    </div>" +
      "  </div>" +
      '  <div style="font-size:11.5px;color:var(--text-muted);overflow-wrap:anywhere;margin-top:2px;">节点 ID: ' + _wtEsc(sel.id) + " · 好感 " + sel.affection + "/100</div>" +
      "</div>" +
      bHeadsHtml +
      selCheck +
      (sel.location ? '<div class="tag">📍 ' + _wtEsc(sel.location) + "</div>" : "") +
      contentBlock +
      '<div style="display:flex;flex-direction:column;gap:7px;margin-top:auto;">' +
      '  <button class="btn primary" type="button" onclick="jumpTreeNode(\'' + selIdJs + '\')">⚡ 跳跃到此节点继续游玩</button>' +
      '  <button class="btn" type="button" onclick="forkTreeNode(\'' + selIdJs + '\', ' + Number(sel.floor) + ')">🌿 从此节点分叉新世界线</button>' +
      (sel.parent ? '  <button class="btn danger" type="button" onclick="deleteTreeNodeItem(\'' + selIdJs + '\', ' + Number(sel.floor) + ')">🗑️ 删除此节点及后续分支</button>' : "") +
      "</div>"
    );
  }

  function enhanceMountedTree() {
    if (typeof document === "undefined" || typeof DATA === "undefined" || !DATA || !DATA.active_session) return;
    var body = document.getElementById("viewBody");
    if (!body) return;
    var layoutEl = body.querySelector(".tree-layout");
    if (!layoutEl) return;
    var sess = DATA.active_session;
    var nodes = sess.tree_nodes || [];
    if (!nodes.length) return;

    var canvasWrap = layoutEl.querySelector(".tree-canvas-wrap");
    if (canvasWrap && !canvasWrap.querySelector(".wt-branch-bar")) {
      var barHtml = renderBranchBarHtml(sess);
      if (barHtml) canvasWrap.insertAdjacentHTML("afterbegin", barHtml);
    }

    var detailEl = layoutEl.querySelector(".tree-detail");
    if (detailEl && detailEl.getAttribute("data-wt-enhanced") !== "1") {
      var selId = (typeof SELECTED_TREE_NODE !== "undefined" && SELECTED_TREE_NODE) ? SELECTED_TREE_NODE : null;
      var sel = nodes.find(function (n) { return n.id === selId; }) || nodes.find(function (n) { return n.is_head; }) || nodes[0];
      if (sel) {
        detailEl.setAttribute("data-wt-enhanced", "1");
        detailEl.innerHTML = renderDetailCardInnerHtml(sel, sess);
      }
    }
  }

  if (typeof document !== "undefined" && typeof MutationObserver !== "undefined") {
    var _bindObserver = function () {
      var target = document.getElementById("viewBody");
      if (!target || target.dataset.wtObserved) return;
      target.dataset.wtObserved = "1";
      var obs = new MutationObserver(function () {
        if (typeof ACTIVE_TAB !== "undefined" && ACTIVE_TAB !== "worldtree") return;
        enhanceMountedTree();
      });
      obs.observe(target, { childList: true });
    };
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", _bindObserver);
    } else {
      _bindObserver();
    }
  }

  var WorldTreeUI = {
    openNodeEditModal: openNodeEditModal,
    submitNodeEdit: submitNodeEditModal,
    startInlineEdit: startInlineNodeEdit,
    cancelInlineEdit: cancelInlineNodeEdit,
    saveInlineEdit: saveInlineNodeEdit,
    openBranchRenameModal: openBranchRenameModal,
    submitBranchRename: submitBranchRenameModal,
    openBranchDeleteModal: openBranchDeleteModal,
    toggleDeleteSwitchMain: toggleDeleteSwitchMain,
    submitBranchDelete: submitBranchDeleteModal,
    checkoutBranch: checkoutTreeBranch,
    closeModal: closeWtModal,
    renderBranchBarHtml: renderBranchBarHtml,
    renderDetailCardInnerHtml: renderDetailCardInnerHtml,
    enhanceMountedTree: enhanceMountedTree,
  };

  window.WorldTreeUI = WorldTreeUI;
  window.openTreeNodeEditModal = openNodeEditModal;
  window.openTreeBranchRenameModal = openBranchRenameModal;
  window.openTreeBranchDeleteModal = openBranchDeleteModal;
})();

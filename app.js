(() => {
  const STORAGE_KEY = "garmin_sub140_plan_override_v1";
  const WEIGHT_KEY = "garmin_sub140_weight_kg_v1";

  if (!window.DASHBOARD_DATA) {
    document.body.innerHTML =
      '<div style="padding:40px;color:#e2e8f0;font-family:sans-serif;">找不到 data.js，請先在終端機執行 <code>python update_dashboard.py</code>。</div>';
    return;
  }

  let data = JSON.parse(JSON.stringify(window.DASHBOARD_DATA));
  let activeWeekIdx = 0;
  let activeRunFilter = "all";
  let showAllRuns = false;
  let editingTarget = null; // { weekIdx, dayIdx }
  let hasLocalOverride = false;

  const TYPE_LABELS = {
    easy: "基礎輕鬆跑",
    long: "長距離有氧",
    tempo: "品質課",
    strength: "下肢肌力",
    rest: "休息日",
  };

  // Load localStorage plan edits if newer or present
  function loadLocalPlanOverride() {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed && parsed.weeks) {
          data.plan = parsed;
          hasLocalOverride = true;
        }
      }
    } catch (e) {
      console.warn("Failed to read local plan override:", e);
    }
  }

  function saveLocalPlanOverride() {
    data.plan.profile.last_updated = new Date().toISOString().slice(0, 10);
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data.plan));
    hasLocalOverride = true;
    updateOverrideUI();
  }

  function updateOverrideUI() {
    document.getElementById("unsavedBadge").classList.toggle("hidden", !hasLocalOverride);
    document.getElementById("resetLocalBtn").classList.toggle("hidden", !hasLocalOverride);
  }

  function fmtPace(sec) {
    if (!sec || sec <= 0) return "--";
    let m = Math.floor(sec / 60);
    let s = Math.round(sec % 60);
    if (s === 60) { m += 1; s = 0; }
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function fmtHms(sec) {
    if (!sec || sec <= 0) return "--";
    sec = Math.round(sec);
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    return h > 0
      ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
      : `${m}:${String(s).padStart(2, "0")}`;
  }

  function fmtDuration(sec) {
    if (!sec) return "--";
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  // Tooltip helpers
  const tooltipEl = document.getElementById("chartTooltip");
  function showTooltip(evt, html) {
    tooltipEl.innerHTML = html;
    tooltipEl.classList.remove("hidden");
    const pad = 14;
    let x = evt.clientX + pad;
    let y = evt.clientY - 12;
    const rect = tooltipEl.getBoundingClientRect();
    if (x + rect.width > window.innerWidth - 10) x = evt.clientX - rect.width - pad;
    if (y + rect.height > window.innerHeight - 10) y = window.innerHeight - rect.height - 10;
    tooltipEl.style.left = `${x}px`;
    tooltipEl.style.top = `${Math.max(10, y)}px`;
  }
  function hideTooltip() {
    tooltipEl.classList.add("hidden");
  }

  // Render Header & Boss Card
  function renderHeaderAndBoss() {
    const { summary, plan } = data;
    const p = plan.profile;
    document.getElementById("goalTitle").textContent = p.goal_title;
    document.getElementById("dataFreshness").textContent =
      `最新活動：${summary.latest_activity_date}（共 ${summary.total_runs} 跑）`;
    document.getElementById("modeBadge").textContent = p.current_mode;
    document.getElementById("rivalTimeText").textContent = p.rival_net_time;
    document.getElementById("rivalPaceText").textContent = p.rival_pace;
    document.getElementById("priorityNote").textContent =
      `${p.primary_priority} · ${p.equipment_notes}`;

    document.getElementById("estHmTime").textContent = summary.est_hm_time || "--";
    document.getElementById("estHmPace").textContent = `${summary.est_hm_pace || "--"} /km`;
    document.getElementById("est10kTime").textContent = summary.est_10k_time || "--";

    if (summary.gap_to_rival_sec != null) {
      const gap = summary.gap_to_rival_sec;
      const gapEl = document.getElementById("gapToRival");
      if (gap <= 0) {
        gapEl.textContent = `已超越 ${fmtHms(Math.abs(gap))}!`;
        gapEl.className = "text-emerald";
      } else {
        gapEl.textContent = `+${fmtHms(gap)}`;
        gapEl.className = "text-amber";
      }
      // Progress bar from 2:15:00 (8100s) -> 1:39:54 (5994s)
      const baseline = 8100;
      const target = p.rival_net_sec;
      const pct = Math.max(0, Math.min(100, ((baseline - summary.est_hm_sec) / (baseline - target)) * 100));
      document.getElementById("bossProgressBar").style.width = `${pct.toFixed(1)}%`;
      document.getElementById("progressPctLabel").textContent = `破 100 進度 ${pct.toFixed(0)}%`;
    }
  }

  // Render KPIs
  function renderKPIs() {
    const { summary } = data;
    const tw = summary.this_week;
    const pw = summary.prev_week;
    if (tw) {
      document.getElementById("kpiWeekDist").textContent = `${tw.dist_adjusted} km`;
      const diff = pw ? (tw.dist_adjusted - pw.dist_adjusted).toFixed(1) : null;
      const diffStr = diff !== null ? `（較上週 ${Number(diff) >= 0 ? "+" : ""}${diff} km）` : "";
      document.getElementById("kpiWeekSub").textContent =
        `${tw.start.slice(5)}~${tw.end.slice(5)} · ${tw.runs} 跑 · 均速 ${tw.avg_pace}${diffStr}`;
    }

    document.getElementById("kpiEf").textContent = summary.latest_ef ? summary.latest_ef.toFixed(3) : "--";
    document.getElementById("kpiEfSub").textContent =
      `自 2026-04 (${summary.first_ef}) 累計提升 ${summary.ef_gain_pct >= 0 ? "+" : ""}${summary.ef_gain_pct}%`;

    const h30 = summary.hr_dist_30d;
    const easyPct = h30 && h30.total ? Math.round((h30.easy / h30.total) * 100) : 0;
    document.getElementById("kpiEasyPct").textContent = `${easyPct}%`;
    document.getElementById("kpiCadenceSub").textContent =
      `目標 ≥70%（≤140 bpm）· 近 30 天均步頻 ${summary.recent_30d_cadence || "--"} spm`;

    if (summary.longest_run) {
      document.getElementById("kpiLongest").textContent = `${summary.longest_run.dist} km`;
      document.getElementById("kpiTotalKm").textContent =
        `PB ${summary.longest_run.date} (${summary.longest_run.pace}/km) · 累計 ${summary.total_run_km_adjusted} km`;
    }
  }

  // Render Schedule Tabs & Cards
  function renderSchedule() {
    const weeks = data.plan.weeks || [];
    if (activeWeekIdx >= weeks.length) activeWeekIdx = Math.max(0, weeks.length - 1);

    const tabsEl = document.getElementById("weekTabs");
    tabsEl.innerHTML = weeks
      .map(
        (w, i) =>
          `<button class="tab-btn ${i === activeWeekIdx ? "active" : ""}" data-widx="${i}">${w.label}</button>`
      )
      .join("");
    tabsEl.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeWeekIdx = Number(btn.dataset.widx);
        renderSchedule();
      });
    });

    const week = weeks[activeWeekIdx];
    if (!week) return;

    // Compute planned vs actual km in this week
    let plannedKm = 0;
    let actualKm = 0;
    let actualRuns = 0;
    week.days.forEach((d) => {
      plannedKm += Number(d.target_km || 0);
      const matched = data.runs_by_date[d.date] || [];
      matched.forEach((r) => {
        actualKm += r.dist < 0.5 && r.est_dist ? r.est_dist : r.dist;
        actualRuns += 1;
      });
    });

    document.getElementById("weekMetaBar").innerHTML = `
      <div>
        <strong>🎯 本週主軸：</strong>${week.theme}
      </div>
      <div>
        計畫跑量 <strong class="text-cyan">${plannedKm.toFixed(1)} km</strong>
        &nbsp;｜&nbsp;
        已實跑 <strong class="text-emerald">${actualKm.toFixed(1)} km（${actualRuns} 跑）</strong>
      </div>
    `;

    const gridEl = document.getElementById("scheduleGrid");
    gridEl.innerHTML = week.days
      .map((d, dIdx) => {
        const matched = data.runs_by_date[d.date] || [];
        const effectiveStatus = matched.length > 0 && d.status === "pending" ? "done" : d.status;
        const statusText =
          effectiveStatus === "done" ? "✓ 已完成" : effectiveStatus === "skipped" ? "✕ 略過" : "○ 待完成";

        const actualHtml = matched
          .map((r) => {
            const distShow = r.dist < 0.5 && r.est_dist ? `~${r.est_dist}` : r.dist;
            return `<div class="actual-run-box">
              <strong>Garmin 實測：${distShow} km</strong><br/>
              配速 ${r.pace} · 心率 ${r.avg_hr || "--"} · TE ${r.te || "--"}
            </div>`;
          })
          .join("");

        return `
          <div class="day-card type-${d.type} status-${effectiveStatus}" data-didx="${dIdx}">
            <div class="day-top">
              <span class="day-date-num">${d.dow} ${d.date.slice(5)}</span>
              <span class="status-dot ${effectiveStatus}">${statusText}</span>
            </div>
            <span class="badge badge-${d.type}">${TYPE_LABELS[d.type] || d.type}</span>
            <div class="day-title">${d.title}</div>
            <div class="day-metrics">
              ${d.target_km > 0 ? `<span>📏 ${d.target_km} km / ${d.target_min} 分</span>` : d.target_min > 0 ? `<span>⏱ ${d.target_min} 分鐘</span>` : ""}
              ${d.target_hr && d.target_hr !== "—" ? `<span>❤️ ${d.target_hr} bpm</span>` : ""}
              ${d.target_pace && d.target_pace !== "—" ? `<span>⚡ ${d.target_pace} /km</span>` : ""}
            </div>
            <div class="day-notes">${d.notes || ""}</div>
            ${actualHtml}
          </div>
        `;
      })
      .join("");

    gridEl.querySelectorAll(".day-card").forEach((card) => {
      card.addEventListener("click", () => {
        openEditModal(activeWeekIdx, Number(card.dataset.didx));
      });
    });
  }

  // Render Monthly EF Line/Area Chart (Pure SVG)
  function renderEfChart() {
    const wrap = document.getElementById("efChartWrap");
    const items = (data.monthly || []).filter((m) => m.avg_ef != null);
    if (items.length === 0) {
      wrap.innerHTML = '<p class="muted">尚無資料</p>';
      return;
    }
    const W = 540, H = 240;
    const pad = { top: 24, right: 24, bottom: 34, left: 46 };
    const cw = W - pad.left - pad.right;
    const ch = H - pad.top - pad.bottom;

    const efs = items.map((i) => i.avg_ef);
    const minY = Math.floor((Math.min(...efs) - 0.04) * 20) / 20;
    const maxY = Math.ceil((Math.max(...efs) + 0.04) * 20) / 20;

    const xOf = (idx) => pad.left + (items.length === 1 ? cw / 2 : (idx / (items.length - 1)) * cw);
    const yOf = (val) => pad.top + ch - ((val - minY) / (maxY - minY || 1)) * ch;

    const pts = items.map((m, i) => `${xOf(i).toFixed(1)},${yOf(m.avg_ef).toFixed(1)}`);
    const linePath = `M ${pts.join(" L ")}`;
    const areaPath = `${linePath} L ${xOf(items.length - 1).toFixed(1)},${pad.top + ch} L ${xOf(0).toFixed(1)},${pad.top + ch} Z`;

    const gridLines = [];
    const steps = 4;
    for (let s = 0; s <= steps; s++) {
      const val = minY + ((maxY - minY) * s) / steps;
      const y = yOf(val);
      gridLines.push(`
        <line x1="${pad.left}" y1="${y}" x2="${W - pad.right}" y2="${y}" stroke="rgba(148,163,184,0.14)" stroke-dasharray="3,4"/>
        <text x="${pad.left - 8}" y="${y + 4}" text-anchor="end" fill="#94a3b8" font-size="11">${val.toFixed(2)}</text>
      `);
    }

    const circles = items
      .map((m, i) => {
        const cx = xOf(i);
        const cy = yOf(m.avg_ef);
        return `
          <g class="ef-point" data-idx="${i}" style="cursor:pointer;">
            <circle cx="${cx}" cy="${cy}" r="14" fill="transparent"/>
            <circle cx="${cx}" cy="${cy}" r="5" fill="#10b981" stroke="#0b1020" stroke-width="2"/>
            <text x="${cx}" y="${cy - 10}" text-anchor="middle" fill="#a7f3d0" font-size="10.5" font-weight="600">${m.avg_ef.toFixed(2)}</text>
            <text x="${cx}" y="${H - 10}" text-anchor="middle" fill="#94a3b8" font-size="11">${m.month.slice(2)}</text>
          </g>
        `;
      })
      .join("");

    wrap.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">
        <defs>
          <linearGradient id="efGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#10b981" stop-opacity="0.35"/>
            <stop offset="100%" stop-color="#10b981" stop-opacity="0.01"/>
          </linearGradient>
        </defs>
        ${gridLines.join("")}
        <path d="${areaPath}" fill="url(#efGrad)"/>
        <path d="${linePath}" fill="none" stroke="#10b981" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
        ${circles}
      </svg>
    `;

    wrap.querySelectorAll(".ef-point").forEach((el) => {
      const m = items[Number(el.dataset.idx)];
      el.addEventListener("mousemove", (e) => {
        showTooltip(
          e,
          `<strong>${m.month}</strong><br/>
           有氧效率 EF：<strong>${m.avg_ef.toFixed(3)}</strong><br/>
           月跑量：${m.dist_adjusted} km（${m.runs} 跑）<br/>
           均速：${m.avg_pace}/km · 均心率：${m.avg_hr}<br/>
           均步頻：${m.avg_cadence || "--"} spm`
        );
      });
      el.addEventListener("mouseleave", hideTooltip);
    });
  }

  // Render Weekly Volume Bar Chart (Pure SVG)
  function renderWeeklyChart() {
    const wrap = document.getElementById("weeklyChartWrap");
    const items = data.weekly || [];
    if (items.length === 0) return;

    const W = 540, H = 240;
    const pad = { top: 22, right: 18, bottom: 34, left: 40 };
    const cw = W - pad.left - pad.right;
    const ch = H - pad.top - pad.bottom;

    const maxVal = Math.max(30, ...items.map((w) => w.dist_adjusted)) * 1.1;
    const barGap = 6;
    const barW = Math.max(10, cw / items.length - barGap);
    const yOf = (val) => pad.top + ch - (val / maxVal) * ch;

    const gridLines = [0, 10, 20, 30].filter((v) => v <= maxVal).map((v) => {
      const y = yOf(v);
      return `
        <line x1="${pad.left}" y1="${y}" x2="${W - pad.right}" y2="${y}" stroke="rgba(148,163,184,0.12)"/>
        <text x="${pad.left - 6}" y="${y + 4}" text-anchor="end" fill="#94a3b8" font-size="10.5">${v}</text>
      `;
    });

    const targetY = yOf(25);
    const bars = items
      .map((w, i) => {
        const x = pad.left + i * (barW + barGap) + barGap / 2;
        const y = yOf(w.dist_adjusted);
        const h = Math.max(2, pad.top + ch - y);
        const fill = w.quality_runs > 0 ? "#38bdf8" : "#10b981";
        const showLabel = i % 2 === 1 || i === items.length - 1;
        return `
          <g class="wk-bar" data-idx="${i}" style="cursor:pointer;">
            <rect x="${x}" y="${y}" width="${barW}" height="${h}" rx="4" fill="${fill}" opacity="${i === items.length - 1 ? 1 : 0.82}"/>
            ${showLabel ? `<text x="${x + barW / 2}" y="${H - 10}" text-anchor="middle" fill="#94a3b8" font-size="10">${w.label}</text>` : ""}
          </g>
        `;
      })
      .join("");

    wrap.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">
        ${gridLines.join("")}
        <line x1="${pad.left}" y1="${targetY}" x2="${W - pad.right}" y2="${targetY}" stroke="#f59e0b" stroke-width="1.4" stroke-dasharray="5,4"/>
        <text x="${W - pad.right}" y="${targetY - 5}" text-anchor="end" fill="#fcd34d" font-size="10">25 km</text>
        ${bars}
      </svg>
    `;

    wrap.querySelectorAll(".wk-bar").forEach((el) => {
      const w = items[Number(el.dataset.idx)];
      el.addEventListener("mousemove", (e) => {
        showTooltip(
          e,
          `<strong>${w.start} ~ ${w.end}</strong><br/>
           跑量：<strong>${w.dist_adjusted} km</strong>（${w.runs} 跑 / ${w.time_min} 分）<br/>
           均速：${w.avg_pace}/km · 均心率：${w.avg_hr || "--"}<br/>
           品質課：${w.quality_runs} 次<br/>
           心率分佈 (輕/灰/高)：${w.hr_easy}/${w.hr_grey}/${w.hr_hard}`
        );
      });
      el.addEventListener("mouseleave", hideTooltip);
    });
  }

  // Render HR Polarization & Zones
  function renderHrAndZones() {
    const { summary, plan } = data;
    const renderBar = (label, b) => {
      const tot = b.total || 1;
      const pE = Math.round((b.easy / tot) * 100);
      const pG = Math.round((b.grey / tot) * 100);
      const pH = Math.max(0, 100 - pE - pG);
      return `
        <div>
          <div class="hr-row-label">
            <strong>${label}（n=${b.total}）</strong>
            <span class="muted">輕鬆 ${pE}% · 灰區 ${pG}% · 高強 ${pH}%</span>
          </div>
          <div class="stacked-bar">
            ${pE > 0 ? `<div class="seg-easy" style="width:${pE}%">${pE >= 12 ? pE + "%" : ""}</div>` : ""}
            ${pG > 0 ? `<div class="seg-grey" style="width:${pG}%">${pG >= 12 ? pG + "%" : ""}</div>` : ""}
            ${pH > 0 ? `<div class="seg-hard" style="width:${pH}%">${pH >= 12 ? pH + "%" : ""}</div>` : ""}
          </div>
        </div>
      `;
    };

    document.getElementById("hrZoneComparison").innerHTML = `
      ${renderBar("近 30 天跑步", summary.hr_dist_30d)}
      ${renderBar("歷史全部跑步", summary.hr_dist_all)}
      <div class="hr-legend">
        <span><i class="legend-dot" style="background:var(--emerald)"></i>輕鬆區 ≤140 bpm（目標佔大宗）</span>
        <span><i class="legend-dot" style="background:var(--amber)"></i>灰色地帶 141–150 bpm（盡量縮減）</span>
        <span><i class="legend-dot" style="background:var(--rose)"></i>中高強度 &gt;150 bpm（留給品質課）</span>
      </div>
    `;

    document.getElementById("zonesList").innerHTML = (plan.zones || [])
      .map(
        (z) => `
        <div class="zone-item">
          <div>
            <strong>${z.name}</strong>
            <small>${z.purpose}</small>
          </div>
          <div class="zone-right">
            <strong class="text-cyan">${z.hr_max ? `${z.hr_min}–${z.hr_max} bpm` : "徒手肌力"}</strong><br/>
            <small>${z.pace}</small>
          </div>
        </div>
      `
      )
      .join("");
  }

  // Render Roadmap & Reviews
  function renderRoadmapAndReviews() {
    const { plan } = data;
    document.getElementById("roadmapList").innerHTML = (plan.milestones || [])
      .map(
        (m) => `
        <div class="roadmap-item ${m.status === "active" ? "active" : ""}">
          <div class="roadmap-top">
            <h4>${m.phase}：${m.title}</h4>
            <span class="pill ${m.status === "active" ? "pill-emerald" : "pill-cyan"}">${m.period}</span>
          </div>
          <div style="font-size:0.82rem;">🎯 <strong>${m.target}</strong> · ${m.weekly_km}</div>
          <p>${m.notes}</p>
        </div>
      `
      )
      .join("");

    const reviews = [...(plan.reviews || [])].reverse();
    document.getElementById("reviewsList").innerHTML = reviews
      .map(
        (rv) => `
        <div class="review-card">
          <div class="review-head">
            <span>${rv.week_label}</span>
            <span>${rv.date}</span>
          </div>
          <p>${rv.summary}</p>
          <p class="review-focus">👉 下週重點：${rv.focus_next}</p>
        </div>
      `
      )
      .join("");
  }

  // Render Nutrition & Fueling Section
  function renderNutrition() {
    const nut = data.plan.nutrition || window.DASHBOARD_DATA.plan.nutrition;
    if (!nut) return;

    const savedW = parseFloat(localStorage.getItem(WEIGHT_KEY));
    const weightInput = document.getElementById("weightInput");
    const w = !isNaN(savedW) && savedW >= 35 ? savedW : nut.default_weight_kg || 65;
    if (document.activeElement !== weightInput) {
      weightInput.value = w;
    }

    document.getElementById("nutritionContextNote").textContent = nut.context_note || "";

    const renderMacros = (kg) => {
      const protLo = Math.round(kg * 1.4);
      const protHi = Math.round(kg * 1.6);
      const carbEasyLo = Math.round(kg * 3.5);
      const carbEasyHi = Math.round(kg * 4.5);
      const carbHardLo = Math.round(kg * 5.0);
      const carbHardHi = Math.round(kg * 6.0);
      const waterLo = Math.round(kg * 35);
      const waterHi = Math.round(kg * 40);

      document.getElementById("macroTargetsGrid").innerHTML = `
        <div class="macro-card">
          <span>每日蛋白質（跑步＋分腿蹲）</span>
          <strong class="text-emerald">${protLo} – ${protHi} g</strong>
          <small>1.4–1.6 g/kg · 均分 3–4 餐吸收最佳</small>
        </div>
        <div class="macro-card">
          <span>輕鬆跑 / 休息日碳水</span>
          <strong class="text-cyan">${carbEasyLo} – ${carbEasyHi} g</strong>
          <small>3.5–4.5 g/kg · 維持健康體態與日常能量</small>
        </div>
        <div class="macro-card">
          <span>品質課 / 長跑日碳水</span>
          <strong class="text-amber">${carbHardLo} – ${carbHardHi} g</strong>
          <small>5–6 g/kg · 確保閾值與長距離尾段不掉速</small>
        </div>
        <div class="macro-card">
          <span>基礎日飲水（不含運動補水）</span>
          <strong style="color:#bae6fd">${(waterLo / 1000).toFixed(1)} – ${(waterHi / 1000).toFixed(1)} L</strong>
          <small>35–40 ml/kg · 悶熱跑日另加 500–800 ml</small>
        </div>
      `;
    };

    renderMacros(w);

    const colorToBadge = {
      emerald: "badge-easy",
      amber: "badge-long",
      violet: "badge-strength",
      cyan: "pill-cyan",
    };

    document.getElementById("nutritionDaysGrid").innerHTML = (nut.day_strategies || [])
      .map(
        (d) => `
        <div class="nut-day-card">
          <span class="badge ${colorToBadge[d.color] || "badge-easy"}">${d.badge}</span>
          <h4>${d.title}</h4>
          <ul>${(d.items || []).map((it) => `<li>${it}</li>`).join("")}</ul>
        </div>
      `
      )
      .join("");

    document.getElementById("supplementsGrid").innerHTML = (nut.supplements || [])
      .map(
        (s) => `
        <div class="supp-card">
          <div class="supp-top">
            <strong>${s.name}</strong>
            <span class="badge ${s.tier_type === "emerald" ? "badge-easy" : s.tier_type === "cyan" ? "pill-cyan" : "badge-long"}">${s.tier}</span>
          </div>
          <div class="supp-dose">建議劑量：${s.dosage}</div>
          <p>${s.reason}</p>
        </div>
      `
      )
      .join("");
  }

  document.getElementById("weightInput").addEventListener("input", (e) => {
    const val = parseFloat(e.target.value);
    if (!isNaN(val) && val >= 35 && val <= 150) {
      localStorage.setItem(WEIGHT_KEY, String(val));
      renderNutrition();
    }
  });

  // Render Runs Table
  function renderRunsTable() {
    let runs = data.runs || [];
    if (activeRunFilter === "base") {
      runs = runs.filter((r) => r.category === "base" || r.category === "general");
    } else if (activeRunFilter === "quality") {
      runs = runs.filter((r) => ["tempo", "threshold", "speed"].includes(r.category));
    } else if (activeRunFilter === "anomaly") {
      runs = runs.filter((r) => r.is_anomaly);
    }

    const visible = showAllRuns ? runs : runs.slice(0, 15);
    document.getElementById("runsTableBody").innerHTML = visible
      .map((r) => {
        let statusBadge = '<span class="badge badge-easy">正常</span>';
        if (r.is_anomaly) {
          statusBadge = `<span class="badge badge-tempo" title="${r.anomaly_reason || "異常"}">⚠ 異常</span>`;
        } else if (r.avg_hr && r.avg_hr <= 140) {
          statusBadge = '<span class="badge badge-easy">輕鬆達標</span>';
        } else if (r.avg_hr && r.avg_hr > 150) {
          statusBadge = '<span class="badge badge-long">偏高強度</span>';
        }
        const distTxt = r.dist < 0.5 && r.est_dist ? `0.00 (~${r.est_dist})` : r.dist.toFixed(2);
        return `
          <tr class="${r.is_anomaly ? "row-anomaly" : ""}">
            <td>${r.date}</td>
            <td>${r.title}</td>
            <td><strong>${distTxt}</strong></td>
            <td>${fmtDuration(r.time_s)}</td>
            <td>${r.pace}</td>
            <td>${r.avg_hr ?? "--"} / ${r.max_hr ?? "--"}</td>
            <td>${r.cadence ?? "--"}</td>
            <td>${r.te ?? "--"}</td>
            <td class="text-emerald">${r.ef ? r.ef.toFixed(3) : "--"}</td>
            <td>${statusBadge}</td>
          </tr>
        `;
      })
      .join("");

    const btn = document.getElementById("toggleMoreRunsBtn");
    if (runs.length <= 15) {
      btn.classList.add("hidden");
    } else {
      btn.classList.remove("hidden");
      btn.textContent = showAllRuns ? "收合為近 15 筆" : `顯示全部 ${runs.length} 筆紀錄`;
    }
  }

  // Modal: Edit Day
  const editModal = document.getElementById("editModal");
  function openEditModal(wIdx, dIdx) {
    editingTarget = { wIdx, dIdx };
    const day = data.plan.weeks[wIdx].days[dIdx];
    document.getElementById("modalTitle").textContent = `編輯課表：${day.date}（${day.dow}）`;
    document.getElementById("editType").value = day.type;
    document.getElementById("editStatus").value = day.status || "pending";
    document.getElementById("editTitle").value = day.title;
    document.getElementById("editKm").value = day.target_km ?? 0;
    document.getElementById("editMin").value = day.target_min ?? 0;
    document.getElementById("editHr").value = day.target_hr || "";
    document.getElementById("editPace").value = day.target_pace || "";
    document.getElementById("editNotes").value = day.notes || "";
    editModal.classList.remove("hidden");
  }
  function closeEditModal() {
    editModal.classList.add("hidden");
    editingTarget = null;
  }

  document.getElementById("editDayForm").addEventListener("submit", (e) => {
    e.preventDefault();
    if (!editingTarget) return;
    const day = data.plan.weeks[editingTarget.wIdx].days[editingTarget.dIdx];
    day.type = document.getElementById("editType").value;
    day.status = document.getElementById("editStatus").value;
    day.title = document.getElementById("editTitle").value.trim();
    day.target_km = parseFloat(document.getElementById("editKm").value) || 0;
    day.target_min = parseInt(document.getElementById("editMin").value, 10) || 0;
    day.target_hr = document.getElementById("editHr").value.trim() || "—";
    day.target_pace = document.getElementById("editPace").value.trim() || "—";
    day.notes = document.getElementById("editNotes").value.trim();
    saveLocalPlanOverride();
    closeEditModal();
    renderSchedule();
  });
  document.getElementById("closeModalBtn").addEventListener("click", closeEditModal);
  document.getElementById("cancelModalBtn").addEventListener("click", closeEditModal);

  // Add New Week Button
  document.getElementById("addWeekBtn").addEventListener("click", () => {
    const weeks = data.plan.weeks;
    const last = weeks[weeks.length - 1];
    const start = new Date(last.end_date + "T00:00:00");
    start.setDate(start.getDate() + 1);
    const dows = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"];
    const template = last.days;
    const newDays = dows.map((dow, i) => {
      const dt = new Date(start);
      dt.setDate(start.getDate() + i);
      const iso = dt.toISOString().slice(0, 10);
      const ref = template[i] || { type: "rest", title: "休息", target_km: 0, target_min: 0, target_hr: "—", target_pace: "—", notes: "" };
      return { ...ref, date: iso, dow, status: "pending" };
    });
    const endIso = newDays[6].date;
    const startIso = newDays[0].date;
    weeks.push({
      week_id: `W-${weeks.length + 1}`,
      label: `第 ${weeks.length + 1} 週（${startIso.slice(5).replace("-", "/")} – ${endIso.slice(5).replace("-", "/")}）`,
      start_date: startIso,
      end_date: endIso,
      theme: "自訂延續週（可點擊各日編修）",
      target_km: last.target_km,
      days: newDays,
    });
    activeWeekIdx = weeks.length - 1;
    saveLocalPlanOverride();
    renderSchedule();
  });

  // Add Review Modal
  const reviewModal = document.getElementById("reviewModal");
  document.getElementById("addReviewBtn").addEventListener("click", () => {
    document.getElementById("revDate").value = new Date().toISOString().slice(0, 10);
    document.getElementById("revLabel").value = "";
    document.getElementById("revSummary").value = "";
    document.getElementById("revFocus").value = "";
    reviewModal.classList.remove("hidden");
  });
  const closeRev = () => reviewModal.classList.add("hidden");
  document.getElementById("closeReviewModalBtn").addEventListener("click", closeRev);
  document.getElementById("cancelReviewModalBtn").addEventListener("click", closeRev);
  document.getElementById("reviewForm").addEventListener("submit", (e) => {
    e.preventDefault();
    data.plan.reviews.push({
      date: document.getElementById("revDate").value,
      week_label: document.getElementById("revLabel").value.trim(),
      summary: document.getElementById("revSummary").value.trim(),
      focus_next: document.getElementById("revFocus").value.trim(),
    });
    saveLocalPlanOverride();
    closeRev();
    renderRoadmapAndReviews();
  });

  // Export training_plan.json
  document.getElementById("exportPlanBtn").addEventListener("click", () => {
    const blob = new Blob([JSON.stringify(data.plan, null, 2)], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "training_plan.json";
    a.click();
    URL.revokeObjectURL(url);
  });

  // Reset local edits
  document.getElementById("resetLocalBtn").addEventListener("click", () => {
    if (confirm("確定要放棄瀏覽器內的暫存修改，還原為本機檔案的課表嗎？")) {
      localStorage.removeItem(STORAGE_KEY);
      data.plan = JSON.parse(JSON.stringify(window.DASHBOARD_DATA.plan));
      hasLocalOverride = false;
      updateOverrideUI();
      renderAll();
    }
  });

  // Run table filters
  document.querySelectorAll("#runFilters .filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#runFilters .filter-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      activeRunFilter = btn.dataset.filter;
      showAllRuns = false;
      renderRunsTable();
    });
  });

  document.getElementById("toggleMoreRunsBtn").addEventListener("click", () => {
    showAllRuns = !showAllRuns;
    renderRunsTable();
  });

  // In-browser CSV instant preview parser
  function parseCsvText(text) {
    const rows = [];
    let row = [];
    let field = "";
    let inQuotes = false;
    text = text.replace(/^\uFEFF/, "");
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (inQuotes) {
        if (c === '"' && text[i + 1] === '"') {
          field += '"';
          i++;
        } else if (c === '"') {
          inQuotes = false;
        } else {
          field += c;
        }
      } else {
        if (c === '"') inQuotes = true;
        else if (c === ",") { row.push(field); field = ""; }
        else if (c === "\n") { row.push(field.replace(/\r$/, "")); rows.push(row); row = []; field = ""; }
        else field += c;
      }
    }
    if (field || row.length) { row.push(field.replace(/\r$/, "")); rows.push(row); }
    const header = rows[0] || [];
    return rows.slice(1).filter((r) => r.length >= 5).map((r) => {
      const obj = {};
      header.forEach((h, idx) => (obj[h.trim()] = (r[idx] || "").trim()));
      return obj;
    });
  }

  function recomputeFromCsv(csvText) {
    const raw = parseCsvText(csvText);
    const pf = (v) => (!v || v === "--" ? null : parseFloat(v.replace(/[,']/g, "")));
    const pt = (v) => {
      if (!v || v === "--") return null;
      const p = v.split(":").map(Number);
      if (p.some(isNaN)) return null;
      return p.length === 3 ? p[0] * 3600 + p[1] * 60 + p[2] : p.length === 2 ? p[0] * 60 + p[1] : null;
    };
    const anomalyMap = {};
    (data.plan.anomalies || []).forEach((a) => (anomalyMap[a.date] = a));

    const runs = [];
    raw.forEach((r) => {
      const type = r["活動類型"] || "";
      if (!type.includes("跑")) return;
      const dt = r["日期"] || "";
      const date = dt.slice(0, 10);
      const dist = pf(r["距離"]) || 0;
      const time_s = Math.round(pt(r["時間"]) || 0);
      const avg_hr = pf(r["平均心率"]);
      const max_hr = pf(r["最大心率"]);
      const te = pf(r["有氧訓練效果"]);
      const cadence = pf(r["平均步頻"]);
      const pace_s = pt(r["平均配速"]);
      const rawTitle = r["標題"] || "";
      const title = rawTitle.replace(/^(?:[\u4e00-\u9fff]{1,5}(?:市|縣|區|鄉|鎮|里)\s*(?:[-–—]\s*|\s+))+/, "").trim() || "跑步";
      const anom = anomalyMap[date];
      const autoAnom = dist < 0.5 || !avg_hr || avg_hr < 100 || (pace_s && (pace_s > 600 || pace_s < 180));
      const is_anomaly = Boolean(anom || autoAnom);
      const ef = !is_anomaly && pace_s && avg_hr >= 110 && dist >= 1 ? Number((1000 / (pace_s / 60) / avg_hr).toFixed(3)) : null;
      const cat = title.includes("閾值") ? "threshold" : title.includes("節奏") ? "tempo" : /速度|間歇|無氧/.test(title) ? "speed" : title.includes("基礎") ? "base" : "general";
      runs.push({
        date, datetime: dt, title, category: cat, dist, est_dist: anom?.estimated_km ?? null,
        time_s, avg_hr, max_hr, te, cadence, pace_s, pace: fmtPace(pace_s), ef,
        is_anomaly, anomaly_reason: anom?.reason || (autoAnom ? "數值異常" : null),
      });
    });

    if (!runs.length) {
      alert("CSV 中沒有找到跑步紀錄，請確認是否為 Garmin Connect 匯出的 Activities.csv。");
      return;
    }
    runs.sort((a, b) => a.datetime.localeCompare(b.datetime));
    const valid = runs.filter((r) => !r.is_anomaly);
    const mean = (arr) => (arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : null);

    // Rebuild monthly
    const mMap = {};
    runs.forEach((r) => {
      const ym = r.date.slice(0, 7);
      (mMap[ym] = mMap[ym] || []).push(r);
    });
    data.monthly = Object.keys(mMap).sort().map((ym) => {
      const ms = mMap[ym];
      const v = ms.filter((x) => !x.is_anomaly);
      const adj = ms.reduce((s, r) => s + (r.dist < 0.5 && r.est_dist ? r.est_dist : r.dist), 0);
      return {
        month: ym, runs: ms.length, dist: Number(ms.reduce((s, r) => s + r.dist, 0).toFixed(1)),
        dist_adjusted: Number(adj.toFixed(1)),
        avg_pace: fmtPace(mean(v.map((x) => x.pace_s).filter(Boolean))),
        avg_hr: Number((mean(v.map((x) => x.avg_hr).filter(Boolean)) || 0).toFixed(1)),
        avg_cadence: Number((mean(v.map((x) => x.cadence).filter(Boolean)) || 0).toFixed(1)),
        avg_ef: mean(v.map((x) => x.ef).filter(Boolean)) ? Number(mean(v.map((x) => x.ef).filter(Boolean)).toFixed(3)) : null,
      };
    });

    // Rebuild runs_by_date & weekly (16 weeks)
    const rbd = {};
    runs.forEach((r) => (rbd[r.date] = rbd[r.date] || []).push(r));
    data.runs_by_date = rbd;
    data.runs = [...runs].reverse();

    const latestDate = new Date(runs[runs.length - 1].date + "T00:00:00");
    const dayIdx = (latestDate.getDay() + 6) % 7;
    const thisMon = new Date(latestDate);
    thisMon.setDate(latestDate.getDate() - dayIdx);

    const weekly = [];
    for (let w = 15; w >= 0; w--) {
      const ws = new Date(thisMon); ws.setDate(thisMon.getDate() - 7 * w);
      const we = new Date(ws); we.setDate(ws.getDate() + 6);
      const wsIso = ws.toISOString().slice(0, 10);
      const weIso = we.toISOString().slice(0, 10);
      const wr = runs.filter((r) => r.date >= wsIso && r.date <= weIso);
      const wv = wr.filter((r) => !r.is_anomaly);
      const adj = wr.reduce((s, r) => s + (r.dist < 0.5 && r.est_dist ? r.est_dist : r.dist), 0);
      weekly.push({
        start: wsIso, end: weIso, label: wsIso.slice(5).replace("-", "/"),
        runs: wr.length, dist_adjusted: Number(adj.toFixed(1)),
        time_min: Math.round(wr.reduce((s, r) => s + r.time_s, 0) / 60),
        avg_pace: fmtPace(mean(wv.map((x) => x.pace_s).filter(Boolean))),
        avg_hr: mean(wv.map((x) => x.avg_hr).filter(Boolean)) ? Number(mean(wv.map((x) => x.avg_hr).filter(Boolean)).toFixed(1)) : null,
        quality_runs: wr.filter((r) => ["tempo", "threshold", "speed"].includes(r.category)).length,
        hr_easy: wv.filter((r) => r.avg_hr <= 140).length,
        hr_grey: wv.filter((r) => r.avg_hr > 140 && r.avg_hr <= 150).length,
        hr_hard: wv.filter((r) => r.avg_hr > 150).length,
      });
    }
    data.weekly = weekly;
    data.summary.latest_activity_date = runs[runs.length - 1].date;
    data.summary.total_runs = runs.length;
    data.summary.total_run_km_adjusted = Number(runs.reduce((s, r) => s + (r.dist < 0.5 && r.est_dist ? r.est_dist : r.dist), 0).toFixed(1));
    data.summary.this_week = weekly[weekly.length - 1];
    data.summary.prev_week = weekly[weekly.length - 2];
    const firstEf = data.monthly[0]?.avg_ef;
    const latestEf = data.monthly[data.monthly.length - 1]?.avg_ef;
    data.summary.first_ef = firstEf;
    data.summary.latest_ef = latestEf;
    data.summary.ef_gain_pct = firstEf && latestEf ? Number((((latestEf - firstEf) / firstEf) * 100).toFixed(1)) : 0;

    renderAll();
    alert(`已即時載入 ${runs.length} 筆跑步紀錄（最新日期：${data.summary.latest_activity_date}）！`);
  }

  document.getElementById("csvUpload").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => recomputeFromCsv(String(reader.result || ""));
    reader.readAsText(file, "utf-8");
    e.target.value = "";
  });

  function renderAll() {
    updateOverrideUI();
    renderHeaderAndBoss();
    renderKPIs();
    renderSchedule();
    renderEfChart();
    renderWeeklyChart();
    renderHrAndZones();
    renderRoadmapAndReviews();
    renderNutrition();
    renderRunsTable();
  }

  loadLocalPlanOverride();
  renderAll();
})();

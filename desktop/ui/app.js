(() => {
  'use strict';

  const STORAGE_API_KEY = 'ag_api_base';
  const STORAGE_THEME_KEY = 'ag_theme';
  const DEFAULT_API_BASE = 'http://127.0.0.1:8090';

  const state = {
    apiBase: (localStorage.getItem(STORAGE_API_KEY) || DEFAULT_API_BASE).replace(/\/+$/, ''),
    activeTab: 'dashboard',
    autoScreenshotTimer: null,
    autoLogsTimer: null,
    statusTimer: null,
    pendingPowerAction: null,
    hasAnimatedMetrics: false,
    screenshotObjectUrl: null,
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  /* ==================== TOASTS ==================== */
  function showToast(message, kind = 'ok') {
    const region = $('#toast-region');
    if (!region) return;
    const existing = Array.from(region.children).find(
      (c) => c.dataset.msg === message && c.classList.contains(`is-${kind}`)
    );
    if (existing) return;
    const el = document.createElement('div');
    el.className = `toast is-${kind}`;
    el.dataset.msg = message;
    el.textContent = message;
    region.appendChild(el);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transform = 'translateY(8px)';
      el.style.transition = 'opacity 0.25s ease, transform 0.25s ease';
      setTimeout(() => el.remove(), 260);
    }, 3200);
  }

  /* ==================== API CLIENT ==================== */
  function apiUrl(path) {
    return `${state.apiBase}${path.startsWith('/') ? path : `/${path}`}`;
  }

  async function apiRequest(path, options = {}) {
    let res;
    try {
      res = await fetch(apiUrl(path), {
        headers: {
          'Content-Type': 'application/json',
          ...(options.headers || {}),
        },
        ...options,
      });
    } catch (netErr) {
      const raw = String(netErr?.message || netErr || '');
      if (/failed to fetch|networkerror|load failed|fetch/i.test(raw)) {
        throw new Error('Нет связи с локальным сервером бота (127.0.0.1:8090). Бот запущен или перезапускается.');
      }
      throw new Error(`Сетевая ошибка: ${raw}`);
    }
    const contentType = res.headers.get('content-type') || '';
    if (!res.ok) {
      let errMsg = `HTTP ${res.status}`;
      if (contentType.includes('application/json')) {
        const errData = await res.json().catch(() => null);
        if (errData && (errData.error || errData.detail || errData.message)) {
          errMsg = errData.error || errData.detail || errData.message;
        }
      }
      throw new Error(errMsg);
    }
    if (contentType.includes('application/json')) {
      const json = await res.json();
      if (json && typeof json === 'object' && json.success === false && json.error && !path.startsWith('/api/quotas')) {
        throw new Error(json.error);
      }
      return json;
    }
    return res.text();
  }

  async function apiGet(path) {
    return apiRequest(path, { method: 'GET' });
  }

  async function apiPost(path, body = null) {
    return apiRequest(path, {
      method: 'POST',
      body: body !== null ? JSON.stringify(body) : undefined,
    });
  }

  /* ==================== THEME & VIEW TRANSITIONS ==================== */
  function applyTheme(theme, persist = false) {
    document.documentElement.setAttribute('data-theme', theme);
    if (persist) {
      localStorage.setItem(STORAGE_THEME_KEY, theme);
    }
  }

  function getSystemTheme() {
    return window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  }

  function initTheme() {
    const saved = localStorage.getItem(STORAGE_THEME_KEY);
    applyTheme(saved === 'light' || saved === 'dark' ? saved : getSystemTheme(), false);

    if (window.matchMedia) {
      const mq = window.matchMedia('(prefers-color-scheme: dark)');
      mq.addEventListener?.('change', () => {
        if (!localStorage.getItem(STORAGE_THEME_KEY)) {
          applyTheme(getSystemTheme(), false);
        }
      });
    }

    const toggleBtn = $('#theme-toggle');
    if (!toggleBtn) return;

    toggleBtn.addEventListener('click', (e) => {
      const current = document.documentElement.getAttribute('data-theme') || 'dark';
      const next = current === 'dark' ? 'light' : 'dark';

      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      if (!document.startViewTransition || reduced) {
        applyTheme(next, true);
        return;
      }

      const x = e.clientX || window.innerWidth / 2;
      const y = e.clientY || 32;
      const endRadius = Math.hypot(
        Math.max(x, window.innerWidth - x),
        Math.max(y, window.innerHeight - y)
      );

      const transition = document.startViewTransition(() => {
        applyTheme(next, true);
      });

      transition.ready.then(() => {
        document.documentElement.animate(
          {
            clipPath: [
              `circle(0px at ${x}px ${y}px)`,
              `circle(${endRadius}px at ${x}px ${y}px)`,
            ],
          },
          {
            duration: 500,
            easing: 'cubic-bezier(0.16, 1, 0.3, 1)',
            pseudoElement: '::view-transition-new(root)',
          }
        );
      });
    });
  }

  /* ==================== SLIDING PILL TABS ==================== */
  function syncNavPill() {
    const tablist = $('#main-tablist');
    const pill = $('#nav-pill');
    const active = $('.tab-btn.is-active', tablist);
    if (!tablist || !pill || !active) return;

    const listRect = tablist.getBoundingClientRect();
    const btnRect = active.getBoundingClientRect();
    const isVertical = document.body.classList.contains('nav-pos-left') || document.body.classList.contains('nav-pos-right');
    if (isVertical) {
      const offsetY = btnRect.top - listRect.top;
      pill.style.width = `${btnRect.width}px`;
      pill.style.height = `${btnRect.height}px`;
      pill.style.top = '0px';
      pill.style.left = '6px';
      pill.style.transform = `translateY(${offsetY}px)`;
    } else {
      const offsetX = btnRect.left - listRect.left;
      pill.style.height = '';
      pill.style.top = '';
      pill.style.left = '0px';
      pill.style.width = `${btnRect.width}px`;
      pill.style.transform = `translateX(${offsetX}px)`;
    }
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    const tabs = $$('.tab-btn');
    const panels = $$('.tab-panel');

    tabs.forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', String(active));
      btn.tabIndex = active ? 0 : -1;
    });

    panels.forEach((panel) => {
      const active = panel.id === `panel-${tabName}`;
      panel.hidden = !active;
      panel.classList.toggle('is-active', active);
      if (active) {
        $$('[data-reveal]', panel).forEach((el) => el.classList.add('is-visible'));
      }
    });

    syncNavPill();

    if (tabName === 'accounts') {
      loadAccounts();
      loadQuotas();
    } else if (tabName === 'light') {
      loadLightStatus();
      loadOpenRgbStatus();
      loadBleStatus();
    } else if (tabName === 'system') {
      loadVpnStatus();
      loadApps(false);
    } else if (tabName === 'settings') {
      loadSettings();
      loadLogs();
      loadUpdaterStatus();
    }
  }

  function initTabs() {
    const tabs = $$('.tab-btn');
    tabs.forEach((btn, idx) => {
      btn.addEventListener('click', () => switchTab(btn.dataset.tab));
      btn.addEventListener('keydown', (e) => {
        if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
          e.preventDefault();
          const dir = e.key === 'ArrowRight' ? 1 : -1;
          const next = tabs[(idx + dir + tabs.length) % tabs.length];
          next.focus();
          switchTab(next.dataset.tab);
        }
      });
    });

    window.addEventListener('resize', syncNavPill);
    requestAnimationFrame(syncNavPill);
  }

  /* ==================== MOTION: SPOTLIGHT, MAGNETIC, REVEAL ==================== */
  function initCursorSpotlight() {
    // Отключено по запросу пользователя (без ореолов от курсора)
  }

  function initMagneticCtas() {
    if (!window.matchMedia('(hover: hover) and (pointer: fine)').matches) return;
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

    $$('.magnetic-cta').forEach((btn) => {
      btn.addEventListener('pointermove', (e) => {
        const rect = btn.getBoundingClientRect();
        const dx = ((e.clientX - rect.left) / rect.width - 0.5) * 10;
        const dy = ((e.clientY - rect.top) / rect.height - 0.5) * 8;
        btn.style.transform = `translate3d(${dx.toFixed(1)}px, ${dy.toFixed(1)}px, 0)`;
      });
      btn.addEventListener('pointerleave', () => {
        btn.style.transform = 'translate3d(0, 0, 0)';
      });
    });
  }

  function initScrollReveals() {
    const items = $$('[data-reveal]');
    if (!('IntersectionObserver' in window)) {
      items.forEach((el) => el.classList.add('is-visible'));
      return;
    }

    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add('is-visible');
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12, rootMargin: '0px 0px -48px 0px' }
    );

    items.forEach((el) => observer.observe(el));
  }

  function animateValue(el, target, suffix = '%') {
    if (!el) return;
    if (state.hasAnimatedMetrics || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      el.textContent = `${Math.round(target)}${suffix}`;
      return;
    }
    const start = performance.now();
    const duration = 900;
    function frame(now) {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      el.textContent = `${Math.round(target * eased)}${suffix}`;
      if (t < 1) requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }

  /* ==================== HELPERS ==================== */
  function setSwitchState(btn, checked) {
    if (!btn) return;
    btn.setAttribute('aria-checked', checked ? 'true' : 'false');
  }

  function isSwitchChecked(btn) {
    return btn?.getAttribute('aria-checked') === 'true';
  }

  function setConnStatus(online, text) {
    const pill = $('#conn-pill');
    const label = $('#conn-pill-text');
    const heroPill = $('#hero-bot-pill');
    const heroText = $('#hero-bot-status');
    if (pill) {
      pill.classList.toggle('is-online', online);
      pill.classList.toggle('is-offline', !online);
    }
    if (label) label.textContent = text;
    if (heroPill) {
      heroPill.classList.toggle('is-online', online);
      heroPill.classList.toggle('is-offline', !online);
    }
    if (heroText) heroText.textContent = online ? 'Локальный сервер активен' : 'Сервер недоступен';
  }

  function hexToRgb(hex) {
    const clean = hex.replace('#', '');
    const num = parseInt(clean, 16);
    return {
      r: (num >> 16) & 255,
      g: (num >> 8) & 255,
      b: num & 255,
    };
  }

  /* ==================== STATUS / DASHBOARD ==================== */
  async function loadStatus() {
    try {
      const data = await apiGet('/api/status');
      const hostLabel = state.apiBase.replace(/^https?:\/\//, '');
      setConnStatus(true, `Онлайн · ${hostLabel}`);

      const cpu = Number(data.cpu ?? 0);
      const ram = Number(data.ram ?? 0);
      const disk = Number(data.disk ?? 0);

      animateValue($('#val-cpu'), cpu, '%');
      state.hasAnimatedMetrics = true;

      $('#bar-cpu').style.width = `${Math.min(100, Math.max(0, cpu))}%`;
      $('#val-ram').textContent = `${Math.round(ram)}% · ${data.ram_used_gb ?? '—'} / ${data.ram_total_gb ?? '—'} ГБ`;
      $('#bar-ram').style.width = `${Math.min(100, Math.max(0, ram))}%`;
      $('#val-disk').textContent = `${Math.round(disk)}% · ${data.disk_free_gb ?? '—'} ГБ свободно`;
      $('#bar-disk').style.width = `${Math.min(100, Math.max(0, disk))}%`;
      $('#telemetry-updated').textContent = new Date().toLocaleTimeString('ru-RU');

      // Antigravity
      const ag = data.antigravity || {};
      const agPill = $('#ag-state-pill');
      if (agPill) {
        agPill.textContent = ag.running ? 'Запущен' : 'Остановлен';
        agPill.classList.toggle('is-ok', Boolean(ag.running));
        agPill.classList.toggle('is-off', !ag.running);
      }
      $('#ag-pid-port').textContent = ag.running ? `${ag.pid || '—'} / :${ag.port || '—'}` : '—';
      $('#ag-active-email').textContent = ag.active_email || 'Не определён';
      const autorotEnabled = Boolean(ag.autorot ?? data.autorotate);
      $('#ag-autorot-text').textContent = autorotEnabled ? 'Включена' : 'Выключена';
      if (!window.__autorotLockUntil || Date.now() > window.__autorotLockUntil) {
        setSwitchState($('#switch-autorot'), autorotEnabled);
      }

      // OpenCode
      const oc = data.opencode || {};
      const ocPill = $('#oc-state-pill');
      if (ocPill) {
        ocPill.textContent = oc.running ? 'Запущен' : 'Остановлен';
        ocPill.classList.toggle('is-ok', Boolean(oc.running));
        ocPill.classList.toggle('is-off', !oc.running);
      }
      $('#oc-pid').textContent = oc.running ? String(oc.pid || '—') : '—';

      // Bot & subsystems
      const bot = data.bot || {};
      $('#bot-uptime-pill').textContent = `PID ${bot.pid ?? data.pid ?? '—'}`;
      const light = data.light || {};
      const lightAvail = light.available ?? light.connected ?? true;
      $('#dash-light-status').textContent = !lightAvail
        ? 'Отключена'
        : (light.strip_off ? 'Выключена' : (light.mode || (light.power ? 'Включена' : 'Готова')));

      const vpn = data.vpn || {};
      const vpnConn = Boolean(vpn.is_connected ?? vpn.connected);
      $('#dash-vpn-status').textContent = vpnConn
        ? (vpn.current_server || vpn.provider || vpn.interface || 'Активен')
        : 'Отключён';

      if (data.audio && $('#audio-state-pill')) {
        const vol = data.audio.volume != null ? `${data.audio.volume}%` : '';
        $('#audio-state-pill').textContent = data.audio.muted ? 'Звук: Mute' : `Звук: ${vol || 'Активен'}`;
      }
    } catch (err) {
      setConnStatus(false, 'Нет связи с API');
    }
  }

  /* ==================== ACCOUNTS & QUOTAS ==================== */
  async function loadAccounts() {
    try {
      const data = await apiGet('/api/accounts');
      const accounts = Array.isArray(data) ? data : (data.accounts || []);
      const activeEmail = data.active_email || accounts.find((a) => a.active)?.email || 'Не определён';
      const autorot = Boolean(data.autorotate ?? data.autorot ?? data.auto_rotation ?? data.enabled);

      $('#acc-active-email').textContent = activeEmail;
      $('#acc-count-pill').textContent = `${accounts.length} проф.`;
      setSwitchState($('#switch-autorot'), autorot);

      if (data.thresholds && typeof data.thresholds === 'object') {
        const fhEl = $('#threshold-5h-input');
        const wkEl = $('#threshold-weekly-input');
        if (fhEl && document.activeElement !== fhEl) fhEl.value = String(data.thresholds.five_hour_pct ?? 10);
        if (wkEl && document.activeElement !== wkEl) wkEl.value = String(data.thresholds.weekly_pct ?? 5);
      }

      const listEl = $('#account-list');
      if (!accounts.length) {
        listEl.innerHTML = '<div class="empty-state">Сохранённых аккаунтов пока нет.</div>';
        return;
      }

      listEl.innerHTML = '';
      accounts.forEach((acc) => {
        const email = typeof acc === 'string' ? acc : (acc.email || acc.name || 'unknown');
        const isActive = email === activeEmail || Boolean(acc.active || acc.is_active);
        const isReserve = Boolean(acc.is_reserve);

        const row = document.createElement('div');
        row.className = 'account-row';

        const left = document.createElement('div');
        left.style.cssText = 'display:flex; align-items:center; gap:8px; min-width:0; flex:1; flex-wrap:wrap;';

        const span = document.createElement('span');
        span.className = 'account-email mono';
        span.textContent = email;
        left.appendChild(span);

        if (isReserve) {
          const badge = document.createElement('span');
          badge.className = 'pill-mini mono';
          badge.style.color = '#fbbf24';
          badge.title = 'Запасной аккаунт: не участвует в авто-ротации, только для ручного срочного переключения';
          badge.textContent = 'Запасной';
          left.appendChild(badge);
        }

        const actions = document.createElement('div');
        actions.style.cssText = 'display:flex; align-items:center; gap:6px; flex-shrink:0;';

        const resBtn = document.createElement('button');
        resBtn.type = 'button';
        resBtn.className = `keycap-btn ${isReserve ? 'is-selected' : ''}`;
        resBtn.style.cssText = 'min-height:32px; padding:5px 10px; font-size:0.78rem;';
        resBtn.textContent = isReserve ? 'В основе' : 'В запас';
        resBtn.title = isReserve
          ? 'Убрать из запасных (вернуть в авто-ротацию)'
          : 'Сделать запасным (исключить из авто-ротации — только для срочной ручной работы)';
        resBtn.addEventListener('click', async () => {
          try {
            await apiPost('/api/accounts/reserve', { email, reserve: !isReserve });
            showToast(!isReserve ? `${email} отмечен как запасной` : `${email} возвращён в авто-ротацию`);
            loadAccounts();
          } catch (err) {
            showToast(`Ошибка: ${err.message}`, 'error');
          }
        });

        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = `keycap-btn ${isActive ? 'is-selected' : ''}`;
        btn.textContent = isActive ? 'Активен' : 'Выбрать';
        btn.disabled = isActive;
        btn.addEventListener('click', async () => {
          try {
            await apiPost('/api/accounts/select', { email });
            showToast(`Аккаунт переключён: ${email}`);
            loadAccounts();
            loadStatus();
          } catch (err) {
            showToast(`Ошибка переключения: ${err.message}`, 'error');
          }
        });

        actions.append(resBtn, btn);
        row.append(left, actions);
        listEl.appendChild(row);
      });
    } catch (err) {
      $('#account-list').innerHTML = `<div class="empty-state">Ошибка загрузки: ${err.message}</div>`;
    }
  }

  function renderQuotaBar(label, pctRaw) {
    const pct = Math.min(100, Math.max(0, Number(pctRaw ?? 0)));
    const cls = pct < 20 ? 'accent-danger' : pct < 50 ? 'accent-warm' : '';
    return `
      <div class="metric-row">
        <div class="metric-meta">
          <span class="metric-label">${label}</span>
          <span class="metric-value mono">${Math.round(pct)}%</span>
        </div>
        <div class="meter-track">
          <div class="meter-fill ${cls}" style="width: ${pct}%"></div>
        </div>
      </div>
    `;
  }

  function formatResetClock(isoStr) {
    if (!isoStr) return '';
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
  }

  let lastTrackerData = null;
  let calViewYear = new Date().getFullYear();
  let calViewMonth = new Date().getMonth(); // 0..11

  function renderTrackerCalendar(tracker) {
    const wrap = $('#tracker-calendar-wrap');
    const grid = $('#tracker-cal-grid');
    const titleEl = $('#tracker-cal-month');
    if (!wrap || !grid || !titleEl) return;
    if (!tracker || !tracker.success) {
      wrap.hidden = true;
      return;
    }
    wrap.hidden = false;

    const monthsRu = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
    titleEl.textContent = `${monthsRu[calViewMonth]} ${calViewYear}`;

    const resetMap = new Map();
    (tracker.reset_dates || []).forEach((r) => {
      if (!r || !r.date) return;
      const list = resetMap.get(r.date) || [];
      list.push(r.local || r.utc || '');
      resetMap.set(r.date, list);
    });

    const today = new Date();
    const todayKey = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
    const predKey = tracker.predicted_date || '';

    const firstDay = new Date(calViewYear, calViewMonth, 1);
    const startOffset = (firstDay.getDay() + 6) % 7; // Mon=0..Sun=6
    const daysInMonth = new Date(calViewYear, calViewMonth + 1, 0).getDate();

    let html = '';
    for (let i = 0; i < startOffset; i++) {
      html += '<div class="tracker-cal-cell is-empty"></div>';
    }
    for (let d = 1; d <= daysInMonth; d++) {
      const key = `${calViewYear}-${String(calViewMonth + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      const resets = resetMap.get(key);
      const isToday = key === todayKey;
      const isPred = key === predKey && !resets;
      const cls = [
        'tracker-cal-cell',
        resets ? 'is-reset-day' : '',
        isPred ? 'is-predicted-day' : '',
        isToday ? 'is-today' : '',
      ].filter(Boolean).join(' ');
      const title = resets
        ? `Сброс квот: ${resets.join(', ')}`
        : (isPred ? `Прогноз следующего сброса (${tracker.predicted_next_local || key})` : (isToday ? 'Сегодня' : key));
      html += `<div class="${cls}" title="${escapeHtml(title)}">${d}</div>`;
    }
    grid.innerHTML = html;
  }

  function renderQuotaTracker(tracker) {
    lastTrackerData = tracker;
    const lineEl = $('#tracker-summary-line');
    const pillsEl = $('#tracker-stats-pills');
    const linkEl = $('#tracker-source-link');
    if (!lineEl || !pillsEl) return;
    if (!tracker || !tracker.success) {
      lineEl.textContent = 'Данные трекера OpenTheRank временно недоступны.';
      pillsEl.innerHTML = '';
      renderTrackerCalendar(null);
      return;
    }
    if (linkEl && tracker.url) linkEl.href = tracker.url;
    lineEl.textContent = `Последний глобальный сброс: ${tracker.latest_reset_local || tracker.latest_reset_utc || '—'} · Прогноз следующего: ${tracker.predicted_next_local || '—'} (${tracker.predicted_eta || '—'})`;
    const chips = [
      `Всего сбросов: ${tracker.resets_count ?? '—'}`,
      `Медиана цикла: ${tracker.median_gap_days ?? '—'} дн.`,
      `Макс. пауза: ${tracker.longest_wait_days ?? '—'} дн.`,
      tracker.live ? 'Источник: Live (OpenTheRank)' : 'Источник: Кэш OpenTheRank',
    ];
    if (Array.isArray(tracker.recent_resets) && tracker.recent_resets.length > 0) {
      chips.push(`Недавние: ${tracker.recent_resets.slice(0, 3).map((r) => r.local || r.utc).join(', ')}`);
    }
    pillsEl.innerHTML = chips.map((c) => `<span class="pill-mini mono">${escapeHtml(c)}</span>`).join('');
    renderTrackerCalendar(tracker);
  }

  async function loadQuotas() {
    const grid = $('#quotas-grid');
    try {
      const data = await apiGet('/api/quotas');
      $('#quotas-updated').textContent = new Date().toLocaleTimeString('ru-RU');
      renderQuotaTracker(data.tracker);

      const models = [];
      if (data.groups && typeof data.groups === 'object' && !Array.isArray(data.groups)) {
        Object.entries(data.groups).forEach(([key, grp]) => {
          if (grp && typeof grp === 'object') {
            models.push({ name: grp.group_name || key, ...grp });
          }
        });
      } else if (data.gemini || data.claude) {
        if (data.gemini) models.push({ name: 'Gemini', ...data.gemini });
        if (data.claude) models.push({ name: 'Claude', ...data.claude });
      } else if (Array.isArray(data.models)) {
        data.models.forEach((m) => models.push(m));
      } else if (Array.isArray(data)) {
        data.forEach((m) => models.push(m));
      }

      if (!models.length) {
        const text = data.error
          ? `Квоты недоступны: ${data.error}`
          : (data.summary || data.text || 'Нет данных о квотах (проверьте, запущен ли Antigravity).');
        grid.innerHTML = `<div class="empty-state" style="grid-column: 1 / -1;">${escapeHtml(text)}</div>`;
        return;
      }

      grid.innerHTML = models.map((m) => {
        const title = m.group_name || m.name || m.model || 'Модель';
        const q5hObj = m.five_hour && typeof m.five_hour === 'object' ? m.five_hour : null;
        const qWeekObj = m.weekly && typeof m.weekly === 'object' ? m.weekly : null;
        const q5h = q5hObj ? q5hObj.percentage : (m.h5 ?? m.quota_5h ?? m.five_hour ?? m.remaining_5h ?? 100);
        const qWeek = qWeekObj ? qWeekObj.percentage : (m.weekly ?? m.quota_weekly ?? m.week ?? m.remaining_weekly ?? 100);
        const reset5h = formatResetClock(q5hObj?.reset_time);
        const resetWeek = formatResetClock(qWeekObj?.reset_time);
        const label5h = q5hObj?.time_left_str
          ? `Окно 5 часов (${q5hObj.time_left_str}${reset5h ? ` · до ${reset5h}` : ''})`
          : 'Окно 5 часов';
        const labelWeek = qWeekObj?.time_left_str
          ? `Недельный лимит (${qWeekObj.time_left_str}${resetWeek ? ` · до ${resetWeek}` : ''})`
          : 'Недельный лимит';
        return `
          <div class="quota-panel">
            <h4 class="quota-panel-title">${escapeHtml(title)}</h4>
            ${renderQuotaBar(label5h, q5h)}
            ${renderQuotaBar(labelWeek, qWeek)}
          </div>
        `;
      }).join('');
    } catch (err) {
      grid.innerHTML = `<div class="empty-state" style="grid-column: 1 / -1;">Не удалось получить квоты: ${escapeHtml(err.message)}</div>`;
    }
  }

  /* ==================== LIGHT & OPENRGB ==================== */
  async function loadLightStatus() {
    try {
      const data = await apiGet('/api/light/status');
      const pill = $('#light-conn-pill');
      const text = $('#light-conn-text');
      const online = Boolean(data.available ?? data.connected ?? data.pc_sync_running);
      if (pill) {
        pill.classList.toggle('is-online', online);
        pill.classList.toggle('is-offline', !online);
      }
      if (text) text.textContent = online ? 'ESP32: подключён' : 'ESP32: нет связи';

      const powerOn = typeof data.strip_off === 'boolean'
        ? !data.strip_off
        : Boolean(data.power ?? data.on ?? true);
      setSwitchState($('#switch-light-power'), powerOn);
      setSwitchState($('#switch-light-ambilight'), Boolean(data.ambilight ?? data.mode === 'AMBILIGHT'));
      $('#light-mode-badge').textContent = data.mode || data.preset || '—';

      $$('.mode-btn').forEach((btn) => {
        btn.classList.toggle('is-selected', btn.dataset.lightMode === data.mode);
      });
      $$('.preset-btn').forEach((btn) => {
        btn.classList.toggle('is-selected', btn.dataset.lightPreset === data.preset);
      });

      if (data.openrgb) {
        updateOpenRgbUi(data.openrgb);
      }
    } catch (err) {
      const text = $('#light-conn-text');
      if (text) text.textContent = 'ESP32: ошибка опроса';
    }
  }

  function updateOpenRgbUi(data) {
    const pill = $('#openrgb-conn-pill');
    if (pill) {
      const connected = Boolean(data.connected || data.sdk_connected || data.cli_available);
      pill.textContent = data.sdk_connected
        ? '127.0.0.1:6742 · SDK активен'
        : data.cli_available
          ? 'OpenRGB найден · SDK не запущен'
          : 'OpenRGB не найден';
      pill.classList.toggle('is-ok', Boolean(data.sdk_connected));
      pill.classList.toggle('is-off', !data.sdk_connected);
    }

    const banner = $('#openrgb-missing-banner');
    const bannerText = $('#openrgb-missing-text');
    const installBtn = $('#btn-openrgb-install');
    const startBtn = $('#btn-openrgb-start');
    if (banner) {
      const needsHelp = !data.sdk_connected;
      banner.hidden = !needsHelp;
      if (!data.cli_available) {
        if (bannerText) {
          bannerText.textContent = 'OpenRGB не обнаружен на ПК. Нажмите «Скачать и установить OpenRGB», чтобы автоматически загрузить портативную версию и запустить SDK-сервер.';
        }
        if (installBtn) installBtn.hidden = false;
        if (startBtn) startBtn.hidden = true;
      } else if (!data.sdk_connected) {
        if (bannerText) {
          bannerText.textContent = 'OpenRGB установлен, но фоновый SDK-сервер (порт 6742) не запущен. Запустите его одной кнопкой.';
        }
        if (installBtn) installBtn.hidden = true;
        if (startBtn) startBtn.hidden = false;
      }
    }

    if (typeof data.auto_off_enabled === 'boolean') {
      setSwitchState($('#switch-openrgb-auto-off'), data.auto_off_enabled);
    }
  }

  function updateBleUi(data) {
    const pill = $('#ble-conn-pill');
    const selected = data?.selected;
    if (pill) {
      if (selected && selected.address) {
        pill.textContent = `${selected.name || selected.address} · ${selected.protocol_label || selected.protocol}`;
        pill.classList.add('is-ok');
        pill.classList.remove('is-off');
      } else {
        pill.textContent = 'Лента не выбрана';
        pill.classList.remove('is-ok');
        pill.classList.add('is-off');
      }
    }
    const protoSel = $('#ble-protocol-select');
    if (protoSel && selected?.protocol) {
      protoSel.value = selected.protocol;
    }
    if (Array.isArray(data?.last_scan) && data.last_scan.length > 0) {
      renderBleDevices(data.last_scan, selected?.address);
    }
  }

  function renderBleDevices(devices, activeAddr = '') {
    const list = $('#ble-devices-list');
    if (!list) return;
    if (!devices || devices.length === 0) {
      list.innerHTML = '<p class="card-desc">Bluetooth-устройства не найдены. Убедитесь, что лента включена в розетку и Bluetooth включён на ПК.</p>';
      return;
    }
    list.innerHTML = '';
    devices.forEach((dev) => {
      const row = document.createElement('div');
      row.className = 'prank-item';
      const isSelected = activeAddr && dev.address?.toLowerCase() === activeAddr.toLowerCase();
      const badge = dev.is_likely_led ? 'LED-лента' : 'BLE устройство';
      const badgeStyle = dev.is_likely_led ? 'background:var(--accent);color:var(--accent-contrast);border-color:transparent;' : '';
      row.innerHTML = `
        <div class="prank-info">
          <span class="prank-name">${escapeHtml(dev.name || 'Без имени')} <span class="pill-mini mono" style="${badgeStyle}">${escapeHtml(badge)} · ${dev.rssi ?? '?'} dBm</span></span>
          <span class="prank-desc mono">${escapeHtml(dev.address)} · Протокол: ${escapeHtml(dev.protocol_label || dev.protocol || 'Авто')}</span>
        </div>
        <div class="prank-btns">
          <button type="button" class="keycap-btn ${isSelected ? 'primary-cta' : ''}" data-ble-connect="${escapeHtml(dev.address)}" title="Подключиться к устройству и автоматически подобрать характеристики управления">${isSelected ? 'Подключено' : 'Подключить'}</button>
          <button type="button" class="keycap-btn" data-ble-manage="${escapeHtml(dev.address)}" title="Открыть управление этим устройством (цвет, питание, протокол)">Управлять</button>
        </div>
      `;
      list.appendChild(row);
    });
  }

  async function loadBleStatus() {
    try {
      const data = await apiGet('/api/ble/status');
      updateBleUi(data);
    } catch {
      // handled gracefully
    }
  }

  async function loadOpenRgbStatus() {
    try {
      const data = await apiGet('/api/openrgb/status');
      updateOpenRgbUi(data);
    } catch {
      // handled gracefully
    }
  }

  /* ==================== SCREENSHOT & VPN ==================== */
  async function loadScreenshot() {
    const img = $('#screenshot-img');
    const placeholder = $('#screenshot-placeholder');
    const timeLabel = $('#screenshot-time');

    try {
      const res = await fetch(apiUrl(`/api/screenshot?t=${Date.now()}`));
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const ct = res.headers.get('content-type') || '';

      if (ct.includes('application/json')) {
        const data = await res.json();
        const b64 = data.image || data.base64 || data.data;
        if (!b64) throw new Error('Пустой ответ');
        img.src = b64.startsWith('data:') ? b64 : `data:image/png;base64,${b64}`;
      } else {
        const blob = await res.blob();
        if (state.screenshotObjectUrl) URL.revokeObjectURL(state.screenshotObjectUrl);
        state.screenshotObjectUrl = URL.createObjectURL(blob);
        img.src = state.screenshotObjectUrl;
      }

      img.hidden = false;
      placeholder.hidden = true;
      timeLabel.textContent = new Date().toLocaleTimeString('ru-RU');
    } catch (err) {
      showToast(`Снимок экрана недоступен: ${err.message}`, 'error');
    }
  }

  async function loadVpnStatus() {
    const pill = $('#vpn-state-pill');
    const details = $('#vpn-details');
    try {
      const data = await apiGet('/api/vpn/status');
      const connected = Boolean(data.is_connected ?? data.connected ?? data.active);
      pill.textContent = connected ? 'VPN активен' : 'VPN отключён';
      pill.classList.toggle('is-ok', connected);
      pill.classList.toggle('is-off', !connected);

      const parts = [];
      const srv = data.current_server && data.current_server !== 'None' ? data.current_server : (data.name || data.client || data.provider);
      if (srv && srv !== 'none') parts.push(srv);
      if (data.interface) parts.push(`Интерфейс: ${data.interface}`);
      if (data.ip && data.ip !== 'Unknown') parts.push(`IP: ${data.ip}`);
      if (data.country && data.country !== 'Unknown') parts.push(data.country);
      details.textContent = parts.length ? parts.join(' · ') : (data.status_text || 'Нет активного туннеля');
    } catch (err) {
      pill.textContent = 'Ошибка';
      details.textContent = err.message;
    }
  }

  /* ==================== SETTINGS & LOGS ==================== */
  async function loadUpdaterStatus() {
    try {
      const data = await apiGet('/api/updater/status');
      const pill = $('#updater-version-pill');
      const sw = $('#switch-updater-auto');
      if (pill && data.current_version) pill.textContent = `Версия: v${data.current_version}`;
      if (sw && typeof data.auto_check === 'boolean') setSwitchState(sw, data.auto_check);
    } catch {
      // handled gracefully
    }
  }

  async function loadSettings() {
    try {
      const data = await apiGet('/api/settings');
      const env = data.settings || data;
      $('#env-workspace').value = env.DEFAULT_WORKSPACE ?? '';
      $('#env-poll').value = env.STEP_POLL_INTERVAL ?? '';
      $('#env-port').value = env.WEBAPP_PORT ?? '';
      $('#env-amnezia').value = env.AMNEZIA_EXE_PATH ?? '';
      $('#env-vpn-kw').value = env.VPN_INTERFACE_KEYWORDS ?? '';
      if ($('#env-bypass-mode')) $('#env-bypass-mode').value = env.TELEGRAM_BYPASS_MODE || 'auto';
      if ($('#env-api-base')) $('#env-api-base').value = env.TELEGRAM_API_BASE ?? '';
      if ($('#env-proxy-url')) $('#env-proxy-url').value = env.TELEGRAM_PROXY_URL ?? '';
      if ($('#env-byedpi-args')) $('#env-byedpi-args').value = env.BYEDPI_ARGS ?? '';
      $('#env-admins').value = env.ADMIN_USER_IDS ?? '';
      setSwitchState(
        $('#switch-env-autoshot'),
        String(env.AUTO_SCREENSHOT_ON_FINISH).toLowerCase() === 'true' || env.AUTO_SCREENSHOT_ON_FINISH === true
      );

      const autoPill = $('#autostart-pill');
      const autoSw = $('#switch-autostart');
      const enabled = Boolean(
        typeof data.autostart === 'object' && data.autostart !== null
          ? data.autostart.enabled
          : (data.autostart ?? data.autostart_enabled)
      );
      if (autoPill) {
        autoPill.textContent = enabled ? 'Автозапуск: ВКЛ' : 'Автозапуск: ВЫКЛ';
        autoPill.classList.toggle('is-ok', enabled);
      }
      if (autoSw) {
        setSwitchState(autoSw, enabled);
      }
    } catch (err) {
      showToast(`Ошибка загрузки настроек: ${err.message}`, 'error');
    }
  }

  async function loadLogs() {
    const viewer = $('#log-viewer');
    const lines = $('#log-lines-select')?.value || '120';
    try {
      const data = await apiGet(`/api/logs?lines=${encodeURIComponent(lines)}`);
      const text = typeof data === 'string'
        ? data
        : (data.text ?? data.logs ?? data.content ?? (Array.isArray(data.lines) ? data.lines.join('\n') : ''));
      viewer.textContent = text || 'Журнал пуст.';
      viewer.scrollTop = viewer.scrollHeight;
    } catch (err) {
      viewer.textContent = `Ошибка загрузки журнала: ${err.message}`;
    }
  }

  /* ==================== EVENT BINDINGS ==================== */
  function bindEvents() {
    // Generic declarative POST buttons
    document.addEventListener('click', async (e) => {
      const revealBtn = e.target.closest('[data-reveal-field]');
      if (revealBtn) {
        const field = revealBtn.dataset.revealField;
        const input = document.getElementById(revealBtn.dataset.targetInput || '');
        if (!input) return;
        const isHidden = input.classList.contains('secret-blurred') || input.type === 'password';
        if (isHidden) {
          revealBtn.classList.add('is-pressed');
          revealBtn.disabled = true;
          try {
            const res = await apiPost('/api/settings/reveal', { field });
            if (res.success && typeof res.value === 'string' && res.value) {
              input.value = res.value;
            }
            input.type = 'text';
            input.classList.remove('secret-blurred');
            revealBtn.title = 'Скрыть и размыть значение';
          } catch (err) {
            showToast(`Не удалось показать: ${err.message}`, 'error');
          } finally {
            revealBtn.classList.remove('is-pressed');
            revealBtn.disabled = false;
          }
        } else {
          input.type = 'password';
          input.classList.add('secret-blurred');
          revealBtn.title = 'Показать (глазик)';
        }
        return;
      }

      const bleManageBtn = e.target.closest('[data-ble-manage]');
      if (bleManageBtn) {
        const address = bleManageBtn.dataset.bleManage;
        const proto = $('#ble-protocol-select')?.value || 'auto';
        bleManageBtn.classList.add('is-pressed');
        bleManageBtn.disabled = true;
        try {
          const res = await apiPost('/api/ble/connect', { address, protocol: proto });
          showToast(`Управление: ${res.device?.name || address}`);
          await loadBleStatus();
          $('#ble-control-panel')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        } catch (err) {
          showToast(`Ошибка подключения BLE: ${err.message}`, 'error');
        } finally {
          bleManageBtn.classList.remove('is-pressed');
          bleManageBtn.disabled = false;
        }
        return;
      }

      const bleBtn = e.target.closest('[data-ble-connect]');
      if (bleBtn) {
        const address = bleBtn.dataset.bleConnect;
        const proto = $('#ble-protocol-select')?.value || 'auto';
        bleBtn.disabled = true;
        bleBtn.textContent = 'Подбор...';
        try {
          const res = await apiPost('/api/ble/connect', { address, protocol: proto });
          showToast(`Подключено: ${res.device?.name || address} (${res.device?.protocol_label || 'OK'})`);
          loadBleStatus();
        } catch (err) {
          showToast(`Ошибка подключения Bluetooth: ${err.message}`, 'error');
        } finally {
          bleBtn.disabled = false;
        }
        return;
      }

      const btn = e.target.closest('[data-api-post]');
      if (!btn) return;
      const endpoint = btn.dataset.apiPost;
      const confirmMsg = btn.dataset.confirm;
      if (confirmMsg && !window.confirm(confirmMsg)) return;

      const payload = {};
      if (endpoint.includes('/api/prank/') && endpoint.endsWith('/start')) {
        const dur = Number($('#prank-duration-select')?.value || 20);
        payload.duration = Math.max(5, Math.min(120, dur));
      } else if (endpoint === '/api/security/lock_input') {
        const dur = Number($('#security-duration-select')?.value || 30);
        payload.duration = Math.max(5, Math.min(120, dur));
      }

      btn.classList.add('is-pressed');
      btn.disabled = true;
      try {
        await apiPost(endpoint, payload);
        if (payload.duration) {
          showToast(`Запущено на ${payload.duration} сек (авто-откат)`);
        } else {
          showToast('Команда выполнена');
        }
        loadStatus();
        if (endpoint.includes('/vpn/')) loadVpnStatus();
      } catch (err) {
        showToast(`Ошибка: ${err.message}`, 'error');
      } finally {
        btn.classList.remove('is-pressed');
        btn.disabled = false;
      }
    });

    // Dashboard actions
    $('#btn-refresh-all')?.addEventListener('click', () => {
      loadStatus();
      showToast('Телеметрия обновлена');
    });

    $('#btn-goto-logs')?.addEventListener('click', () => switchTab('settings'));

    const runPanic = async () => {
      try {
        await apiPost('/api/panic', {});
        showToast('Все эффекты и блокировки сброшены');
        loadStatus();
      } catch (err) {
        showToast(`Ошибка сброса: ${err.message}`, 'error');
      }
    };
    $('#btn-panic-main')?.addEventListener('click', runPanic);
    $('#btn-panic-pranks')?.addEventListener('click', runPanic);

    $('#btn-dash-screenshot')?.addEventListener('click', () => {
      switchTab('system');
      loadScreenshot();
    });

    $('#btn-dash-lights-off')?.addEventListener('click', async () => {
      try {
        await Promise.allSettled([
          apiPost('/api/openrgb/off', {}),
          apiPost('/api/light/power', { on: false }),
        ]);
        showToast('Вся подсветка ПК и стола выключена');
        loadStatus();
      } catch (err) {
        showToast(`Ошибка выключения подсветки: ${err.message}`, 'error');
      }
    });

    // Accounts
    $('#btn-refresh-accounts')?.addEventListener('click', loadAccounts);
    $('#btn-refresh-quotas')?.addEventListener('click', loadQuotas);

    $('#btn-capture-account')?.addEventListener('click', async () => {
      try {
        await apiPost('/api/accounts/capture', {});
        showToast('Текущий профиль сохранён');
        loadAccounts();
      } catch (err) {
        showToast(`Ошибка захвата: ${err.message}`, 'error');
      }
    });

    $('#btn-cal-prev')?.addEventListener('click', () => {
      calViewMonth -= 1;
      if (calViewMonth < 0) { calViewMonth = 11; calViewYear -= 1; }
      renderTrackerCalendar(lastTrackerData);
    });

    $('#btn-cal-next')?.addEventListener('click', () => {
      calViewMonth += 1;
      if (calViewMonth > 11) { calViewMonth = 0; calViewYear += 1; }
      renderTrackerCalendar(lastTrackerData);
    });

    $('#switch-autostart')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const next = !isSwitchChecked(btn);
      setSwitchState(btn, next);
      try {
        const res = await apiPost('/api/settings/autostart', { enabled: next });
        const actual = Boolean(res.autostart?.enabled ?? next);
        setSwitchState(btn, actual);
        const autoPill = $('#autostart-pill');
        if (autoPill) {
          autoPill.textContent = actual ? 'Автозапуск: ВКЛ' : 'Автозапуск: ВЫКЛ';
          autoPill.classList.toggle('is-ok', actual);
        }
        showToast(actual ? 'Автозапуск бота с Windows включён' : 'Автозапуск бота с Windows выключен');
      } catch (err) {
        setSwitchState(btn, !next);
        showToast(`Ошибка автозапуска: ${err.message}`, 'error');
      }
    });

    $('#btn-save-thresholds')?.addEventListener('click', async () => {
      const fh = Math.max(0, Math.min(95, Number($('#threshold-5h-input')?.value ?? 10)));
      const wk = Math.max(0, Math.min(95, Number($('#threshold-weekly-input')?.value ?? 5)));
      try {
        await apiPost('/api/accounts/thresholds', { five_hour_pct: fh, weekly_pct: wk, enabled: true });
        showToast(`Пороги сохранены: 5ч ≤ ${fh}%, неделя ≤ ${wk}%`);
      } catch (err) {
        showToast(`Ошибка сохранения порогов: ${err.message}`, 'error');
      }
    });

    $('#switch-autorot')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const next = !isSwitchChecked(btn);
      window.__autorotLockUntil = Date.now() + 3000;
      setSwitchState(btn, next);
      try {
        await apiPost('/api/accounts/autorotate', { enabled: next });
        showToast(next ? 'Авто-ротация включена' : 'Авто-ротация выключена');
        loadStatus();
      } catch (err) {
        window.__autorotLockUntil = 0;
        setSwitchState(btn, !next);
        showToast(`Ошибка: ${err.message}`, 'error');
      }
    });

    // Light switches & modes
    $('#switch-light-power')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const next = !isSwitchChecked(btn);
      setSwitchState(btn, next);
      try {
        await apiPost('/api/light/power', { on: next });
        showToast(next ? 'Лента включена' : 'Лента выключена');
        loadLightStatus();
      } catch (err) {
        setSwitchState(btn, !next);
        showToast(`Ошибка: ${err.message}`, 'error');
      }
    });

    $('#switch-light-ambilight')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const next = !isSwitchChecked(btn);
      setSwitchState(btn, next);
      try {
        await apiPost('/api/light/ambilight', { enabled: next });
        showToast(next ? 'Ambilight включён' : 'Ambilight выключен');
        loadLightStatus();
      } catch (err) {
        setSwitchState(btn, !next);
        showToast(`Ошибка: ${err.message}`, 'error');
      }
    });

    $$('[data-light-mode]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const mode = btn.dataset.lightMode;
        try {
          await apiPost('/api/light/mode', { mode });
          showToast(`Режим: ${btn.textContent.trim()}`);
          loadLightStatus();
        } catch (err) {
          showToast(`Ошибка: ${err.message}`, 'error');
        }
      });
    });

    const presetBrightnessInput = $('#light-preset-brightness');
    const presetBrightnessVal = $('#light-preset-brightness-val');
    let activePresetName = '';
    let presetBrTimer = null;

    if (presetBrightnessInput && presetBrightnessVal) {
      const savedBr = Number(localStorage.getItem('light_preset_brightness') || 100);
      const initBr = Number.isFinite(savedBr) ? Math.max(5, Math.min(100, savedBr)) : 100;
      presetBrightnessInput.value = String(initBr);
      presetBrightnessVal.textContent = `${initBr}%`;

      presetBrightnessInput.addEventListener('input', () => {
        const br = Number(presetBrightnessInput.value || 100);
        presetBrightnessVal.textContent = `${br}%`;
        localStorage.setItem('light_preset_brightness', String(br));
        if (presetBrTimer) clearTimeout(presetBrTimer);
        presetBrTimer = setTimeout(async () => {
          const targetPreset = activePresetName || $('.preset-btn.is-selected')?.dataset.lightPreset || 'NEUTRAL_WHITE';
          try {
            await apiPost('/api/light/preset', { preset: targetPreset, brightness: br });
          } catch {}
        }, 140);
      });
    }

    $$('[data-light-preset]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const preset = btn.dataset.lightPreset;
        activePresetName = preset;
        const br = Number(presetBrightnessInput?.value || 100);
        try {
          await apiPost('/api/light/preset', { preset, brightness: br });
          showToast(`Пресет: ${btn.textContent.trim()} (${br}%)`);
          loadLightStatus();
        } catch (err) {
          showToast(`Ошибка: ${err.message}`, 'error');
        }
      });
    });

    const rgbInput = $('#rgb-color-input');
    rgbInput?.addEventListener('input', () => {
      const { r, g, b } = hexToRgb(rgbInput.value);
      $('#rgb-readout').textContent = `${r}, ${g}, ${b}`;
    });

    $('#btn-apply-rgb')?.addEventListener('click', async () => {
      const rgb = hexToRgb(rgbInput.value);
      try {
        await apiPost('/api/light/color', rgb);
        showToast(`Цвет ленты: ${rgb.r}, ${rgb.g}, ${rgb.b}`);
      } catch (err) {
        showToast(`Ошибка: ${err.message}`, 'error');
      }
    });

    $('#switch-sync-openrgb')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const next = !isSwitchChecked(btn);
      setSwitchState(btn, next);
      try {
        await apiPost('/api/light/sync_openrgb', { enabled: next });
        showToast(next ? 'Синхронизация OpenRGB с лентой включена' : 'Синхронизация OpenRGB отключена');
      } catch (err) {
        setSwitchState(btn, !next);
        showToast(`Ошибка синхронизации: ${err.message}`, 'error');
      }
    });

    $('#light-backend-select')?.addEventListener('change', async (e) => {
      const backend = e.target.value;
      try {
        await apiPost('/api/light/backend', { backend });
        const msg = backend === 'ble'
          ? 'Источник: Bluetooth ПК'
          : backend === 'usb'
            ? 'Источник: USB / OpenRGB напрямую'
            : 'Источник: ESP32 (pc_sync)';
        showToast(msg);
      } catch (err) {
        showToast(`Ошибка смены источника: ${err.message}`, 'error');
      }
    });

    $('#effect-custom-select')?.addEventListener('change', (e) => {
      const mode = e.target.value;
      const colorsRow = $('#effect-colors-row');
      const secColor = $('#effect-color-secondary');
      if (colorsRow) {
        colorsRow.hidden = ['RAINBOW', 'LOAD', 'FIRE', 'AMBILIGHT'].includes(mode);
      }
      if (secColor) {
        secColor.hidden = mode !== 'PULSE';
      }
    });

    $('#btn-apply-custom-effect')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const mode = $('#effect-custom-select')?.value || 'BREATHE';
      const backend = $('#light-backend-select')?.value || 'esp32';
      const c1 = hexToRgb($('#effect-color-primary')?.value || '#8b5cf6');
      const c2 = hexToRgb($('#effect-color-secondary')?.value || '#ec4899');
      const speed = Number($('#effect-speed')?.value || 65);
      const brightness = Number($('#effect-bright')?.value || 90);
      btn.classList.add('is-pressed');
      btn.disabled = true;
      try {
        const res = await apiPost('/api/light/custom_effect', {
          mode,
          color1: [c1.r, c1.g, c1.b],
          color2: [c2.r, c2.g, c2.b],
          speed,
          brightness,
          backend,
        });
        showToast(`Эффект ${mode} запущен (${res.backend === 'ble' ? 'Bluetooth' : 'ESP32'})`);
        loadLightStatus();
      } catch (err) {
        showToast(`Ошибка настройки эффекта: ${err.message}`, 'error');
      } finally {
        btn.classList.remove('is-pressed');
        btn.disabled = false;
      }
    });

    $('#effect-speed')?.addEventListener('input', (e) => {
      const el = $('#effect-speed-val');
      if (el) el.textContent = `${e.target.value}%`;
    });
    $('#effect-bright')?.addEventListener('input', (e) => {
      const el = $('#effect-bright-val');
      if (el) el.textContent = `${e.target.value}%`;
    });

    $('#btn-scan-vpn')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      btn.classList.add('is-pressed');
      btn.disabled = true;
      const prev = btn.textContent;
      btn.textContent = 'Поиск серверов...';
      try {
        const res = await apiPost('/api/vpn/servers/scan', {});
        const amzSel = $('#vpn-amnezia-select');
        const happSel = $('#vpn-happ-select');
        if (amzSel && Array.isArray(res.amnezia)) {
          amzSel.innerHTML = '';
          res.amnezia.forEach((s) => {
            const opt = document.createElement('option');
            opt.value = s.name;
            const ping = s.latency_ms ? ` · ${s.latency_ms} мс` : (s.reachable ? ' · доступен' : ' · недоступен');
            opt.textContent = `${s.name}${ping}`;
            amzSel.appendChild(opt);
          });
          refreshCustomSelect(amzSel);
        }
        if (happSel && Array.isArray(res.happ)) {
          happSel.innerHTML = '';
          res.happ.forEach((s) => {
            const opt = document.createElement('option');
            opt.value = s.name;
            const ping = s.latency_ms ? ` · ${s.latency_ms} мс` : (s.reachable ? ' · доступен' : ' · недоступен');
            opt.textContent = `${s.name}${ping}`;
            happSel.appendChild(opt);
          });
          refreshCustomSelect(happSel);
        }
        showToast(`Найдено серверов: Amnezia (${res.amnezia?.length || 0}), Happ (${res.happ?.length || 0})`);
      } catch (err) {
        showToast(`Ошибка поиска серверов VPN: ${err.message}`, 'error');
      } finally {
        btn.classList.remove('is-pressed');
        btn.disabled = false;
        btn.textContent = prev;
      }
    });

    // OpenRGB
    const openRgbInput = $('#openrgb-color-input');
    openRgbInput?.addEventListener('input', () => {
      const { r, g, b } = hexToRgb(openRgbInput.value);
      $('#openrgb-rgb-readout').textContent = `${r}, ${g}, ${b}`;
    });

    $('#btn-openrgb-color')?.addEventListener('click', async () => {
      const rgb = hexToRgb(openRgbInput.value);
      try {
        await apiPost('/api/openrgb/color', rgb);
        showToast(`OpenRGB цвет: ${rgb.r}, ${rgb.g}, ${rgb.b}`);
      } catch (err) {
        showToast(`Ошибка OpenRGB: ${err.message}`, 'error');
      }
    });

    $('#btn-openrgb-off')?.addEventListener('click', async () => {
      try {
        await apiPost('/api/openrgb/off', {});
        showToast('Подсветка ПК (OpenRGB) выключена');
        loadOpenRgbStatus();
      } catch (err) {
        showToast(`Ошибка OpenRGB: ${err.message}`, 'error');
      }
    });

    $('#switch-openrgb-auto-off')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const next = !isSwitchChecked(btn);
      setSwitchState(btn, next);
      try {
        await apiPost('/api/openrgb/auto_off', { enabled: next });
        showToast(next ? 'Автоотключение OpenRGB включено' : 'Автоотключение OpenRGB выключено');
      } catch (err) {
        setSwitchState(btn, !next);
        showToast(`Ошибка: ${err.message}`, 'error');
      }
    });

    $('#btn-openrgb-install')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      const prev = btn.textContent;
      btn.textContent = 'Скачивание OpenRGB...';
      try {
        const res = await apiPost('/api/openrgb/install', {});
        showToast(res.message || 'OpenRGB установлен и запущен');
        loadOpenRgbStatus();
      } catch (err) {
        showToast(`Не удалось установить OpenRGB: ${err.message}`, 'error');
      } finally {
        btn.disabled = false;
        btn.textContent = prev;
      }
    });

    $('#btn-openrgb-start')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const res = await apiPost('/api/openrgb/start_server', {});
        showToast(res.message || 'SDK-сервер OpenRGB запущен');
        loadOpenRgbStatus();
      } catch (err) {
        showToast(`Ошибка запуска OpenRGB: ${err.message}`, 'error');
      } finally {
        btn.disabled = false;
      }
    });

    // Bluetooth LED Scanner & Control
    const bleColorInput = $('#ble-color-input');
    bleColorInput?.addEventListener('input', () => {
      const { r, g, b } = hexToRgb(bleColorInput.value);
      $('#ble-rgb-readout').textContent = `${r}, ${g}, ${b}`;
    });

    $('#btn-ble-scan')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const via = $('#ble-scan-via')?.value || 'pc';
      btn.classList.add('is-pressed');
      btn.disabled = true;
      const prev = btn.textContent;
      btn.textContent = 'Поиск Bluetooth...';
      try {
        const res = await apiPost('/api/ble/scan', { timeout: 5, via });
        renderBleDevices(res.devices || []);
        if (res.hint) {
          const list = $('#ble-devices-list');
          if (list) list.innerHTML = `<p class="card-desc" style="color:var(--accent-warm);">${escapeHtml(res.hint)}</p>`;
          showToast(res.hint, 'error');
        } else {
          showToast(`Найдено Bluetooth-устройств: ${res.count || 0}`);
        }
      } catch (err) {
        showToast(`Ошибка сканирования Bluetooth: ${err.message}`, 'error');
      } finally {
        btn.classList.remove('is-pressed');
        btn.disabled = false;
        btn.textContent = prev;
      }
    });

    $('#btn-ble-on')?.addEventListener('click', async () => {
      const protocol = $('#ble-protocol-select')?.value;
      try {
        await apiPost('/api/ble/power', { on: true, protocol });
        showToast('Bluetooth-лента включена');
      } catch (err) {
        showToast(`Ошибка BLE: ${err.message}`, 'error');
      }
    });

    $('#btn-ble-off')?.addEventListener('click', async () => {
      const protocol = $('#ble-protocol-select')?.value;
      try {
        await apiPost('/api/ble/power', { on: false, protocol });
        showToast('Bluetooth-лента выключена');
      } catch (err) {
        showToast(`Ошибка BLE: ${err.message}`, 'error');
      }
    });

    $('#btn-ble-color')?.addEventListener('click', async () => {
      const rgb = hexToRgb(bleColorInput.value);
      const protocol = $('#ble-protocol-select')?.value;
      try {
        await apiPost('/api/ble/color', { ...rgb, protocol });
        showToast(`BLE цвет: ${rgb.r}, ${rgb.g}, ${rgb.b}`);
      } catch (err) {
        showToast(`Ошибка цвета BLE: ${err.message}`, 'error');
      }
    });

    // Screenshot & Power Confirm
    $('#btn-refresh-screenshot')?.addEventListener('click', loadScreenshot);
    $('#btn-refresh-vpn')?.addEventListener('click', loadVpnStatus);

    $('#switch-auto-screenshot')?.addEventListener('click', (e) => {
      const btn = e.currentTarget;
      const next = !isSwitchChecked(btn);
      setSwitchState(btn, next);
      clearInterval(state.autoScreenshotTimer);
      if (next) {
        loadScreenshot();
        state.autoScreenshotTimer = setInterval(loadScreenshot, 5000);
      }
    });

    const confirmBar = $('#power-confirm-bar');
    const confirmText = $('#power-confirm-text');
    $('#btn-ask-reboot')?.addEventListener('click', () => {
      state.pendingPowerAction = '/api/power/reboot';
      confirmText.textContent = 'Перезагрузить компьютер?';
      confirmBar.hidden = false;
    });
    $('#btn-ask-shutdown')?.addEventListener('click', () => {
      state.pendingPowerAction = '/api/power/shutdown';
      confirmText.textContent = 'Выключить компьютер?';
      confirmBar.hidden = false;
    });
    $('#btn-power-confirm-no')?.addEventListener('click', () => {
      state.pendingPowerAction = null;
      confirmBar.hidden = true;
    });
    $('#btn-power-confirm-yes')?.addEventListener('click', async () => {
      if (!state.pendingPowerAction) return;
      const endpoint = state.pendingPowerAction;
      confirmBar.hidden = true;
      state.pendingPowerAction = null;
      try {
        await apiPost(endpoint, {});
        showToast('Команда питания отправлена');
      } catch (err) {
        showToast(`Ошибка: ${err.message}`, 'error');
      }
    });

    $('#btn-auto-bypass')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const report = $('#auto-bypass-report');
      btn.disabled = true;
      const prev = btn.textContent;
      btn.textContent = 'Скачивание и проверка...';
      if (report) report.textContent = 'Выполняю авто-настройку обхода...';
      try {
        const res = await apiPost('/api/bypass/auto_setup', {});
        showToast(res.summary || 'Авто-настройка обхода завершена');
        if (report) {
          report.innerHTML = (res.steps || []).map((s) => `• ${escapeHtml(s)}`).join('<br>');
        }
        loadSettings();
      } catch (err) {
        showToast(`Ошибка авто-настройки: ${err.message}`, 'error');
        if (report) report.textContent = `Ошибка: ${err.message}`;
      } finally {
        btn.disabled = false;
        btn.textContent = prev;
      }
    });

    $('#switch-updater-auto')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const next = !isSwitchChecked(btn);
      setSwitchState(btn, next);
      try {
        await apiPost('/api/updater/auto_check', { enabled: next });
        showToast(next ? 'Автопроверка обновлений включена' : 'Автопроверка обновлений выключена');
      } catch (err) {
        setSwitchState(btn, !next);
        showToast(`Ошибка: ${err.message}`, 'error');
      }
    });

    let updaterReleases = [];
    let updaterCurrentVer = '';
    let pendingRollbackTag = '';

    function formatReleaseMarkdown(raw) {
      const text = String(raw || '').trim();
      if (!text) return '<p class="card-desc">Описание релиза на GitHub не указано.</p>';
      const lines = text.split(/\r?\n/);
      let html = '';
      let inList = false;
      const formatInline = (s) => {
        let out = escapeHtml(s);
        out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
        out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
        out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
        return out;
      };
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed) {
          if (inList) { html += '</ul>'; inList = false; }
          continue;
        }
        const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
        if (hMatch) {
          if (inList) { html += '</ul>'; inList = false; }
          const tag = hMatch[1].length <= 2 ? 'h3' : 'h4';
          html += `<${tag}>${formatInline(hMatch[2])}</${tag}>`;
          continue;
        }
        const liMatch = trimmed.match(/^[-*•]\s+(.+)$/);
        if (liMatch) {
          if (!inList) { html += '<ul>'; inList = true; }
          html += `<li>${formatInline(liMatch[1])}</li>`;
          continue;
        }
        if (inList) { html += '</ul>'; inList = false; }
        html += `<p style="margin:4px 0;">${formatInline(trimmed)}</p>`;
      }
      if (inList) html += '</ul>';
      return html;
    }

    function renderReleaseDetails(tagName) {
      const card = $('#updater-release-card');
      if (!card) return;
      const rel = updaterReleases.find((r) => r.tag_name === tagName);
      if (!rel) {
        card.hidden = true;
        return;
      }
      card.hidden = false;
      const titleEl = $('#updater-release-title');
      const badgeEl = $('#updater-release-badge');
      const dateEl = $('#updater-release-date');
      const linkEl = $('#updater-release-link');
      const warnEl = $('#updater-old-warning');
      const bodyEl = $('#updater-release-body');

      if (titleEl) titleEl.textContent = rel.name || rel.tag_name;
      const isCur = rel.version === updaterCurrentVer;
      if (badgeEl) {
        if (isCur) {
          badgeEl.textContent = 'Текущая';
          badgeEl.style.color = 'var(--accent)';
        } else if (rel.is_older) {
          badgeEl.textContent = 'Старая версия';
          badgeEl.style.color = '#fbbf24';
        } else {
          badgeEl.textContent = 'Новая версия';
          badgeEl.style.color = 'var(--accent)';
        }
      }
      if (dateEl) {
        if (rel.published_at) {
          const d = new Date(rel.published_at);
          dateEl.textContent = Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString('ru-RU');
          dateEl.hidden = !dateEl.textContent;
        } else {
          dateEl.hidden = true;
        }
      }
      if (linkEl) {
        if (rel.html_url) {
          linkEl.href = rel.html_url;
          linkEl.hidden = false;
        } else {
          linkEl.hidden = true;
        }
      }
      if (warnEl) warnEl.hidden = !rel.is_older;
      if (bodyEl) bodyEl.innerHTML = formatReleaseMarkdown(rel.body);
    }

    async function runApplyUpdate(tagName) {
      const btn = $('#btn-apply-update');
      const statusEl = $('#updater-status-text');
      const confirmBar = $('#updater-confirm-bar');
      if (confirmBar) confirmBar.hidden = true;
      pendingRollbackTag = '';
      if (btn) {
        btn.classList.add('is-pressed');
        btn.disabled = true;
        btn.textContent = 'Скачивание версии...';
      }
      try {
        const res = await apiPost('/api/updater/apply', { tag_name: tagName });
        if (res.success) {
          if (statusEl) statusEl.textContent = res.message || 'Установка запущена!';
          showToast(res.message || 'Установка запущена');
        } else {
          if (statusEl) statusEl.textContent = res.error || 'Ошибка обновления';
          showToast(res.error || 'Ошибка обновления', 'error');
        }
      } catch (err) {
        showToast(`Ошибка обновления: ${err.message}`, 'error');
      } finally {
        if (btn) {
          btn.classList.remove('is-pressed');
          btn.disabled = false;
          btn.textContent = 'Установить выбранную версию';
        }
      }
    }

    $('#updater-version-select')?.addEventListener('change', (e) => {
      const confirmBar = $('#updater-confirm-bar');
      if (confirmBar) confirmBar.hidden = true;
      pendingRollbackTag = '';
      renderReleaseDetails(e.target.value);
    });

    $('#btn-updater-confirm-no')?.addEventListener('click', () => {
      const confirmBar = $('#updater-confirm-bar');
      if (confirmBar) confirmBar.hidden = true;
      pendingRollbackTag = '';
    });

    $('#btn-updater-confirm-yes')?.addEventListener('click', async () => {
      const tag = pendingRollbackTag || $('#updater-version-select')?.value || '';
      if (!tag) return;
      await runApplyUpdate(tag);
    });

    $('#btn-check-update')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const statusEl = $('#updater-status-text');
      const applyBtn = $('#btn-apply-update');
      const verSel = $('#updater-version-select');
      const confirmBar = $('#updater-confirm-bar');
      if (confirmBar) confirmBar.hidden = true;
      pendingRollbackTag = '';
      btn.classList.add('is-pressed');
      btn.disabled = true;
      if (statusEl) statusEl.textContent = 'Загрузка списка релизов с GitHub...';
      try {
        const res = await apiPost('/api/updater/check', {});
        const relsRes = await apiGet('/api/updater/releases');
        const releases = relsRes.releases || [];
        updaterReleases = releases;
        updaterCurrentVer = relsRes.current_version || res.current_version || '';

        if (verSel && releases.length > 0) {
          verSel.innerHTML = '';
          releases.forEach((rel) => {
            const opt = document.createElement('option');
            opt.value = rel.tag_name;
            const isCur = rel.version === updaterCurrentVer;
            opt.textContent = `${rel.tag_name}${isCur ? ' (текущая)' : ''}`;
            verSel.appendChild(opt);
          });
          verSel.hidden = false;
          refreshCustomSelect(verSel);
          renderReleaseDetails(verSel.value);
          if (applyBtn) {
            applyBtn.hidden = false;
            applyBtn.textContent = 'Установить выбранную версию';
          }
        } else if (verSel) {
          verSel.hidden = true;
          refreshCustomSelect(verSel);
          renderReleaseDetails('');
        }

        if (!res.success && releases.length === 0) {
          if (statusEl) statusEl.textContent = res.error || 'Релизы не найдены';
          if (applyBtn) applyBtn.hidden = true;
          showToast(res.error || 'Ошибка проверки обновлений', 'error');
          return;
        }

        if (res.update_available) {
          if (statusEl) statusEl.textContent = `Доступна новая версия v${res.latest_version} (текущая v${res.current_version}). Доступно релизов: ${releases.length}.`;
          showToast(`Найдено обновление: v${res.latest_version}`);
        } else {
          if (statusEl) statusEl.textContent = `Установлена актуальная версия v${res.current_version}. Можно выбрать любую версию из списка (${releases.length}) для переустановки или отката.`;
          showToast('Список версий загружен');
        }
      } catch (err) {
        if (statusEl) statusEl.textContent = `Ошибка: ${err.message}`;
        showToast(`Ошибка проверки обновлений: ${err.message}`, 'error');
      } finally {
        btn.classList.remove('is-pressed');
        btn.disabled = false;
      }
    });

    $('#btn-apply-update')?.addEventListener('click', async () => {
      const tagName = $('#updater-version-select')?.value || '';
      const rel = updaterReleases.find((r) => r.tag_name === tagName);
      if (rel && rel.is_older) {
        pendingRollbackTag = tagName;
        const confirmBar = $('#updater-confirm-bar');
        const confirmText = $('#updater-confirm-text');
        if (confirmText) {
          confirmText.textContent = `Точно обновить на старую версию ${rel.tag_name}? Мы не рекомендуем откатываться на устаревшие релизы.`;
        }
        if (confirmBar) confirmBar.hidden = false;
        return;
      }
      await runApplyUpdate(tagName);
    });

    // Settings & Logs
    $('#input-api-base').value = state.apiBase;
    $('#footer-api-url').textContent = state.apiBase;

    $('#btn-save-api-base')?.addEventListener('click', () => {
      const raw = $('#input-api-base').value.trim().replace(/\/+$/, '');
      if (!raw) return;
      state.apiBase = raw;
      localStorage.setItem(STORAGE_API_KEY, raw);
      $('#footer-api-url').textContent = raw;
      showToast(`API URL сохранён: ${raw}`);
      loadStatus();
    });

    $('#switch-env-autoshot')?.addEventListener('click', (e) => {
      setSwitchState(e.currentTarget, !isSwitchChecked(e.currentTarget));
    });

    $('#env-settings-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const payload = {
        DEFAULT_WORKSPACE: $('#env-workspace').value.trim(),
        STEP_POLL_INTERVAL: $('#env-poll').value.trim(),
        WEBAPP_PORT: $('#env-port').value.trim(),
        AUTO_SCREENSHOT_ON_FINISH: isSwitchChecked($('#switch-env-autoshot')),
        AMNEZIA_EXE_PATH: $('#env-amnezia').value.trim(),
        VPN_INTERFACE_KEYWORDS: $('#env-vpn-kw').value.trim(),
        TELEGRAM_BYPASS_MODE: $('#env-bypass-mode') ? $('#env-bypass-mode').value : 'auto',
        TELEGRAM_API_BASE: $('#env-api-base') ? $('#env-api-base').value.trim() : '',
        TELEGRAM_PROXY_URL: $('#env-proxy-url') ? $('#env-proxy-url').value.trim() : '',
        BYEDPI_ARGS: $('#env-byedpi-args') ? $('#env-byedpi-args').value.trim() : '',
      };
      const token = $('#env-token').value.trim();
      const admins = $('#env-admins').value.trim();
      if (token) payload.TELEGRAM_BOT_TOKEN = token;
      if (admins) payload.ADMIN_USER_IDS = admins;

      try {
        await apiPost('/api/settings', payload);
        $('#env-token').value = '';
        showToast('Настройки .env сохранены');
      } catch (err) {
        showToast(`Ошибка сохранения: ${err.message}`, 'error');
      }
    });

    $('#btn-refresh-logs')?.addEventListener('click', loadLogs);
    $('#log-lines-select')?.addEventListener('change', loadLogs);

    $('#btn-probe-bypass')?.addEventListener('click', async () => {
      const box = $('#bypass-probe-results');
      if (box) box.innerHTML = '<span>Проверка каналов обхода...</span>';
      try {
        const res = await apiPost('/api/bypass/probe', {
          mode: $('#env-bypass-mode') ? $('#env-bypass-mode').value : 'auto',
          api_base: $('#env-api-base') ? $('#env-api-base').value.trim() || null : null,
          proxy_url: $('#env-proxy-url') ? $('#env-proxy-url').value.trim() || null : null,
        });
        if (box && Array.isArray(res.results)) {
          box.innerHTML = '';
          res.results.forEach((r) => {
            const row = document.createElement('div');
            row.className = 'recessed-box';
            row.style.padding = '6px 10px';
            const badge = r.ok ? `OK (${r.latency_ms} мс)` : `ERR: ${r.error || 'таймаут'}`;
            row.textContent = `${r.label}: ${badge}`;
            box.appendChild(row);
          });
        }
      } catch (err) {
        if (box) box.textContent = `Ошибка проверки: ${err.message}`;
      }
    });

    $('#switch-auto-logs')?.addEventListener('click', (e) => {
      const btn = e.currentTarget;
      const next = !isSwitchChecked(btn);
      setSwitchState(btn, next);
      clearInterval(state.autoLogsTimer);
      if (next) {
        loadLogs();
        state.autoLogsTimer = setInterval(loadLogs, 4000);
      }
    });

    /* Apps Auto-Discovery & Universal Launcher */
    let appsSearchTimer = null;
    $('#btn-refresh-apps')?.addEventListener('click', () => loadApps(true));
    $('#btn-launch-app')?.addEventListener('click', () => {
      const target = ($('#app-launch-input')?.value || '').trim();
      if (target) launchAppTarget(target);
    });
    $('#app-launch-input')?.addEventListener('input', () => {
      clearTimeout(appsSearchTimer);
      appsSearchTimer = setTimeout(() => loadApps(false), 220);
    });
    $('#app-launch-input')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        const target = ($('#app-launch-input')?.value || '').trim();
        if (target) launchAppTarget(target);
      }
    });
  }

  async function loadApps(refresh = false) {
    const coreEl = $('#core-tools-grid');
    const listEl = $('#apps-list');
    const query = ($('#app-launch-input')?.value || '').trim();
    try {
      const data = await apiGet(`/api/apps?q=${encodeURIComponent(query)}&refresh=${refresh ? 1 : 0}`);
      if (coreEl && data.core) {
        coreEl.innerHTML = '';
        ['antigravity', 'opencode', 'openrgb'].forEach((k) => {
          const item = data.core[k];
          if (!item) return;
          const box = document.createElement('div');
          box.className = 'recessed-box';
          const statusLabel = item.installed ? (item.running ? 'Запущен' : 'Найден') : 'Не найден';
          const pathText = item.path || '—';
          box.innerHTML = `
            <div class="recessed-label">${item.name} · <span class="mono">${statusLabel}</span></div>
            <div class="recessed-value mono" style="font-size:12px;overflow-wrap:anywhere;margin:4px 0 8px;"></div>
          `;
          box.querySelector('.recessed-value').textContent = pathText;
          if (item.path) {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'keycap-btn';
            btn.textContent = 'Запустить';
            btn.addEventListener('click', () => launchAppTarget(item.path));
            box.appendChild(btn);
          }
          coreEl.appendChild(box);
        });
      }
      if (listEl && Array.isArray(data.apps)) {
        listEl.innerHTML = '';
        data.apps.forEach((app) => {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'keycap-btn';
          btn.style.justifyContent = 'flex-start';
          btn.style.textAlign = 'left';
          btn.style.overflow = 'hidden';
          btn.style.textOverflow = 'ellipsis';
          btn.style.whiteSpace = 'nowrap';
          btn.title = app.path;
          btn.textContent = app.name;
          btn.addEventListener('click', () => launchAppTarget(app.path));
          listEl.appendChild(btn);
        });
      }
    } catch (err) {
      if (coreEl) coreEl.innerHTML = `<div class="recessed-box"><div class="recessed-value mono">Ошибка поиска: ${err.message}</div></div>`;
    }
  }

  async function launchAppTarget(target) {
    try {
      const res = await apiPost('/api/apps/launch', { target });
      showToast(res.message || `Запущено: ${res.name || target}`);
    } catch (err) {
      showToast(`Ошибка запуска: ${err.message}`, 'error');
    }
  }

  function initWindowControls() {
    const winControls = $('#win-controls');
    const sendWin = (cmd) => {
      if (window.ipc && typeof window.ipc.postMessage === 'function') {
        window.ipc.postMessage(cmd);
      }
    };
    if (!window.ipc && winControls) {
      winControls.style.display = 'none';
    }
    ['min', 'max', 'close'].forEach((kind) => {
      const btn = $(`#win-${kind}`);
      if (!btn) return;
      btn.addEventListener('mousedown', (e) => e.stopPropagation());
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        sendWin(`win_${kind}`);
      });
    });

    document.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      if (e.target.closest('button, a, input, select, textarea, .tablist, .status-pill')) return;
      if (e.clientY <= 56 || e.target.closest('.site-header, .app-header, .header-inner')) {
        sendWin('win_drag');
      }
    });
    const header = $('.site-header') || $('.app-header');
    if (header) {
      header.addEventListener('dblclick', (e) => {
        if (e.target.closest('button, a, input, select, textarea, .tablist, .status-pill')) return;
        sendWin('win_max');
      });
    }
  }

  function refreshCustomSelect(sel) {
    if (!sel) return;
    const wrap = sel.closest('.custom-select');
    if (!wrap) return;
    wrap.hidden = sel.hidden;
    const labelEl = wrap.querySelector('.custom-select-label');
    const menu = wrap.querySelector('.custom-select-menu');
    const opts = Array.from(sel.options || []);
    const activeOpt = opts[sel.selectedIndex] || opts[0];
    if (labelEl) labelEl.textContent = activeOpt ? activeOpt.textContent : '—';
    if (!menu) return;
    menu.innerHTML = '';
    opts.forEach((opt, idx) => {
      const item = document.createElement('button');
      item.type = 'button';
      item.className = `custom-select-option${idx === sel.selectedIndex ? ' is-selected' : ''}`;
      item.textContent = opt.textContent;
      item.addEventListener('click', (e) => {
        e.stopPropagation();
        sel.selectedIndex = idx;
        sel.dispatchEvent(new Event('change', { bubbles: true }));
        refreshCustomSelect(sel);
        wrap.classList.remove('is-open');
      });
      menu.appendChild(item);
    });
  }

  function initCustomSelects() {
    $$('select').forEach((sel) => {
      if (sel.dataset.customized === '1') return;
      sel.dataset.customized = '1';
      const wrap = document.createElement('div');
      wrap.className = 'custom-select';
      if (sel.style.width === '100%') wrap.classList.add('is-full');
      if (sel.hidden) wrap.hidden = true;

      const trigger = document.createElement('button');
      trigger.type = 'button';
      trigger.className = 'custom-select-trigger';
      trigger.title = sel.title || '';
      trigger.innerHTML = `<span class="custom-select-label truncate"></span><svg class="custom-select-arrow" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>`;

      const menu = document.createElement('div');
      menu.className = 'custom-select-menu';

      sel.parentNode.insertBefore(wrap, sel);
      sel.classList.add('custom-select-native');
      wrap.appendChild(sel);
      wrap.appendChild(trigger);
      wrap.appendChild(menu);

      menu.addEventListener('wheel', (e) => {
        if (menu.scrollHeight > menu.clientHeight) {
          e.preventDefault();
          e.stopPropagation();
          menu.scrollTop += e.deltaY;
        }
      }, { passive: false });

      trigger.addEventListener('click', (e) => {
        e.stopPropagation();
        const wasOpen = wrap.classList.contains('is-open');
        $$('.custom-select.is-open').forEach((w) => w.classList.remove('is-open', 'open-up'));
        if (!wasOpen) {
          const rect = trigger.getBoundingClientRect();
          const spaceBelow = window.innerHeight - rect.bottom - 16;
          const spaceAbove = rect.top - 16;
          if (spaceBelow < 220 && spaceAbove > spaceBelow) {
            wrap.classList.add('open-up');
            menu.style.maxHeight = `${Math.max(140, Math.min(260, Math.floor(spaceAbove)))}px`;
          } else {
            wrap.classList.remove('open-up');
            menu.style.maxHeight = `${Math.max(140, Math.min(260, Math.floor(spaceBelow)))}px`;
          }
          wrap.classList.add('is-open');
          const activeOpt = menu.querySelector('.custom-select-option.is-selected');
          if (activeOpt) activeOpt.scrollIntoView({ block: 'nearest' });
        }
      });

      sel.addEventListener('change', () => refreshCustomSelect(sel));
      refreshCustomSelect(sel);
    });

    document.addEventListener('click', () => {
      $$('.custom-select.is-open').forEach((w) => w.classList.remove('is-open'));
    });
  }

  function initSwaPersonalization() {
    const KEY = 'swa_ui_prefs';
    let prefs = { themeMode: 'system', accent: '#10b981', glass: false, ambient: true, blur: 12, navPos: 'top', motion: 'full', snow: true };
    try {
      const saved = JSON.parse(localStorage.getItem(KEY) || 'null');
      if (saved && typeof saved === 'object') prefs = { ...prefs, ...saved };
    } catch {}

    const savePrefs = () => {
      try { localStorage.setItem(KEY, JSON.stringify(prefs)); } catch {}
    };

    const applyAll = () => {
      const root = document.documentElement;
      const effTheme = prefs.themeMode === 'system' ? getSystemTheme() : prefs.themeMode;
      applyTheme(effTheme, prefs.themeMode !== 'system');
      if (prefs.themeMode === 'system') localStorage.removeItem(STORAGE_THEME_KEY);

      root.style.setProperty('--accent', prefs.accent || '#10b981');
      root.classList.toggle('swa-glass', Boolean(prefs.glass));
      root.classList.toggle('swa-no-ambient', !prefs.ambient);
      root.style.setProperty('--lg-blur', `${prefs.blur ?? 12}px`);
      root.setAttribute('data-motion', prefs.motion || 'full');

      const navEl = $('.tab-nav');
      const headerInner = $('.header-inner');
      const headerActions = $('.header-actions');
      const pos = prefs.navPos || 'top';
      document.body.classList.remove('nav-pos-top', 'nav-pos-left', 'nav-pos-right', 'nav-pos-bottom');
      document.body.classList.add(`nav-pos-${pos}`);
      if (navEl) {
        if (pos === 'top' && headerInner) {
          if (navEl.parentElement !== headerInner) {
            headerInner.insertBefore(navEl, headerActions || null);
          }
        } else if (pos !== 'top' && navEl.parentElement !== document.body) {
          document.body.appendChild(navEl);
        }
      }
      setTimeout(syncNavPill, 40);

      if ($('#swa-theme-mode')) { $('#swa-theme-mode').value = prefs.themeMode; refreshCustomSelect($('#swa-theme-mode')); }
      if ($('#swa-nav-pos')) { $('#swa-nav-pos').value = prefs.navPos; refreshCustomSelect($('#swa-nav-pos')); }
      if ($('#swa-motion-mode')) { $('#swa-motion-mode').value = prefs.motion; refreshCustomSelect($('#swa-motion-mode')); }
      if ($('#swa-accent-custom')) $('#swa-accent-custom').value = prefs.accent || '#10b981';
      if ($('#swa-blur-range')) $('#swa-blur-range').value = String(prefs.blur ?? 12);
      if ($('#swa-blur-val')) $('#swa-blur-val').textContent = `${prefs.blur ?? 12}px`;
      setSwitchState($('#switch-swa-glass'), Boolean(prefs.glass));
      setSwitchState($('#switch-swa-ambient'), Boolean(prefs.ambient));
      setSwitchState($('#switch-swa-snow'), Boolean(prefs.snow));
      $$('.swatch-btn').forEach((b) => b.classList.toggle('is-active', b.dataset.accent === prefs.accent));
      const snowActive = Boolean(prefs.snow) && prefs.motion !== 'off';
      if (window.SwaSnow && typeof window.SwaSnow.setEnabled === 'function') {
        window.SwaSnow.setEnabled(snowActive);
      }
    };

    $('#swa-theme-mode')?.addEventListener('change', (e) => { prefs.themeMode = e.target.value; savePrefs(); applyAll(); });
    $('#swa-nav-pos')?.addEventListener('change', (e) => { prefs.navPos = e.target.value; savePrefs(); applyAll(); });
    $('#swa-motion-mode')?.addEventListener('change', (e) => { prefs.motion = e.target.value; savePrefs(); applyAll(); });
    $('#swa-accent-custom')?.addEventListener('input', (e) => { prefs.accent = e.target.value; savePrefs(); applyAll(); });
    $$('.swatch-btn').forEach((b) => b.addEventListener('click', () => { prefs.accent = b.dataset.accent; savePrefs(); applyAll(); }));
    $('#switch-swa-glass')?.addEventListener('click', () => { prefs.glass = !prefs.glass; savePrefs(); applyAll(); });
    $('#switch-swa-ambient')?.addEventListener('click', () => { prefs.ambient = !prefs.ambient; savePrefs(); applyAll(); });
    $('#switch-swa-snow')?.addEventListener('click', () => { prefs.snow = !prefs.snow; savePrefs(); applyAll(); });
    $('#swa-blur-range')?.addEventListener('input', (e) => { prefs.blur = Number(e.target.value); savePrefs(); applyAll(); });

    applyAll();
  }

  /* ==================== INIT ==================== */
  function init() {
    initTheme();
    initTabs();
    initWindowControls();
    initCustomSelects();
    initSwaPersonalization();
    initCursorSpotlight();
    initMagneticCtas();
    initScrollReveals();
    bindEvents();
    loadStatus();
    state.statusTimer = setInterval(loadStatus, 3000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();

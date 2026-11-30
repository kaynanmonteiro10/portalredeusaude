(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const text = value => value === null || value === undefined || value === '' ? 'Não informado' : String(value);
  const state = { active: false, epoch: 0, timer: null, controller: null, busy: false, mode: 'range', start: '', end: '', year: '', snapshots: new Map(), attempted: new Set(), companies: [], companyId: '', job: null, error: '', link: null, detail: null, polls: 0, pending: false, searchTimer: null };
  const INDICATORS = [['plan', 'Plano'], ['paymentType', 'Forma de pagamento'], ['periodStatus', 'Situação no período'], ['currentStatus', 'Situação atual'], ['clientType', 'Tipo de cliente'], ['state', 'Estado'], ['city', 'Cidade']];
  const today = () => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  };
  const key = () => `${state.start}/${state.end}`;
  const admin = () => window.PortalAccess?.Access?.user?.role === 'admin';
  const visible = () => state.active && admin() && !document.hidden && !el('vendasScreen').classList.contains('hidden') && !document.body.classList.contains('locked');
  const current = () => state.snapshots.get(key());
  const isAggregate = snapshot => (snapshot === undefined ? current() : snapshot)?.granularity === 'month';
  const status = row => row.kind === 'cancelled' ? 'Cancelado' : text(row.status);
  const team = row => text(row.team);
  const seller = row => text(row.seller);
  const dateLabel = value => {
    if (!value) return 'Não informado';
    const d = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T12:00:00` : value);
    return Number.isNaN(d.getTime()) ? text(value) : d.toLocaleString('pt-BR', /^\d{4}-\d{2}-\d{2}$/.test(value) ? { year: 'numeric', month: '2-digit', day: '2-digit' } : {});
  };
  const numeric = value => {
    if (typeof value === 'number') return Number.isFinite(value) ? value : 0;
    const n = Number(String(value || '0').replace(/R\$|%|\s/g, '').replace(/\./g, '').replace(',', '.'));
    return Number.isFinite(n) ? n : 0;
  };
  const money = value => (Number.isFinite(value) ? value : numeric(value)).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
  const pct = value => `${(Number.isFinite(value) ? value : 0).toLocaleString('pt-BR', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;
  const compact = value => {
    const v = numeric(value);
    const abs = Math.abs(v);
    if (!abs) return 'R$ 0';
    if (abs >= 1e6) return `R$ ${(v / 1e6).toFixed(1).replace('.', ',')} mi`;
    if (abs >= 1e3) return `R$ ${(v / 1e3).toFixed(1).replace('.', ',')} mil`;
    return money(v);
  };
  const toISO = value => {
    const m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(String(value || '').trim());
    return m ? `${m[3]}-${m[2]}-${m[1]}` : '';
  };
  const enumerateDays = (start, end) => {
    const out = [];
    if (!/^\d{4}-\d{2}-\d{2}$/.test(start) || !/^\d{4}-\d{2}-\d{2}$/.test(end)) return out;
    let cursor = Date.parse(`${start}T00:00:00Z`);
    const last = Date.parse(`${end}T00:00:00Z`);
    if (!Number.isFinite(cursor) || !Number.isFinite(last) || cursor > last) return out;
    while (cursor <= last && out.length < 40) {
      const iso = new Date(cursor).toISOString().slice(0, 10);
      out.push({ iso, label: `${iso.slice(8, 10)}/${iso.slice(5, 7)}` });
      cursor += 86400000;
    }
    return out;
  };
  const windowLabel = snapshot => {
    if (!snapshot) return `${dateLabel(state.start)} a ${dateLabel(state.end)}`;
    if (isAggregate(snapshot)) return `Ano ${String(snapshot.start).slice(0, 4)}`;
    return `${dateLabel(snapshot.start)} a ${dateLabel(snapshot.end)}`;
  };

  function invalidate() {
    state.epoch += 1;
    clearTimeout(state.timer);
    state.timer = null;
    state.controller?.abort();
    state.controller = null;
    state.busy = false;
  }
  function valid(epoch, token) {
    return epoch === state.epoch && visible() && token === window.PortalAccess.Access.token;
  }
  async function request(path, options, epoch, token) {
    state.controller = new AbortController();
    const response = await fetch(`${window.PORTAL_API_BASE || ''}${path}`, { ...options, signal: state.controller.signal, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` } });
    const data = await response.json().catch(() => ({}));
    if (!valid(epoch, token)) throw new DOMException('Resposta antiga', 'AbortError');
    if (response.status === 401) {
      clearSession();
      showLogin(data.error || 'Faça login para continuar.');
      throw new DOMException('Sessão encerrada', 'AbortError');
    }
    if (response.status === 423) {
      showSystemLock(data);
      throw new DOMException('Portal bloqueado', 'AbortError');
    }
    if (!response.ok) throw new Error(data.error || 'Não foi possível consultar as vendas. Tente novamente pelo botão Consultar.');
    return data;
  }
  function periodError(start, end) {
    const parse = value => {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return NaN;
      const n = Date.parse(`${value}T00:00:00Z`);
      return Number.isFinite(n) && new Date(n).toISOString().slice(0, 10) === value ? n : NaN;
    };
    const a = parse(start), b = parse(end);
    if (!Number.isFinite(a) || !Number.isFinite(b)) return 'Informe duas datas válidas.';
    if (start > today() || end > today()) return 'Não são permitidas datas futuras.';
    if (a > b) return 'A data inicial deve ser anterior ou igual à final.';
    if ((b - a) / 86400000 + 1 > 31) return 'Selecione um período de até 31 dias.';
    return '';
  }
  function monthBounds(value) {
    const match = /^(\d{4})-(\d{2})$/.exec(String(value || ''));
    if (!match || Number(match[2]) < 1 || Number(match[2]) > 12) return null;
    const last = new Date(Number(match[1]), Number(match[2]), 0).getDate();
    return { start: `${match[1]}-${match[2]}-01`, end: `${match[1]}-${match[2]}-${String(last).padStart(2, '0')}` };
  }
  function planWindow() {
    if (state.mode === 'month') {
      const value = el('vendasMonth').value;
      const bounds = monthBounds(value);
      if (!bounds) return { error: 'Escolha um mês válido.' };
      if (bounds.start > today()) return { error: 'Não é possível consultar um mês futuro.' };
      return { queryMode: 'range', start: bounds.start, end: bounds.end > today() ? today() : bounds.end, year: '' };
    }
    if (state.mode === 'year') {
      const value = String(el('vendasYear').value || '').trim();
      const maxYear = Number(today().slice(0, 4));
      const year = Number(value);
      if (!/^\d{4}$/.test(value) || year < 2000 || year > maxYear) return { error: `Escolha um ano entre 2000 e ${maxYear}.` };
      return { queryMode: 'year', start: `${value}-01-01`, end: year === maxYear ? today() : `${value}-12-31`, year: value };
    }
    const start = el('vendasStart').value, end = el('vendasEnd').value;
    const error = periodError(start, end);
    if (error) return { error };
    return { queryMode: 'range', start, end, year: '' };
  }
  function queryParams() {
    const params = new URLSearchParams({ start: state.start, end: state.end });
    if (state.mode === 'year') { params.set('mode', 'year'); params.set('year', state.year); }
    return params;
  }
  function initializeDates() {
    if (state.start) return;
    state.end = today();
    state.start = `${state.end.slice(0, 7)}-01`;
    el('vendasStart').value = state.start;
    el('vendasEnd').value = state.end;
    el('vendasStart').max = el('vendasEnd').max = today();
    el('vendasMonth').value = state.end.slice(0, 7);
    el('vendasYear').value = state.end.slice(0, 4);
    el('vendasYear').max = state.end.slice(0, 4);
  }
  function applyMode(mode) {
    state.mode = ['month', 'year'].includes(mode) ? mode : 'range';
    const tabs = el('vendasModes').querySelectorAll('button[data-mode]');
    tabs.forEach(button => {
      const active = button.dataset.mode === state.mode;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    el('vendasPeriodForm').querySelectorAll('label[data-window]').forEach(label => {
      label.classList.toggle('hidden', label.dataset.window !== state.mode);
    });
    if (state.mode === 'month' && !el('vendasMonth').value) el('vendasMonth').value = today().slice(0, 7);
    if (state.mode === 'year' && !el('vendasYear').value) el('vendasYear').value = today().slice(0, 4);
  }
  function accept(data) {
    const snapshot = data.snapshot;
    if (snapshot && snapshot.start === state.start && snapshot.end === state.end) state.snapshots.set(key(), snapshot);
    state.job = data.job || null;
    state.companies = Array.isArray(data.companies) ? data.companies : [];
    if (state.job && state.job.start === state.start && state.job.end === state.end && (state.job.startedAt || state.job.running || state.job.error)) state.attempted.add(key());
    state.error = state.job?.start === state.start && state.job?.end === state.end && state.job?.error ? text(state.job.error) : '';
    fillFilters();
    render();
  }
  function schedule() {
    clearTimeout(state.timer);
    if (!visible() || state.error) return;
    if (state.job?.running && state.polls >= 360) {
      state.error = 'A consulta continua em andamento. O acompanhamento foi pausado; use Consultar para verificar novamente.';
      renderMonitor();
      return;
    }
    state.timer = setTimeout(() => load(false), state.job?.running ? 2500 : 30000);
  }
  async function load(auto = false) {
    if (!visible() || state.busy) return;
    const epoch = state.epoch, token = window.PortalAccess.Access.token;
    state.busy = true;
    renderMonitor();
    try {
      const data = await request(`/api/vendas?${queryParams()}`, {}, epoch, token);
      if (!valid(epoch, token)) return;
      accept(data);
      state.polls = state.job?.running ? state.polls + 1 : 0;
      if (!state.job?.running && !state.error && (state.pending || (auto && !current() && !state.attempted.has(key())))) {
        state.pending = false;
        state.attempted.add(key());
        const result = await request('/api/vendas/consultar', { method: 'POST', body: JSON.stringify(consultPayload()) }, epoch, token);
        if (!valid(epoch, token)) return;
        state.job = result.job;
      }
    } catch (error) {
      if (valid(epoch, token) && error.name !== 'AbortError') state.error = error.message || 'Não foi possível conectar. Use Consultar para tentar novamente.';
    } finally {
      if (valid(epoch, token)) {
        state.busy = false;
        state.controller = null;
        renderMonitor();
        schedule();
      }
    }
  }
  function consultPayload() {
    return state.mode === 'year' ? { mode: 'year', year: state.year } : { start: state.start, end: state.end };
  }
  async function consult() {
    if (!visible() || state.busy) return;
    const plan = planWindow();
    if (plan.error) { state.error = plan.error; renderMonitor(); return; }
    const changed = plan.start !== state.start || plan.end !== state.end;
    invalidate();
    state.start = plan.start;
    state.end = plan.end;
    state.year = plan.year;
    state.error = '';
    state.polls = 0;
    state.attempted.add(key());
    if (changed) state.job = null;
    fillFilters();
    render();
    const epoch = state.epoch, token = window.PortalAccess.Access.token;
    state.busy = true;
    renderMonitor();
    try {
      const cached = await request(`/api/vendas?${queryParams()}`, {}, epoch, token);
      accept(cached);
      state.pending = Boolean(state.job?.running && (state.job.start !== state.start || state.job.end !== state.end));
      if (!state.job?.running) {
        const data = await request('/api/vendas/consultar', { method: 'POST', body: JSON.stringify(consultPayload()) }, epoch, token);
        if (!valid(epoch, token)) return;
        state.job = data.job;
        state.error = state.job?.error ? text(state.job.error) : '';
      }
    } catch (err) {
      if (valid(epoch, token) && err.name !== 'AbortError') state.error = err.message;
    } finally {
      if (valid(epoch, token)) {
        state.busy = false;
        state.controller = null;
        renderMonitor();
        schedule();
      }
    }
  }
  function renderMonitor() {
    const job = state.job;
    const label = state.mode === 'year' ? `Ano ${state.year}` : state.mode === 'month' ? `Mês ${el('vendasMonth').value || '—'}` : `${dateLabel(state.start)} a ${dateLabel(state.end)}`;
    let message = state.busy ? 'Consultando…' : `Janela selecionada: ${label}.`;
    if (job?.running) {
      const began = new Date(job.startedAt).getTime();
      const seconds = Number.isFinite(began) ? Math.max(0, Math.floor((Date.now() - began) / 1000)) : null;
      message = `${text(job.message || 'Consulta em andamento')} · ${dateLabel(job.start)} a ${dateLabel(job.end)}`;
      if (seconds !== null) message += ` · Decorrido: ${Math.floor(seconds / 60)}min ${seconds % 60}s`;
      if (job.done !== null && job.done !== undefined && job.total !== null && job.total !== undefined) message += ` · ${job.done}/${job.total}`;
    } else if (job?.message && job.start === state.start && job.end === state.end) message += ` ${text(job.message)}`;
    if (state.pending) message += ` · A janela ${dateLabel(state.start)} a ${dateLabel(state.end)} será consultada após a conclusão atual.`;
    el('vendasMonitor').textContent = message;
    const progress = el('vendasProgress');
    progress.classList.toggle('hidden', !job?.running);
    if (Number(job?.total) > 0) { progress.max = Number(job.total); progress.value = Math.max(0, Number(job.done) || 0); }
    else progress.removeAttribute('value');
    el('vendasError').textContent = state.error;
    el('vendasError').classList.toggle('hidden', !state.error);
    el('vendasConsult').disabled = state.busy;
    el('vendasToday').disabled = state.busy;
  }
  function fillSelect(id, values, label) {
    const select = el(id), previous = select.value;
    select.innerHTML = `<option value="">${label}</option>` + [...new Set(values)].sort((a, b) => a.localeCompare(b, 'pt-BR')).map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
    select.value = values.includes(previous) ? previous : '';
  }
  function fillFilters() {
    const rows = current()?.rows || [];
    fillSelect('vendasTeam', rows.map(team), 'Todas');
    fillSelect('vendasSeller', rows.map(seller), 'Todos');
    fillSelect('vendasStatus', rows.map(status), 'Todas');
  }

  /* ── Filtros cruzados (PowerBI) ─────────────────────── */
  function activeFilters() {
    return {
      team: el('vendasTeam').value,
      seller: el('vendasSeller').value,
      status: el('vendasStatus').value,
      kind: el('vendasKind').value,
      linked: el('vendasLinked').value,
      query: el('vendasSearch').value.trim().toLocaleLowerCase('pt-BR'),
      companyId: state.companyId,
    };
  }
  function rowSearch(row) {
    return [row.client, row.company, row.batch, row.commission, row.seller, row.team, row.plan, row.reason, row.responsible, row.linkedCompany?.name, row.linkedCompany?.cnpj]
      .map(text).join(' ').toLocaleLowerCase('pt-BR');
  }
  function matches(row, f, exempt) {
    const linked = Boolean(row.companyId && row.linkedCompany?.id === row.companyId);
    if (exempt !== 'company' && f.companyId && !(linked && row.companyId === f.companyId)) return false;
    if (exempt !== 'team' && f.team && team(row) !== f.team) return false;
    if (exempt !== 'seller' && f.seller && seller(row) !== f.seller) return false;
    if (exempt !== 'status' && f.status && status(row) !== f.status) return false;
    if (exempt !== 'kind' && f.kind && row.kind !== f.kind) return false;
    if (exempt !== 'linked' && f.linked && linked !== (f.linked === 'yes')) return false;
    if (f.query && !rowSearch(row).includes(f.query)) return false;
    return true;
  }
  function filteredRows(exempt) {
    const f = activeFilters();
    return (current()?.rows || []).filter(row => matches(row, f, exempt));
  }
  function hasActiveFilters() {
    const f = activeFilters();
    return Boolean(f.team || f.seller || f.status || f.kind || f.linked || f.query || f.companyId);
  }
  function groupSum(rows, keyFn, valueFn) {
    const map = new Map();
    rows.forEach(row => {
      const group = keyFn(row);
      map.set(group, (map.get(group) || 0) + valueFn(row));
    });
    return map;
  }
  function aggregateTotals() {
    return (current()?.teams || []).reduce((sum, item) => {
      sum.value += numeric(item.value);
      sum.cancelledValue += numeric(item.cancelledValue);
      sum.lives += numeric(item.lives);
      sum.contracts += numeric(item.contracts);
      sum.cancelledLives += numeric(item.cancelledLives);
      return sum;
    }, { value: 0, cancelledValue: 0, lives: 0, contracts: 0, cancelledLives: 0 });
  }

  /* ── KPIs ───────────────────────────────────────────── */
  function renderKpis(rows) {
    const host = el('vendasTotals');
    const snapshot = current();
    if (!snapshot) { host.innerHTML = ''; return; }
    let cards;
    if (isAggregate(snapshot)) {
      const totals = aggregateTotals();
      const ticket = totals.contracts ? totals.value / totals.contracts : 0;
      const rate = totals.value ? (totals.cancelledValue / totals.value) * 100 : 0;
      cards = [
        { cls: 'kpi-sales', label: 'Vendas', value: money(totals.value), note: `${totals.contracts.toLocaleString('pt-BR')} contrato(s) no ano` },
        { cls: 'kpi-cancel', label: 'Cancelamentos', value: money(totals.cancelledValue), note: `${totals.cancelledLives.toLocaleString('pt-BR')} vida(s) cancelada(s)` },
        { cls: 'kpi-records', label: 'Vidas vendidas', value: totals.lives.toLocaleString('pt-BR'), note: `${totals.contracts.toLocaleString('pt-BR')} contratos no ano` },
        { cls: 'kpi-ticket', label: 'Ticket médio', value: money(ticket), note: 'Valor médio por contrato' },
        { cls: 'kpi-rate', label: 'Taxa de cancelamento', value: pct(rate), note: 'Valor cancelado sobre vendas' },
      ];
    } else {
      const sales = rows.filter(r => r.kind === 'sale');
      const cancel = rows.filter(r => r.kind === 'cancelled');
      const salesValue = sales.reduce((sum, r) => sum + numeric(r.value), 0);
      const cancelValue = cancel.reduce((sum, r) => sum + numeric(r.value), 0);
      const ticket = sales.length ? salesValue / sales.length : 0;
      const rate = salesValue ? (cancelValue / salesValue) * 100 : 0;
      cards = [
        { cls: 'kpi-sales', label: 'Vendas', value: money(salesValue), note: `${sales.length.toLocaleString('pt-BR')} venda(s) no recorte` },
        { cls: 'kpi-cancel', label: 'Cancelamentos', value: money(cancelValue), note: `${cancel.length.toLocaleString('pt-BR')} cancelamento(s) no recorte` },
        { cls: 'kpi-records', label: 'Registros', value: (sales.length + cancel.length).toLocaleString('pt-BR'), note: `${sales.length} vendas · ${cancel.length} cancelamentos` },
        { cls: 'kpi-ticket', label: 'Ticket médio', value: money(ticket), note: 'Valor médio por venda' },
        { cls: 'kpi-rate', label: 'Taxa de cancelamento', value: pct(rate), note: 'Valor cancelado sobre vendas' },
      ];
    }
    host.innerHTML = cards.map(c => `<article class="${c.cls}"><span>${esc(c.label)}</span><strong>${esc(c.value)}</strong><small>${esc(c.note)}</small></article>`).join('');
  }

  /* ── Gráfico de linha/área (reutilizado por dia e por mês) ── */
  function lineChart(host, points, salesVals, cancelVals, ariaLabel) {
    const maxV = Math.max(1, ...salesVals, ...cancelVals);
    const W = 760, H = 240, padL = 58, padR = 16, padT = 16, padB = 30;
    const plotW = W - padL - padR, plotH = H - padT - padB, n = points.length;
    const x = i => padL + (n === 1 ? plotW / 2 : (i * plotW) / (n - 1));
    const y = v => padT + plotH * (1 - v / maxV);
    const line = vals => vals.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
    const baseline = (padT + plotH).toFixed(1);
    const area = `${line(salesVals)} L${x(n - 1).toFixed(1)},${baseline} L${x(0).toFixed(1)},${baseline} Z`;
    const grid = [0, 1, 2, 3, 4].map(k => {
      const gy = padT + (plotH * k) / 4;
      return `<line class="vendas-grid-line" x1="${padL}" y1="${gy.toFixed(1)}" x2="${W - padR}" y2="${gy.toFixed(1)}"/><text class="vendas-axis" x="${padL - 8}" y="${(gy + 3).toFixed(1)}" text-anchor="end">${esc(compact(maxV * (1 - k / 4)))}</text>`;
    }).join('');
    const step = Math.max(1, Math.ceil(n / 10));
    const xlabels = points.map((d, i) => (i % step === 0 || i === n - 1) ? `<text class="vendas-axis" x="${x(i).toFixed(1)}" y="${H - 8}" text-anchor="middle">${esc(d.label)}</text>` : '').join('');
    host.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(ariaLabel)}">
      <defs><linearGradient id="vendasGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#0fb6a6" stop-opacity="0.34"/><stop offset="100%" stop-color="#0fb6a6" stop-opacity="0.02"/></linearGradient></defs>
      ${grid}
      <path class="vendas-series-sales-fill" d="${area}"/>
      <path class="vendas-series-sales" d="${line(salesVals)}"/>
      <path class="vendas-series-cancel" d="${line(cancelVals)}"/>
      ${xlabels}
    </svg>`;
  }
  function renderTrend(rows) {
    const host = el('vendasTrend'), snapshot = current();
    const title = el('vendasTrendTitle'), hint = el('vendasTrendHint');
    if (!snapshot) { title.textContent = 'Vendas por dia'; hint.textContent = 'Valor de vendas (área) e cancelamentos (linha)'; host.innerHTML = '<p class="vendas-chart-empty">Consulte uma janela para ver o gráfico.</p>'; return; }
    if (isAggregate(snapshot)) {
      title.textContent = 'Vendas por mês';
      hint.textContent = 'Valor de vendas (área) e cancelamentos (linha)';
      const monthly = Array.isArray(snapshot.monthly) ? snapshot.monthly : [];
      if (!monthly.length) { host.innerHTML = '<p class="vendas-chart-empty">Sem meses no ano selecionado.</p>'; return; }
      lineChart(host, monthly.map(m => ({ label: m.label || m.month || '' })), monthly.map(m => numeric(m.sales)), monthly.map(m => numeric(m.cancelled)), 'Vendas e cancelamentos por mês');
      return;
    }
    title.textContent = 'Vendas por dia';
    hint.textContent = 'Valor de vendas (área) e cancelamentos (linha)';
    const days = enumerateDays(state.start, state.end);
    if (!days.length) { host.innerHTML = '<p class="vendas-chart-empty">Sem dados para o período selecionado.</p>'; return; }
    const sales = new Map(), cancel = new Map();
    rows.forEach(row => {
      const iso = row.kind === 'sale' ? toISO(row.registeredAt) : toISO(row.cancelledAt);
      if (!iso) return;
      const map = row.kind === 'sale' ? sales : cancel;
      map.set(iso, (map.get(iso) || 0) + numeric(row.value));
    });
    lineChart(host, days, days.map(d => sales.get(d.iso) || 0), days.map(d => cancel.get(d.iso) || 0), 'Vendas e cancelamentos por dia');
  }

  /* ── Gráfico: valor por equipe ──────────────────────── */
  function renderTeamChart(rows) {
    const host = el('vendasTeamChart');
    const aggregate = isAggregate();
    const entries = aggregate
      ? (current()?.teams || []).map(t => [text(t.team), numeric(t.value)]).filter(([, value]) => value > 0).sort((a, b) => b[1] - a[1]).slice(0, 8)
      : [...groupSum(rows.filter(r => r.kind === 'sale'), r => team(r), r => numeric(r.value))].sort((a, b) => b[1] - a[1]).slice(0, 8);
    if (!entries.length) { host.innerHTML = `<p class="vendas-chart-empty">${aggregate ? 'Sem equipes no ano.' : 'Sem vendas no recorte atual.'}</p>`; return; }
    const max = Math.max(...entries.map(e => e[1]), 1);
    const active = el('vendasTeam').value;
    host.innerHTML = `<div class="vendas-bars">${entries.map(([name, value]) => {
      const width = Math.max((value / max) * 100, value ? 4 : 0);
      const inner = `<span>${esc(name)}</span><div class="vendas-bar-track"><i style="width:${width.toFixed(1)}%"></i></div><strong>${esc(compact(value))}</strong>`;
      return aggregate
        ? `<div class="vendas-bar-row" title="${esc(name)}">${inner}</div>`
        : `<button type="button" class="vendas-bar-row${active === name ? ' is-active' : ''}" data-team="${esc(name)}" title="${esc(name)}">${inner}</button>`;
    }).join('')}</div>`;
  }

  /* ── Gráfico: vendas x cancelamentos (donut) ────────── */
  function renderMixChart(rows) {
    const host = el('vendasMixChart');
    const snapshot = current();
    let salesValue, cancelValue;
    if (isAggregate(snapshot)) {
      const totals = aggregateTotals();
      salesValue = totals.value;
      cancelValue = totals.cancelledValue;
    } else {
      salesValue = rows.filter(r => r.kind === 'sale').reduce((sum, r) => sum + numeric(r.value), 0);
      cancelValue = rows.filter(r => r.kind === 'cancelled').reduce((sum, r) => sum + numeric(r.value), 0);
    }
    const total = salesValue + cancelValue;
    if (!snapshot || total <= 0) { host.innerHTML = `<p class="vendas-chart-empty">${snapshot ? 'Sem valores no recorte atual.' : 'Consulte uma janela para ver o gráfico.'}</p>`; return; }
    const activeKind = el('vendasKind').value;
    const segs = [ { key: 'sale', label: 'Vendas', value: salesValue, color: '#0b8f87' }, { key: 'cancelled', label: 'Cancelamentos', value: cancelValue, color: '#cf5346' } ];
    const r = 62, cx = 75, cy = 75, circ = 2 * Math.PI * r;
    let offset = 0;
    const arcs = segs.map(seg => {
      const len = (seg.value / total) * circ;
      const node = `<circle class="seg" data-kind="${seg.key}" cx="${cx}" cy="${cy}" r="${r}" stroke="${seg.color}" stroke-dasharray="${len.toFixed(2)} ${(circ - len).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 ${cx} ${cy})"><title>${esc(seg.label)}: ${esc(money(seg.value))}</title></circle>`;
      offset += len;
      return node;
    }).join('');
    const legend = segs.map(seg => `<button type="button" data-kind="${seg.key}" class="${!isAggregate(snapshot) && activeKind === seg.key ? 'is-active' : ''}"><i style="background:${seg.color}"></i><span>${esc(seg.label)}<small>${esc(money(seg.value))}</small></span><strong>${esc(pct(total ? (seg.value / total) * 100 : 0))}</strong></button>`).join('');
    host.innerHTML = `<div class="vendas-donut-wrap"><div class="vendas-donut"><svg viewBox="0 0 150 150" role="img" aria-label="Proporção entre vendas e cancelamentos">${arcs}</svg><div class="vendas-donut-center"><strong>${esc(compact(total))}</strong><span>Total</span></div></div><div class="vendas-legend">${legend}</div></div>`;
  }

  /* ── Gráfico: top empresas (ou cidades no ano) ──────── */
  function renderCompanyChart(rows) {
    const host = el('vendasCompanyChart');
    const title = el('vendasCompanyChartTitle'), hint = el('vendasCompanyChartHint');
    const aggregate = isAggregate();
    let entries;
    if (aggregate) {
      title.textContent = 'Top cidades';
      hint.textContent = 'Maiores valores por cidade (indicador S4E)';
      entries = (current()?.breakdowns?.city || []).map(item => [text(item.label), numeric(item.value)])
        .filter(([name, value]) => name && name !== 'Não informado' && value > 0).sort((a, b) => b[1] - a[1]).slice(0, 8);
    } else {
      title.textContent = 'Top empresas';
      hint.textContent = 'Maiores valores no recorte';
      entries = [...groupSum(rows, r => text(r.company), r => numeric(r.value))]
        .filter(([name]) => name && name !== 'Não informado').sort((a, b) => b[1] - a[1]).slice(0, 8);
    }
    if (!entries.length) { host.innerHTML = `<p class="vendas-chart-empty">${aggregate ? 'Sem cidades no ano.' : 'Sem empresas no recorte atual.'}</p>`; return; }
    const max = Math.max(...entries.map(e => e[1]), 1);
    host.innerHTML = `<div class="vendas-bars">${entries.map(([name, value]) => `<div class="vendas-bar-row" title="${esc(name)}"><span>${esc(name)}</span><div class="vendas-bar-track"><i style="width:${Math.max((value / max) * 100, value ? 4 : 0).toFixed(1)}%"></i></div><strong>${esc(compact(value))}</strong></div>`).join('')}</div>`;
  }

  /* ── Resumo oficial (equipes S4E) ───────────────────── */
  function renderOfficial(teams) {
    const host = el('vendasOfficial');
    if (!teams.length) { host.innerHTML = ''; return; }
    const totals = teams.reduce((sum, t) => {
      ['lives', 'contracts', 'value', 'cancelledLives', 'cancelledValue'].forEach(field => { sum[field] += numeric(t[field]); });
      return sum;
    }, { lives: 0, contracts: 0, value: 0, cancelledLives: 0, cancelledValue: 0 });
    const chips = [
      ['Vidas vendidas', totals.lives.toLocaleString('pt-BR')],
      ['Contratos', totals.contracts.toLocaleString('pt-BR')],
      ['Valor de vendas', money(totals.value)],
      ['Vidas canceladas', totals.cancelledLives.toLocaleString('pt-BR')],
      ['Valor cancelado', money(totals.cancelledValue)],
    ];
    host.innerHTML = chips.map(([label, value]) => `<div class="vendas-official-chip"><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`).join('');
  }

  /* ── Indicadores por segmento (BI) ──────────────────── */
  function renderBreakdowns(snapshot) {
    const host = el('vendasBreakdowns');
    if (!snapshot) { host.innerHTML = '<p class="vendas-bi-empty">Consulte uma janela para ver os indicadores.</p>'; return; }
    host.innerHTML = INDICATORS.map(([field, label]) => {
      const entries = Array.isArray(snapshot.breakdowns?.[field]) ? snapshot.breakdowns[field].slice() : [];
      entries.sort((a, b) => numeric(b.percent) - numeric(a.percent));
      const total = entries.reduce((sum, item) => sum + numeric(item.value), 0);
      const rowHtml = item => {
        const width = Math.max(0, Math.min(100, numeric(item.percent)));
        return `<div class="vendas-bi-row" title="${esc(text(item.label))} · ${esc(money(numeric(item.value)))} · ${esc(text(item.lives))} vida(s)">
          <span class="vendas-bi-label">${esc(text(item.label))}</span>
          <div class="vendas-bi-track"><i style="width:${width.toFixed(1)}%"></i></div>
          <span class="vendas-bi-value">${esc(compact(numeric(item.value)))}</span>
          <span class="vendas-bi-pct">${esc(pct(numeric(item.percent)))}</span>
        </div>`;
      };
      const primeiraPagina = entries.slice(0, 10).map(rowHtml).join('');
      const restante = entries.slice(10).map(rowHtml).join('');
      const ocultos = restante ? `<div class="vendas-bi-rest hidden" data-bi-rest>${restante}</div>` : '';
      const abrirLabel = `Mostrar todas as ${entries.length.toLocaleString('pt-BR')} categorias`;
      const toggle = restante
        ? `<button type="button" class="vendas-bi-toggle" data-bi-toggle data-open-label="Mostrar menos" data-close-label="${esc(abrirLabel)}">${esc(abrirLabel)}</button>`
        : '';
      const lista = (primeiraPagina || restante) ? `${primeiraPagina}${ocultos}` : '<p class="vendas-bi-empty">Sem dados.</p>';
      const totalNota = restante ? `<p class="vendas-bi-more">10 de ${entries.length.toLocaleString('pt-BR')} exibidas · total ${esc(compact(total))}</p>` : '';
      return `<article class="vendas-bi-card"><header><h4>${esc(label)}</h4><span>${entries.length.toLocaleString('pt-BR')} categoria(s)</span></header><div class="vendas-bi-list" data-bi-list>${lista}</div>${toggle}${totalNota}</article>`;
    }).join('');
  }

  /* ── Tabela de registros ────────────────────────────── */
  function renderRows() {
    const rows = current()?.rows || [];
    const f = activeFilters();
    const pairs = rows.map((row, index) => ({ row, index })).filter(({ row }) => matches(row, f, null));
    el('vendasRows').innerHTML = pairs.map(({ row: r, index }) => {
      const linked = r.companyId && r.linkedCompany?.id === r.companyId;
      const linkButtons = linked
        ? `<button type="button" class="vendas-row-btn" data-vendas-contract="${index}">Contrato</button><button type="button" class="vendas-row-btn" data-vendas-commission="${index}">Comissões</button>`
        : '';
      const linkButton = r.linkKey ? `<button type="button" class="vendas-row-btn${linked ? '' : ' is-primary'}" data-vendas-link="${index}">${linked ? 'Alterar vínculo' : 'Vincular contrato'}</button>` : '';
      const linkCell = linked
        ? `<span class="vendas-pill is-linked">Vinculado</span><strong>${esc(text(r.linkedCompany.name))}</strong><small class="vendas-cell-sub">${esc(text(r.linkedCompany.cnpj))}</small>`
        : '<span class="vendas-pill">Sem vínculo</span>';
      return `<tr>
        <td><span class="vendas-tag${r.kind === 'cancelled' ? ' vendas-cancelled' : ''}">${r.kind === 'cancelled' ? 'Cancelamento' : 'Venda'}</span><small class="vendas-cell-sub">${esc(status(r))}</small></td>
        <td><strong class="vendas-cell-strong">${esc(text(r.client))}</strong><small class="vendas-cell-sub">${esc(text(r.company))}</small></td>
        <td>${esc(team(r))}<small class="vendas-cell-sub">${esc(seller(r))}</small></td>
        <td>${esc(text(r.kind === 'cancelled' ? r.cancelledAt : r.registeredAt))}<small class="vendas-cell-sub">${r.kind === 'cancelled' ? 'Cancelamento' : `Lote: ${esc(text(r.batch))}`}</small></td>
        <td class="vendas-cell-num">${esc(text(r.value))}</td>
        <td class="vendas-cell-comm">${esc(text(r.commission))}</td>
        <td>${linkCell}<div class="vendas-actions">${linkButtons}${linkButton}</div></td>
        <td><button type="button" class="vendas-row-btn" data-vendas-detail="${index}">Ver detalhes</button></td>
      </tr>`;
    }).join('');
    const aggregate = isAggregate();
    el('vendasRowCount').textContent = aggregate
      ? `${rows.length} registro(s) · visão anual consolidada por mês`
      : `${pairs.length} de ${rows.length} registros (não é contagem de contratos).`;
    el('vendasEmpty').textContent = pairs.length ? '' : aggregate ? 'A visão anual consolida os totais por mês. Para registros individuais, consulte por período ou por mês.' : current() ? 'Nenhum registro corresponde à janela e aos filtros selecionados.' : 'Ainda não há dados consultados desta janela.';
    el('vendasEmpty').classList.toggle('hidden', pairs.length > 0);
    const matchedCompany = rows.filter(row => row.companyId === state.companyId && row.linkedCompany?.id === state.companyId);
    const company = state.companies.find(c => c.id === state.companyId) || matchedCompany[0]?.linkedCompany;
    el('vendasCompanyNote').classList.toggle('hidden', !state.companyId);
    el('vendasClearCompany').classList.toggle('hidden', !state.companyId);
    el('vendasCompanyNote').textContent = state.companyId ? `Vínculos confirmados: ${text(company?.name || state.companyId)}${company?.cnpj ? ` · ${company.cnpj}` : ''}. ${matchedCompany.length ? 'Os demais filtros também se aplicam.' : 'Sem linhas vinculadas a esta empresa na janela selecionada.'}` : '';
  }

  /* ── Render geral ───────────────────────────────────── */
  function render() {
    renderMonitor();
    const snapshot = current();
    el('vendasChecked2').textContent = snapshot ? dateLabel(snapshot.checkedAt) : 'Aguardando';
    el('vendasCheckedNote').textContent = snapshot ? `S4E · ${windowLabel(snapshot)}` : 'Aguardando a primeira consulta';
    el('vendasSnapshotTitle').textContent = snapshot ? `Dados de ${windowLabel(snapshot)}` : `Sem dados · ${windowLabel(null)}`;
    const teams = snapshot?.teams || [];
    renderOfficial(teams);
    el('vendasTeams').innerHTML = teams.map(t => `<tr>${['team', 'lives', 'contracts', 'value', 'averageValue', 'cancelledLives', 'cancelledValue', 'cancelledAverageValue'].map(f => `<td>${esc(text(t[f]))}</td>`).join('')}</tr>`).join('') || '<tr><td colspan="8">Nenhuma equipe disponível nesta janela.</td></tr>';
    renderBreakdowns(snapshot);
    renderDynamic();
  }
  function renderDynamic() {
    const rows = filteredRows();
    renderKpis(rows);
    renderTrend(rows);
    renderTeamChart(rows);
    renderMixChart(rows);
    renderCompanyChart(rows);
    renderRows();
    el('vendasClearFilters').classList.toggle('hidden', !hasActiveFilters());
  }

  /* ── Exportação ─────────────────────────────────────── */
  const COLS = ['Tipo', 'Situação', 'Cliente', 'Empresa', 'Equipe', 'Vendedor', 'Responsável', 'Data cadastro', 'Lote', 'Data assinatura', 'Cancelado em', 'Motivo', 'Valor S4E', 'Comissão S4E', 'Contrato vinculado', 'CNPJ vinculado', 'Registro'];
  const exportBaseName = () => isAggregate() ? `vendas-ano-${(state.start || '').slice(0, 4)}` : `vendas-${(state.start || '').replace(/-/g, '')}-a-${(state.end || '').replace(/-/g, '')}`;
  function exportRecords() {
    return filteredRows().map(r => {
      const linked = r.companyId && r.linkedCompany?.id === r.companyId;
      return {
        'Tipo': r.kind === 'cancelled' ? 'Cancelamento' : 'Venda',
        'Situação': status(r),
        'Cliente': text(r.client),
        'Empresa': text(r.company),
        'Equipe': team(r),
        'Vendedor': seller(r),
        'Responsável': text(r.responsible),
        'Data cadastro': text(r.registeredAt),
        'Lote': text(r.batch),
        'Data assinatura': text(r.signatureDate),
        'Cancelado em': text(r.cancelledAt),
        'Motivo': text(r.reason),
        'Valor S4E': text(r.value),
        'Comissão S4E': text(r.commission),
        'Contrato vinculado': linked ? text(r.linkedCompany.name) : '',
        'CNPJ vinculado': linked ? text(r.linkedCompany.cnpj) : '',
        'Registro': text(r.key),
      };
    });
  }
  function triggerDownload(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  }
  function csvCell(value) {
    let s = String(value ?? '');
    if (/^[=+\-@]/.test(s)) s = `'${s}`;
    return `"${s.replace(/"/g, '""')}"`;
  }
  function exportCsv() {
    if (!current()) { alert('Consulte uma janela antes de exportar.'); return; }
    const records = exportRecords();
    const lines = [COLS.map(csvCell).join(';'), ...records.map(r => COLS.map(c => csvCell(r[c])).join(';'))];
    triggerDownload(new Blob(['\ufeff' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' }), `${exportBaseName()}.csv`);
  }
  const excelNumber = value => {
    if (typeof value === 'number') return Number.isFinite(value) ? value : null;
    const raw = String(value ?? '').trim();
    if (!raw) return null;
    const n = Number(raw.replace(/R\$|%|\s/g, '').replace(/\./g, '').replace(',', '.'));
    return Number.isFinite(n) ? n : null;
  };
  function styleHeader(row, argb) {
    row.height = 22;
    row.eachCell({ includeEmpty: true }, cell => {
      cell.font = { bold: true, color: { argb: 'FFFFFFFF' } };
      cell.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb } };
      cell.alignment = { vertical: 'middle', horizontal: 'left' };
      cell.border = { bottom: { style: 'thin', color: { argb: 'FFB7C4CC' } } };
    });
  }
  function applyWidths(sheet, widths) {
    sheet.columns.forEach((column, index) => { if (widths[index]) column.width = widths[index]; });
  }
  async function exportXlsx() {
    if (!current()) { alert('Consulte uma janela antes de exportar.'); return; }
    if (!window.ExcelJS) { exportCsv(); return; }
    try {
      const snapshot = current();
      const aggregate = isAggregate(snapshot);
      const workbook = new ExcelJS.Workbook();
      workbook.creator = 'Portal · Acompanhamento de Vendas';
      workbook.created = new Date();

      /* Resumo */
      const shSummary = workbook.addWorksheet('Resumo');
      shSummary.addRow(['Acompanhamento de Vendas']).font = { bold: true, size: 16, color: { argb: 'FF0F3D46' } };
      shSummary.addRow(['Janela', windowLabel(snapshot)]);
      shSummary.addRow(['Consultado em', dateLabel(snapshot.checkedAt)]);
      shSummary.addRow(['Tipo de consulta', aggregate ? 'Ano (consolidado mês a mês no S4E)' : 'Período (registros detalhados)']);
      shSummary.addRow([]);
      if (aggregate) {
        const totals = aggregateTotals();
        const ticket = totals.contracts ? totals.value / totals.contracts : 0;
        const rate = totals.value ? (totals.cancelledValue / totals.value) * 100 : 0;
        shSummary.addRow(['Indicador', 'Valor']).eachCell(cell => cell.font = { bold: true });
        [['Vidas vendidas', totals.lives], ['Contratos', totals.contracts], ['Valor de vendas', totals.value],
         ['Vidas canceladas', totals.cancelledLives], ['Valor cancelado', totals.cancelledValue],
         ['Ticket médio (por contrato)', ticket], ['Taxa de cancelamento (%)', rate]].forEach(([label, value]) => shSummary.addRow([label, value]));
      } else {
        const sales = filteredRows().filter(r => r.kind === 'sale');
        const cancel = filteredRows().filter(r => r.kind === 'cancelled');
        const salesValue = sales.reduce((sum, r) => sum + numeric(r.value), 0);
        const cancelValue = cancel.reduce((sum, r) => sum + numeric(r.value), 0);
        shSummary.addRow(['Indicador', 'Valor']).eachCell(cell => cell.font = { bold: true });
        [['Registros', sales.length + cancel.length], ['Vendas (registros)', sales.length], ['Cancelamentos (registros)', cancel.length],
         ['Valor de vendas', salesValue], ['Valor cancelado', cancelValue],
         ['Ticket médio (por venda)', sales.length ? salesValue / sales.length : 0],
         ['Taxa de cancelamento (%)', salesValue ? (cancelValue / salesValue) * 100 : 0]].forEach(([label, value]) => shSummary.addRow([label, value]));
      }
      applyWidths(shSummary, [32, 28]);

      /* Indicadores */
      const shInd = workbook.addWorksheet('Indicadores');
      styleHeader(shInd.addRow(['Indicador', 'Categoria', 'Vidas', 'Valor S4E', 'Percentual de valor']), 'FF0A6A62');
      INDICATORS.forEach(([field, label]) => {
        const entries = Array.isArray(snapshot.breakdowns?.[field]) ? snapshot.breakdowns[field].slice() : [];
        entries.sort((a, b) => numeric(b.percent) - numeric(a.percent));
        entries.forEach(item => shInd.addRow([label, text(item.label), excelNumber(item.lives), excelNumber(item.value), excelNumber(item.percent) / 100]));
      });
      shInd.getColumn(3).numFmt = '#,##0';
      shInd.getColumn(4).numFmt = 'R$ #,##0.00';
      shInd.getColumn(5).numFmt = '0.0%';
      shInd.autoFilter = { from: 'A1', to: 'E1' };
      shInd.views = [{ state: 'frozen', ySplit: 1 }];
      applyWidths(shInd, [24, 34, 12, 18, 18]);

      /* Equipes */
      const shTeams = workbook.addWorksheet('Equipes');
      styleHeader(shTeams.addRow(['Equipe', 'Vidas', 'Contratos', 'Valor de vendas', 'Ticket médio', 'Vidas canceladas', 'Valor cancelado', 'Média cancelada']), 'FF0B8F87');
      (snapshot.teams || []).forEach(t => shTeams.addRow([text(t.team), excelNumber(t.lives), excelNumber(t.contracts), excelNumber(t.value), excelNumber(t.averageValue), excelNumber(t.cancelledLives), excelNumber(t.cancelledValue), excelNumber(t.cancelledAverageValue)]));
      [2, 3, 6].forEach(c => { shTeams.getColumn(c).numFmt = '#,##0'; });
      [4, 5, 7, 8].forEach(c => { shTeams.getColumn(c).numFmt = 'R$ #,##0.00'; });
      shTeams.autoFilter = { from: 'A1', to: 'H1' };
      shTeams.views = [{ state: 'frozen', ySplit: 1 }];
      applyWidths(shTeams, [28, 12, 12, 18, 16, 16, 18, 18]);

      /* Série (dias ou meses) */
      const shSeries = workbook.addWorksheet(aggregate ? 'Série mensal' : 'Série diária');
      styleHeader(shSeries.addRow([aggregate ? 'Mês' : 'Dia', 'Vendas', 'Cancelamentos', 'Saldo']), 'FF3D72B8');
      if (aggregate) {
        (snapshot.monthly || []).forEach(m => {
          const sales = numeric(m.sales);
          const cancelled = numeric(m.cancelled);
          shSeries.addRow([m.label || m.month || '', sales, cancelled, sales - cancelled]);
        });
      } else {
        const days = enumerateDays(state.start, state.end);
        const sales = new Map(), cancel = new Map();
        (snapshot.rows || []).forEach(row => {
          const iso = row.kind === 'sale' ? toISO(row.registeredAt) : toISO(row.cancelledAt);
          if (!iso) return;
          const map = row.kind === 'sale' ? sales : cancel;
          map.set(iso, (map.get(iso) || 0) + numeric(row.value));
        });
        days.forEach(d => {
          const s = sales.get(d.iso) || 0, c = cancel.get(d.iso) || 0;
          shSeries.addRow([d.label, s, c, s - c]);
        });
      }
      [2, 3, 4].forEach(c => { shSeries.getColumn(c).numFmt = 'R$ #,##0.00'; });
      shSeries.autoFilter = { from: 'A1', to: 'D1' };
      shSeries.views = [{ state: 'frozen', ySplit: 1 }];
      applyWidths(shSeries, [16, 18, 18, 18]);

      /* Registros */
      const shRecords = workbook.addWorksheet('Registros');
      styleHeader(shRecords.addRow(COLS), 'FFC88921');
      const records = exportRecords();
      records.forEach(r => shRecords.addRow([r['Tipo'], r['Situação'], r['Cliente'], r['Empresa'], r['Equipe'], r['Vendedor'], r['Responsável'], r['Data cadastro'], r['Lote'], r['Data assinatura'], r['Cancelado em'], r['Motivo'], excelNumber(r['Valor S4E']), r['Comissão S4E'], r['Contrato vinculado'], r['CNPJ vinculado'], r['Registro']]));
      if (!records.length) shRecords.addRow([aggregate ? 'Visão anual consolidada — sem registros individuais' : 'Nenhum registro para os filtros atuais']);
      shRecords.getColumn(13).numFmt = 'R$ #,##0.00';
      shRecords.autoFilter = { from: 'A1', to: 'Q1' };
      shRecords.views = [{ state: 'frozen', ySplit: 1, xSplit: 3 }];
      applyWidths(shRecords, [14, 14, 30, 28, 18, 20, 22, 14, 12, 14, 14, 24, 16, 20, 28, 18, 20]);

      /* Filtros */
      const shFilters = workbook.addWorksheet('Filtros');
      styleHeader(shFilters.addRow(['Campo', 'Valor']), 'FF6A7C8A');
      [['Janela', windowLabel(snapshot)], ['Modo', state.mode === 'year' ? 'Ano' : state.mode === 'month' ? 'Mês' : 'Período'], ['Equipe', el('vendasTeam').value || 'Todas'], ['Vendedor', el('vendasSeller').value || 'Todos'], ['Situação', el('vendasStatus').value || 'Todas'], ['Tipo', el('vendasKind').value || 'Vendas e cancelamentos'], ['Vínculos', el('vendasLinked').value || 'Todos'], ['Busca', el('vendasSearch').value || '—'], ['Empresa vinculada', state.companyId || '—']].forEach(row => shFilters.addRow(row));
      applyWidths(shFilters, [22, 44]);

      const buffer = await workbook.xlsx.writeBuffer();
      triggerDownload(new Blob([buffer], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }), `${exportBaseName()}.xlsx`);
    } catch (error) {
      console.error(error);
      alert('Não foi possível gerar o arquivo Excel. Um CSV será baixado como alternativa.');
      exportCsv();
    }
  }

  /* ── Detalhes do registro ───────────────────────────── */
  function detailGroups(row) {
    const linked = row.companyId && row.linkedCompany?.id === row.companyId;
    return [
      ['Identificação', [['Situação', status(row)], ['Empresa de origem', row.company], ['Cliente', row.client], ['Telefone', row.phone], ['Dentista', row.dentist]]],
      ['Equipe e responsáveis', [['Equipe', team(row)], ['Equipe (ID)', row.teamId], ['Vendedor', seller(row)], ['Vendedor (ID)', row.sellerId], ['Responsável', row.responsible], ['Responsável (ID)', row.responsibleId]]],
      ['Datas e movimento', [['Data de cadastro', row.registeredAt], ['Lote', row.batch], ['Data de assinatura', row.signatureDate], ['Cancelado em', row.cancelledAt], ['Motivo', row.reason]]],
      ['Financeiro (S4E)', [['Plano', row.plan], ['Valor', row.value], ['Comissão (texto S4E)', row.commission]]],
      ['Vínculo confirmado', [['Contrato do portal', linked ? row.linkedCompany.name : 'Sem vínculo confirmado'], ['CNPJ', linked ? row.linkedCompany.cnpj : '—'], ['Chave de vínculo', row.linkKey], ['Registro de origem', row.key]]],
    ];
  }
  function openDetail(index) {
    const rows = current()?.rows || [];
    const row = rows[index];
    if (!visible() || !row) return;
    clearTimeout(state.timer);
    state.detail = { index, epoch: state.epoch };
    el('vendasDetailTag').className = `vendas-tag${row.kind === 'cancelled' ? ' vendas-cancelled' : ''}`;
    el('vendasDetailTag').textContent = row.kind === 'cancelled' ? 'Cancelamento' : 'Venda';
    el('vendasDetailTitle').textContent = text(row.client);
    el('vendasDetailSubtitle').textContent = `${text(row.company)} · ${team(row)} · ${seller(row)}`;
    el('vendasDetailBody').innerHTML = detailGroups(row).map(([title, items]) => {
      const body = items.filter(([, value]) => value !== null && value !== undefined && value !== '').map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${esc(text(value))}</dd></div>`).join('') || '<div><dd>Não informado.</dd></div>';
      return `<section class="vendas-detail-group"><h4>${esc(title)}</h4><dl>${body}</dl></section>`;
    }).join('');
    el('vendasDetailActions').innerHTML = row.linkKey ? `<button type="button" class="button button-primary" data-vendas-detail-link="${index}">${row.companyId && row.linkedCompany?.id === row.companyId ? 'Alterar vínculo' : 'Vincular contrato'}</button>` : '';
    el('vendasDetailDialog').showModal();
  }
  el('vendasDetailClose').addEventListener('click', () => el('vendasDetailDialog').close());
  el('vendasDetailDialog').addEventListener('cancel', () => { state.detail = null; });
  el('vendasDetailDialog').addEventListener('close', () => { state.detail = null; schedule(); });
  el('vendasDetailActions').addEventListener('click', event => {
    const button = event.target.closest('button[data-vendas-detail-link]');
    if (!button) return;
    const row = current()?.rows?.[Number(button.dataset.vendasDetailLink)];
    if (!row) return;
    el('vendasDetailDialog').close();
    openLink(row);
  });

  /* ── Vínculo de contrato ────────────────────────────── */
  function companyOptions() {
    const select = el('vendasCompanySelect'), previous = select.value;
    const query = el('vendasCompanySearch').value.trim().toLocaleLowerCase('pt-BR');
    const companies = state.companies.filter(c => !query || `${c.name} ${c.cnpj}`.toLocaleLowerCase('pt-BR').includes(query));
    select.innerHTML = '<option value="">Selecione explicitamente um contrato</option>' + companies.map(c => `<option value="${esc(c.id)}">${esc(text(c.name))} · ${esc(text(c.cnpj))}</option>`).join('');
    select.value = companies.some(c => c.id === previous) ? previous : '';
    targetDescription();
  }
  function targetDescription() {
    const c = state.companies.find(item => item.id === el('vendasCompanySelect').value);
    el('vendasLinkTarget').textContent = c ? `Contrato: ${text(c.name)} · CNPJ: ${text(c.cnpj)} · Vendedor: ${text(c.seller)}` : 'Nenhum contrato selecionado. Não há sugestão ou vínculo automático por nome.';
  }
  function openLink(row) {
    if (!visible() || state.busy || !row.linkKey || !current()) return;
    clearTimeout(state.timer);
    state.link = { row, snapshotId: current().id, epoch: state.epoch };
    el('vendasLinkSource').textContent = `Fonte S4E: ${text(row.company)} · Responsável ID: ${text(row.responsibleId)} · Responsável: ${text(row.responsible)} · Vendedor: ${seller(row)} (ID: ${text(row.sellerId)}) · Registro: ${text(row.key)} · Chave: ${row.linkKey}`;
    el('vendasCompanySearch').value = '';
    el('vendasCompanySelect').value = '';
    el('vendasLinkError').classList.add('hidden');
    el('vendasLinkConfirm').disabled = false;
    el('vendasLinkCancel').disabled = false;
    companyOptions();
    el('vendasLinkDialog').showModal();
  }
  el('vendasLinkForm').addEventListener('submit', async event => {
    event.preventDefault();
    const link = state.link, companyId = el('vendasCompanySelect').value;
    if (!visible() || state.busy || !link || link.epoch !== state.epoch || !state.companies.some(c => c.id === companyId)) return;
    const epoch = state.epoch, token = window.PortalAccess.Access.token;
    state.busy = true;
    el('vendasLinkConfirm').disabled = true;
    el('vendasLinkCancel').disabled = true;
    try {
      await request('/api/vendas/vinculos', { method: 'PUT', body: JSON.stringify({ linkKey: link.row.linkKey, companyId, snapshotId: link.snapshotId }) }, epoch, token);
      if (!valid(epoch, token)) return;
      state.busy = false;
      el('vendasLinkDialog').close();
      await load(false);
    } catch (error) {
      if (valid(epoch, token) && error.name !== 'AbortError') {
        el('vendasLinkError').textContent = error.message;
        el('vendasLinkError').classList.remove('hidden');
      }
    } finally {
      if (valid(epoch, token)) { state.busy = false; el('vendasLinkConfirm').disabled = false; el('vendasLinkCancel').disabled = false; renderMonitor(); }
    }
  });
  el('vendasLinkCancel').addEventListener('click', () => el('vendasLinkDialog').close());
  el('vendasLinkDialog').addEventListener('cancel', event => { if (state.busy) event.preventDefault(); });
  el('vendasLinkDialog').addEventListener('close', () => { state.link = null; schedule(); });
  el('vendasCompanySearch').addEventListener('input', companyOptions);
  el('vendasCompanySelect').addEventListener('change', targetDescription);

  /* ── Eventos do painel ──────────────────────────────── */
  el('vendasModes').addEventListener('click', event => {
    const button = event.target.closest('button[data-mode]');
    if (!button || !visible() || state.busy) return;
    applyMode(button.dataset.mode);
    renderMonitor();
  });
  el('vendasPeriodForm').addEventListener('submit', event => { event.preventDefault(); consult(); });
  el('vendasToday').addEventListener('click', () => {
    if (state.mode === 'month') el('vendasMonth').value = today().slice(0, 7);
    else if (state.mode === 'year') el('vendasYear').value = today().slice(0, 4);
    else el('vendasStart').value = el('vendasEnd').value = today();
    consult();
  });
  ['vendasTeam', 'vendasSeller', 'vendasStatus', 'vendasKind', 'vendasLinked'].forEach(id => el(id).addEventListener('change', renderDynamic));
  el('vendasSearch').addEventListener('input', () => { clearTimeout(state.searchTimer); state.searchTimer = setTimeout(renderDynamic, 150); });
  el('vendasClearCompany').addEventListener('click', () => { state.companyId = ''; renderDynamic(); });
  el('vendasClearFilters').addEventListener('click', () => {
    state.companyId = '';
    ['vendasTeam', 'vendasSeller', 'vendasStatus', 'vendasKind', 'vendasLinked', 'vendasSearch'].forEach(id => { el(id).value = ''; });
    renderDynamic();
  });
  el('vendasExportCsv').addEventListener('click', exportCsv);
  el('vendasExportXlsx').addEventListener('click', exportXlsx);
  el('vendasTeamChart').addEventListener('click', event => {
    const button = event.target.closest('button[data-team]');
    if (!button || !visible()) return;
    const select = el('vendasTeam');
    select.value = select.value === button.dataset.team ? '' : button.dataset.team;
    renderDynamic();
  });
  el('vendasMixChart').addEventListener('click', event => {
    const node = event.target.closest('[data-kind]');
    if (!node || !visible() || isAggregate()) return;
    const select = el('vendasKind');
    select.value = select.value === node.dataset.kind ? '' : node.dataset.kind;
    renderDynamic();
  });
  el('vendasBreakdowns').addEventListener('click', event => {
    const button = event.target.closest('[data-bi-toggle]');
    if (!button) return;
    const card = button.closest('.vendas-bi-card');
    const rest = card?.querySelector('[data-bi-rest]');
    const list = card?.querySelector('[data-bi-list]');
    if (!rest || !list) return;
    const aberto = !rest.classList.toggle('hidden');
    list.classList.toggle('is-open', aberto);
    button.textContent = aberto ? button.dataset.openLabel : button.dataset.closeLabel;
    if (!aberto) list.scrollTop = 0;
  });
  el('vendasRows').addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button || !visible()) return;
    const field = ['vendasLink', 'vendasContract', 'vendasCommission', 'vendasDetail'].find(f => button.dataset[f] !== undefined);
    if (!field) return;
    const row = current()?.rows?.[Number(button.dataset[field])];
    if (!row) return;
    if (field === 'vendasLink') openLink(row);
    else if (field === 'vendasDetail') openDetail(Number(button.dataset.vendasDetail));
    else if (row.companyId && row.linkedCompany?.id === row.companyId) {
      if (field === 'vendasContract') window.openContractFromVendas?.(row.companyId);
      else window.openCommissionFromVendas?.(row.companyId);
    }
  });

  window.enterVendasScreen = () => {
    if (!admin()) return;
    initializeDates();
    applyMode(state.mode);
    if (state.active && visible()) return;
    state.active = true;
    state.error = '';
    state.polls = 0;
    render();
    load(true);
  };
  window.leaveVendasScreen = () => {
    state.active = false;
    state.pending = false;
    invalidate();
    el('vendasLinkDialog').close();
    el('vendasDetailDialog').close();
  };
  window.resetVendas = () => {
    window.leaveVendasScreen();
    state.snapshots.clear();
    state.attempted.clear();
    state.companies = [];
    state.companyId = '';
    state.start = state.end = state.year = '';
    state.mode = 'range';
    state.job = null;
    state.error = '';
    state.link = null;
    state.detail = null;
    ['vendasTeam', 'vendasSeller', 'vendasStatus', 'vendasKind', 'vendasLinked', 'vendasSearch', 'vendasCompanySearch'].forEach(id => { el(id).value = ''; });
    el('vendasCompanySelect').innerHTML = '';
    el('vendasLinkSource').textContent = '';
    el('vendasLinkTarget').textContent = '';
    el('vendasLinkCancel').disabled = false;
    el('vendasLinkError').textContent = '';
    applyMode('range');
    fillFilters();
    render();
  };
  window.openVendasForCompany = companyId => {
    if (!admin() || !companyId) return;
    state.companyId = String(companyId);
    ['vendasTeam', 'vendasSeller', 'vendasStatus', 'vendasKind', 'vendasLinked', 'vendasSearch'].forEach(id => { el(id).value = ''; });
    window.PortalAccess.openScreen('vendasScreen');
    renderDynamic();
  };
  document.addEventListener('visibilitychange', () => {
    if (!state.active) return;
    invalidate();
    el('vendasLinkDialog').close();
    el('vendasDetailDialog').close();
    if (visible()) { state.error = ''; state.polls = 0; load(true); }
  });
})();

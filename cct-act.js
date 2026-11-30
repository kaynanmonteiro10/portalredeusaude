(() => {
  const byId = id => document.getElementById(id);
  const api = (path, opts) => window.PortalAccess.api(path, opts);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = v => Number(v || 0).toLocaleString('pt-BR');
  const money = v => Number(v || 0).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });

  const state = {
    data: null,
    pollTimer: null,
    bound: false,
    filters: {
      search: '',
      tipo: 'all',
      status: 'all',
      month: new Date().toISOString().slice(0, 7),
    },
  };

  function allowed() {
    const screen = byId('cctActScreen');
    return Boolean(screen && !screen.classList.contains('hidden') && window.PortalAccess?.Access?.token);
  }

  function monthLabel(ym) {
    if (!ym || !/^\d{4}-\d{2}$/.test(ym)) return ym || '—';
    const [y, m] = ym.split('-').map(Number);
    return new Date(y, m - 1, 1).toLocaleDateString('pt-BR', { month: 'short', year: 'numeric' }).replace('.', '');
  }

  function tipoBadgeClass(tipo) {
    if (tipo === 'CCT/ACT') return 'both';
    if (tipo === 'ACT') return 'act';
    if (tipo === 'CCT') return 'cct';
    return 'other';
  }

  function filteredItems() {
    const items = state.data?.items || [];
    const q = state.filters.search.trim().toLowerCase();
    return items.filter(item => {
      if (state.filters.tipo !== 'all' && item.tipo !== state.filters.tipo) return false;
      if (state.filters.status === 'assinada' && !item.assinada) return false;
      if (state.filters.status === 'pendente' && item.assinada) return false;
      if (state.filters.status === 'sem_vidas' && !item.semVidas) return false;
      if (q) {
        const hay = [
          item.nome,
          item.centroCustoNome,
          item.responsavel,
          item.assinadoPor,
          ...(item.grupos || []),
        ].join(' ').toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderSyncBar() {
    const sync = state.data?.sync || {};
    const bar = byId('cctSyncBar');
    const btn = byId('cctSyncBtn');
    if (btn) btn.disabled = Boolean(sync.running);
    if (!bar) return;
    if (sync.running) {
      bar.classList.remove('hidden');
      byId('cctSyncMsg').textContent = sync.message || 'Sincronizando com o S4E...';
      byId('cctSyncPct').style.width = `${Math.min(100, Math.max(5, Number(sync.done) || 10))}%`;
    } else if (sync.error) {
      bar.classList.remove('hidden');
      byId('cctSyncMsg').textContent = `Aviso na última sincronização: ${sync.error}`;
      byId('cctSyncPct').style.width = '100%';
    } else {
      bar.classList.add('hidden');
    }
    const metaEl = byId('cctLastSync');
    if (metaEl) {
      metaEl.textContent = sync.lastSyncAt
        ? `Última sincronização S4E: ${new Date(sync.lastSyncAt).toLocaleString('pt-BR')} · Automação ativa (a cada 2h)`
        : 'Automação ativa (a cada 2h) · Clique em Sincronizar para atualizar agora';
    }
  }

  function renderKpis() {
    const s = state.data?.summary || {};
    const kpis = byId('cctKpis');
    if (!kpis) return;
    kpis.innerHTML = `
      <article class="cct-kpi is-clickable" data-cct-quick="assinada" title="Filtrar assinadas">
        <span class="cct-kpi-label">CCTs & ACTs Assinadas</span>
        <strong class="cct-kpi-val">${num(s.totalAssinadas)} <small style="font-size:13px;font-weight:500">/ ${num(s.totalRegistros)}</small></strong>
        <span class="cct-kpi-sub">CCT: ${num(s.totalCct)} · ACT: ${num(s.totalAct)}</span>
      </article>
      <article class="cct-kpi">
        <span class="cct-kpi-label">Vidas Ativas (S4E)</span>
        <strong class="cct-kpi-val">${num(s.vidasAtivasTotal)}</strong>
        <span class="cct-kpi-sub">${num(s.gruposTotal)} grupos vinculados</span>
      </article>
      <article class="cct-kpi">
        <span class="cct-kpi-label">Vendas (Total / ${esc(monthLabel(s.selectedMonth))})</span>
        <strong class="cct-kpi-val">${num(s.vendasTotal)}</strong>
        <span class="cct-kpi-sub">No mês: ${num(s.vendasMes)} vendas</span>
      </article>
      <article class="cct-kpi">
        <span class="cct-kpi-label">Vidas Entraram / Saíram</span>
        <strong class="cct-kpi-val"><span class="cct-pos">+${num(s.entradasTotal)}</span> / <span class="cct-neg">-${num(s.saidasTotal)}</span></strong>
        <span class="cct-kpi-sub">Saldo acumulado no período</span>
      </article>
      <article class="cct-kpi is-clickable ${s.semVidasCount ? 'is-warn' : ''}" data-cct-quick="sem_vidas" title="Ver CCTs/ACTs sem vidas">
        <span class="cct-kpi-label">CCT / ACT sem vidas</span>
        <strong class="cct-kpi-val">${num(s.semVidasCount)}</strong>
        <span class="cct-kpi-sub">${s.semVidasCount ? 'Clique para listar as zeradas' : 'Nenhuma zerada'}</span>
      </article>
    `;
  }

  function renderMonthlySummary() {
    const grid = byId('cctMonthlyGrid');
    if (!grid) return;
    const months = state.data?.monthly || [];
    if (!months.length) {
      grid.innerHTML = '<p class="empty-state">Sincronize com o S4E para ver a evolução mensal de vidas e vendas.</p>';
      return;
    }
    grid.innerHTML = months.slice(0, 12).map(m => {
      const saldo = (m.entradas || 0) - (m.saidas || 0);
      return `
        <article class="cct-month-card">
          <strong>${esc(monthLabel(m.month))}</strong>
          <small>Entraram: <span class="cct-pos">+${num(m.entradas)}</span> · Saíram: <span class="cct-neg">-${num(m.saidas)}</span></small>
          <small>Saldo: <strong class="${saldo >= 0 ? 'cct-pos' : 'cct-neg'}">${saldo >= 0 ? '+' : ''}${num(saldo)}</strong> · Vendas: <strong>${num(m.vendas)}</strong></small>
        </article>
      `;
    }).join('');
  }

  function renderTable() {
    const tbody = byId('cctTableBody');
    if (!tbody) return;
    const items = filteredItems();
    byId('cctCountNote').textContent = `${num(items.length)} registro(s) exibido(s)`;
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;padding:24px;color:var(--muted)">${
        (state.data?.items || []).length
          ? 'Nenhum registro encontrado com os filtros atuais.'
          : 'Nenhum dado sincronizado ainda. Clique em "Sincronizar com S4E" acima.'
      }</td></tr>`;
      return;
    }
    tbody.innerHTML = items.map(item => {
      const gruposHtml = item.grupos?.length
        ? item.grupos.map(g => `<span class="cct-chip">${esc(g)}</span>`).join('')
        : '<span style="color:var(--muted);font-size:12px">Sem grupo vinculado</span>';
      const resp = item.responsavel ? esc(item.responsavel) : '<span style="color:var(--muted)">Não informado</span>';
      const assinou = item.assinadoPor ? esc(item.assinadoPor) : '<span style="color:var(--muted)">Não informado</span>';
      const dtAss = item.dataAssinatura ? `<small style="display:block;color:var(--muted)">Em ${esc(item.dataAssinatura)}</small>` : '';
      return `
        <tr>
          <td>
            <strong>${esc(item.nome)}</strong>
            <div style="display:flex;gap:4px;margin-top:4px;flex-wrap:wrap">
              <span class="cct-badge ${tipoBadgeClass(item.tipo)}">${esc(item.tipo)}</span>
              <span class="cct-badge ${item.assinada ? 'ok' : 'pend'}">${item.assinada ? 'Assinada' : 'Pendente'}</span>
              ${item.semVidas ? '<span class="cct-badge zero">Sem vidas</span>' : ''}
            </div>
          </td>
          <td>${esc(item.centroCustoNome || '—')}<small style="display:block;color:var(--muted)">${num(item.empresasAtivas)}/${num(item.empresasTotal)} emp. ativas</small></td>
          <td><div class="cct-chips">${gruposHtml}</div></td>
          <td>
            <div><strong>Resp.:</strong> ${resp}</div>
            <div><strong>Assinou:</strong> ${assinou}</div>
            ${dtAss}
          </td>
          <td class="cct-num">
            <strong>${num(item.vidasAtivas)}</strong>
            <small style="display:block;color:var(--muted)">${num(item.titularesAtivos)} tit · ${num(item.dependentesAtivos)} dep</small>
          </td>
          <td class="cct-num">
            <div>Total: <span class="cct-pos">+${num(item.vidasEntradasTotal)}</span> / <span class="cct-neg">-${num(item.vidasSaidasTotal)}</span></div>
            <small style="color:var(--muted)">Mês: +${num(item.entradasMes)} / -${num(item.saidasMes)}</small>
          </td>
          <td class="cct-num">
            <strong>${num(item.vendasTotal)}</strong> <small>total</small>
            <small style="display:block;color:var(--muted)">Mês: ${num(item.vendasMes)}</small>
          </td>
          <td>
            <div class="cct-actions-cell">
              <button type="button" class="button button-secondary" data-cct-detail="${esc(item.id)}">Meses</button>
              <button type="button" class="button button-ghost" data-cct-edit="${esc(item.id)}">Editar</button>
            </div>
          </td>
        </tr>
      `;
    }).join('');
  }

  function renderAll() {
    renderSyncBar();
    renderKpis();
    renderMonthlySummary();
    renderTable();
  }

  async function load() {
    if (!window.PortalAccess?.Access?.token) return;
    try {
      const q = state.filters.month ? `?month=${encodeURIComponent(state.filters.month)}` : '';
      state.data = await api(`/api/cct-act${q}`);
      renderAll();
      if (state.data?.sync?.running) startPolling();
    } catch (err) {
      if (err.message !== 'auth') window.showToast?.(err.message || 'Erro ao carregar CCTs e ACTs', 'warning');
    }
  }

  function startPolling() {
    if (state.pollTimer) return;
    state.pollTimer = setInterval(async () => {
      if (!window.PortalAccess?.Access?.token) return;
      try {
        const s = await api('/api/cct-act/status');
        if (state.data) state.data.sync = s;
        renderSyncBar();
        if (!s.running) {
          clearInterval(state.pollTimer);
          state.pollTimer = null;
          await load();
        }
      } catch {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
      }
    }, 2500);
  }

  async function triggerSync(fullHistory = false) {
    try {
      const res = await api('/api/cct-act/sync', {
        method: 'POST',
        body: JSON.stringify({ fullHistory }),
      });
      if (state.data) state.data.sync = res.sync;
      renderSyncBar();
      startPolling();
      window.showToast?.('Sincronização com S4E iniciada em segundo plano.');
    } catch (err) {
      if (err.message !== 'auth') window.showToast?.(err.message || 'Erro ao iniciar sincronização', 'warning');
    }
  }

  function openEditDialog(itemId) {
    const item = (state.data?.items || []).find(i => i.id === itemId);
    if (!item) return;
    byId('cctEditId').value = item.id;
    byId('cctEditNome').value = item.nome || '';
    byId('cctEditTipo').value = item.tipo || 'CCT';
    byId('cctEditAssinada').checked = Boolean(item.assinada);
    byId('cctEditResponsavel').value = item.responsavel || '';
    byId('cctEditAssinadoPor').value = item.assinadoPor || '';
    byId('cctEditDataAssinatura').value = item.dataAssinatura || '';
    byId('cctEditObs').value = item.observacoes || '';
    byId('cctEditDialog').showModal();
  }

  async function saveEdit(ev) {
    ev.preventDefault();
    const id = byId('cctEditId').value;
    const payload = {
      nome: byId('cctEditNome').value.trim(),
      tipo: byId('cctEditTipo').value,
      assinada: byId('cctEditAssinada').checked,
      responsavel: byId('cctEditResponsavel').value.trim(),
      assinadoPor: byId('cctEditAssinadoPor').value.trim(),
      dataAssinatura: byId('cctEditDataAssinatura').value,
      observacoes: byId('cctEditObs').value.trim(),
    };
    try {
      await api(`/api/cct-act/${encodeURIComponent(id)}`, {
        method: 'PUT',
        body: JSON.stringify(payload),
      });
      byId('cctEditDialog').close();
      window.showToast?.('Registro atualizado!');
      await load();
    } catch (err) {
      if (err.message !== 'auth') window.showToast?.(err.message || 'Erro ao salvar', 'warning');
    }
  }

  function openDetailDialog(itemId) {
    const item = (state.data?.items || []).find(i => i.id === itemId);
    if (!item) return;
    byId('cctDetailTitle').textContent = `${item.nome} — Evolução Mensal`;
    byId('cctDetailSub').textContent = `Centro de Custo: ${item.centroCustoNome} · Vidas ativas: ${num(item.vidasAtivas)} · Vendas totais: ${num(item.vendasTotal)}`;
    const rows = item.monthly || [];
    byId('cctDetailBody').innerHTML = rows.length
      ? rows.map(m => {
        const saldo = (m.entradas || 0) - (m.saidas || 0);
        return `
          <tr>
            <td><strong>${esc(monthLabel(m.month))}</strong></td>
            <td class="cct-num cct-pos">+${num(m.entradas)}</td>
            <td class="cct-num cct-neg">-${num(m.saidas)}</td>
            <td class="cct-num ${saldo >= 0 ? 'cct-pos' : 'cct-neg'}">${saldo >= 0 ? '+' : ''}${num(saldo)}</td>
            <td class="cct-num"><strong>${num(m.vendas)}</strong></td>
            <td class="cct-num">${money(m.valorVendas)}</td>
          </tr>
        `;
      }).join('')
      : '<tr><td colspan="6" style="text-align:center;padding:16px">Sem movimentações registradas nos meses sincronizados.</td></tr>';
    byId('cctDetailDialog').showModal();
  }

  function exportCsv() {
    const items = filteredItems();
    if (!items.length) {
      window.showToast?.('Nenhum registro para exportar.', 'warning');
      return;
    }
    const headers = ['Nome', 'Tipo', 'Assinada', 'Centro de Custo', 'Grupos', 'Responsável', 'Quem Assinou', 'Data Assinatura', 'Vidas Ativas', 'Entradas Total', 'Saídas Total', 'Vendas Total', 'Vendas no Mês'];
    const cell = v => `"${String(v ?? '').replace(/"/g, '""')}"`;
    const lines = [headers.map(cell).join(';')];
    for (const i of items) {
      lines.push([
        i.nome, i.tipo, i.assinada ? 'Sim' : 'Não', i.centroCustoNome,
        (i.grupos || []).join(' | '), i.responsavel, i.assinadoPor, i.dataAssinatura,
        i.vidasAtivas, i.vidasEntradasTotal, i.vidasSaidasTotal, i.vendasTotal, i.vendasMes,
      ].map(cell).join(';'));
    }
    const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `ccts-acts-${state.filters.month || 'geral'}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function bind() {
    if (state.bound) return;
    state.bound = true;

    const monthInput = byId('cctMonthFilter');
    if (monthInput) monthInput.value = state.filters.month;

    byId('cctSyncBtn')?.addEventListener('click', () => triggerSync(false));
    byId('cctExportBtn')?.addEventListener('click', exportCsv);
    byId('cctSearch')?.addEventListener('input', e => { state.filters.search = e.target.value; renderTable(); });
    byId('cctTipoFilter')?.addEventListener('change', e => { state.filters.tipo = e.target.value; renderTable(); });
    byId('cctStatusFilter')?.addEventListener('change', e => { state.filters.status = e.target.value; renderTable(); });
    byId('cctMonthFilter')?.addEventListener('change', e => { state.filters.month = e.target.value; load(); });

    byId('cctKpis')?.addEventListener('click', e => {
      const card = e.target.closest('[data-cct-quick]');
      if (!card) return;
      const val = card.dataset.cctQuick;
      state.filters.status = state.filters.status === val ? 'all' : val;
      if (byId('cctStatusFilter')) byId('cctStatusFilter').value = state.filters.status;
      renderTable();
    });

    byId('cctTableBody')?.addEventListener('click', e => {
      const editBtn = e.target.closest('[data-cct-edit]');
      const detBtn = e.target.closest('[data-cct-detail]');
      if (editBtn) openEditDialog(editBtn.dataset.cctEdit);
      if (detBtn) openDetailDialog(detBtn.dataset.cctDetail);
    });

    byId('cctEditForm')?.addEventListener('submit', saveEdit);
    byId('cctEditCancel')?.addEventListener('click', () => byId('cctEditDialog')?.close());
    byId('cctDetailClose')?.addEventListener('click', () => byId('cctDetailDialog')?.close());

    const screen = byId('cctActScreen');
    if (screen) {
      new MutationObserver(() => {
        if (allowed()) load();
      }).observe(screen, { attributes: true, attributeFilter: ['class'] });
    }
  }

  document.addEventListener('DOMContentLoaded', bind);
  window.refreshCctAct = load;
})();

// ===== Guias baixadas sem solicitação de pagamento (S4E) =====
(function () {
  'use strict';

  const state = {
    active: false, busy: false, data: null, job: null, error: '',
    timer: null, controller: null, polls: 0, epoch: 0, attempted: new Set(), open: new Set(),
  };

  const esc = value => (window.escapeHtml
    ? window.escapeHtml(String(value == null ? '' : value))
    : String(value == null ? '' : value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])));
  const $ = sel => document.querySelector(sel);
  const pad = value => String(value).padStart(2, '0');
  function isoToday() { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; }
  function firstOfMonthIso() { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-01`; }
  function brDate(value) { if (!/^\d{4}-\d{2}-\d{2}$/.test(value || '')) return '—'; const [y, m, d] = value.split('-'); return `${d}/${m}/${y}`; }
  function money(value) { return (Number(value) || 0).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' }); }
  function stamp(value) { if (!value) return ''; const d = new Date(value); return Number.isNaN(d.getTime()) ? '' : d.toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }); }
  function count(value) { return Number(value || 0).toLocaleString('pt-BR'); }
  function visible() { const el = $('#guiasScreen'); return state.active && el && !el.classList.contains('hidden'); }
  function keyOf(clinic) { return String(clinic.codigo || clinic.nome || ''); }
  function currentRange() {
    const start = $('#guiasStart')?.value || firstOfMonthIso();
    const end = $('#guiasEnd')?.value || isoToday();
    return { start, end };
  }
  function invalidate() { clearTimeout(state.timer); state.timer = null; state.controller?.abort(); state.controller = null; }
  function errorMessage(error) {
    const text = String(error?.message || '');
    if (!text || /failed to fetch|networkerror|load failed/i.test(text)) return 'Sem resposta do portal agora. Verifique a conexão e tente novamente.';
    return text;
  }

  async function api(path, options = {}) {
    const controller = new AbortController();
    state.controller = controller;
    const attempt = async () => {
      const response = await fetch(`${window.PORTAL_API_BASE || ''}${path}`, {
        ...options, signal: controller.signal, headers: window.PortalAccess.authHeaders(options.headers || {}),
      });
      const data = await response.json().catch(() => ({}));
      if (response.status === 401) { clearSession(); showLogin(data.error || 'Faça login para continuar.'); throw new DOMException('Sessão encerrada', 'AbortError'); }
      if (response.status === 423) throw new DOMException('Portal bloqueado', 'AbortError');
      if (!response.ok) throw new Error(data.error || 'Não foi possível consultar as guias em aberto.');
      return data;
    };
    try { return await attempt(); }
    catch (error) {
      const retryable = error instanceof TypeError && (!options.method || options.method === 'GET');
      if (!retryable) throw error;
      await new Promise(resolve => setTimeout(resolve, 700));
      return attempt();
    }
  }

  function schedule() {
    clearTimeout(state.timer);
    if (!visible() || state.error) return;
    if (state.job?.running && state.polls >= 360) { state.error = 'A consulta continua em andamento. O acompanhamento foi pausado; use Atualizar do S4E para verificar novamente.'; render(); return; }
    state.timer = setTimeout(() => load(false), state.job?.running ? 3000 : 60000);
  }

  async function start(force) {
    const range = currentRange();
    const data = await api('/api/guias/atualizar', { method: 'POST', body: JSON.stringify({ ...range, force: Boolean(force) }) });
    state.job = data.job || null;
    state.polls = 0;
    render();
  }

  async function load(auto = false) {
    if (!visible()) return;
    const epoch = ++state.epoch;
    invalidate();
    state.busy = true;
    render();
    try {
      const range = currentRange();
      const data = await api(`/api/guias?start=${range.start}&end=${range.end}`);
      if (epoch !== state.epoch) return;
      state.data = data;
      state.job = data.job || null;
      state.error = '';
      state.polls = state.job?.running ? state.polls + 1 : 0;
      render();
      const runningCurrent = state.job?.running && state.job?.start === range.start && state.job?.end === range.end;
      if (!runningCurrent && auto && data.desatualizado && !state.attempted.has(`${range.start}/${range.end}`)) {
        state.attempted.add(`${range.start}/${range.end}`);
        await start(false);
        if (epoch !== state.epoch) return;
      }
    } catch (error) {
      if (epoch === state.epoch && error.name !== 'AbortError') state.error = errorMessage(error);
    } finally {
      if (epoch === state.epoch) { state.busy = false; render(); schedule(); }
    }
  }

  async function refresh() {
    if (state.busy || state.job?.running) return;
    const epoch = ++state.epoch;
    invalidate();
    state.busy = true;
    state.error = '';
    render();
    try { await start(true); if (epoch !== state.epoch) return; }
    catch (error) { if (epoch === state.epoch && error.name !== 'AbortError') state.error = errorMessage(error); }
    finally { if (epoch === state.epoch) { state.busy = false; render(); schedule(); } }
  }

  function applyRange() {
    const range = currentRange();
    if (range.start > range.end) { state.error = 'A data inicial não pode ser maior que a final.'; render(); return; }
    if (range.end > isoToday()) { state.error = 'O período não pode ter datas futuras.'; render(); return; }
    state.error = '';
    state.attempted.clear();
    state.data = null;
    render();
    load(true);
  }

  function contactHtml(clinic) {
    const rows = [
      ['CNPJ', clinic.documento],
      ['Rede', clinic.rede],
      ['Situação', clinic.situacao],
      ['Código do estabelecimento', clinic.codigo],
      ['Responsável', clinic.responsavel],
      ['Endereço', [clinic.endereco, clinic.cep].filter(Boolean).join(' · ')],
    ].filter(([, value]) => value);
    if (!rows.length) return '<p class="guias-empty-note">O S4E não retornou dados de contato para este estabelecimento.</p>';
    return `<dl class="guias-contact">${rows.map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>`;
  }

  function peopleHtml(clinic) {
    const dentists = clinic.dentistas || [];
    if (!dentists.length) return '<p class="guias-empty-note">Nenhum profissional listado.</p>';
    return `<div class="guias-people">${dentists.map(dentist => `<div class="guias-person"><strong>${esc(dentist.nome)}</strong><span>${count(dentist.procedimentos)} procedimento(s) · ${money(dentist.valor)}</span></div>`).join('')}</div>`;
  }

  function proceduresHtml(clinic) {
    const rows = clinic.procedimentos || [];
    if (!rows.length) return '<p class="guias-empty-note">Nenhum procedimento detalhado para este estabelecimento.</p>';
    const body = rows.map(row => `<tr><td>${esc(row.beneficiario)}</td><td>${esc(row.dentista)}</td><td>${esc(row.data)}</td><td>${esc(row.procedimento)}</td><td>${esc(row.gto)}</td><td class="guias-money">${money(row.valor)}</td></tr>`).join('');
    return `<div class="guias-table-wrap"><table class="history-table guias-table"><thead><tr><th>Pessoa (beneficiário)</th><th>Profissional</th><th>Data</th><th>Procedimento</th><th>Guia (GTO)</th><th class="guias-money">Valor</th></tr></thead><tbody>${body}</tbody></table></div>`;
  }

  function clinicHtml(clinic) {
    const key = keyOf(clinic);
    const isOpen = state.open.has(key);
    const situacao = String(clinic.situacao || '');
    const situacaoClass = /ativo/i.test(situacao) ? 'is-ok' : (situacao ? 'is-off' : 'is-muted');
    const credenciada = clinic.credenciada;
    const title = clinic.nome || clinic.razao || 'Estabelecimento';
    const subtitle = [clinic.codigo ? `#${clinic.codigo}` : '', clinic.documento].filter(Boolean).join(' · ');
    return `<article class="guias-card${isOpen ? ' is-open' : ''}" data-key="${esc(key)}">
      <div class="guias-head" role="button" tabindex="0" aria-expanded="${isOpen}">
        <div>
          <p class="guias-name">${esc(title)}${subtitle ? `<small>${esc(subtitle)}</small>` : ''}</p>
          <div class="guias-badges">
            ${situacao ? `<span class="guias-badge ${situacaoClass}">${esc(situacao)}</span>` : ''}
            ${clinic.rede ? `<span class="guias-badge is-info">${esc(clinic.rede)}</span>` : ''}
            <span class="guias-badge ${credenciada ? 'is-ok' : 'is-off'}">${credenciada ? 'Credenciada' : 'Não credenciada'}</span>
          </div>
        </div>
        <div class="guias-totals">
          <div><b>${count(clinic.totalProcedimentos)}</b><span>procedimentos</span></div>
          <div><b>${money(clinic.totalValor)}</b><span>valor em aberto</span></div>
          <span class="guias-caret" aria-hidden="true">&#9662;</span>
        </div>
      </div>
      <div class="guias-body">
        <div class="guias-section"><h4>Contato da clínica</h4>${contactHtml(clinic)}</div>
        <div class="guias-section"><h4>Pessoas / profissionais</h4>${peopleHtml(clinic)}</div>
        <div class="guias-section"><h4>Procedimentos em aberto</h4>${proceduresHtml(clinic)}</div>
      </div>
    </article>`;
  }

  function render() {
    const data = state.data || {};
    const clinics = data.clinicas || [];
    const totals = data.totais || {};
    $('#guiasClinicCount').textContent = count(totals.clinicas ?? clinics.length);
    $('#guiasDentistCount').textContent = count(totals.dentistas);
    $('#guiasProcCount').textContent = count(totals.procedimentos);
    $('#guiasValue').textContent = money(totals.valor);
    $('#guiasList').innerHTML = clinics.map(clinicHtml).join('');
    $('#guiasEmpty').classList.toggle('hidden', clinics.length > 0 || state.busy || state.job?.running);
    $('#guiasSummary').textContent = clinics.length
      ? `${count(clinics.length)} estabelecimento(s)${data.consultadoEm ? ` · S4E em ${stamp(data.consultadoEm)}` : ''}`
      : (state.busy ? 'Carregando...' : 'Nenhuma guia em aberto');
    const job = state.job;
    let message;
    if (job?.running) { message = `${job.message || 'Consultando o S4E...'}`; if (Number(job.total) > 0) message += ` · ${job.done}/${job.total}`; }
    else if (state.busy) message = 'Carregando as guias em aberto...';
    else if (state.error) message = state.error;
    else if (data.consultadoEm) message = `Última consulta ao S4E em ${stamp(data.consultadoEm)}.${data.desatualizado ? ' Os dados podem estar desatualizados.' : ''}`;
    else message = 'Ainda não consultamos o S4E para este período.';
    $('#guiasMonitor').textContent = message;
    const progress = $('#guiasProgress');
    progress.classList.toggle('hidden', !job?.running);
    if (Number(job?.total) > 0) { progress.max = Number(job.total); progress.value = Math.max(0, Number(job.done) || 0); }
    else { progress.removeAttribute('value'); progress.max = 100; }
    $('#guiasError').textContent = state.error;
    $('#guiasError').classList.toggle('hidden', !state.error);
    $('#guiasRefresh').disabled = state.busy || Boolean(job?.running);
    $('#guiasExport').disabled = !clinics.length;
  }

  function toggleCard(head) {
    const card = head.closest('.guias-card');
    if (!card) return;
    const key = card.dataset.key;
    const open = !card.classList.contains('is-open');
    card.classList.toggle('is-open', open);
    head.setAttribute('aria-expanded', String(open));
    if (open) state.open.add(key); else state.open.delete(key);
  }

  async function exportXlsx() {
    if (!window.ExcelJS) throw new Error('ExcelJS não foi carregado pelas CDNs');
    const clinics = state.data?.clinicas || [];
    if (!clinics.length) return;
    const range = currentRange();
    const workbook = new window.ExcelJS.Workbook();
    workbook.creator = 'Intranet Rede Saúde';
    workbook.created = new Date();

    const head = ['Estabelecimento', 'CNPJ', 'Situação', 'Credenciamento', 'Rede', 'Responsável', 'Endereço', 'CEP', 'Código', 'Pessoas', 'Procedimentos', 'Valor em aberto'];
    const resumo = workbook.addWorksheet('Resumo por estabelecimento');
    resumo.getCell('A1').value = 'GUIAS BAIXADAS SEM SOLICITAÇÃO DE PAGAMENTO'; resumo.getCell('A1').font = { bold: true, size: 16, color: { argb: 'FF087F78' } };
    resumo.getCell('A2').value = `Período: ${brDate(range.start)} a ${brDate(range.end)} · Fonte: S4E`;
    resumo.getCell('A2').font = { color: { argb: 'FF70808C' } };
    const headerRow = resumo.getRow(4);
    headerRow.values = head; headerRow.font = { bold: true, color: { argb: 'FFFFFFFF' } };
    headerRow.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FF087F78' } };
    clinics.forEach(clinic => {
      resumo.addRow([
        clinic.nome || clinic.razao, clinic.documento, clinic.situacao,
        clinic.credenciada ? 'Credenciada' : 'Não credenciada', clinic.rede, clinic.responsavel,
        clinic.endereco, clinic.cep, clinic.codigo,
        (clinic.dentistas || []).length, clinic.totalProcedimentos, clinic.totalValor,
      ]);
    });
    [38, 20, 14, 16, 16, 34, 30, 12, 10, 9, 14, 16].forEach((width, index) => { resumo.getColumn(index + 1).width = width; });
    resumo.getColumn(12).numFmt = 'R$ #,##0.00';

    const detalhe = workbook.addWorksheet('Procedimentos');
    const detailHead = ['Estabelecimento', 'CNPJ', 'Pessoa (beneficiário)', 'Profissional', 'Data', 'Procedimento', 'Guia (GTO)', 'Valor'];
    const detailHeader = detalhe.getRow(1);
    detailHeader.values = detailHead; detailHeader.font = { bold: true, color: { argb: 'FFFFFFFF' } };
    detailHeader.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FF376395' } };
    clinics.forEach(clinic => {
      (clinic.procedimentos || []).forEach(row => {
        detalhe.addRow([
          clinic.nome || clinic.razao, clinic.documento, row.beneficiario, row.dentista,
          row.data, row.procedimento, row.gto, row.valor,
        ]);
      });
    });
    [38, 20, 34, 34, 12, 42, 14, 14].forEach((width, index) => { detalhe.getColumn(index + 1).width = width; });
    detalhe.getColumn(8).numFmt = 'R$ #,##0.00';

    const buffer = await workbook.xlsx.writeBuffer();
    const name = `guias-sem-pagamento-${range.start}_a_${range.end}.xlsx`;
    if (window.downloadFile) window.downloadFile(name, buffer, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
    else { const url = URL.createObjectURL(new Blob([buffer], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' })); const link = document.createElement('a'); link.href = url; link.download = name; document.body.appendChild(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
  }

  function bind() {
    $('#guiasList').addEventListener('click', event => { const head = event.target.closest('.guias-head'); if (head) toggleCard(head); });
    $('#guiasList').addEventListener('keydown', event => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      const head = event.target.closest('.guias-head');
      if (head) { event.preventDefault(); toggleCard(head); }
    });
    $('#guiasApply').addEventListener('click', applyRange);
    $('#guiasRefresh').addEventListener('click', refresh);
    $('#guiasExport').addEventListener('click', async () => {
      try { await exportXlsx(); }
      catch (error) { console.error(error); alert(`Não foi possível gerar o Excel. Motivo: ${error.message}`); }
    });
  }

  window.enterGuiasScreen = () => {
    if (!$('#guiasStart').value) $('#guiasStart').value = firstOfMonthIso();
    if (!$('#guiasEnd').value) $('#guiasEnd').value = isoToday();
    state.active = true;
    state.error = '';
    state.polls = 0;
    state.attempted.clear();
    render();
    load(true);
  };
  window.leaveGuiasScreen = () => { state.active = false; invalidate(); };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind);
  else bind();
})();

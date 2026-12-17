/* Otimizador do Notebook - lógica da interface (pywebview) */
'use strict';

const POLL_INTERVAL = 2000; // ms entre atualizações do dashboard
const RAM_HISTORY = 90; // pontos mantidos no gráfico de RAM

const state = {
  api: null,
  page: 'dashboard',
  polling: false,
  timer: null,
  data: null,
  log: [],
  ramHistory: [],
  actions: new Set(),
};

const PAGE_META = {
  dashboard: ['Dashboard', 'Visão geral do seu notebook em tempo real'],
  limpeza: ['Limpeza', 'Lixeira e arquivos temporários'],
  memoria: ['Memória', 'Uso da RAM e otimização'],
  disco: ['Disco', 'Unidades conectadas a esta máquina'],
  processos: ['Processos', 'Os processos que mais consomem RAM'],
  sobre: ['Sobre', 'Informações, segurança e versão'],
};

const ACTIONS = {
  empty_trash: {
    label: 'Esvaziando…',
    confirm: () => {
      const trash = state.data?.trash;
      const summary = trash && !trash.pending && !trash.error
        ? `${trash.items} item(ns) · ${fmtBytes(trash.bytes)}`
        : 'Tamanho ainda não medido.';
      return `Esvaziar a lixeira?\n\n${summary}\n\nEsta ação é permanente e não pode ser desfeita.`;
    },
  },
  free_ram: {
    label: 'Liberando…',
    confirm: () =>
      'Liberar RAM agora?\n\nO working set dos processos acessíveis será reduzido. Nenhum processo será encerrado.',
  },
  clean_temp: {
    label: 'Limpando…',
    confirm: () => {
      const temp = state.data?.temp;
      const paths = temp?.folders?.length
        ? temp.folders.map((folder) => `- ${folder.path}`).join('\n')
        : '- %TEMP%\n- C:\\Windows\\Temp';
      const size = temp && !temp.pending ? fmtBytes(temp.bytes) : 'ainda não medido';
      return `Limpar os arquivos temporários?\n\nPastas afetadas:\n${paths}\n\nTamanho medido: ${size}\n\nArquivos em uso ou recém-criados serão ignorados.`;
    },
  },
};

/* ---------------------------------------------------------------- helpers */
function fmtBytes(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '–';
  let amount = Math.max(0, Number(value));
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let index = 0;
  while (amount >= 1024 && index < units.length - 1) {
    amount /= 1024;
    index += 1;
  }
  return `${amount.toFixed(index === 0 ? 0 : 1).replace('.', ',')} ${units[index]}`;
}

function fmtPercent(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '–';
  return `${Number(value).toFixed(1).replace('.', ',')}%`;
}

function fmtMb(bytes) {
  if (!bytes) return '0,0 MB';
  return `${(bytes / (1024 * 1024)).toFixed(1).replace('.', ',')} MB`;
}

function esc(text) {
  const replacements = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  return String(text ?? '').replace(/[&<>"']/g, (char) => replacements[char]);
}

function setText(bind, value) {
  document.querySelectorAll(`[data-bind="${bind}"]`).forEach((element) => {
    element.textContent = value;
  });
}

function setBar(name, percent) {
  const value = Math.max(0, Math.min(100, Number(percent) || 0));
  document.querySelectorAll(`[data-bar="${name}"]`).forEach((element) => {
    element.style.width = `${value}%`;
    element.classList.toggle('warn', value >= 70 && value < 90);
    element.classList.toggle('crit', value >= 90);
  });
}

function setList(name, html) {
  document.querySelectorAll(`[data-list="${name}"]`).forEach((element) => {
    element.innerHTML = html;
  });
}

function emptyItem(text) {
  return `<li class="empty">${esc(text)}</li>`;
}

function emptyBox(text) {
  return `<div class="empty">${esc(text)}</div>`;
}

function toneOf(percent) {
  return percent >= 90 ? 'crit' : percent >= 70 ? 'warn' : '';
}

function toneLabel(percent) {
  return percent >= 90 ? 'red' : percent >= 70 ? 'amber' : 'green';
}

/* ---------------------------------------------------------------- estado */
function setStatus(kind, text) {
  const status = document.getElementById('status');
  const label = document.getElementById('status-text');
  if (status) status.className = `status ${kind}`;
  if (label) label.textContent = text;
}

function toast(message, kind = 'info') {
  const container = document.getElementById('toasts');
  if (!container) return;
  const node = document.createElement('div');
  node.className = `toast ${kind}`;
  node.textContent = message;
  container.appendChild(node);
  setTimeout(() => node.remove(), 6000);
}

/* -------------------------------------------------------------- polling */
async function poll() {
  if (!state.api || state.polling) return;
  state.polling = true;
  try {
    const limit = state.page === 'processos' ? 50 : 5;
    const [data, log] = await Promise.all([state.api.dashboard(limit), state.api.log()]);
    state.data = data;
    state.log = Array.isArray(log) ? log : [];
    const ram = data?.ram;
    if (ram && typeof ram.percent === 'number') {
      state.ramHistory.push(ram.percent);
      if (state.ramHistory.length > RAM_HISTORY) state.ramHistory.shift();
    }
    renderAll();
    const busy = Array.isArray(data?.busy) && data.busy.length > 0;
    setStatus(busy ? 'busy' : 'online', busy ? 'Otimizando…' : 'Conectado');
  } catch (error) {
    console.error('Falha ao consultar o backend:', error);
    setStatus('error', 'Falha na conexão');
  } finally {
    state.polling = false;
  }
}

function refreshNow() {
  if (!state.polling) poll();
}

/* -------------------------------------------------------------- render */
function renderAll() {
  renderApp();
  renderCpu();
  renderRam();
  renderPing();
  renderDisks();
  renderTrash();
  renderTemp();
  renderProcesses();
  renderLog();
  syncActionButtons();
  drawSparks();
}

function renderApp() {
  const app = state.data?.app;
  if (!app) return;
  const admin = Boolean(app.admin);
  document.querySelectorAll('[data-bind="admin-badge"]').forEach((element) => {
    element.textContent = admin ? 'ADMINISTRADOR' : 'USUÁRIO PADRÃO';
    element.classList.toggle('is-admin', admin);
  });
}

function renderCpu() {
  const cpu = state.data?.cpu;
  if (!cpu) return;
  setText('cpu-percent', cpu.error ? '–' : Number(cpu.percent || 0).toFixed(0));
  setBar('cpu', cpu.percent);
  setText('cpu-cores', cpu.count ? `${cpu.count} núcleos` : '–');
  if (cpu.error) {
    setText('cpu-detail', `Erro: ${cpu.error}`);
  } else if (cpu.freq_mhz) {
    setText('cpu-detail', `${cpu.physical} núcleos físicos · ${cpu.freq_mhz} MHz`);
  } else {
    setText('cpu-detail', `${cpu.physical} núcleos físicos`);
  }
}

function renderRam() {
  const ram = state.data?.ram;
  if (!ram) return;
  setText('ram-percent', ram.error ? '–' : Number(ram.percent || 0).toFixed(0));
  setBar('ram', ram.percent);
  setText('ram-total', fmtBytes(ram.total));
  setText('ram-used', fmtBytes(ram.used));
  setText('ram-available', fmtBytes(ram.available));
  setText(
    'ram-detail',
    ram.error ? `Erro: ${ram.error}` : `${fmtBytes(ram.used)} de ${fmtBytes(ram.total)} em uso`,
  );
}

function renderPing() {
  const ping = state.data?.ping;
  if (!ping || ping.pending) {
    setText('ping-value', '…');
    setText('ping-detail', 'Verificando a conexão…');
    return;
  }
  if (ping.ok) {
    setText('ping-value', String(Math.round(ping.ms)));
    setText('ping-detail', 'Conexão respondendo normalmente');
  } else {
    setText('ping-value', '–');
    setText('ping-detail', 'Sem conexão ou bloqueado pela rede');
  }
}

function diskRow(disk) {
  const percent = Math.max(0, Math.min(100, Number(disk.percent) || 0));
  const tone = toneOf(percent);
  const label = toneLabel(percent);
  const mount = String(disk.mountpoint || '').replace(/[\\/]+$/, '');
  const kind = disk.removable ? 'Removível' : 'Disco local';
  return `
    <div class="disk">
      <div class="disk-head">
        <span class="disk-name">${esc(mount)} <em>${esc(disk.fstype || 'desconhecido')}</em></span>
        <span class="disk-pct ${label}">${fmtPercent(percent)}</span>
      </div>
      <div class="bar"><div class="bar-fill ${tone}" style="width:${percent}%"></div></div>
      <div class="disk-meta">
        <span>${esc(kind)} · ${fmtBytes(disk.used)} usados de ${fmtBytes(disk.total)}</span>
        <span>${fmtBytes(disk.free)} livres</span>
      </div>
    </div>`;
}

function renderDisks() {
  const disks = state.data?.disks;
  if (!disks) return;
  const items = disks.items || [];
  setText('disk-count', `${items.length} unidade${items.length === 1 ? '' : 's'}`);
  const html = disks.error
    ? emptyBox(`Erro ao listar discos: ${disks.error}`)
    : items.length
      ? items.map(diskRow).join('')
      : emptyBox('Nenhum disco detectado.');
  setList('disks-dashboard', html);
  setList('disks-full', html);
}

function renderTrash() {
  const trash = state.data?.trash;
  if (!trash) return;
  if (trash.pending) {
    setText('trash-size', 'Medindo…');
    setText('trash-items', 'Consultando a lixeira…');
    return;
  }
  if (trash.error) {
    setText('trash-size', '–');
    setText('trash-items', `Erro: ${trash.error}`);
    return;
  }
  setText('trash-size', fmtBytes(trash.bytes));
  setText('trash-items', trash.items ? `${trash.items} item(ns) na lixeira` : 'A lixeira está vazia');
}

function renderTemp() {
  const temp = state.data?.temp;
  if (!temp) return;
  if (temp.pending) {
    setText('temp-size', 'Medindo…');
    setText('temp-files', '…');
    setList('temp-folders', emptyBox('Medindo as pastas temporárias…'));
    return;
  }
  if (temp.error) {
    setText('temp-size', '–');
    setText('temp-files', '–');
    setList('temp-folders', emptyBox(`Erro: ${temp.error}`));
    return;
  }
  setText('temp-size', fmtBytes(temp.bytes));
  setText('temp-files', `${temp.files} arquivo${temp.files === 1 ? '' : 's'}`);
  const folders = temp.folders || [];
  setList(
    'temp-folders',
    folders.length
      ? folders
          .map(
            (folder) => `
        <div class="disk">
          <div class="disk-head">
            <span class="disk-name">${esc(folder.path)}</span>
            <span class="disk-pct">${fmtBytes(folder.size)}</span>
          </div>
          <div class="disk-meta"><span>${folder.files} arquivo(s)</span><span>pasta permitida</span></div>
        </div>`,
          )
          .join('')
      : emptyBox('Nenhuma pasta temporária encontrada.'),
  );
}

function procItem(proc, maxRss) {
  const percent = Math.max(2, Math.min(100, ((proc.rss || 0) / (maxRss || 1)) * 100));
  return `
    <li class="proc-item">
      <div class="proc-line">
        <span class="proc-name" title="${esc(proc.name)}">${esc(proc.name)}</span>
        <span class="proc-pid">PID ${proc.pid}</span>
        <span class="proc-rss">${fmtMb(proc.rss)}</span>
      </div>
      <div class="proc-bar"><span style="width:${percent}%"></span></div>
    </li>`;
}

function procTableRow(proc, maxRss) {
  const percent = Math.max(2, Math.min(100, ((proc.rss || 0) / (maxRss || 1)) * 100));
  return `
    <tr>
      <td class="name" title="${esc(proc.name)}">${esc(proc.name)}</td>
      <td class="pid">${proc.pid}</td>
      <td class="num">${fmtMb(proc.rss)}</td>
      <td><div class="proc-bar"><span style="width:${percent}%"></span></div></td>
    </tr>`;
}

function renderProcesses() {
  const processes = state.data?.processes;
  if (!processes) return;
  const items = processes.items || [];
  const maxRss = items.length ? items[0].rss || 1 : 1;
  setText('proc-count', `${items.length} processo${items.length === 1 ? '' : 's'}`);
  setList(
    'top-processes',
    items.length ? items.slice(0, 5).map((proc) => procItem(proc, maxRss)).join('') : emptyItem('Nenhum processo acessível.'),
  );
  setList(
    'process-table',
    items.length
      ? items.map((proc) => procTableRow(proc, maxRss)).join('')
      : `<tr><td colspan="4">${emptyBox('Nenhum processo acessível.')}</td></tr>`,
  );
}

function renderLog() {
  const entries = (state.log || []).slice(-40).reverse();
  setList(
    'log-list',
    entries.length
      ? entries
          .map(
            (entry) => `
        <li class="log-entry">
          <span class="log-time">${esc(entry.time)}</span>
          <span class="log-level ${esc(entry.level)}">${esc(entry.level)}</span>
          <span class="log-msg">${esc(entry.message)}</span>
        </li>`,
          )
          .join('')
      : emptyItem('Nenhuma atividade registrada ainda.'),
  );
}

/* -------------------------------------------------------------- gráfico */
function drawSpark(canvas, values, maxValue) {
  const dpr = window.devicePixelRatio || 1;
  const cssWidth = canvas.clientWidth;
  const cssHeight = canvas.clientHeight;
  if (!cssWidth || !cssHeight) return;
  canvas.width = Math.round(cssWidth * dpr);
  canvas.height = Math.round(cssHeight * dpr);
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, cssWidth, cssHeight);

  // Grade horizontal
  ctx.strokeStyle = 'rgba(139, 149, 167, 0.12)';
  ctx.lineWidth = 1;
  for (let row = 1; row <= 3; row += 1) {
    const y = (cssHeight / 4) * row;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(cssWidth, y);
    ctx.stroke();
  }

  const points = values.length === 1 ? [values[0], values[0]] : values;
  if (points.length < 2) return;

  const pad = 3;
  const step = cssWidth / (points.length - 1);
  const coords = points.map((value, index) => [
    index * step,
    cssHeight - pad - (Math.max(0, Math.min(maxValue, value)) / maxValue) * (cssHeight - pad * 2),
  ]);

  // Área preenchida
  ctx.beginPath();
  ctx.moveTo(coords[0][0], cssHeight);
  coords.forEach(([x, y]) => ctx.lineTo(x, y));
  ctx.lineTo(coords[coords.length - 1][0], cssHeight);
  ctx.closePath();
  const gradient = ctx.createLinearGradient(0, 0, 0, cssHeight);
  gradient.addColorStop(0, 'rgba(244, 63, 94, 0.30)');
  gradient.addColorStop(1, 'rgba(244, 63, 94, 0)');
  ctx.fillStyle = gradient;
  ctx.fill();

  // Linha
  ctx.beginPath();
  coords.forEach(([x, y], index) => (index ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
  ctx.strokeStyle = '#e11d48';
  ctx.lineWidth = 1.6;
  ctx.lineJoin = 'round';
  ctx.stroke();

  // Ponto atual
  const [lastX, lastY] = coords[coords.length - 1];
  ctx.beginPath();
  ctx.arc(lastX - 1, lastY, 2.4, 0, Math.PI * 2);
  ctx.fillStyle = '#fb7185';
  ctx.fill();
}

function drawSparks() {
  document.querySelectorAll('[data-spark="ram"]').forEach((canvas) => {
    if (!canvas.offsetParent) return; // página oculta
    drawSpark(canvas, state.ramHistory, 100);
  });
}

/* -------------------------------------------------------------- ações */
function setActionButtons(name, busy, label) {
  document.querySelectorAll(`[data-action="${name}"]`).forEach((button) => {
    button.disabled = busy;
    const span = button.querySelector('.btn-label');
    if (!span) return;
    if (busy) {
      if (!span.dataset.idle) span.dataset.idle = span.textContent;
      span.textContent = label || 'Processando…';
    } else if (span.dataset.idle) {
      span.textContent = span.dataset.idle;
      delete span.dataset.idle;
    }
  });
}

function syncActionButtons() {
  const busy = new Set(state.data?.busy || []);
  Object.keys(ACTIONS).forEach((name) => {
    if (state.actions.has(name)) return;
    setActionButtons(name, busy.has(name), ACTIONS[name].label);
  });
}

async function runAction(name) {
  const config = ACTIONS[name];
  if (!config || !state.api || state.actions.has(name)) return;
  if (!window.confirm(config.confirm())) return;

  state.actions.add(name);
  setActionButtons(name, true, config.label);
  setStatus('busy', config.label);

  try {
    const result = await state.api[name]();
    if (result && result.ok === false) {
      toast(result.message || 'A operação falhou.', 'error');
    } else {
      toast(result?.message || 'Operação concluída.', 'success');
    }
  } catch (error) {
    console.error(`Falha em ${name}:`, error);
    toast(`Erro inesperado: ${error}`, 'error');
  } finally {
    state.actions.delete(name);
    setActionButtons(name, false, null);
    state.polling = false; // garante uma atualização imediata após a ação
    poll();
  }
}

/* -------------------------------------------------------------- navegação */
function setupNav() {
  document.querySelectorAll('.nav-item').forEach((button) => {
    button.addEventListener('click', () => {
      const page = button.dataset.page;
      state.page = page;
      document.querySelectorAll('.nav-item').forEach((item) => {
        item.classList.toggle('active', item === button);
      });
      document.querySelectorAll('.page').forEach((section) => {
        section.classList.toggle('active', section.id === `page-${page}`);
      });
      const [title, subtitle] = PAGE_META[page] || ['', ''];
      const titleNode = document.getElementById('page-title');
      const subtitleNode = document.getElementById('page-subtitle');
      if (titleNode) titleNode.textContent = title;
      if (subtitleNode) subtitleNode.textContent = subtitle;
      document.querySelector('.content')?.scrollTo({ top: 0 });
      requestAnimationFrame(drawSparks);
      refreshNow();
    });
  });
}

function setupActions() {
  document.addEventListener('click', (event) => {
    const button = event.target.closest('[data-action]');
    if (button) runAction(button.dataset.action);
  });
}

function setupResize() {
  let timeout = null;
  window.addEventListener('resize', () => {
    clearTimeout(timeout);
    timeout = setTimeout(drawSparks, 120);
  });
}

/* -------------------------------------------------------------- inicialização */
function start() {
  if (state.timer) return;
  setStatus('online', 'Conectado');
  poll();
  state.timer = setInterval(poll, POLL_INTERVAL);
}

function boot() {
  if (state.api) return true;
  const api = window.pywebview && window.pywebview.api;
  if (!api || typeof api.dashboard !== 'function') return false;
  state.api = api;
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start, { once: true });
  } else {
    start();
  }
  return true;
}

document.addEventListener('pywebviewready', boot);

document.addEventListener('DOMContentLoaded', () => {
  setupNav();
  setupActions();
  setupResize();
  renderAll();
  if (!boot()) {
    // A injeção da API pode chegar depois do DOM: tenta de novo por alguns segundos.
    const retry = setInterval(() => {
      if (boot()) clearInterval(retry);
    }, 250);
    setTimeout(() => {
      clearInterval(retry);
      if (!state.api) setStatus('error', 'Interface sem conexão com o backend');
    }, 15000);
  }
});

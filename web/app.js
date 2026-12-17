/* OpenOptimizer - lógica da interface (pywebview) */
'use strict';

const HISTORY = 90; // pontos mantidos nos sparklines
const DEFAULT_INTERVAL = 2; // segundos entre atualizações

/* Paletas de destaque (aplicadas via variáveis CSS) */
const ACCENTS = {
  vermelho: {
    accent: '#e11d48', hover: '#f43f5e', deep: '#be123c',
    soft: 'rgba(225, 29, 72, 0.12)', border: 'rgba(244, 63, 94, 0.26)',
    glow: 'rgba(225, 29, 72, 0.30)', glowWeak: 'rgba(225, 29, 72, 0.12)',
  },
  azul: {
    accent: '#2563eb', hover: '#3b82f6', deep: '#1d4ed8',
    soft: 'rgba(37, 99, 235, 0.14)', border: 'rgba(59, 130, 246, 0.30)',
    glow: 'rgba(37, 99, 235, 0.30)', glowWeak: 'rgba(37, 99, 235, 0.12)',
  },
  verde: {
    accent: '#16a34a', hover: '#22c55e', deep: '#15803d',
    soft: 'rgba(22, 163, 74, 0.14)', border: 'rgba(34, 197, 94, 0.30)',
    glow: 'rgba(22, 163, 74, 0.30)', glowWeak: 'rgba(22, 163, 74, 0.12)',
  },
  roxo: {
    accent: '#7c3aed', hover: '#8b5cf6', deep: '#6d28d9',
    soft: 'rgba(124, 58, 237, 0.16)', border: 'rgba(139, 92, 246, 0.32)',
    glow: 'rgba(124, 58, 237, 0.30)', glowWeak: 'rgba(124, 58, 237, 0.12)',
  },
};

const settings = {
  accent: 'vermelho',
  refresh_interval: 2,
  confirm_destructive: true,
  show_ping: true,
  density: 'confortavel',
  glass: 'leve',
};

const state = {
  api: null,
  booting: false,
  page: 'dashboard',
  polling: false,
  timer: null,
  data: null,
  log: [],
  cpuHistory: [],
  ramHistory: [],
  diskHistory: [],
  pingHistory: [],
  scoreHistory: [],
  lastScore: null,
  actions: new Set(),
  sort: { key: 'rss', dir: -1 },
  selected: null,
  procFilter: '',
  procGroup: false,
  apps: [],
  appsFilter: '',
  performance: null,
  security: null,
};

const PAGE_META = {
  dashboard: ['Dashboard', 'Visão geral, pontuação e ações rápidas'],
  limpeza: ['Limpeza', 'Lixeira, temporários, miniaturas e cache DNS'],
  memoria: ['Memória', 'RAM, swap/pagefile e otimização por processo'],
  processos: ['Processos', 'Lista completa com detalhes e encerramento seguro'],
  desempenho: ['Desempenho', 'Game Mode, energia, vídeo e prioridade'],
  rede: ['Rede', 'Adaptadores, DNS e latência'],
  disco: ['Disco', 'Unidades conectadas a esta máquina'],
  apps: ['Apps', 'Programas instalados (somente leitura)'],
  sistema: ['Sistema', 'Fabricante, CPU, BIOS e versão do Windows'],
  debloat: ['Debloat', 'Apps opcionais do Windows (somente leitura)'],
  atualizacoes: ['Atualizações', 'Pacotes recentes e reinício pendente'],
  inicializacao: ['Inicialização', 'Entradas Run de HKCU e HKLM (somente leitura)'],
  seguranca: ['Segurança', 'Defender, Malwarebytes, ameaças e suspeitos'],
  vpn: ['VPN', 'Gerencia as conexões VPN do Windows'],
  personalizacao: ['Personalização', 'Cor de destaque, densidade e vidro'],
  configuracoes: ['Configurações', 'Comportamento, energia e diagnóstico'],
  sobre: ['Sobre', 'Informações, segurança e versão'],
};

const PAGE_LOADERS = {
  desempenho: loadPerformance,
  rede: loadNetwork,
  apps: loadApps,
  sistema: loadSystem,
  debloat: loadDebloat,
  atualizacoes: loadUpdates,
  inicializacao: loadStartup,
  seguranca: loadSecurity,
  vpn: loadVpn,
};

const ACTION_LABELS = {
  empty_trash: 'Esvaziando…',
  free_ram: 'Liberando…',
  clean_temp: 'Limpando…',
  flush_dns: 'Limpando DNS…',
  clean_thumbnails: 'Limpando…',
  open_task_manager: 'Abrindo…',
  export_report: 'Exportando…',
  set_high_performance: 'Aplicando…',
  defender_scan: 'Verificando…',
  defender_update: 'Atualizando…',
  open_malwarebytes: 'Abrindo…',
  open_vpn_settings: 'Abrindo…',
  create_vpn: 'Abrindo…',
  reanalyze: 'Reanalisando…',
  vpn_connect: 'Conectando…',
  vpn_disconnect: 'Desconectando…',
  open_vpn_client: 'Abrindo…',
  toggle_game_mode: 'Aplicando…',
  restore_game_mode: 'Restaurando…',
  set_priority: 'Aplicando…',
  refresh_startup: 'Atualizando…',
  kill_selected: 'Encerrando…',
  free_process_working_set: 'Liberando…',
  open_location: 'Abrindo…',
};

const CONFIRMS = {
  empty_trash: () => {
    const trash = state.data?.trash;
    const summary = trash && !trash.pending && !trash.error
      ? `${trash.items} item(ns) · ${fmtBytes(trash.bytes)}`
      : 'Tamanho ainda não medido.';
    return `Esvaziar a lixeira?\n\n${summary}\n\nEsta ação é permanente e não pode ser desfeita.`;
  },
  free_ram: () =>
    'Liberar RAM agora?\n\nO working set dos processos acessíveis será reduzido. Nenhum processo será encerrado.',
  clean_temp: () => {
    const temp = state.data?.temp;
    const paths = temp?.folders?.length
      ? temp.folders.map((folder) => `- ${folder.path}`).join('\n')
      : '- %TEMP%\n- C:\\Windows\\Temp';
    const size = temp && !temp.pending ? fmtBytes(temp.bytes) : 'ainda não medido';
    return `Limpar os arquivos temporários?\n\nPastas afetadas:\n${paths}\n\nTamanho medido: ${size}\n\nArquivos em uso ou recém-criados serão ignorados.`;
  },
  flush_dns: () =>
    'Limpar o cache DNS agora?\n\nOs nomes serão resolvidos de novo na próxima conexão. Nada é removido do disco.',
  clean_thumbnails: () => {
    const thumbs = state.data?.thumbs;
    const size = thumbs && !thumbs.pending && !thumbs.error ? fmtBytes(thumbs.bytes) : 'ainda não medido';
    const path = thumbs?.path || '%LOCALAPPDATA%\\Microsoft\\Windows\\Explorer';
    return `Limpar o cache de miniaturas e ícones?\n\nSomente thumbcache_*.db e iconcache_*.db em:\n${path}\n\nTamanho medido: ${size}\n\nArquivos em uso serão ignorados.`;
  },
  set_high_performance: () =>
    'Mudar o plano de energia para Alto desempenho?\n\nIsso aumenta o consumo de bateria. Pode ser necessário executar como administrador.',
  defender_scan: () =>
    'Iniciar a verificação rápida do Defender?\n\nPode demorar vários minutos e consumir CPU. Pode exigir administrador.',
  defender_update: () =>
    'Atualizar as definições do Defender agora?\n\nRequer internet. Pode exigir administrador.',
  toggle_game_mode: () =>
    'Alternar o Game Mode do Windows?\n\nO valor anterior é salvo e pode ser restaurado depois.',
  free_process_working_set: (name) =>
    `Liberar a RAM do processo "${name}"?\n\nSomente o working set dele será reduzido; o processo continua rodando.`,
};

/* ---------------------------------------------------------------- helpers */
function clamp(value, min = 0, max = 100) {
  return Math.max(min, Math.min(max, Number(value) || 0));
}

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

function fmtDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours) return `${hours}h ${String(minutes).padStart(2, '0')}min`;
  if (minutes) return `${minutes}min ${String(secs).padStart(2, '0')}s`;
  return `${secs}s`;
}

function timeOnly(iso) {
  try {
    return new Date(iso).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
  } catch (error) {
    return iso;
  }
}

function shortPath(path) {
  const text = String(path || '');
  return text.length > 46 ? `…${text.slice(-43)}` : text;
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

function skeletonRows(columns = 4, rows = 5) {
  return Array.from(
    { length: rows },
    () => `<tr class="skeleton-row">${'<td><span class="skeleton"></span></td>'.repeat(columns)}</tr>`,
  ).join('');
}

function skeletonLines(lines = 3) {
  return Array.from({ length: lines }, () => '<div class="skeleton skeleton-line"></div>').join('');
}

function accentColors() {
  const styles = getComputedStyle(document.documentElement);
  return {
    line: (styles.getPropertyValue('--accent') || '#e11d48').trim() || '#e11d48',
    dot: (styles.getPropertyValue('--accent-hover') || '#f43f5e').trim() || '#f43f5e',
  };
}

function hexToRgba(hex, alpha) {
  const value = String(hex || '').replace('#', '');
  const full = value.length === 3 ? value.split('').map((c) => c + c).join('') : value;
  const num = parseInt(full, 16);
  if (Number.isNaN(num) || full.length !== 6) return `rgba(244, 63, 94, ${alpha})`;
  return `rgba(${(num >> 16) & 255}, ${(num >> 8) & 255}, ${num & 255}, ${alpha})`;
}

/* ---------------------------------------------------------------- ícones glossy */
function glossIcon(name, tone = 'red', extraClass = '') {
  return `<svg class="gloss ${extraClass}" viewBox="0 0 24 24" aria-hidden="true">
    <rect class="gloss-bg" x="0.75" y="0.75" width="22.5" height="22.5" rx="7" fill="url(#grad-${tone})"/>
    <rect class="gloss-rim" x="1.4" y="1.4" width="21.2" height="21.2" rx="6.4"/>
    <ellipse class="gloss-shine" cx="8.6" cy="5.2" rx="6.2" ry="2.7"/>
    <g class="gloss-glyph"><use href="#glyph-${name}" x="4.4" y="4.4" width="15.2" height="15.2"/></g>
  </svg>`;
}

function enhanceIcons(root = document) {
  root.querySelectorAll('[data-gloss]').forEach((element) => {
    if (element.dataset.glossDone) return;
    element.innerHTML = glossIcon(element.dataset.gloss, element.dataset.tone || 'red');
    element.dataset.glossDone = '1';
  });
}

/* ---------------------------------------------------------------- toasts */
const TOAST_GLYPHS = { success: 'check-square', error: 'alert', info: 'info' };

function toast(message, kind = 'info') {
  const container = document.getElementById('toasts');
  if (!container) return;
  const node = document.createElement('div');
  node.className = `toast ${kind}`;
  node.innerHTML = `<span class="toast-icon"><svg viewBox="0 0 24 24"><use href="#glyph-${TOAST_GLYPHS[kind] || 'info'}"/></svg></span>
    <span class="toast-msg"></span>
    <button class="toast-close" aria-label="Fechar">×</button>`;
  node.querySelector('.toast-msg').textContent = message;
  const close = () => {
    if (node.classList.contains('leaving')) return;
    node.classList.add('leaving');
    setTimeout(() => node.remove(), 240);
  };
  node.querySelector('.toast-close').addEventListener('click', close);
  container.appendChild(node);
  setTimeout(close, 6500);
}

function report(result) {
  if (result && result.ok === false) toast(result.message || 'A operação falhou.', 'error');
  else toast(result?.message || 'Concluído.', 'success');
}

/* ---------------------------------------------------------------- estado */
function setStatus(kind, text) {
  const status = document.getElementById('status');
  const label = document.getElementById('status-text');
  if (status) status.className = `status ${kind}`;
  if (label) label.textContent = text;
}

function setRing(name, percent) {
  const value = clamp(percent);
  document.querySelectorAll(`[data-ring="${name}"] .ring-value`).forEach((circle) => {
    const radius = Number(circle.getAttribute('r')) || 52;
    const circumference = 2 * Math.PI * radius;
    circle.style.strokeDasharray = `${circumference.toFixed(2)}`;
    circle.style.strokeDashoffset = `${(circumference * (1 - value / 100)).toFixed(2)}`;
    circle.classList.toggle('warn', value >= 70 && value < 90);
    circle.classList.toggle('crit', value >= 90);
  });
}

function setBar(name, percent) {
  const value = clamp(percent);
  document.querySelectorAll(`[data-bar="${name}"]`).forEach((element) => {
    element.style.width = `${value}%`;
    element.classList.toggle('warn', value >= 70 && value < 90);
    element.classList.toggle('crit', value >= 90);
  });
}

function setSegment(name, percent) {
  const value = clamp(percent);
  document.querySelectorAll(`[data-seg="${name}"]`).forEach((element) => {
    element.style.width = `${value}%`;
  });
}

function toneOf(percent) {
  return percent >= 90 ? 'crit' : percent >= 70 ? 'warn' : '';
}

function toneLabel(percent) {
  return percent >= 90 ? 'red' : percent >= 70 ? 'amber' : 'green';
}

/* -------------------------------------------------------------- polling */
function pushHistory(list, value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return;
  list.push(value);
  if (list.length > HISTORY) list.shift();
}

function aggregateDiskPercent(data = state.data) {
  const items = data?.disks?.items || [];
  const total = items.reduce((sum, disk) => sum + (Number(disk.total) || 0), 0);
  const used = items.reduce((sum, disk) => sum + (Number(disk.used) || 0), 0);
  return total ? (used / total) * 100 : 0;
}

function pushHistories(data) {
  pushHistory(state.cpuHistory, Number(data?.cpu?.percent));
  pushHistory(state.ramHistory, Number(data?.ram?.percent));
  pushHistory(state.diskHistory, aggregateDiskPercent(data));
  if (data?.ping?.ok && typeof data.ping.ms === 'number') pushHistory(state.pingHistory, data.ping.ms);
}

async function poll() {
  if (!state.api || state.polling) return;
  state.polling = true;
  try {
    const limit = state.page === 'processos' ? 50 : state.page === 'memoria' ? 10 : 5;
    const [data, log] = await Promise.all([state.api.dashboard(limit), state.api.log()]);
    state.data = data;
    state.log = Array.isArray(log) ? log : [];
    pushHistories(data);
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

function restartPolling() {
  if (!state.timer) return;
  clearInterval(state.timer);
  state.timer = setInterval(poll, Math.max(1, Number(settings.refresh_interval) || DEFAULT_INTERVAL) * 1000);
}

/* -------------------------------------------------------------- render */
function renderAll() {
  renderApp();
  renderCpu();
  renderRam();
  renderDisks();
  renderPing();
  renderTrash();
  renderTemp();
  renderThumbs();
  renderPower();
  renderScore();
  renderProcesses();
  renderLog();
  syncActionButtons();
  redrawCanvases();
}

function renderApp() {
  const app = state.data?.app;
  if (!app) return;
  const admin = Boolean(app.admin);
  document.querySelectorAll('[data-bind="admin-badge"]').forEach((element) => {
    element.textContent = admin ? 'ADMINISTRADOR' : 'USUÁRIO PADRÃO';
    element.classList.toggle('is-admin', admin);
  });
  setText('app-uptime', fmtDuration(app.uptime));
  setText('app-version', `v${app.version}`);
}

function renderCpu() {
  const cpu = state.data?.cpu;
  if (!cpu) return;
  const percent = Number(cpu.percent) || 0;
  setText('cpu-percent', cpu.error ? '–' : percent.toFixed(0));
  setRing('cpu', percent);
  setBar('cpu', percent);
  setText('cpu-cores', cpu.count ? `${cpu.count} núcleos` : '–');
  if (cpu.error) setText('cpu-detail', `Erro: ${cpu.error}`);
  else if (cpu.freq_mhz) setText('cpu-detail', `${cpu.physical} núcleos físicos · ${cpu.freq_mhz} MHz`);
  else setText('cpu-detail', `${cpu.physical} núcleos físicos`);
}

function renderRam() {
  const ram = state.data?.ram;
  if (!ram) return;
  const percent = clamp(Number(ram.percent) || 0);
  setText('ram-percent', ram.error ? '–' : percent.toFixed(0));
  setRing('ram', percent);
  setBar('ram', percent);
  setText('ram-total', fmtBytes(ram.total));
  setText('ram-used', fmtBytes(ram.used));
  setText('ram-available', fmtBytes(ram.available));
  setText('ram-live', `${fmtBytes(ram.used)} / ${fmtBytes(ram.total)}`);
  setText('ram-swap', `${fmtBytes(ram.swap_used || 0)} / ${fmtBytes(ram.swap_total || 0)}`);
  setText('ram-commit', ram.commit_total ? `${fmtBytes(ram.commit_used || 0)} / ${fmtBytes(ram.commit_total)}` : '–');
  setText('ram-detail', ram.error ? `Erro: ${ram.error}` : `${fmtBytes(ram.used)} / ${fmtBytes(ram.total)} · ${percent.toFixed(0)}% em uso`);
  const pressure = ram.pressure || 'normal';
  const pressureLabel = { alta: 'Pressão alta', moderada: 'Pressão moderada', normal: 'Pressão normal' }[pressure] || 'Pressão normal';
  setText('ram-pressure', pressureLabel);
  document.querySelectorAll('[data-bind="ram-pressure"]').forEach((element) => {
    element.classList.remove('tone-green', 'tone-amber', 'tone-red');
    element.classList.add(pressure === 'alta' ? 'tone-red' : pressure === 'moderada' ? 'tone-amber' : 'tone-green');
  });
  setSegment('ram-used', percent);
  setSegment('ram-available', 100 - percent);
  if (ram.commit_total) {
    const commit = clamp(((ram.commit_used || 0) / ram.commit_total) * 100);
    setSegment('commit-used', commit);
    setSegment('commit-avail', 100 - commit);
  }
  renderRamAlert(ram, percent);
}

function renderRamAlert(ram, percent) {
  if (ram.error || percent < 85) {
    setList('ram-alert', '');
    return;
  }
  const processes = state.data?.processes?.items || [];
  const top = processes.slice(0, 3).map((proc) => `${esc(proc.name)} (${fmtMb(proc.rss)})`).join(', ');
  setList('ram-alert', `<div class="alert-box">
    <svg class="alert-svg" viewBox="0 0 24 24"><use href="#glyph-alert"/></svg>
    <div><strong>RAM em ${percent.toFixed(0)}%.</strong> Os maiores consumidores agora: ${top || '–'}.
    Feche programas que não estiver usando ou libere a RAM abaixo.</div>
  </div>`);
}

function diskRow(disk) {
  const percent = clamp(disk.percent);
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
  const percent = aggregateDiskPercent();
  setRing('disk', percent);
  setText('disk-percent', percent.toFixed(0));
  const total = items.reduce((sum, disk) => sum + (Number(disk.total) || 0), 0);
  const used = items.reduce((sum, disk) => sum + (Number(disk.used) || 0), 0);
  setText('disk-ring-detail', total ? `${fmtBytes(used)} de ${fmtBytes(total)}` : '–');
}

function renderPing() {
  const ping = state.data?.ping;
  if (!ping || ping.pending) {
    setText('ping-value', '…');
    setText('ping-detail', 'Verificando a conexão…');
    setText('ping-state', '…');
    return;
  }
  if (ping.ok) {
    setText('ping-value', String(Math.round(ping.ms)));
    setText('ping-detail', 'Conexão respondendo normalmente');
    setText('ping-state', 'online');
  } else {
    setText('ping-value', '–');
    setText('ping-detail', 'Sem conexão ou bloqueado pela rede');
    setText('ping-state', 'offline');
  }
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

function renderThumbs() {
  const thumbs = state.data?.thumbs;
  if (!thumbs) return;
  if (thumbs.pending) {
    setText('thumbs-size', 'Medindo…');
    setText('thumbs-files', '…');
    return;
  }
  if (thumbs.error) {
    setText('thumbs-size', '–');
    setText('thumbs-files', `Erro: ${thumbs.error}`);
    return;
  }
  setText('thumbs-size', fmtBytes(thumbs.bytes));
  setText('thumbs-files', `${thumbs.files} arquivo${thumbs.files === 1 ? '' : 's'}`);
}

function renderPower() {
  const power = state.data?.power;
  if (!power) return;
  if (power.pending) {
    setText('power-plan', 'Lendo…');
    return;
  }
  if (power.error) {
    setText('power-plan', '–');
    return;
  }
  setText('power-plan', power.name || '–');
  setText('power-note', power.admin ? 'Plano atual do Windows.' : 'Algumas mudanças de plano podem exigir administrador.');
}

function axisRow(axis) {
  const value = clamp(axis.value);
  const tone = value >= 70 ? 'green' : value >= 40 ? 'amber' : 'red';
  return `<div class="axis-row">
    <div class="axis-head"><span>${esc(axis.label)}</span><strong class="${tone}">${Math.round(value)}</strong></div>
    <div class="axis-bar"><span class="${tone}" style="width:${value}%"></span></div>
    <div class="axis-detail" title="${esc(axis.detail || '')}">${esc(axis.detail || '')}</div>
  </div>`;
}

function renderScore() {
  const score = state.data?.score;
  if (!score) return;
  if (score.pending) {
    setText('score-value', '…');
    setText('score-grade', 'Analisando…');
    return;
  }
  if (score.error || score.score === null || score.score === undefined) {
    setText('score-value', '–');
    setText('score-grade', `Falha: ${score.error || 'desconhecida'}`);
    return;
  }
  const value = clamp(score.score);
  setText('score-value', String(value));
  setText('score-grade', score.grade || '');
  setText('score-time', score.measured_at ? `medido ${timeOnly(score.measured_at)}` : '–');
  const axes = Array.isArray(score.axes) ? score.axes : [];
  setList('score-axes', axes.map(axisRow).join(''));
  if (state.lastScore !== value) {
    state.scoreHistory.push(value);
    if (state.scoreHistory.length > 20) state.scoreHistory.shift();
    state.lastScore = value;
  }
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

function procItemFree(proc, maxRss) {
  const percent = Math.max(2, Math.min(100, ((proc.rss || 0) / (maxRss || 1)) * 100));
  return `
    <li class="proc-item">
      <div class="proc-line">
        <span class="proc-name" title="${esc(proc.name)}">${esc(proc.name)}</span>
        <span class="proc-rss">${fmtMb(proc.rss)}</span>
        <button class="btn btn-ghost btn-xs" data-action="free_process_working_set" data-pid="${proc.pid}" data-name="${esc(proc.name)}">
          <span class="btn-label">Liberar</span>
        </button>
      </div>
      <div class="proc-bar"><span style="width:${percent}%"></span></div>
    </li>`;
}

function processSource() {
  const items = state.data?.processes?.items || [];
  const filter = state.procFilter.trim().toLowerCase();
  const filtered = filter
    ? items.filter((proc) => String(proc.name).toLowerCase().includes(filter))
    : items;
  if (!state.procGroup) return filtered.map((proc) => ({ ...proc, groupCount: 1 }));
  const groups = new Map();
  for (const proc of filtered) {
    const key = String(proc.name).toLowerCase();
    const group = groups.get(key);
    if (!group) {
      groups.set(key, { ...proc, groupCount: 1, groupRss: Number(proc.rss) || 0, groupCpu: Number(proc.cpu) || 0 });
    } else {
      group.groupCount += 1;
      group.groupRss += Number(proc.rss) || 0;
      group.groupCpu += Number(proc.cpu) || 0;
      if ((Number(proc.rss) || 0) > (Number(group.rss) || 0)) {
        group.pid = proc.pid;
        group.rss = proc.rss;
        group.exe = proc.exe;
        group.elevated = proc.elevated;
        group.suspicious = proc.suspicious;
      }
    }
  }
  return Array.from(groups.values()).map((group) => ({
    ...group,
    rss: group.groupRss,
    cpu: group.groupCpu,
  }));
}

function sortProcesses(items) {
  const { key, dir } = state.sort;
  const valueOf = (item) => {
    if (key === 'name') return String(item.name || '').toLowerCase();
    if (key === 'pid') return Number(item.pid) || 0;
    if (key === 'cpu') return Number(item.cpu) || 0;
    return Number(item.rss) || 0;
  };
  return [...items].sort((a, b) => {
    const va = valueOf(a);
    const vb = valueOf(b);
    if (typeof va === 'string') return va.localeCompare(vb) * dir;
    return (va - vb) * dir;
  });
}

function procTableRow(proc, maxRss, rank = 0) {
  const percent = Math.max(2, Math.min(100, ((proc.rss || 0) / (maxRss || 1)) * 100));
  const selected = state.selected && state.selected.pid === proc.pid;
  const count = proc.groupCount > 1 ? `<span class="group-count">${proc.groupCount}×</span> ` : '';
  const badges = [];
  if (proc.suspicious) {
    badges.push('<span class="mini-badge suspect" title="Executa a partir de %TEMP%/AppData - suspeito, não veredito de vírus">suspeito</span>');
  }
  if (proc.elevated) {
    badges.push('<span class="mini-badge elevated" title="Processo elevado (token de administrador)">elevado</span>');
  }
  return `<tr class="proc-row rank-${rank} ${selected ? 'selected' : ''}" data-pid="${proc.pid}" data-name="${esc(proc.name)}">
    <td class="name" title="${esc(proc.name)}">${count}${esc(proc.name)} ${badges.join(' ')}</td>
    <td class="pid">${proc.pid}</td>
    <td class="num">${(Number(proc.cpu) || 0).toFixed(1).replace('.', ',')}%</td>
    <td class="num">${fmtMb(proc.rss)}</td>
    <td><div class="proc-bar rank-${rank}"><span style="width:${percent}%"></span></div></td>
  </tr>`;
}

function updateSortHeaders() {
  document.querySelectorAll('th[data-sort]').forEach((th) => {
    th.classList.toggle('asc', th.dataset.sort === state.sort.key && state.sort.dir === 1);
    th.classList.toggle('desc', th.dataset.sort === state.sort.key && state.sort.dir === -1);
  });
}

function renderProcesses() {
  const processes = state.data?.processes;
  if (!processes) return;
  const items = processes.items || [];
  if (state.selected && !items.some((proc) => proc.pid === state.selected.pid)) state.selected = null;
  const maxRss = Math.max(1, ...items.map((proc) => Number(proc.rss) || 0));
  const rows = sortProcesses(processSource());
  const rankByPid = new Map();
  [...rows]
    .sort((a, b) => (Number(b.rss) || 0) - (Number(a.rss) || 0))
    .slice(0, 3)
    .forEach((item, index) => rankByPid.set(item.pid, index + 1));
  setText('proc-count', `${items.length} processo${items.length === 1 ? '' : 's'}`);
  setList('top-processes', items.length ? items.slice(0, 5).map((proc) => procItem(proc, maxRss)).join('') : emptyItem('Nenhum processo acessível.'));
  setList('ram-processes', items.length ? items.slice(0, 10).map((proc) => procItemFree(proc, maxRss)).join('') : emptyItem('Nenhum processo acessível.'));
  setList(
    'process-table',
    rows.length
      ? rows.map((proc) => procTableRow(proc, maxRss, rankByPid.get(proc.pid) || 0)).join('')
      : `<tr><td colspan="5">${emptyBox(state.procFilter ? 'Nenhum processo corresponde ao filtro.' : 'Nenhum processo acessível.')}</td></tr>`,
  );
  updateSortHeaders();
  const selectedItem = state.selected ? items.find((proc) => proc.pid === state.selected.pid) : null;
  setText('proc-total', `Memória dos processos listados: ${fmtMb(items.reduce((sum, proc) => sum + (Number(proc.rss) || 0), 0))}`);
  setText(
    'proc-selected',
    selectedItem ? `Selecionado: ${selectedItem.name} (PID ${selectedItem.pid}) · ${fmtMb(selectedItem.rss)}` : 'Nenhum processo selecionado',
  );
  const kill = document.getElementById('kill-selected');
  if (kill) kill.disabled = !selectedItem || state.actions.has('kill_selected');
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

/* -------------------------------------------------------------- gráficos */
const sparkAnimations = new WeakMap();

function paintSpark(canvas, values, maxValue) {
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
  const colors = accentColors();
  const bound = Math.max(1, maxValue || 100);
  const pad = 3;
  const step = cssWidth / (points.length - 1);
  const coords = points.map((value, index) => [
    index * step,
    cssHeight - pad - (clamp(value, 0, bound) / bound) * (cssHeight - pad * 2),
  ]);

  ctx.beginPath();
  ctx.moveTo(coords[0][0], cssHeight);
  coords.forEach(([x, y]) => ctx.lineTo(x, y));
  ctx.lineTo(coords[coords.length - 1][0], cssHeight);
  ctx.closePath();
  const gradient = ctx.createLinearGradient(0, 0, 0, cssHeight);
  gradient.addColorStop(0, hexToRgba(colors.dot, 0.30));
  gradient.addColorStop(1, hexToRgba(colors.dot, 0));
  ctx.fillStyle = gradient;
  ctx.fill();

  ctx.beginPath();
  coords.forEach(([x, y], index) => (index ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
  ctx.strokeStyle = colors.line;
  ctx.lineWidth = 1.6;
  ctx.lineJoin = 'round';
  ctx.stroke();

  const [lastX, lastY] = coords[coords.length - 1];
  ctx.beginPath();
  ctx.arc(lastX - 1, lastY, 2.4, 0, Math.PI * 2);
  ctx.fillStyle = colors.dot;
  ctx.fill();
}

function animateSpark(canvas, values, maxValue) {
  const previous = sparkAnimations.get(canvas);
  if (previous && previous.raf) cancelAnimationFrame(previous.raf);
  const from = previous && previous.values ? previous.values : values;
  const target = [...values];
  const duration = 380;
  const started = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - started) / duration);
    const eased = 1 - Math.pow(1 - t, 3);
    const current = target.map((value, index) => {
      const startValue = from[Math.min(index, from.length - 1)] ?? value;
      return startValue + (value - startValue) * eased;
    });
    paintSpark(canvas, current, maxValue);
    if (t < 1) {
      const raf = requestAnimationFrame(step);
      sparkAnimations.set(canvas, { values: current, raf });
    } else {
      sparkAnimations.set(canvas, { values: target, raf: 0 });
    }
  };
  step(started);
}

function drawSparks() {
  const draws = [
    ['cpu', state.cpuHistory, 100],
    ['ram', state.ramHistory, 100],
    ['disk', state.diskHistory, 100],
    ['ping', state.pingHistory, Math.max(60, ...state.pingHistory)],
  ];
  for (const [name, values, maxValue] of draws) {
    if (!values.length) continue;
    document.querySelectorAll(`[data-spark="${name}"]`).forEach((canvas) => {
      if (!canvas.offsetParent) return;
      animateSpark(canvas, values, maxValue);
    });
  }
}

function drawRadar(axes) {
  const canvas = document.getElementById('radar-canvas');
  if (!canvas || !canvas.offsetParent || !axes.length) return;
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight || 238;
  if (!width || !height) return;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const cx = width / 2;
  const cy = height / 2 + 2;
  const radius = Math.min(width, height) / 2 - 36;
  const count = axes.length;
  const angleFor = (index) => (Math.PI * 2 * index) / count - Math.PI / 2;

  for (let ring = 1; ring <= 4; ring += 1) {
    ctx.beginPath();
    for (let index = 0; index <= count; index += 1) {
      const angle = angleFor(index % count);
      const r = (radius * ring) / 4;
      const x = cx + Math.cos(angle) * r;
      const y = cy + Math.sin(angle) * r;
      if (index) ctx.lineTo(x, y);
      else ctx.moveTo(x, y);
    }
    ctx.closePath();
    ctx.strokeStyle = 'rgba(139, 149, 167, 0.16)';
    ctx.lineWidth = 1;
    ctx.stroke();
  }

  ctx.font = '10px "Segoe UI", sans-serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  axes.forEach((axis, index) => {
    const angle = angleFor(index);
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.lineTo(cx + Math.cos(angle) * radius, cy + Math.sin(angle) * radius);
    ctx.strokeStyle = 'rgba(139, 149, 167, 0.16)';
    ctx.stroke();
    ctx.fillStyle = 'rgba(139, 149, 167, 0.95)';
    ctx.fillText(axis.label, cx + Math.cos(angle) * (radius + 18), cy + Math.sin(angle) * (radius + 18));
  });

  const colors = accentColors();
  ctx.beginPath();
  axes.forEach((axis, index) => {
    const angle = angleFor(index);
    const r = (radius * clamp(axis.value)) / 100;
    const x = cx + Math.cos(angle) * r;
    const y = cy + Math.sin(angle) * r;
    if (index) ctx.lineTo(x, y);
    else ctx.moveTo(x, y);
  });
  ctx.closePath();
  const gradient = ctx.createRadialGradient(cx, cy, 4, cx, cy, radius);
  gradient.addColorStop(0, hexToRgba(colors.dot, 0.35));
  gradient.addColorStop(1, hexToRgba(colors.line, 0.14));
  ctx.fillStyle = gradient;
  ctx.fill();
  ctx.strokeStyle = colors.line;
  ctx.lineWidth = 1.8;
  ctx.stroke();

  axes.forEach((axis, index) => {
    const angle = angleFor(index);
    const r = (radius * clamp(axis.value)) / 100;
    ctx.beginPath();
    ctx.arc(cx + Math.cos(angle) * r, cy + Math.sin(angle) * r, 2.6, 0, Math.PI * 2);
    ctx.fillStyle = colors.dot;
    ctx.fill();
  });
}

function drawRadarFromState() {
  const axes = state.data?.score?.axes || [];
  if (axes.length) drawRadar(axes);
}

function drawScoreHistory() {
  const canvas = document.getElementById('score-history');
  if (!canvas || !canvas.offsetParent) return;
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight || 64;
  if (!width || !height) return;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  ctx.strokeStyle = 'rgba(139, 149, 167, 0.12)';
  ctx.lineWidth = 1;
  for (let row = 1; row <= 3; row += 1) {
    const y = (height / 4) * row;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
    ctx.stroke();
  }

  const values = state.scoreHistory;
  if (!values.length) return;
  const colors = accentColors();
  const slot = width / Math.max(12, values.length);
  const barWidth = Math.max(3, slot - 4);
  values.forEach((value, index) => {
    const barHeight = Math.max(2, (clamp(value) / 100) * (height - 8));
    const x = index * slot + 2;
    const y = height - barHeight;
    const gradient = ctx.createLinearGradient(0, y, 0, height);
    gradient.addColorStop(0, colors.dot);
    gradient.addColorStop(1, hexToRgba(colors.line, 0.35));
    ctx.fillStyle = gradient;
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, barWidth, barHeight, 3);
    else ctx.rect(x, y, barWidth, barHeight);
    ctx.fill();
  });
}

function redrawCanvases() {
  drawSparks();
  drawRadarFromState();
  drawScoreHistory();
}

/* -------------------------------------------------------------- ações */
function setActionButtons(name, busy, label) {
  document.querySelectorAll(`[data-action="${name}"]`).forEach((button) => {
    if (busy) {
      button.dataset.wasDisabled = button.disabled ? '1' : '';
      button.disabled = true;
      const span = button.querySelector('.btn-label');
      if (span) {
        if (!span.dataset.idle) span.dataset.idle = span.textContent;
        span.textContent = label || 'Processando…';
      }
    } else if (button.dataset.wasDisabled !== undefined) {
      button.disabled = button.dataset.wasDisabled === '1';
      delete button.dataset.wasDisabled;
      const span = button.querySelector('.btn-label');
      if (span && span.dataset.idle) {
        span.textContent = span.dataset.idle;
        delete span.dataset.idle;
      }
    }
  });
}

function syncActionButtons() {
  const busy = new Set(state.data?.busy || []);
  Object.keys(ACTION_LABELS).forEach((name) => {
    if (state.actions.has(name)) return;
    setActionButtons(name, busy.has(name), ACTION_LABELS[name]);
  });
}

async function withBusy(name, task) {
  if (state.actions.has(name)) return null;
  state.actions.add(name);
  setActionButtons(name, true, ACTION_LABELS[name]);
  try {
    return await task();
  } catch (error) {
    console.error(`Falha em ${name}:`, error);
    toast(`Erro inesperado: ${error}`, 'error');
    return null;
  } finally {
    state.actions.delete(name);
    setActionButtons(name, false);
    state.polling = false;
    poll();
  }
}

async function invoke(name, args = [], options = {}) {
  return withBusy(name, async () => {
    const result = await state.api[name](...args);
    report(result);
    if (typeof options.reload === 'function') await options.reload();
    return result;
  });
}

function updateRamResult(result) {
  if (!result) return;
  const before = result.available_before;
  const after = result.available_after;
  if (typeof before === 'number' && typeof after === 'number') {
    setText(
      'ram-last-result',
      `Última otimização: ${fmtBytes(before)} → ${fmtBytes(after)} disponíveis ` +
        `(${fmtBytes(result.working_set_bytes)} de working set reduzidos, ${result.optimized} processo(s)).`,
    );
  }
}

async function killProcess(target) {
  if (!target || !state.api) return;
  const first = window.confirm(
    `Encerrar o processo "${target.name}" (PID ${target.pid})?\n\nProgramas abertos podem perder dados não salvos.`,
  );
  if (!first) return;
  const second = window.confirm(
    `Confirmação final\n\nEncerrar "${target.name}" (PID ${target.pid}) agora?\n\nEsta ação não pode ser desfeita.`,
  );
  if (!second) return;
  await withBusy('kill_selected', async () => {
    const result = await state.api.terminate_process(target.pid);
    report(result);
    if (result?.ok) state.selected = null;
  });
}

async function toggleGameMode() {
  const gameMode = state.performance?.game_mode;
  if (!gameMode || gameMode.enabled === null || gameMode.enabled === undefined) return;
  if (settings.confirm_destructive && !window.confirm(CONFIRMS.toggle_game_mode())) return;
  await withBusy('toggle_game_mode', async () => {
    const result = await state.api.set_game_mode(!gameMode.enabled);
    report(result);
    await loadPerformance();
  });
}

async function runAction(name, button) {
  if (!state.api) return;
  switch (name) {
    case 'kill_selected':
      return killProcess(state.selected);
    case 'kill_details': {
      const modal = document.getElementById('proc-modal');
      if (modal) modal.hidden = true;
      return killProcess({ pid: Number(button?.dataset.pid), name: button?.dataset.name || 'processo' });
    }
    case 'open_location':
      return invoke('open_file_location', [button?.dataset.path || '']);
    case 'refresh_startup':
      return loadStartup();
    case 'toggle_game_mode':
      return toggleGameMode();
    case 'restore_game_mode':
      return invoke('restore_game_mode', [], { reload: loadPerformance });
    case 'set_priority':
      return invoke('set_process_priority', [Number(button?.dataset.pid), button?.dataset.priority || 'high'], { reload: loadPerformance });
    case 'test_ping':
      return loadNetwork();
    case 'vpn_connect':
    case 'vpn_disconnect':
      return invoke(name, [button?.dataset.name || ''], { reload: loadVpn });
    case 'open_vpn_client':
      return invoke(name, [button?.dataset.key || '']);
    case 'free_process_working_set': {
      const label = button?.dataset.name || 'processo';
      if (settings.confirm_destructive && !window.confirm(CONFIRMS.free_process_working_set(label))) return;
      return invoke(name, [Number(button?.dataset.pid)]);
    }
    case 'reanalyze': {
      const result = await invoke(name, []);
      if (result) state.lastScore = null;
      return result;
    }
    default:
      break;
  }
  const confirmMessage = CONFIRMS[name] ? CONFIRMS[name]() : null;
  if (confirmMessage && settings.confirm_destructive && !window.confirm(confirmMessage)) return;
  const result = await invoke(name, []);
  if (result && name === 'free_ram') updateRamResult(result);
  if (result && name === 'export_report' && result.path) setText('report-path', `Salvo em: ${result.path}`);
}

/* -------------------------------------------------------------- configurações */
function applySettings() {
  const palette = ACCENTS[settings.accent] || ACCENTS.vermelho;
  const root = document.documentElement.style;
  root.setProperty('--accent', palette.accent);
  root.setProperty('--accent-hover', palette.hover);
  root.setProperty('--accent-deep', palette.deep);
  root.setProperty('--accent-soft', palette.soft);
  root.setProperty('--accent-border', palette.border);
  root.setProperty('--accent-glow', palette.glow);
  root.setProperty('--accent-glow-weak', palette.glowWeak);
  document.body.classList.toggle('hide-ping', !settings.show_ping);
  document.body.classList.toggle('density-compact', settings.density === 'compacto');
  document.body.classList.toggle('glass-strong', settings.glass === 'forte');
  document.body.classList.toggle('glass-light', settings.glass !== 'forte');
  document.querySelectorAll('[data-setting="accent"]').forEach((element) => {
    element.classList.toggle('active', element.dataset.value === settings.accent);
  });
  const interval = document.getElementById('setting-interval');
  if (interval) interval.value = String(settings.refresh_interval);
  const density = document.getElementById('setting-density');
  if (density) density.value = settings.density;
  const glass = document.getElementById('setting-glass');
  if (glass) glass.value = settings.glass;
  const confirmToggle = document.getElementById('setting-confirm');
  if (confirmToggle) confirmToggle.checked = Boolean(settings.confirm_destructive);
  const pingToggle = document.getElementById('setting-ping');
  if (pingToggle) pingToggle.checked = Boolean(settings.show_ping);
  restartPolling();
  requestAnimationFrame(redrawCanvases);
}

async function persistSettings() {
  if (!state.api) return;
  try {
    const result = await state.api.update_settings({ ...settings });
    if (result?.ok === false) toast(result.message || 'Falha ao salvar as configurações.', 'error');
  } catch (error) {
    console.error('Falha ao salvar as configurações:', error);
    toast('Falha ao salvar as configurações.', 'error');
  }
}

function setupSettings() {
  document.addEventListener('click', (event) => {
    const swatch = event.target.closest('[data-setting="accent"]');
    if (!swatch) return;
    settings.accent = swatch.dataset.value;
    applySettings();
    persistSettings();
  });
  document.addEventListener('change', (event) => {
    const target = event.target;
    if (target.id === 'setting-interval') settings.refresh_interval = Number(target.value) || DEFAULT_INTERVAL;
    else if (target.id === 'setting-confirm') settings.confirm_destructive = Boolean(target.checked);
    else if (target.id === 'setting-ping') settings.show_ping = Boolean(target.checked);
    else if (target.id === 'setting-density') settings.density = target.value;
    else if (target.id === 'setting-glass') settings.glass = target.value;
    else return;
    applySettings();
    persistSettings();
  });
}

/* -------------------------------------------------------------- páginas */
async function loadStartup() {
  if (!state.api) return;
  setList('startup-table', skeletonRows(3, 5));
  try {
    const result = await state.api.startup_entries();
    if (result?.error) {
      setList('startup-table', `<tr><td colspan="3">${emptyBox(`Erro: ${result.error}`)}</td></tr>`);
      return;
    }
    const items = result?.items || [];
    setList(
      'startup-table',
      items.length
        ? items
            .map(
              (entry) => `<tr>
                <td class="name">${esc(entry.name)}</td>
                <td><span class="chip">${esc(entry.origin)}</span></td>
                <td class="path" title="${esc(entry.command)}">${esc(entry.command)}</td>
              </tr>`,
            )
            .join('')
        : `<tr><td colspan="3">${emptyBox('Nenhum programa na inicialização.')}</td></tr>`,
    );
  } catch (error) {
    setList('startup-table', `<tr><td colspan="3">${emptyBox(`Falha: ${error}`)}</td></tr>`);
  }
}

function renderDisplayStats(display) {
  if (!display) return;
  if (display.error) {
    setList('display-stats', emptyBox(display.error));
    setList('system-display', emptyBox(display.error));
    return;
  }
  const html = `
    <div class="stat"><span>Resolução</span><strong>${display.width} × ${display.height}</strong></div>
    <div class="stat"><span>Taxa de atualização</span><strong>${display.refresh_hz ? `${display.refresh_hz} Hz` : '–'}</strong></div>`;
  setList('display-stats', html);
  setList('system-display', html);
}

function renderGameMode(gameMode) {
  if (!gameMode) return;
  const enabled = gameMode.enabled;
  setText(
    'game-mode',
    enabled === null || enabled === undefined
      ? '–'
      : `${enabled ? 'Ligado' : 'Desligado'}${gameMode.explicit ? '' : ' (padrão)'}`,
  );
  const restore = document.querySelector('[data-action="restore_game_mode"]');
  if (restore) restore.disabled = !gameMode.has_backup;
  const toggle = document.querySelector('[data-action="toggle_game_mode"]');
  if (toggle) toggle.disabled = gameMode.error !== undefined || enabled === null || enabled === undefined;
}

function windowProcessRow(proc) {
  return `<tr>
    <td class="name">${esc(proc.name)}</td>
    <td class="pid">${proc.pid}</td>
    <td class="num">${fmtMb(proc.rss)}</td>
    <td>${proc.protected
      ? '<span class="mini-badge elevated">protegido</span>'
      : '<span class="mini-badge ok">disponível</span>'}</td>
    <td class="num">
      <button class="btn btn-ghost btn-xs" data-action="set_priority" data-pid="${proc.pid}" ${proc.protected ? 'disabled title="Processo protegido pela lista negra"' : ''}>
        <span class="btn-label">Alta</span>
      </button>
    </td>
  </tr>`;
}

async function loadPerformance() {
  if (!state.api) return;
  setList('window-processes', skeletonRows(5, 4));
  setList('display-stats', skeletonLines(2));
  try {
    const info = await state.api.performance_info();
    state.performance = info;
    renderDisplayStats(info.display);
    renderGameMode(info.game_mode);
    const processes = info.processes || [];
    setText('window-count', `${processes.length} processo${processes.length === 1 ? '' : 's'}`);
    setList(
      'window-processes',
      processes.length ? processes.map(windowProcessRow).join('') : `<tr><td colspan="5">${emptyBox('Nenhuma janela visível no momento.')}</td></tr>`,
    );
    if (info.power) {
      setText('power-plan', info.power.name || '–');
      setText('power-note', info.power.admin ? 'Plano atual do Windows.' : 'Algumas mudanças de plano podem exigir administrador.');
    }
  } catch (error) {
    setList('window-processes', `<tr><td colspan="5">${emptyBox(`Falha: ${error}`)}</td></tr>`);
    toast(`Não foi possível carregar o desempenho: ${error}`, 'error');
  }
}

function adapterRow(adapter) {
  return `<div class="disk">
    <div class="disk-head">
      <span class="disk-name">${esc(adapter.name)}</span>
      <span class="disk-pct">${adapter.speed_mbps ? `${adapter.speed_mbps} Mbps` : 'ativo'}</span>
    </div>
    <div class="disk-meta">
      <span>IPv4 ${esc(adapter.ipv4 || '–')}</span>
      <span>MAC ${esc(adapter.mac || '–')}</span>
    </div>
  </div>`;
}

function dnsRow(entry) {
  return `<div class="disk">
    <div class="disk-head">
      <span class="disk-name">${esc(entry.adapter || 'Adaptador')}</span>
      <span class="disk-pct">${esc(entry.servers)}</span>
    </div>
    <div class="disk-meta"><span>Servidores DNS IPv4</span><span>somente leitura</span></div>
  </div>`;
}

async function loadNetwork() {
  if (!state.api) return;
  setList('net-adapters', skeletonLines(3));
  setList('net-dns', skeletonLines(2));
  try {
    const info = await state.api.network_info();
    const adapters = info.adapters || [];
    setText('net-count', `${adapters.length} ativo(s)`);
    setList('net-adapters', adapters.length ? adapters.map(adapterRow).join('') : emptyBox(info.adapters_error || 'Nenhum adaptador ativo.'));
    const dns = info.dns || [];
    setList('net-dns', dns.length ? dns.map(dnsRow).join('') : emptyBox(info.dns_error || 'DNS não informado.'));
    setText('net-ping', info.ping?.ok ? String(Math.round(info.ping.ms)) : '–');
    setText('net-ping-detail', info.ping?.ok ? 'Conexão respondendo normalmente' : info.ping?.error || 'Sem conexão');
  } catch (error) {
    setList('net-adapters', emptyBox(`Falha: ${error}`));
    setList('net-dns', emptyBox(`Falha: ${error}`));
  }
}

function appRow(app) {
  return `<tr>
    <td class="name">${esc(app.name)}</td>
    <td>${esc(app.version || '–')}</td>
    <td class="path">${esc(app.publisher || '–')}</td>
    <td class="num">${app.size_bytes ? fmtBytes(app.size_bytes) : '–'}</td>
  </tr>`;
}

function renderAppsTable() {
  const filter = state.appsFilter.trim().toLowerCase();
  const items = filter
    ? state.apps.filter((app) => `${app.name} ${app.version} ${app.publisher}`.toLowerCase().includes(filter))
    : state.apps;
  setText('apps-count', `${items.length} programa${items.length === 1 ? '' : 's'}`);
  setList(
    'apps-table',
    items.length ? items.map(appRow).join('') : `<tr><td colspan="4">${emptyBox('Nenhum programa corresponde ao filtro.')}</td></tr>`,
  );
}

async function loadApps() {
  if (!state.api) return;
  setList('apps-table', skeletonRows(4, 7));
  try {
    const result = await state.api.installed_apps();
    if (result?.error) {
      setList('apps-table', `<tr><td colspan="4">${emptyBox(`Erro: ${result.error}`)}</td></tr>`);
      return;
    }
    state.apps = result?.items || [];
    renderAppsTable();
  } catch (error) {
    setList('apps-table', `<tr><td colspan="4">${emptyBox(`Falha: ${error}`)}</td></tr>`);
  }
}

async function loadSystem() {
  if (!state.api) return;
  setList('system-info-grid', skeletonLines(8));
  try {
    const result = await state.api.system_overview();
    const system = result?.system || {};
    renderDisplayStats(result?.display);
    if (system.error) {
      setList('system-info-grid', emptyBox(system.error));
      return;
    }
    const rows = [
      ['Fabricante', system.manufacturer],
      ['Modelo', system.model],
      ['Processador', system.cpu],
      ['Núcleos / Threads', system.cpu_cores ? `${system.cpu_cores} / ${system.cpu_threads}` : null],
      ['Placa-mãe', system.board],
      ['BIOS', [system.bios_vendor, system.bios_version, system.bios_date].filter(Boolean).join(' · ')],
      ['Windows', system.windows],
      ['Versão / Build', [system.windows_version, system.build].filter(Boolean).join(' · ')],
      ['Tempo ligado', system.uptime_seconds !== null ? fmtDuration(system.uptime_seconds) : null],
      ['Privilégios', system.admin ? 'Administrador' : 'Usuário padrão'],
    ];
    setList(
      'system-info-grid',
      rows
        .map(
          ([label, value]) => `<div class="info"><span>${esc(label)}</span><strong>${esc(value || '–')}</strong></div>`,
        )
        .join(''),
    );
  } catch (error) {
    setList('system-info-grid', emptyBox(`Falha ao consultar o sistema: ${error}`));
  }
}

async function loadDebloat() {
  if (!state.api) return;
  setList('appx-table', skeletonRows(3, 7));
  try {
    const result = await state.api.optional_apps();
    if (result?.error) {
      setList('appx-table', `<tr><td colspan="3">${emptyBox(`Erro: ${result.error}`)}</td></tr>`);
      return;
    }
    const items = result?.items || [];
    setText('appx-count', `${items.length} pacote${items.length === 1 ? '' : 's'}`);
    setList(
      'appx-table',
      items.length
        ? items
            .map(
              (item) => `<tr>
                <td class="name">${esc(item.name)}</td>
                <td>${esc(item.version || '–')}</td>
                <td class="path">${esc(item.publisher || '–')}</td>
              </tr>`,
            )
            .join('')
        : `<tr><td colspan="3">${emptyBox('Nenhum pacote opcional encontrado.')}</td></tr>`,
    );
  } catch (error) {
    setList('appx-table', `<tr><td colspan="3">${emptyBox(`Falha: ${error}`)}</td></tr>`);
  }
}

async function loadUpdates() {
  if (!state.api) return;
  setList('updates-list', skeletonLines(3));
  setList('reboot-list', skeletonLines(2));
  try {
    const result = await state.api.updates_info();
    const updates = result?.updates || [];
    setList(
      'updates-list',
      updates.length
        ? updates
            .map(
              (update) => `<div class="disk">
                <div class="disk-head">
                  <span class="disk-name">${esc(update.id)}</span>
                  <span class="chip">${esc(update.installed || '–')}</span>
                </div>
                <div class="disk-meta"><span>${esc(update.description || 'Atualização')}</span></div>
              </div>`,
            )
            .join('')
        : emptyBox(result?.updates_error || 'Nenhuma atualização recente encontrada.'),
    );
    const pending = result?.pending_reboot || [];
    setList(
      'reboot-list',
      pending.length
        ? pending
            .map(
              (reason) => `<div class="disk">
                <div class="disk-head">
                  <span class="disk-name">${esc(reason)}</span>
                  <span class="vpn-status off">pendente</span>
                </div>
              </div>`,
            )
            .join('')
        : `<div class="disk"><div class="disk-head"><span class="disk-name">Sem reinício pendente</span><span class="vpn-status on">ok</span></div></div>`,
    );
  } catch (error) {
    setList('updates-list', emptyBox(`Falha: ${error}`));
    setList('reboot-list', emptyBox(`Falha: ${error}`));
  }
}

function threatRow(threat) {
  const severe = (threat.severity_id || 0) >= 4;
  return `<li class="threat">
    <span class="threat-icon ${severe ? 'danger' : ''}"><svg viewBox="0 0 24 24"><use href="#glyph-alert"/></svg></span>
    <div class="threat-body">
      <strong>${esc(threat.name)}</strong>
      <span><span class="sev ${severe ? 'alta' : ''}">${esc(threat.severity)}</span> · ${esc(threat.time || '–')} · ${esc(threat.action || '')}</span>
    </div>
  </li>`;
}

function suspiciousRow(item) {
  return `<li class="threat">
    <span class="threat-icon"><svg viewBox="0 0 24 24"><use href="#glyph-search"/></svg></span>
    <div class="threat-body">
      <strong>${esc(item.name)}${item.pid ? ` (PID ${item.pid})` : ''}</strong>
      <span>${esc(item.kind)} · ${esc(item.detail)}${item.path ? ` · ${esc(shortPath(item.path))}` : ''}</span>
    </div>
  </li>`;
}

function renderDefender(defender) {
  if (!defender || defender.available === false) {
    setText('defender-state', 'indisponível');
    setText('defender-realtime', '–');
    setText('defender-signature', '–');
    setText('defender-quickscan', '–');
    return;
  }
  setText('defender-state', defender.enabled ? 'ativo' : 'inativo');
  setText('defender-realtime', defender.realtime ? 'Ativo' : 'Inativo');
  setText(
    'defender-signature',
    defender.signature_version
      ? `${defender.signature_version} (${defender.signature_age_days ?? '?'} dia(s))`
      : '–',
  );
  setText('defender-quickscan', defender.last_quick_scan || 'nunca');
}

function renderMalwarebytes(mb, error) {
  if (!mb) {
    setText('mb-state', 'indisponível');
    setText('mb-detail', error || 'Não foi possível detectar o Malwarebytes.');
    return;
  }
  setText('mb-state', mb.installed ? (mb.running ? 'rodando' : 'instalado') : 'não instalado');
  setText(
    'mb-detail',
    mb.installed
      ? `Versão ${mb.version || '–'}${mb.exe ? ` · ${mb.exe}` : ''}`
      : 'Não detectado nesta máquina - a página funciona sem ele.',
  );
  const button = document.querySelector('[data-action="open_malwarebytes"]');
  if (button) button.disabled = !mb.installed;
}

async function loadSecurity() {
  if (!state.api) return;
  setList('threat-list', skeletonLines(3));
  setList('suspicious-list', skeletonLines(3));
  try {
    const info = await state.api.security_info();
    state.security = info;
    renderDefender(info.defender);
    renderMalwarebytes(info.malwarebytes, info.malwarebytes_error);
    const threats = info.threats || [];
    setList(
      'threat-list',
      threats.length
        ? threats.map(threatRow).join('')
        : emptyItem(info.threats_error || 'Nenhuma ameaça recente detectada.'),
    );
    const suspicious = info.suspicious || {};
    const items = [...(suspicious.processes || []), ...(suspicious.startup || [])];
    setList(
      'suspicious-list',
      items.length
        ? items.map(suspiciousRow).join('')
        : emptyItem(suspicious.error || 'Nada suspeito encontrado.'),
    );
  } catch (error) {
    setList('threat-list', emptyItem(`Falha: ${error}`));
    setList('suspicious-list', emptyItem(`Falha: ${error}`));
  }
}

function vpnProfileRow(profile) {
  const connected = Boolean(profile.connected);
  return `<div class="disk">
    <div class="disk-head">
      <span class="disk-name">${esc(profile.name)} <em>${esc(profile.server || 'servidor não informado')}</em></span>
      <span class="vpn-status ${connected ? 'on' : 'off'}">${connected ? 'conectado' : 'desconectado'}</span>
    </div>
    <div class="disk-meta">
      <span>${esc(profile.origin)}${connected && profile.ip ? ` · IP ${esc(profile.ip)}` : ''}</span>
      <span class="vpn-buttons">
        ${connected
          ? `<button class="btn btn-ghost btn-sm" data-action="vpn_disconnect" data-name="${esc(profile.name)}"><span class="btn-label">Desconectar</span></button>`
          : `<button class="btn btn-primary btn-sm" data-action="vpn_connect" data-name="${esc(profile.name)}"><span class="btn-label">Conectar</span></button>`}
      </span>
    </div>
  </div>`;
}

function vpnClientRow(client) {
  return `<div class="disk">
    <div class="disk-head">
      <span class="disk-name">${esc(client.name)}</span>
      <span class="vpn-status ${client.installed ? 'on' : 'off'}">${client.installed ? (client.running ? 'em execução' : 'instalado') : 'não instalado'}</span>
    </div>
    <div class="disk-meta">
      <span title="${esc(client.exe || '')}">${client.installed ? esc(shortPath(client.exe || '')) : 'Não detectado nesta máquina'}</span>
      ${client.installed
        ? `<button class="btn btn-ghost btn-sm" data-action="open_vpn_client" data-key="${esc(client.key)}"><span class="btn-label">Abrir</span></button>`
        : ''}
    </div>
  </div>`;
}

async function loadVpn() {
  if (!state.api) return;
  setList('vpn-profiles', skeletonLines(3));
  setList('vpn-clients', skeletonLines(3));
  try {
    const info = await state.api.vpn_info();
    const profiles = info.profiles || [];
    setList(
      'vpn-profiles',
      profiles.length
        ? profiles.map(vpnProfileRow).join('')
        : emptyBox(
            'Nenhum perfil VPN configurado no Windows. Use "Criar conexão VPN no Windows" ou as configurações de VPN para adicionar.',
          ),
    );
    setText(
      'vpn-profiles-note',
      profiles.length
        ? `${profiles.length} perfil(is) encontrado(s). O login usa as credenciais do Windows.`
        : info.profiles_error || 'Nenhum perfil VPN configurado.',
    );
    const clients = info.clients || [];
    setList(
      'vpn-clients',
      clients.length ? clients.map(vpnClientRow).join('') : emptyBox(info.clients_error || 'Nenhum cliente VPN detectado.'),
    );
  } catch (error) {
    setList('vpn-profiles', emptyBox(`Falha: ${error}`));
    setList('vpn-clients', emptyBox(`Falha: ${error}`));
  }
}

function renderProcessDetails(details) {
  const rows = [
    ['Caminho do executável', details.exe || '–'],
    ['Linha de comando', details.command || '–'],
    ['Usuário', details.username || '–'],
    ['Threads', details.threads ?? '–'],
    ['Tempo de execução', details.uptime_seconds !== null ? fmtDuration(details.uptime_seconds) : '–'],
    ['RAM', details.rss !== null ? `${fmtMb(details.rss)} (${fmtPercent(details.memory_percent)})` : '–'],
    ['CPU (amostra)', `${(Number(details.cpu_percent) || 0).toFixed(1).replace('.', ',')}%`],
    ['Status', details.status || '–'],
    ['Elevado', details.elevated === true ? 'sim' : details.elevated === false ? 'não' : 'indeterminado'],
    ['Proteção', details.protected ? `protegido (${details.protected_reason})` : 'pode encerrar'],
  ];
  return `
    <div class="details-grid">
      ${rows
        .map(
          ([label, value]) => `<div class="info"><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`,
        )
        .join('')}
    </div>
    <div class="details-signature" data-list="file-signature">${details.exe ? skeletonLines(2) : ''}</div>
    <div class="card-actions">
      ${details.exe
        ? `<button class="btn btn-ghost" data-action="open_location" data-path="${esc(details.exe)}"><span class="btn-label">Abrir local do arquivo</span></button>`
        : ''}
      <button class="btn btn-danger" data-action="kill_details" data-pid="${details.pid}" data-name="${esc(details.name)}" ${details.protected ? 'disabled title="Processo protegido pela lista negra"' : ''}>
        <span class="btn-label">Encerrar processo</span>
      </button>
    </div>`;
}

function renderSignature(signature) {
  if (!signature || signature.error) return '<p class="muted">Assinatura indisponível.</p>';
  const signed = signature.signature === 'Valid';
  return `<div class="signature-line ${signed ? 'ok' : 'warn'}">
    <strong>${esc(signature.company || signature.description || 'Editor desconhecido')}</strong>
    <span>Assinatura: ${esc(signature.signature)}${signature.version ? ` · versão ${esc(signature.version)}` : ''}</span>
    ${signature.signer ? `<span class="signer" title="${esc(signature.signer)}">${esc(shortPath(signature.signer))}</span>` : ''}
  </div>`;
}

async function openProcessDetails(pid) {
  const modal = document.getElementById('proc-modal');
  if (!modal || !state.api) return;
  modal.hidden = false;
  setText('proc-modal-title', 'Detalhes do processo');
  setList('proc-details', `<div class="details-skeleton">${skeletonLines(4)}</div>`);
  try {
    const details = await state.api.process_details(Number(pid));
    if (modal.hidden) return;
    if (!details || details.error) {
      setList('proc-details', emptyBox(`Não foi possível ler os detalhes: ${details?.error || 'processo encerrado'}`));
      return;
    }
    setText('proc-modal-title', `${details.name} · PID ${details.pid}`);
    setList('proc-details', renderProcessDetails(details));
    if (details.exe) {
      try {
        const signature = await state.api.file_signature(details.exe);
        if (!modal.hidden) setList('file-signature', renderSignature(signature));
      } catch (error) {
        if (!modal.hidden) setList('file-signature', '<p class="muted">Assinatura indisponível.</p>');
      }
    }
  } catch (error) {
    setList('proc-details', emptyBox(`Falha ao ler os detalhes: ${error}`));
  }
}

/* -------------------------------------------------------------- navegação */
function navigate(page) {
  const button = document.querySelector(`.nav-item[data-page="${page}"]`);
  if (button) button.click();
}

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
      requestAnimationFrame(redrawCanvases);
      const loader = PAGE_LOADERS[page];
      if (loader) loader();
      refreshNow();
    });
  });
}

function setupActions() {
  document.addEventListener('click', (event) => {
    const goto = event.target.closest('[data-goto]');
    if (goto) {
      navigate(goto.dataset.goto);
      return;
    }
    const windowsPage = event.target.closest('[data-windows-page]');
    if (windowsPage) {
      withBusy('windows_page', async () => {
        const result = await state.api.open_windows_page(windowsPage.dataset.windowsPage);
        report(result);
      });
      return;
    }
    const button = event.target.closest('[data-action]');
    if (button) runAction(button.dataset.action, button);
  });
}

function setupProcesses() {
  document.addEventListener('click', (event) => {
    const header = event.target.closest('th[data-sort]');
    if (header) {
      const key = header.dataset.sort;
      if (state.sort.key === key) state.sort.dir *= -1;
      else state.sort = { key, dir: key === 'name' ? 1 : -1 };
      renderProcesses();
      return;
    }
    const close = event.target.closest('[data-close-modal]');
    if (close) {
      const modal = document.getElementById(close.dataset.closeModal);
      if (modal) modal.hidden = true;
      return;
    }
    const backdrop = event.target.closest('.modal-backdrop');
    if (backdrop && event.target === backdrop) {
      backdrop.hidden = true;
      return;
    }
    const row = event.target.closest('#page-processos tbody tr.proc-row');
    if (!row) return;
    const pid = Number(row.dataset.pid);
    if (state.selected && state.selected.pid === pid) {
      state.selected = null;
      renderProcesses();
      return;
    }
    state.selected = { pid, name: row.dataset.name };
    renderProcesses();
    openProcessDetails(pid);
  });

  const filter = document.getElementById('proc-filter');
  if (filter) {
    filter.addEventListener('input', () => {
      state.procFilter = filter.value;
      renderProcesses();
    });
  }
  const group = document.getElementById('proc-group');
  if (group) {
    group.addEventListener('change', () => {
      state.procGroup = group.checked;
      renderProcesses();
    });
  }
  const appsFilter = document.getElementById('apps-filter');
  if (appsFilter) {
    appsFilter.addEventListener('input', () => {
      state.appsFilter = appsFilter.value;
      renderAppsTable();
    });
  }
}

function setupResize() {
  let timeout = null;
  window.addEventListener('resize', () => {
    clearTimeout(timeout);
    timeout = setTimeout(redrawCanvases, 120);
  });
}

/* -------------------------------------------------------------- inicialização */
function start() {
  if (state.timer) return;
  setStatus('online', 'Conectado');
  poll();
  state.timer = setInterval(poll, Math.max(1, Number(settings.refresh_interval) || DEFAULT_INTERVAL) * 1000);
}

async function boot() {
  if (state.api) return true;
  if (state.booting) return false;
  const api = window.pywebview && window.pywebview.api;
  if (!api || typeof api.dashboard !== 'function') return false;
  state.booting = true;
  try {
    state.api = api;
    try {
      const saved = await api.get_settings();
      if (saved && typeof saved === 'object') Object.assign(settings, saved);
    } catch (error) {
      console.warn('Não foi possível ler as configurações salvas:', error);
    }
    applySettings();
    start();
    return true;
  } finally {
    state.booting = false;
  }
}

document.addEventListener('pywebviewready', () => boot());

document.addEventListener('DOMContentLoaded', () => {
  enhanceIcons();
  setupNav();
  setupActions();
  setupProcesses();
  setupSettings();
  setupResize();
  renderAll();
  boot().then((ready) => {
    if (ready) return;
    // A injeção da API pode chegar depois do DOM: tenta de novo por alguns segundos.
    const retry = setInterval(() => {
      boot().then((ok) => {
        if (ok) clearInterval(retry);
      });
    }, 250);
    setTimeout(() => {
      clearInterval(retry);
      if (!state.api) setStatus('error', 'Interface sem conexão com o backend');
    }, 15000);
  });
});

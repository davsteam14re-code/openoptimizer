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
  rosa: {
    accent: '#ec4899', hover: '#f472b6', deep: '#be185d',
    soft: 'rgba(236, 72, 153, 0.14)', border: 'rgba(244, 114, 182, 0.30)',
    glow: 'rgba(236, 72, 153, 0.30)', glowWeak: 'rgba(236, 72, 153, 0.12)',
  },
  laranja: {
    accent: '#f97316', hover: '#fb923c', deep: '#c2410c',
    soft: 'rgba(249, 115, 22, 0.14)', border: 'rgba(251, 146, 60, 0.30)',
    glow: 'rgba(249, 115, 22, 0.30)', glowWeak: 'rgba(249, 115, 22, 0.12)',
  },
  amarelo: {
    accent: '#d97706', hover: '#f59e0b', deep: '#a16207',
    soft: 'rgba(217, 119, 6, 0.14)', border: 'rgba(245, 158, 11, 0.30)',
    glow: 'rgba(217, 119, 6, 0.30)', glowWeak: 'rgba(217, 119, 6, 0.12)',
  },
  ciano: {
    accent: '#0891b2', hover: '#22d3ee', deep: '#0e7490',
    soft: 'rgba(8, 145, 178, 0.14)', border: 'rgba(34, 211, 238, 0.30)',
    glow: 'rgba(8, 145, 178, 0.30)', glowWeak: 'rgba(8, 145, 178, 0.12)',
  },
  teal: {
    accent: '#0d9488', hover: '#2dd4bf', deep: '#0f766e',
    soft: 'rgba(13, 148, 136, 0.14)', border: 'rgba(45, 212, 191, 0.30)',
    glow: 'rgba(13, 148, 136, 0.30)', glowWeak: 'rgba(13, 148, 136, 0.12)',
  },
};

const settings = {
  accent: 'vermelho',
  refresh_interval: 2,
  confirm_destructive: true,
  show_ping: true,
  density: 'confortavel',
  glass: 'leve',
  visual_quality: 'auto',
  text_scale: 'normal',
  text_color: '',
  virustotal_api_key: '',
  virustotal_configured: false,
  mullvad_connect_on_start: false,
  performance_mode: false,
  mascot_show: true,
  mascot_explain: true,
  game_fps: false,
  ollama_url: '',
  ollama_model: '',
  mascot_x: -1,
  mascot_y: -1,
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
  games: [],
  gamesFilter: '',
  hashes: new Map(),
  vtResults: new Map(),
  benchmark: null,
  stress: { timer: null, history: [], running: false, lastTempAt: 0 },
  chat: [],
  chatBusy: false,
  guide: null,
  tour: null,
  overlayFpsTimer: null,
  overlayFpsRunning: false,
  ctSteps: null,
  ctDone: null,
  movieServices: [],
  movieService: 'netflix',
  movieHistory: [],
  gamePlatform: 'hydra',
  steamGames: [],
  steamFound: null,
  estimateTarget: null,
  gameCaptureTimer: null,
  gpu: { running: false, mode: null, raf: 0, startTime: 0, lastSecond: 0, fpsHistory: [], frameTimes: [], program: null, gl: null, uniforms: {}, renderer: '' },
  gaming: { timer: null, active: false },
};

const PAGE_META = {
  dashboard: ['Dashboard', 'Visão geral, pontuação e ações rápidas'],
  limpeza: ['Limpeza', 'Lixeira, temporários, miniaturas e cache DNS'],
  memoria: ['Memória', 'RAM, swap/pagefile e otimização por processo'],
  processos: ['Processos', 'Lista completa com detalhes e encerramento seguro'],
  desempenho: ['Desempenho', 'Game Mode, energia, vídeo e prioridade'],
  boost: ['Boost', 'Modo desempenho, latência e ajustes reversíveis'],
  rede: ['Rede', 'Adaptadores, DNS e latência'],
  disco: ['Disco', 'Unidades conectadas a esta máquina'],
  apps: ['Apps', 'Programas instalados (somente leitura)'],
  sistema: ['Sistema', 'Fabricante, CPU, BIOS e versão do Windows'],
  debloat: ['Debloat', 'Apps opcionais do Windows (somente leitura)'],
  atualizacoes: ['Atualizações', 'Pacotes recentes e reinício pendente'],
  inicializacao: ['Inicialização', 'Entradas Run de HKCU e HKLM (somente leitura)'],
  seguranca: ['Segurança', 'Defender, Malwarebytes, ameaças e suspeitos'],
  vpn: ['VPN', 'Conexões VPN do Windows e controle do Mullvad'],
  assistente: ['Assistente', 'Laren: perguntas sobre o app e o seu PC'],
  ctdebloat: ['CT Debloat', 'CTT WinUtil: debloat máximo com aviso de risco'],
  jogos: ['Jogos', 'Biblioteca do Hydra Launcher (somente leitura) e Turbo'],
  filmes: ['Filmes', 'Busca em apps de filmes e séries pelo Laren'],
  melhoria: ['Melhoria', 'Análise do hardware e recomendações de upgrade'],
  benchmark: ['Benchmark', 'Informações, benchmark e stress de CPU/GPU'],
  personalizacao: ['Personalização', 'Cor de destaque, densidade e vidro'],
  configuracoes: ['Configurações', 'Comportamento, energia e diagnóstico'],
  sobre: ['Sobre', 'Informações, segurança e versão'],
};

const PAGE_LOADERS = {
  dashboard: loadAutoPlan,
  limpeza: loadBrowserCache,
  desempenho: loadPerformance,
  boost: loadBoost,
  rede: () => { loadNetwork(); loadNetworkHistory(); },
  disco: loadStorageHealth,
  apps: loadApps,
  sistema: loadSystem,
  debloat: () => { loadDebloat(); loadPrivacy(); },
  atualizacoes: loadUpdates,
  inicializacao: loadStartup,
  seguranca: loadSecurity,
  vpn: loadVpn,
  assistente: loadAssistente,
  filmes: loadFilmes,
  ctdebloat: loadCtDebloat,
  configuracoes: () => {
    loadOllamaModels();
    loadUpdateCache();
  },
  jogos: () => { loadJogos(); loadGaming(); loadGameProfiles(); },
  melhoria: loadMelhoria,
  benchmark: loadBenchmark,
};

const ACTION_LABELS = {
  empty_trash: 'Esvaziando…',
  free_ram: 'Liberando…',
  purge_standby: 'Limpando standby…',
  clear_file_cache: 'Limpando cache…',
  apply_ram_profile: 'Aplicando perfil…',
  restore_item: 'Restaurando…',
  auto_plan: 'Analisando…',
  browser_cache_scan: 'Analisando…',
  clean_browser_cache: 'Limpando…',
  network_test: 'Testando…',
  storage_scan: 'Analisando…',
  save_game_profile: 'Salvando…',
  apply_game_profile: 'Aplicando…',
  privacy_apply: 'Aplicando…',
  privacy_restore: 'Restaurando…',
  clean_temp: 'Limpando…',
  flush_dns: 'Limpando DNS…',
  clean_thumbnails: 'Limpando…',
  open_task_manager: 'Abrindo…',
  export_report: 'Exportando…',
  set_high_performance: 'Aplicando…',
  defender_scan: 'Verificando…',
  defender_full_scan: 'Verificando…',
  defender_update: 'Atualizando…',
  malwarebytes_scan: 'Abrindo…',
  heuristic_scan: 'Analisando…',
  quarantine_startup: 'Movendo…',
  restore_startup: 'Restaurando…',
  open_malwarebytes: 'Abrindo…',
  open_vpn_settings: 'Abrindo…',
  create_vpn: 'Abrindo…',
  reanalyze: 'Reanalisando…',
  vpn_connect: 'Conectando…',
  vpn_disconnect: 'Desconectando…',
  open_vpn_client: 'Abrindo…',
  vpn_mullvad_connect: 'Conectando…',
  vpn_mullvad_disconnect: 'Desconectando…',
  vpn_mullvad_location: 'Aplicando…',
  vpn_warp_connect: 'Conectando…',
  vpn_warp_disconnect: 'Desconectando…',
  assistant_ask: 'Pensando…',
  assistant_tour: 'Iniciando…',
  assistant_clear: 'Limpando…',
  ollama_refresh: 'Buscando…',
  mascot_more: 'Abrindo…',
  mascot_reset_position: 'Redefinindo…',
  ct_open_site: 'Abrindo…',
  ct_copy_command: 'Copiando…',
  ct_restore_point: 'Criando…',
  movie_search: 'Buscando…',
  integrity_check: 'Consultando…',
  integrity_open: 'Abrindo…',
  integrity_copy: 'Copiando…',
  steam_play: 'Abrindo…',
  steam_open_client: 'Abrindo…',
  game_fps_start: 'Iniciando…',
  game_fps_stop: 'Parando…',
  game_bar: 'Ativando…',
  estimate_close: 'Fechando…',
  update_check: 'Verificando…',
  update_download: 'Baixando…',
  update_install: 'Instalando…',
  update_open_release: 'Abrindo…',
  open_download_folder: 'Abrindo…',
  boost_measure: 'Medindo…',
  boost_latency: 'Medindo…',
  boost_apply: 'Aplicando…',
  boost_restore: 'Restaurando…',
  toggle_game_mode: 'Aplicando…',
  restore_game_mode: 'Restaurando…',
  set_priority: 'Aplicando…',
  refresh_startup: 'Atualizando…',
  kill_selected: 'Encerrando…',
  free_process_working_set: 'Liberando…',
  open_location: 'Abrindo…',
  hydra_play: 'Iniciando…',
  hydra_turbo: 'Aplicando…',
  hydra_turbo_restore: 'Restaurando…',
  hydra_open: 'Abrindo…',
  hydra_choose_db: 'Abrindo…',
  hydra_refresh: 'Atualizando…',
  run_benchmark: 'Medindo…',
  stress_start: 'Iniciando…',
  stress_stop: 'Parando…',
  gpu_benchmark: 'Medindo…',
  gpu_stress: 'Estressando…',
  vt_check: 'Consultando…',
  vt_upload: 'Enviando…',
  vt_upload_page: 'Abrindo…',
  save_vt_key: 'Salvando…',
  clear_vt_key: 'Removendo…',
  open_store: 'Abrindo…',
  open_all_stores: 'Abrindo…',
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
  purge_standby: () =>
    'Esvaziar a lista standby de memória?\n\nLibera as páginas em espera do Windows. Pode exigir administrador.\n\nDica: use quando o PC estiver pesado; o Windows usa essa memória como cache de propósito.',
  clear_file_cache: () =>
    'Limpar o cache de arquivos do sistema?\n\nPode exigir administrador e deixar os apps um pouco mais lentos por alguns instantes até recarregarem o cache.',
  apply_ram_profile: (profile) =>
    profile === 'economia'
      ? 'Aplicar o perfil Economia de memória?\n\nReduz working sets, esvazia a lista standby e limpa o cache de arquivos (admin). Apps podem demorar um pouco mais para reabrir.'
      : `Aplicar o perfil de RAM "${profile}"?`,
  restore_item: () =>
    'Restaurar este item ao estado anterior?\n\nA ação desfaz uma alteração feita pelo Open e remove o backup correspondente.',
  clean_browser_cache: (selected) =>
    `Limpar o cache de ${selected.join(', ')}?\n\nSó pastas de cache conhecidas são tocadas; perfis, senhas e favoritos ficam intactos. Sites podem abrir um pouco mais devagar na próxima visita.`,
  privacy_apply: (id) =>
    `Aplicar o ajuste de privacidade "${id}"?\n\nOs valores atuais são salvos em backup e dá para restaurar depois.`,
  privacy_restore: (id) =>
    `Restaurar os valores anteriores de "${id}"?`,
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
  defender_full_scan: () =>
    'Iniciar a verificação COMPLETA do Defender?\n\nPode demorar horas e consumir muita CPU. Você pode continuar usando a interface. Pode exigir administrador.',
  quarantine_startup: (name) =>
    `Desativar a entrada de inicialização "${name}"?\n\nEla será movida para uma chave de backup reversível (nada é apagado) e poderá ser restaurada depois.`,
  toggle_game_mode: () =>
    'Alternar o Game Mode do Windows?\n\nO valor anterior é salvo e pode ser restaurado depois.',
  free_process_working_set: (name) =>
    `Liberar a RAM do processo "${name}"?\n\nSomente o working set dele será reduzido; o processo continua rodando.`,
  hydra_turbo: () =>
    'Aplicar o Turbo agora?\n\nEnergia → Alto desempenho, Game Mode ligado e liberação de RAM. O plano anterior e o Game Mode são guardados para restaurar. Não garante FPS.',
  open_all_stores: (term) =>
    `Abrir a busca de "${term}" em 7 lojas de uma vez?\n\nSerão abertas várias abas no navegador.`,
  stress_start: (seconds) =>
    `Iniciar o stress de CPU por ${seconds} s?\n\nO computador vai esquentar e pode ficar lento durante o teste. Há sempre um botão Parar e ele termina sozinho.`,
  gpu_stress: () =>
    'Iniciar o stress de GPU?\n\nO teste usa a GPU real até você parar (máx. 5 minutos). O computador pode esquentar.',
  vt_upload: (name) =>
    `Enviar "${name}" ao VirusTotal?\n\nATENÇÃO: o arquivo enviado passa a ser compartilhado com os parceiros do VirusTotal. Nunca envie arquivos com dados pessoais.`,
  boost_apply: () =>
    'Aplicar o Boost do sistema agora?\n\nEfeitos visuais do Windows ajustados para desempenho (com backup), plano Alto desempenho e Game Mode ligado. Tudo pode ser desfeito em "Restaurar padrão".',
  boost_restore: () =>
    'Restaurar os valores anteriores do sistema?\n\nUsa os backups salvos de efeitos visuais, energia e Game Mode.',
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

function mixHex(hex, target, amount) {
  const value = String(hex || '').replace('#', '');
  const full = value.length === 3 ? value.split('').map((c) => c + c).join('') : value;
  const num = parseInt(full, 16);
  const tone = parseInt(String(target || 'ffffff'), 16);
  if (Number.isNaN(num) || full.length !== 6) return '#e11d48';
  const channels = [16, 8, 0].map((shift) => {
    const base = (num >> shift) & 255;
    const other = (tone >> shift) & 255;
    return Math.round(base + (other - base) * amount);
  });
  return `#${channels.map((channel) => channel.toString(16).padStart(2, '0')).join('')}`;
}

function paletteFromHex(hex) {
  const accent = /^#[0-9a-f]{6}$/i.test(String(hex || '')) ? hex : '#e11d48';
  return {
    accent,
    hover: mixHex(accent, 'ffffff', 0.3),
    deep: mixHex(accent, '000000', 0.32),
    soft: hexToRgba(accent, 0.14),
    border: hexToRgba(accent, 0.32),
    glow: hexToRgba(accent, 0.30),
    glowWeak: hexToRgba(accent, 0.12),
  };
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
  // janela escondida (minimizada/outra aba): não gasta CPU medindo o PC
  if (document.hidden) return;
  state.polling = true;
  try {
    const limit = state.page === 'processos' ? 50 : state.page === 'memoria' ? 10 : 5;
    const [data, log] = await Promise.all([state.api.dashboard(limit), state.api.log()]);
    state.data = data;
    if (data?.version) {
      setText('app-version-side', `v${data.version} · Windows`);
      setText('app-version-chip', `v${data.version}`);
    }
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
  const leaks = Array.isArray(ram.possible_leaks) ? ram.possible_leaks : [];
  const leakText = leaks.length
    ? `<div class="alert-box">
    <svg class="alert-svg" viewBox="0 0 24 24"><use href="#glyph-alert"/></svg>
    <div><strong>Possível vazamento de memória:</strong> ${leaks
      .map((leak) => `${esc(leak.name)} (+${fmtBytes(leak.growth)} em ~1 min${leak.steady ? ', crescendo direto' : ''})`)
      .join(', ')}. É um aviso heurístico: considere reiniciar o app, nada é encerrado.</div>
  </div>`
    : '';
  if (ram.error || percent < 85) {
    setList('ram-alert', leakText);
    return;
  }
  const processes = state.data?.processes?.items || [];
  const top = processes.slice(0, 3).map((proc) => `${esc(proc.name)} (${fmtMb(proc.rss)})`).join(', ');
  setList('ram-alert', `<div class="alert-box">
    <svg class="alert-svg" viewBox="0 0 24 24"><use href="#glyph-alert"/></svg>
    <div><strong>RAM em ${percent.toFixed(0)}%.</strong> Os maiores consumidores agora: ${top || '–'}.
    Feche programas que não estiver usando ou libere a RAM abaixo.</div>
  </div>${leakText}`);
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
    const extra =
      typeof result.working_set_bytes === 'number'
        ? ` (${fmtBytes(result.working_set_bytes)} de working set reduzidos, ${result.optimized} processo(s))`
        : '';
    setText(
      'ram-last-result',
      `Última otimização: ${fmtBytes(before)} → ${fmtBytes(after)} disponíveis${extra}.`,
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
    case 'create_vpn':
      return invoke('open_new_vpn_connection');
    case 'vpn_mullvad_connect':
      setTimeout(() => loadVpn(), 5000); // a conexão completa em segundo plano
      return invoke(name, [], { reload: loadVpn });
    case 'vpn_mullvad_disconnect':
      return invoke(name, [], { reload: loadVpn });
    case 'vpn_mullvad_location': {
      const country = document.getElementById('mullvad-country');
      return invoke(name, [country?.value || ''], { reload: loadVpn });
    }
    case 'vpn_warp_connect':
      setTimeout(() => loadVpn(), 4000); // a conexão completa em segundo plano
      return invoke(name, [], { reload: loadVpn });
    case 'vpn_warp_disconnect':
      return invoke(name, [], { reload: loadVpn });
    case 'boost_measure':
      return measureAndApplyBoost();
    case 'boost_latency':
      return measureLatency();
    case 'boost_apply':
      if (settings.confirm_destructive && !window.confirm(CONFIRMS.boost_apply())) return;
      return withBusy('boost_apply', async () => {
        const result = await state.api.boost_system_apply();
        report(result);
        await loadBoost();
        return result;
      });
    case 'boost_restore':
      if (settings.confirm_destructive && !window.confirm(CONFIRMS.boost_restore())) return;
      return withBusy('boost_restore', async () => {
        const result = await state.api.boost_system_restore();
        report(result);
        await loadBoost();
        return result;
      });
    case 'assistant_ask':
      return askAssistant();
    case 'assistant_tour':
      return startTour();
    case 'assistant_clear':
      return clearChat();
    case 'ollama_refresh':
      return loadOllamaModels(true);
    case 'mascot_more': {
      const bubble = document.getElementById('mascot-bubble');
      const page = bubble?.dataset.page || 'dashboard';
      hidePageBubble();
      navigate('assistente');
      return askAssistant(`o que é a página ${PAGE_META[page]?.[0] || page}?`);
    }
    case 'mascot_reset_position': {
      window.dispatchEvent(new CustomEvent('laren-reset'));
      const result = await persistSettings({ mascot_x: -1, mascot_y: -1 });
      if (result?.ok !== false) toast('Posição do Laren redefinida.', 'success');
      return result;
    }
    case 'ct_open_site':
      return invoke('ct_open_site');
    case 'ct_copy_command':
      return invoke('ct_copy_command');
    case 'ct_restore_point':
      return invoke('ct_restore_point');
    case 'hydra_turbo': {
      if (settings.confirm_destructive && !window.confirm(CONFIRMS.hydra_turbo())) return;
      const result = await invoke('hydra_turbo');
      if (result?.overlay) startOverlayFpsReporting();
      return result;
    }
    case 'hydra_turbo_restore': {
      const result = await invoke('hydra_turbo_restore');
      stopOverlayFpsReporting();
      return result;
    }
    case 'movie_search':
      return sendMovieSearch();
    case 'integrity_check':
      return checkIntegrity();
    case 'integrity_open':
      return invoke('integrity_open');
    case 'integrity_copy':
      return copyIntegrityHash();
    case 'game_fps_start': {
      const game = {
        platform: button?.dataset.platform || 'steam',
        name: button?.dataset.name || '',
        appid: button?.dataset.appid || '',
        executable: button?.dataset.exe || '',
        install_dir: button?.dataset.installDir || '',
      };
      const result = await state.api.game_fps_start(game);
      report(result);
      updateFpsCapture(result?.status || { running: Boolean(result?.ok) });
      if (result?.ok) startFpsPolling();
      return result;
    }
    case 'game_fps_stop': {
      const result = await state.api.game_fps_stop();
      report(result);
      updateFpsCapture(result?.status || {});
      return result;
    }
    case 'game_bar':
      return ensureGameBar();
    case 'steam_play': {
      const result = await state.api.steam_play(button?.dataset.appid || '');
      report(result);
      return result;
    }
    case 'steam_open_client':
      return invoke('steam_open_client');
    case 'game_estimate':
      return showEstimate(button?.dataset.appid || '', button?.dataset.name || '', button?.dataset.exe || '');
    case 'estimate_close': {
      const card = document.getElementById('fps-estimate-card');
      if (card) card.hidden = true;
      return null;
    }
    case 'update_check':
      return checkForUpdates();
    case 'update_download':
      return downloadUpdate();
    case 'update_install':
      return installUpdate();
    case 'update_open_release':
      return invoke('open_release_page');
    case 'open_download_folder':
      return invoke('open_file_location', [button?.dataset.path || '']);
    case 'heuristic_scan':
      return loadHeuristic();
    case 'quarantine_startup': {
      const entryName = button?.dataset.name || '';
      if (settings.confirm_destructive && !window.confirm(CONFIRMS.quarantine_startup(entryName))) return;
      return invoke(name, [button?.dataset.origin || '', entryName], { reload: loadStartup });
    }
    case 'restore_startup':
      return invoke(name, [button?.dataset.origin || '', button?.dataset.name || ''], { reload: loadStartup });
    case 'free_process_working_set': {
      const label = button?.dataset.name || 'processo';
      if (settings.confirm_destructive && !window.confirm(CONFIRMS.free_process_working_set(label))) return;
      return invoke(name, [Number(button?.dataset.pid)]);
    }
    case 'apply_ram_profile': {
      const profile = button?.dataset.profile || 'equilibrado';
      if (settings.confirm_destructive && !window.confirm(CONFIRMS.apply_ram_profile(profile))) return;
      return invoke(name, [profile]);
    }
    case 'restore_item': {
      const id = button?.dataset.id || '';
      if (settings.confirm_destructive && !window.confirm(CONFIRMS.restore_item())) return;
      return invoke(name, [id], { reload: loadBoost });
    }
    case 'auto_plan':
      return loadAutoPlan();
    case 'browser_cache_scan':
      return loadBrowserCache();
    case 'clean_browser_cache': {
      const selected = Array.from(document.querySelectorAll('[data-browser]:checked')).map((el) => el.dataset.browser);
      if (!selected.length) {
        toast('Selecione pelo menos um navegador.', 'error');
        return null;
      }
      if (settings.confirm_destructive && !window.confirm(CONFIRMS.clean_browser_cache(selected))) return;
      return invoke(name, [selected], { reload: loadBrowserCache });
    }
    case 'gaming_refresh':
      return loadGaming();
    case 'gaming_session_start':
      return gamingSession('start');
    case 'gaming_session_stop':
      return gamingSession('stop');
    case 'save_game_profile': {
      const preset = document.getElementById('game-profile-preset')?.value || 'turbo';
      const result = await invoke('save_game_profile', ['', preset]);
      loadGameProfiles();
      return result;
    }
    case 'apply_game_profile': {
      const result = await invoke('apply_game_profile', [button?.dataset.exe || '']);
      loadGameProfiles();
      return result;
    }
    case 'network_test':
      return runNetworkTest();
    case 'storage_scan':
      return scanStorageFolders();
    case 'privacy_apply':
    case 'privacy_restore': {
      const id = button?.dataset.id || '';
      if (settings.confirm_destructive && !window.confirm(CONFIRMS[name]?.(id) || `${name === 'privacy_apply' ? 'Aplicar' : 'Restaurar'} "${id}"?`)) return;
      const result = await invoke(name, [id]);
      loadPrivacy();
      return result;
    }
    case 'reanalyze': {
      const result = await invoke(name, []);
      if (result) state.lastScore = null;
      return result;
    }
    case 'hydra_refresh':
      return loadJogos(true);
    case 'hydra_choose_db':
      return chooseHydraDb();
    case 'hydra_play':
      return invoke('hydra_play', [button?.dataset.exe || '']);
    case 'melhoria_refresh':
      return loadMelhoria(true);
    case 'open_store':
      return invoke('open_store_search', [button?.dataset.store || '', button?.dataset.term || '']);
    case 'open_all_stores': {
      const term = button?.dataset.term || '';
      if (settings.confirm_destructive && !window.confirm(CONFIRMS.open_all_stores(term))) return;
      return invoke('open_all_store_searches', [term]);
    }
    case 'save_vt_key':
      return saveVtKey();
    case 'clear_vt_key':
      return clearVtKey();
    case 'vt_check':
      return vtCheck(button?.dataset.path || '');
    case 'vt_upload':
      return vtUpload(button?.dataset.path || '');
    case 'copy_hash':
      return copyHash(button?.dataset.path || '');
    case 'run_benchmark':
      return runCpuBenchmark();
    case 'stress_start':
      return startStress();
    case 'stress_stop':
      return stopStress();
    case 'gpu_benchmark':
      return startGpuTest('benchmark');
    case 'gpu_stress':
      if (!window.confirm(CONFIRMS.gpu_stress())) return;
      return startGpuTest('stress');
    case 'gpu_stop':
      return stopGpuTest();
    default:
      break;
  }
  const confirmMessage = CONFIRMS[name] ? CONFIRMS[name]() : null;
  if (confirmMessage && settings.confirm_destructive && !window.confirm(confirmMessage)) return;
  const result = await invoke(name, []);
  if (result && ['free_ram', 'purge_standby', 'clear_file_cache', 'apply_ram_profile'].includes(name)) updateRamResult(result);
  if (result && name === 'export_report' && result.path) setText('report-path', `Salvo em: ${result.path}`);
}

/* -------------------------------------------------------------- configurações */
function detectQuality() {
  const cores = navigator.hardwareConcurrency || 4;
  const memory = navigator.deviceMemory || 4;
  if (cores >= 8 && memory >= 8) return 'ultra';
  if (cores >= 4 && memory >= 4) return 'equilibrado';
  if (cores >= 2) return 'leve';
  return 'minimo';
}

function contrastRatio(hexA, hexB) {
  const luminance = (hex) => {
    const channels = [0, 2, 4]
      .map((index) => parseInt(String(hex).slice(index + 1, index + 3), 16) / 255)
      .map((value) => (value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4));
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
  };
  const [light, dark] = [luminance(hexA), luminance(hexB)].sort((a, b) => b - a);
  return (light + 0.05) / (dark + 0.05);
}

function applySettings() {
  const palette =
    settings.accent === 'personalizado'
      ? paletteFromHex(settings.accent_custom)
      : ACCENTS[settings.accent] || ACCENTS.vermelho;
  const root = document.documentElement.style;  root.setProperty('--accent', palette.accent);
  root.setProperty('--accent-hover', palette.hover);
  root.setProperty('--accent-deep', palette.deep);
  root.setProperty('--accent-soft', palette.soft);
  root.setProperty('--accent-border', palette.border);
  root.setProperty('--accent-glow', palette.glow);
  root.setProperty('--accent-glow-weak', palette.glowWeak);
  document.body.classList.toggle('hide-ping', !settings.show_ping);
  document.body.classList.toggle('density-compact', settings.density === 'compacto');
  document.body.classList.toggle('glass-strong', settings.glass === 'forte');
  document.body.classList.toggle('glass-ultra', settings.glass === 'ultra');
  document.body.classList.toggle('glass-light', settings.glass === 'leve');
  const quality = settings.visual_quality === 'auto' ? detectQuality() : settings.visual_quality;
  ['ultra', 'equilibrado', 'leve', 'minimo'].forEach((mode) => {
    document.body.classList.toggle(`quality-${mode}`, quality === mode);
  });
  const qualitySelect = document.getElementById('setting-quality');
  if (qualitySelect) qualitySelect.value = settings.visual_quality;
  if (settings.text_color) root.setProperty('--text', settings.text_color);
  else root.removeProperty('--text');
  const textColorInput = document.getElementById('setting-text-color');
  if (textColorInput && document.activeElement !== textColorInput) {
    textColorInput.value = settings.text_color || '#e8edf6';
  }
  const textWarn = document.querySelector('[data-bind="text-color-warn"]');
  if (textWarn) {
    const ratio = contrastRatio(settings.text_color || '#e8edf6', '#0b0e14');
    textWarn.textContent =
      ratio < 4.5
        ? `Atenção: contraste baixo (${ratio.toFixed(1)}:1) - o texto pode ficar difícil de ler.`
        : `Contraste do texto: ${ratio.toFixed(1)}:1 (bom).`;
    textWarn.classList.toggle('warn', ratio < 4.5);
  }
  document.body.classList.toggle('text-grande', settings.text_scale === 'grande');
  document.body.classList.toggle('text-maior', settings.text_scale === 'maior');
  const textScale = document.getElementById('setting-text-scale');
  if (textScale) textScale.value = settings.text_scale;
  document.querySelectorAll('[data-setting="accent"]').forEach((element) => {
    element.classList.toggle('active', element.dataset.value === settings.accent);
  });
  const customDot = document.querySelector('[data-accent-dot]');
  if (customDot) customDot.style.background = settings.accent_custom || '#e11d48';
  const customInput = document.getElementById('setting-accent-custom');
  if (customInput && document.activeElement !== customInput) {
    customInput.value = settings.accent_custom || '#e11d48';
  }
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
  const mullvadToggle = document.getElementById('setting-mullvad-autoconnect');
  if (mullvadToggle) mullvadToggle.checked = Boolean(settings.mullvad_connect_on_start);
  document.body.classList.toggle('performance-mode', Boolean(settings.performance_mode));
  const performanceToggle = document.getElementById('setting-performance-mode');
  if (performanceToggle) performanceToggle.checked = Boolean(settings.performance_mode);
  const mascotShow = document.getElementById('setting-mascot-show');
  if (mascotShow) mascotShow.checked = Boolean(settings.mascot_show);
  const mascotExplain = document.getElementById('setting-mascot-explain');
  if (mascotExplain) mascotExplain.checked = Boolean(settings.mascot_explain);
  const gameFps = document.getElementById('setting-game-fps');
  if (gameFps) gameFps.checked = Boolean(settings.game_fps);
  const ollamaUrl = document.getElementById('setting-ollama-url');
  if (ollamaUrl && document.activeElement !== ollamaUrl) ollamaUrl.value = settings.ollama_url || '';
  const walking = document.getElementById('walking-mascot');
  if (walking) walking.hidden = !settings.mascot_show;
  if (!settings.mascot_explain) hidePageBubble();
  updateVtKeyState();
  restartPolling();
  requestAnimationFrame(redrawCanvases);
}

async function persistSettings(patch) {
  if (!state.api || !patch || typeof patch !== 'object') return null;
  try {
    const result = await state.api.update_settings(patch);
    if (result?.ok === false) {
      toast(result.message || 'Falha ao salvar as configurações.', 'error');
      return null;
    }
    const saved = result?.settings;
    if (saved) {
      settings.virustotal_configured = Boolean(saved.virustotal_configured);
      if (typeof saved.hydra_db_path === 'string') settings.hydra_db_path = saved.hydra_db_path;
    }
    updateVtKeyState();
    return result;
  } catch (error) {
    console.error('Falha ao salvar as configurações:', error);
    toast('Falha ao salvar as configurações.', 'error');
    return null;
  }
}

function updateVtKeyState() {
  setText('vt-key-state', settings.virustotal_configured ? 'Chave configurada (oculta)' : 'Sem chave configurada');
  setText('vt-state', settings.virustotal_configured ? 'chave configurada' : 'sem chave');
}

function setupSettings() {
  document.addEventListener('click', (event) => {
    const swatch = event.target.closest('[data-setting="accent"]');
    if (!swatch) return;
    settings.accent = swatch.dataset.value;
    applySettings();
    persistSettings({ accent: settings.accent });
  });
  document.addEventListener('change', (event) => {
    const target = event.target;
    let patch = null;
    if (target.id === 'setting-interval') {
      settings.refresh_interval = Number(target.value) || DEFAULT_INTERVAL;
      patch = { refresh_interval: settings.refresh_interval };
    } else if (target.id === 'setting-confirm') {
      settings.confirm_destructive = Boolean(target.checked);
      patch = { confirm_destructive: settings.confirm_destructive };
    } else if (target.id === 'setting-ping') {
      settings.show_ping = Boolean(target.checked);
      patch = { show_ping: settings.show_ping };
    } else if (target.id === 'setting-mullvad-autoconnect') {
      settings.mullvad_connect_on_start = Boolean(target.checked);
      patch = { mullvad_connect_on_start: settings.mullvad_connect_on_start };
    } else if (target.id === 'setting-performance-mode') {
      settings.performance_mode = Boolean(target.checked);
      patch = { performance_mode: settings.performance_mode };
    } else if (target.id === 'setting-mascot-show') {
      settings.mascot_show = Boolean(target.checked);
      patch = { mascot_show: settings.mascot_show };
    } else if (target.id === 'setting-mascot-explain') {
      settings.mascot_explain = Boolean(target.checked);
      patch = { mascot_explain: settings.mascot_explain };
    } else if (target.id === 'setting-game-fps') {
      settings.game_fps = Boolean(target.checked);
      patch = { game_fps: settings.game_fps };
      if (settings.game_fps) ensureGameBar();
    } else if (target.id === 'setting-ollama-url') {
      settings.ollama_url = target.value.trim();
      patch = { ollama_url: settings.ollama_url };
    } else if (target.id === 'setting-ollama-model') {
      settings.ollama_model = target.value;
      patch = { ollama_model: settings.ollama_model };
    } else if (target.id === 'setting-accent-custom') {
      settings.accent = 'personalizado';
      settings.accent_custom = target.value;
      patch = { accent: 'personalizado', accent_custom: settings.accent_custom };
    } else if (target.id === 'setting-density') {
      settings.density = target.value;
      patch = { density: settings.density };
    } else if (target.id === 'setting-glass') {
      settings.glass = target.value;
      patch = { glass: settings.glass };
    } else if (target.id === 'setting-text-color') {
      settings.text_color = target.value;
      patch = { text_color: settings.text_color };
    } else if (target.id === 'setting-quality') {
      settings.visual_quality = target.value;
      patch = { visual_quality: settings.visual_quality };
    } else if (target.id === 'setting-text-scale') {
      settings.text_scale = target.value;
      patch = { text_scale: settings.text_scale };
    }
    if (!patch) return;
    applySettings();
    persistSettings(patch);
    if (target.id === 'setting-ollama-url') loadOllamaModels();
  });
}

/* -------------------------------------------------------------- páginas */
function startupRow(entry) {
  return `<tr>
    <td class="name">${esc(entry.name)}</td>
    <td><span class="chip">${esc(entry.origin)}</span></td>
    <td class="path" title="${esc(entry.command)}">${esc(entry.command)}</td>
    <td class="num">
      <button class="btn btn-ghost btn-xs" data-action="quarantine_startup" data-origin="${esc(entry.origin)}" data-name="${esc(entry.name)}">
        <span class="btn-label">Desativar</span>
      </button>
    </td>
  </tr>`;
}

async function loadStartup() {
  if (!state.api) return;
  setList('startup-table', skeletonRows(4, 5));
  setList('quarantine-list', skeletonLines(2));
  try {
    const [result, quarantine] = await Promise.all([
      state.api.startup_entries(),
      state.api.startup_quarantine(),
    ]);
    if (result?.error) {
      setList('startup-table', `<tr><td colspan="4">${emptyBox(`Erro: ${result.error}`)}</td></tr>`);
    } else {
      const items = result?.items || [];
      setList(
        'startup-table',
        items.length
          ? items.map(startupRow).join('')
          : `<tr><td colspan="4">${emptyBox('Nenhum programa na inicialização.')}</td></tr>`,
      );
    }
    const quarantined = quarantine?.items || [];
    setText('quarantine-count', `${quarantined.length} entrada(s)`);
    setList(
      'quarantine-list',
      quarantined.length
        ? quarantined
            .map(
              (entry) => `<div class="disk">
                <div class="disk-head">
                  <span class="disk-name">${esc(entry.name)}</span>
                  <span class="chip">${esc(entry.origin)}</span>
                </div>
                <div class="disk-meta">
                  <span title="${esc(entry.command)}">${esc(shortPath(entry.command))}${entry.quarantined_at ? ` · ${esc(entry.quarantined_at.replace('T', ' '))}` : ''}</span>
                  <button class="btn btn-ghost btn-sm" data-action="restore_startup" data-origin="${esc(entry.origin)}" data-name="${esc(entry.name)}">
                    <span class="btn-label">Restaurar</span>
                  </button>
                </div>
              </div>`,
            )
            .join('')
        : emptyBox(quarantine?.error || 'Nenhuma entrada na quarentena.'),
    );
  } catch (error) {
    setList('startup-table', `<tr><td colspan="4">${emptyBox(`Falha: ${error}`)}</td></tr>`);
    setList('quarantine-list', emptyBox(`Falha: ${error}`));
  }
}

function heuristicRow(finding) {
  const risk = finding.risk || 'info';
  const riskLabel = { alto: 'Alto risco', medio: 'Médio', info: 'Info' }[risk] || risk;
  const actions = [];
  if (finding.path) {
    actions.push(`<button class="btn btn-ghost btn-xs" data-action="open_location" data-path="${esc(finding.path)}"><span class="btn-label">Abrir local</span></button>`);
    actions.push(`<button class="btn btn-ghost btn-xs" data-action="vt_check" data-path="${esc(finding.path)}"><span class="btn-label">Ver no VirusTotal</span></button>`);
    actions.push(`<button class="btn btn-ghost btn-xs" data-action="vt_upload" data-path="${esc(finding.path)}"><span class="btn-label">Enviar ao VirusTotal</span></button>`);
  }
  if (finding.pid || ['Serviço', 'Tarefa agendada'].includes(finding.category)) {
    actions.push(`<button class="btn btn-ghost btn-xs" data-action="open_task_manager"><span class="btn-label">Gerenciador de Tarefas</span></button>`);
  }
  return `<li class="threat heuristic ${risk}">
    <span class="risk-badge ${risk}">${riskLabel}</span>
    <div class="threat-body">
      <strong>${esc(finding.title)}</strong>
      <span>${esc(finding.detail || '')}</span>
      <span class="threat-meta">${esc(finding.category)}${finding.pid ? ` · PID ${finding.pid}` : ''}</span>
      ${finding.path ? `<span class="hash-line">SHA-256: <span class="hash-value" data-hash-path="${esc(finding.path)}">calculando…</span><button class="btn btn-ghost btn-xs" data-action="copy_hash" data-path="${esc(finding.path)}" disabled><span class="btn-label">Copiar hash</span></button></span>` : ''}
      ${finding.path ? `<span class="vt-result" data-vt-result="${esc(finding.path)}"></span>` : ''}
      ${actions.length ? `<div class="threat-actions">${actions.join('')}</div>` : ''}
    </div>
  </li>`;
}

async function loadHeuristic() {
  if (!state.api) return;
  setList('heuristic-list', `<li class="threat"><div class="threat-body" style="flex:1">${skeletonLines(3)}</div></li>`);
  setText('heuristic-count', 'analisando…');
  try {
    const result = await state.api.heuristic_scan();
    if (!result || result.ok === false) {
      setList('heuristic-list', emptyItem(result?.message || 'Falha na verificação heurística.'));
      setText('heuristic-count', '–');
      return;
    }
    const findings = result.findings || [];
    const counts = result.counts || {};
    setText('heuristic-count', `${findings.length} sinal(is) · ${counts.alto || 0} alto`);
    setList('heuristic-list', findings.length ? findings.map(heuristicRow).join('') : emptyItem('Nenhum sinal heurístico encontrado.'));
    document.querySelectorAll('[data-hash-path]').forEach((node) => ensureHash(node.dataset.hashPath));
    (result.errors || []).forEach((message) => toast(`Heurística: ${message}`, 'info'));
  } catch (error) {
    setList('heuristic-list', emptyItem(`Falha: ${error}`));
    setText('heuristic-count', '–');
  }
}

/* -------------------------------------------------------------- VirusTotal */
async function ensureHash(path) {
  if (!path || !state.api) return;
  const existing = state.hashes.get(path);
  if (existing && !existing.pending) {
    paintHash(path);
    return;
  }
  if (existing && existing.pending) return;
  state.hashes.set(path, { pending: true });
  while (state.hashes.size > 200) {
    state.hashes.delete(state.hashes.keys().next().value);
  }
  try {
    const result = await state.api.virustotal_hash(path);
    state.hashes.set(
      path,
      result?.ok ? { sha256: result.sha256, short: result.short } : { error: result?.error || 'falha' },
    );
  } catch (error) {
    state.hashes.set(path, { error: String(error) });
  }
  paintHash(path);
}

function paintHash(path) {
  const entry = state.hashes.get(path);
  if (!entry) return;
  document.querySelectorAll('[data-hash-path]').forEach((node) => {
    if (node.dataset.hashPath !== path) return;
    if (entry.pending) node.textContent = 'calculando…';
    else if (entry.error) node.textContent = `indisponível (${entry.error})`;
    else node.textContent = `SHA-256: ${entry.short}`;
  });
  document.querySelectorAll('[data-action="copy_hash"]').forEach((button) => {
    if (button.dataset.path !== path) return;
    button.disabled = !entry.sha256;
  });
}

async function copyHash(path) {
  const entry = state.hashes.get(path);
  if (!entry?.sha256) return;
  await withBusy('copy_hash', async () => {
    const result = await state.api.copy_text(entry.sha256);
    report(result);
  });
}

function renderVtResults() {
  const items = [...state.vtResults.values()].slice(-10).reverse();
  setList(
    'vt-results',
    items.length
      ? items
          .map(
            (item) => `<li class="threat ${item.detected ? 'heuristic alto' : ''}">
        <span class="threat-icon ${item.detected ? 'danger' : ''}"><svg viewBox="0 0 24 24"><use href="#glyph-globe"/></svg></span>
        <div class="threat-body"><span>${esc(item.text)}</span></div>
      </li>`,
          )
          .join('')
      : emptyItem('Nenhuma consulta ao VirusTotal ainda.'),
  );
}

function renderVtResult(path, result) {
  const query = result.query || null;
  let text;
  if (result.needs_key) {
    text = `${path}: sem chave configurada - relatório aberto no navegador.`;
  } else if (!query) {
    text = `${path}: consulta não realizada.`;
  } else if (query.error) {
    text = `${path}: erro - ${query.error}`;
  } else if (!query.known) {
    text = `${path}: o VirusTotal ainda não conhece este arquivo (${result.short}).`;
  } else {
    const engines = (query.engines || [])
      .slice(0, 5)
      .map((engine) => `${engine.engine}: ${engine.result}`)
      .join(', ');
    text = `${path}: ${query.detected}/${query.total} mecanismos detectaram${query.threat ? ` (${query.threat})` : ''}${engines ? ` - ${engines}` : ''}`;
  }
  state.vtResults.set(path, { text, detected: query?.detected || 0 });
  while (state.vtResults.size > 30) {
    state.vtResults.delete(state.vtResults.keys().next().value);
  }
  renderVtResults();
}

async function vtCheck(path) {
  await ensureHash(path);
  const entry = state.hashes.get(path);
  if (!entry?.sha256) {
    toast('Hash indisponível; não é possível abrir o VirusTotal.', 'error');
    return;
  }
  await withBusy('vt_check', async () => {
    const opened = await state.api.virustotal_open(entry.sha256);
    const result = await state.api.virustotal_check(path);
    if (!result?.ok) {
      toast(result?.error || 'Falha na consulta.', 'error');
      return;
    }
    renderVtResult(path, result);
    if (result.needs_key) {
      toast('Relatório aberto no navegador. Configure a chave do VirusTotal para ver detecções aqui.', 'info');
    } else if (result.query?.ok && result.query.known) {
      toast(
        `${result.query.detected}/${result.query.total} mecanismos detectaram este arquivo.`,
        result.query.detected ? 'error' : 'success',
      );
    } else {
      toast(
        result.query?.error || result.query?.message || opened?.message || 'Consulta concluída.',
        result.query?.error ? 'error' : 'success',
      );
    }
  });
}

async function vtUpload(path) {
  if (!path || !state.api) return;
  const name = path.split(/[\\/]/).pop() || path;
  if (!window.confirm(CONFIRMS.vt_upload(name))) return;
  const final = window.confirm(
    `Confirmação final\n\nEnviar "${name}" para o VirusTotal? O arquivo será compartilhado com os parceiros do VirusTotal.`,
  );
  if (!final) return;
  await withBusy('vt_upload', async () => {
    const result = settings.virustotal_configured
      ? await state.api.virustotal_upload(path)
      : await state.api.virustotal_upload_page(path);
    if (result?.ok) toast(result.message || 'Concluído.', 'success');
    else toast(result?.message || result?.error || 'Envio falhou.', 'error');
  });
}

async function saveVtKey() {
  const input = document.getElementById('setting-vt-key');
  if (!input) return;
  const value = input.value.trim();
  if (!value) {
    toast('Digite a chave antes de salvar.', 'error');
    return;
  }
  const result = await persistSettings({ virustotal_api_key: value });
  if (result) {
    input.value = '';
    toast('Chave salva localmente (texto puro).', 'success');
  }
}

async function clearVtKey() {
  const result = await persistSettings({ virustotal_api_key: '' });
  if (result) toast('Chave do VirusTotal removida.', 'success');
}

function shieldRow(item) {
  const tone = { ok: 'green', aviso: 'amber', indisponivel: 'red' }[item.status] || 'amber';
  const label = { ok: 'ok', aviso: 'atenção', indisponivel: 'indisponível' }[item.status] || item.status;
  return `<div class="disk shield-item">
    <div class="disk-head">
      <span class="disk-name">${esc(item.label)} <em class="shield-status ${tone}">${esc(label)}</em></span>
      <span class="disk-pct">${esc(item.value || '–')}</span>
    </div>
    <div class="disk-meta">
      <span>${esc(item.hint || '')}</span>
      ${item.fix ? `<button class="btn btn-ghost btn-xs" data-windows-page="${esc(item.fix)}"><span class="btn-label">Como corrigir</span></button>` : ''}
    </div>
  </div>`;
}

async function loadShield() {
  if (!state.api) return;
  setList('shield-list', skeletonLines(4));
  try {
    const result = await state.api.shield_diagnostics();
    const items = result?.items || [];
    setList(
      'shield-list',
      items.length ? items.map(shieldRow).join('') : emptyBox(result?.error || 'Sem dados de blindagem.'),
    );
  } catch (error) {
    setList('shield-list', emptyBox(`Falha: ${error}`));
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
  loadGpu();
  loadCpu();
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

async function loadGpu() {
  if (!state.api) return;
  setList('gpu-stats', skeletonLines(3));
  setText('gpu-util-chip', 'medindo…');
  try {
    const info = await state.api.gpu_info();
    renderGpu(info);
    const usage = await state.api.gpu_utilization();
    setText(
      'gpu-util-chip',
      typeof usage?.percent === 'number' ? `${usage.percent}% em uso` : 'utilização indisponível',
    );
    const procs = await state.api.gpu_processes();
    renderGpuProcesses(procs);
  } catch (error) {
    setList('gpu-stats', emptyBox(`Falha: ${error}`));
    setText('gpu-util-chip', 'utilização indisponível');
  }
}

function renderGpu(info) {
  const gpus = info?.gpus || [];
  if (!gpus.length) {
    setList('gpu-stats', emptyBox(info?.error || 'Nenhuma GPU detectada.'));
    return;
  }
  setList(
    'gpu-stats',
    gpus
      .map(
        (gpu) => `<div class="stat"><span>${gpu.integrated ? 'Integrada' : 'Dedicada'}</span><strong>${esc(gpu.name)}</strong></div>
        <div class="stat"><span>Driver</span><strong>${esc(gpu.driver || '–')}</strong></div>
        <div class="stat"><span>Memória</span><strong>${gpu.memory ? fmtBytes(gpu.memory) : '–'}</strong></div>`,
      )
      .join(''),
  );
}

function renderGpuProcesses(result) {
  const items = result?.items || [];
  setList(
    'gpu-processes',
    items.length
      ? items
          .map(
            (item) => `<div class="info"><span>${esc(item.name)} <em class="muted">PID ${esc(String(item.pid))}</em></span><strong>${item.percent}%</strong></div>`,
          )
          .join('')
      : emptyBox(result?.error || 'Nenhum processo usando GPU agora.'),
  );
}

async function loadCpu() {
  if (!state.api) return;
  setList('cpu-stats', skeletonLines(3));
  setText('cpu-usage-chip', 'medindo…');
  try {
    const info = await state.api.cpu_info();
    renderCpu(info);
  } catch (error) {
    setList('cpu-stats', emptyBox(`Falha: ${error}`));
    setText('cpu-usage-chip', '–');
  }
}

function renderCpu(info) {
  if (!info || info.error) {
    setList('cpu-stats', emptyBox(info?.error || 'CPU indisponível.'));
    setText('cpu-usage-chip', '–');
    return;
  }
  const freq = info.frequency?.current_mhz
    ? `${(info.frequency.current_mhz / 1000).toFixed(1)} GHz${
        info.frequency.max_mhz ? ` (máx ${(info.frequency.max_mhz / 1000).toFixed(1)} GHz)` : ''
      }`
    : '–';
  const temp = info.temperature?.celsius;
  setText('cpu-usage-chip', typeof info.percent === 'number' ? `${info.percent}%` : '–');
  setList(
    'cpu-stats',
    `<div class="stat"><span>Modelo</span><strong>${esc(info.model || '–')}</strong></div>
     <div class="stat"><span>Núcleos</span><strong>${info.physical_cores || '?'} físicos · ${info.logical_cores || '?'} lógicos</strong></div>
     <div class="stat"><span>Frequência</span><strong>${esc(freq)}</strong></div>
     <div class="stat"><span>Temperatura</span><strong>${typeof temp === 'number' ? `${temp} °C` : 'indisponível'}</strong></div>`,
  );
}

async function loadBrowserCache() {
  if (!state.api) return;
  setList('browser-cache', skeletonLines(3));
  setText('browser-cache-total', '–');
  try {
    const result = await state.api.browser_cache_overview();
    const items = result?.items || [];
    if (!items.length) {
      setList('browser-cache', emptyBox(result?.error || 'Nenhum cache de navegador encontrado.'));
      setText('browser-cache-total', 'vazio');
      return;
    }
    setList('browser-cache', items.map(browserCacheRow).join(''));
    setText('browser-cache-total', fmtBytes(result.total || 0));
  } catch (error) {
    setList('browser-cache', emptyBox(`Falha: ${error}`));
  }
}

function browserCacheRow(item) {
  return `<div class="info">
    <span><strong>${esc(item.browser)}</strong> <em class="muted">${fmtBytes(item.size)} · ${item.files} arquivo(s)</em></span>
    <label class="browser-check"><input type="checkbox" data-browser="${esc(item.browser)}" checked> limpar</label>
  </div>`;
}

async function loadGaming() {
  if (!state.api) return;
  try {
    const status = await state.api.gaming_status();
    renderGaming(status);
  } catch (error) {
    setText('gaming-chip', 'indisponível');
  }
}

function renderGaming(status) {
  if (!status || status.error) {
    setText('gaming-chip', 'indisponível');
    return;
  }
  const game = status.game;
  setText('gaming-game', game ? `${game.name} (PID ${game.pid})` : 'nenhum detectado');
  setText('gaming-cpu', typeof status.cpu_percent === 'number' ? `${status.cpu_percent.toFixed(0)}%` : '–');
  setText('gaming-ram', typeof status.ram_percent === 'number' ? `${status.ram_percent.toFixed(0)}%` : '–');
  setText('gaming-chip', status.session_active ? `gravando · ${status.session_samples} amostra(s)` : 'parado');
}

async function gamingSession(action) {
  if (!state.api) return;
  if (action === 'start') {
    const result = await state.api.gaming_session('start');
    if (result?.ok) {
      state.gaming.active = true;
      if (!state.gaming.timer) {
        state.gaming.timer = setInterval(() => loadGaming(), 3000);
      }
      toast(result.message || 'Monitoramento iniciado.');
    } else if (result?.message) {
      toast(result.message, 'error');
    }
    loadGaming();
    return;
  }
  if (state.gaming.timer) {
    clearInterval(state.gaming.timer);
    state.gaming.timer = null;
  }
  state.gaming.active = false;
  const report = await state.api.gaming_session('stop');
  if (report?.ok) {
    toast(report.message || 'Sessão encerrada.');
    setText('gaming-report', report.message || '');
  } else if (report?.message) {
    toast(report.message, 'error');
  }
  loadGaming();
}

async function loadGameProfiles() {
  if (!state.api) return;
  try {
    const data = await state.api.game_profiles();
    const profiles = data?.profiles || [];
    setList(
      'game-profiles',
      profiles.length
        ? profiles
            .map(
              (item) => `<div class="info">
                <span><strong>${esc(item.exe)}</strong> <em class="muted">${esc(item.label)}</em></span>
                <button class="btn btn-ghost btn-xs" data-action="apply_game_profile" data-exe="${esc(item.exe)}">
                  <span class="btn-label">Aplicar</span>
                </button>
              </div>`,
            )
            .join('')
        : emptyBox('Nenhum perfil salvo ainda. Jogue algo e salve um preset.'),
    );
  } catch (error) {
    setList('game-profiles', emptyBox(`Falha: ${error}`));
  }
}

async function runNetworkTest() {
  if (!state.api) return;
  const target = document.getElementById('network-target')?.value || '8.8.8.8';
  setList('network-test', skeletonLines(2));
  const result = await invoke('network_test', [target, 10]);
  if (!result) {
    setList('network-test', emptyBox('Teste cancelado.'));
    return;
  }
  const rows = [];
  if (result.ok) {
    rows.push(['Perda de pacotes', `${result.packet_loss}% (${result.lost}/${result.sent})`]);
    rows.push(['Média / mín / máx', `${result.avg_ms} / ${result.min_ms} / ${result.max_ms} ms`]);
    rows.push(['Jitter', `${result.jitter ?? '–'} ms`]);
  } else {
    rows.push(['Resultado', result.error || 'sem resposta']);
  }
  const tips = (result.tips || [])
    .map((tip) => `<div class="info"><span><strong>Dica</strong> <em class="muted">${esc(tip)}</em></span></div>`)
    .join('');
  setList(
    'network-test',
    rows.map(([label, value]) => `<div class="info"><span>${esc(label)}</span><strong>${esc(String(value))}</strong></div>`).join('') + tips,
  );
  loadNetworkHistory();
}

async function loadNetworkHistory() {
  if (!state.api) return;
  try {
    const history = await state.api.network_history();
    setList(
      'network-history',
      (history || []).length
        ? history
            .map(
              (entry) => `<div class="info">
                <span><strong>${esc(entry.target)}</strong></span>
                <em class="muted">média ${entry.avg_ms ?? '–'} ms · mín ${entry.min_ms ?? '–'} · máx ${entry.max_ms ?? '–'} · perda ${entry.packet_loss ?? '–'}% · jitter ${entry.jitter ?? '–'} ms</em>
              </div>`,
            )
            .join('')
        : emptyBox('Nenhum teste ainda nesta sessão.'),
    );
  } catch (error) {
    // histórico é secundário: falha silenciosa
  }
}

async function loadStorageHealth() {
  if (!state.api) return;
  setList('storage-health', skeletonLines(3));
  try {
    const health = await state.api.storage_health();
    const disks = health?.disks || [];
    if (!disks.length) {
      setList('storage-health', emptyBox(health?.error || 'Sem informações de disco físico.'));
      return;
    }
    setList(
      'storage-health',
      disks
        .map(
          (disk) => `<div class="disk">
            <div class="disk-head">
              <span class="disk-name">${esc(disk.name || 'Disco')}</span>
              <span class="disk-pct">${esc(disk.media || '?')}${disk.bus ? ` · ${esc(disk.bus)}` : ''}</span>
            </div>
            <div class="disk-meta">
              <span>Saúde: ${esc(disk.health || '?')}</span>
              <span>Temperatura: ${disk.temperature != null ? `${disk.temperature} °C` : '–'}</span>
              <span>Horas ligado: ${disk.power_on_hours ?? '–'}</span>
              <span>Erros leitura/escrita: ${disk.read_errors ?? '–'}/${disk.write_errors ?? '–'}</span>
            </div>
          </div>`,
        )
        .join(''),
    );
  } catch (error) {
    setList('storage-health', emptyBox(`Falha: ${error}`));
  }
}

async function scanStorageFolders() {
  if (!state.api) return;
  setList('storage-folders', skeletonLines(3));
  setText('storage-folders-total', '–');
  try {
    const result = await state.api.largest_folders(null);
    const items = result?.items || [];
    setText(
      'storage-folders-total',
      result?.partial ? 'parcial' : fmtBytes(items.reduce((sum, item) => sum + (item.size || 0), 0)),
    );
    setList(
      'storage-folders',
      items.length
        ? items
            .map(
              (item) => `<div class="info">
                <span><strong>${esc(item.name)}</strong> <em class="muted">${item.files} arquivo(s)</em></span>
                <span class="chip">${fmtBytes(item.size)}</span>
              </div>`,
            )
            .join('')
        : emptyBox(result?.error || 'Nada encontrado.'),
    );
  } catch (error) {
    setList('storage-folders', emptyBox(`Falha: ${error}`));
  }
}

async function loadPrivacy() {
  if (!state.api) return;
  setList('privacy-list', skeletonLines(3));
  try {
    const items = await state.api.privacy_status();
    setList(
      'privacy-list',
      (items || []).length
        ? items
            .map(
              (item) => `<div class="info">
                <span>
                  <strong>${esc(item.name)}</strong>
                  <span class="chip">${item.disabled ? 'aplicado' : 'padrão'}</span>
                  ${item.backed_up ? '<span class="chip">backup</span>' : ''}
                  <em class="muted">${esc(item.description)}</em>
                </span>
                <button class="btn btn-ghost btn-xs" data-action="${item.disabled ? 'privacy_restore' : 'privacy_apply'}" data-id="${esc(item.id)}">
                  <span class="btn-label">${item.disabled ? 'Restaurar' : 'Aplicar'}</span>
                </button>
              </div>`,
            )
            .join('')
        : emptyBox('Nada mapeado.'),
    );
  } catch (error) {
    setList('privacy-list', emptyBox(`Falha: ${error}`));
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
      ${threat.files ? `<span class="threat-files" title="${esc(threat.files)}">${esc(threat.files)}</span>` : ''}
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
    setText('defender-cfa', '–');
    setText('defender-quickscan', '–');
    setText('defender-fullscan', '–');
    return;
  }
  setText('defender-state', defender.enabled ? 'ativo' : 'inativo');
  setText('defender-realtime', defender.realtime ? 'Ativo' : 'Inativo');
  setText('defender-cfa', defender.controlled_folder_access || '–');
  setText(
    'defender-signature',
    defender.signature_version
      ? `${defender.signature_version} (${defender.signature_age_days ?? '?'} dia(s))`
      : '–',
  );
  setText('defender-quickscan', defender.last_quick_scan || 'nunca');
  setText('defender-fullscan', defender.last_full_scan || 'nunca');
}

function renderMalwarebytes(mb, error) {
  if (!mb) {
    setText('mb-state', 'indisponível');
    setText('mb-detail', error || 'Não foi possível detectar o Malwarebytes.');
    setText('mb-service', '–');
    return;
  }
  setText('mb-state', mb.installed ? (mb.running ? 'rodando' : 'instalado') : 'não instalado');
  setText(
    'mb-detail',
    mb.installed
      ? `Versão ${mb.version || '–'}${mb.exe ? ` · ${mb.exe}` : ''}`
      : 'Não detectado nesta máquina - a página funciona sem ele.',
  );
  setText('mb-service', mb.service || 'não encontrado');
  document.querySelectorAll('[data-action="open_malwarebytes"], [data-action="malwarebytes_scan"]').forEach((button) => {
    button.disabled = !mb.installed;
  });
}

async function loadSecurity() {
  if (!state.api) return;
  loadIntegrity();
  setList('threat-list', skeletonLines(3));
  setList('suspicious-list', skeletonLines(3));
  const heuristicList = document.querySelector('[data-list="heuristic-list"]');
  if (heuristicList && !heuristicList.children.length) {
    setList('heuristic-list', emptyItem('Clique em "Verificar agora" para analisar os sinais.'));
    setText('heuristic-count', 'aguardando');
  }
  renderVtResults();
  loadShield();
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

function renderMullvad(info) {
  if (!info || typeof info !== 'object') {
    setText('mullvad-note', 'Controle do Mullvad indisponível neste backend.');
    return;
  }
  const connected = Boolean(info.connected);
  const connecting = Boolean(info.connecting);
  const badge = document.getElementById('mullvad-status');
  if (badge) {
    badge.className = `vpn-status ${connected ? 'on' : connecting ? 'warn' : 'off'}`;
    badge.textContent = info.state_label || 'desconhecido';
  }
  setText('mullvad-location', info.location || '–');
  setText('mullvad-ip', connected ? info.ip || '–' : '– (desconectado)');
  setText('mullvad-relay', info.relay || '–');
  setText('mullvad-lockdown', info.lockdown === true ? 'ligado' : info.lockdown === false ? 'desligado' : '–');
  setText('mullvad-note', info.installed === false ? '' : info.error ? `Mullvad: ${info.error}` : '');
  const missing = document.getElementById('mullvad-missing');
  if (missing) missing.hidden = info.installed !== false;
  const open = document.getElementById('mullvad-open');
  if (open) open.hidden = info.installed === false;
  const country = document.getElementById('mullvad-country');
  if (country && info.relay_constraint && info.relay_constraint !== 'any') {
    const option = Array.from(country.options).find((item) => item.value === info.relay_constraint);
    if (option) country.value = info.relay_constraint;
  }
}

function renderWarp(info) {
  const data = info || {};
  const connected = Boolean(data.connected);
  const connecting = Boolean(data.connecting);
  const badge = document.getElementById('warp-status');
  if (badge) {
    badge.className = `vpn-status ${connected ? 'on' : connecting ? 'warn' : 'off'}`;
    badge.textContent = data.state_label || 'desconhecido';
  }
  setText('warp-state', data.state_label || (data.installed === false ? 'não instalado' : '–'));
  setText('warp-reason', data.reason || '–');
  setText('warp-note', data.installed === false ? '' : data.error ? `WARP: ${data.error}` : '');
  const missing = document.getElementById('warp-missing');
  if (missing) missing.hidden = data.installed !== false;
}

async function loadVpn() {
  if (!state.api) return;
  setList('vpn-profiles', skeletonLines(3));
  setList('vpn-clients', skeletonLines(3));
  const mullvadPromise = typeof state.api.vpn_mullvad_status === 'function'
    ? state.api.vpn_mullvad_status().catch((error) => ({ error: String(error) }))
    : Promise.resolve(null);
  const warpPromise = typeof state.api.vpn_warp_status === 'function'
    ? state.api.vpn_warp_status().catch((error) => ({ error: String(error) }))
    : Promise.resolve(null);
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
  try {
    renderMullvad(await mullvadPromise);
    renderWarp(await warpPromise);
  } catch (error) {
    renderMullvad({ error: String(error) });
  }
}

/* ---------------------------------------------------------------- boost */
function measureFps(duration = 1200) {
  return new Promise((resolve) => {
    const start = performance.now();
    let frames = 0;
    let settled = false;
    const finish = (now) => {
      if (settled) return;
      settled = true;
      const elapsed = Math.max(1, now - start);
      resolve({ fps: (frames / elapsed) * 1000, frames, elapsed });
    };
    // Se a janela não desenhar (minimizada), resolve com o que houver.
    const guard = setTimeout(() => finish(performance.now()), duration * 2 + 500);
    function tick(now) {
      frames += 1;
      if (now - start < duration) {
        requestAnimationFrame(tick);
      } else {
        clearTimeout(guard);
        finish(now);
      }
    }
    requestAnimationFrame(tick);
  });
}

function fmtFps(value) {
  return `${Number(value || 0).toFixed(1).replace('.', ',')} FPS`;
}

async function measureAndApplyBoost() {
  if (state.actions.has('boost_measure')) return;
  state.actions.add('boost_measure');
  setActionButtons('boost_measure', true, ACTION_LABELS.boost_measure);
  try {
    // Mede com o modo desligado e depois ligado, nas mesmas condições.
    settings.performance_mode = false;
    applySettings();
    await new Promise((resolve) => setTimeout(resolve, 350));
    const before = await measureFps(1200);
    settings.performance_mode = true;
    applySettings();
    await new Promise((resolve) => setTimeout(resolve, 350));
    const after = await measureFps(1200);
    const gain = before.fps > 0 ? ((after.fps - before.fps) / before.fps) * 100 : 0;
    setText('boost-fps-before', fmtFps(before.fps));
    setText('boost-fps-after', fmtFps(after.fps));
    setText('boost-fps-gain', `${gain >= 0 ? '+' : ''}${gain.toFixed(1).replace('.', ',')}%`);
    await persistSettings({ performance_mode: true });
    toast(
      `Modo desempenho ativado: ${gain >= 0 ? '+' : ''}${gain.toFixed(1).replace('.', ',')}% de FPS na medição.`,
      gain >= 0 ? 'success' : 'info',
    );
  } finally {
    state.actions.delete('boost_measure');
    setActionButtons('boost_measure', false);
  }
}

async function measureLatency() {
  if (!state.api || state.actions.has('boost_latency')) return;
  state.actions.add('boost_latency');
  setActionButtons('boost_latency', true, ACTION_LABELS.boost_latency);
  setList('boost-ping-targets', skeletonLines(2));
  setList('boost-dns', skeletonLines(2));
  try {
    const result = await state.api.boost_latency();
    if (!result?.ok) {
      const message = result?.message || 'Não foi possível medir a latência.';
      toast(message, 'error');
      setList('boost-ping-targets', emptyBox(message));
      setList('boost-dns', '');
      return;
    }
    const ping = result.ping || {};
    setText('boost-ping-avg', `${ping.avg_ms ?? '–'} ms`);
    setText('boost-ping-range', `${ping.min_ms ?? '–'} / ${ping.max_ms ?? '–'} ms`);
    setText('boost-ping-jitter', `${ping.jitter_ms ?? '–'} ms`);
    const targets = ping.targets || [];
    setList(
      'boost-ping-targets',
      targets.length
        ? targets
            .map(
              (item) => `<div class="disk">
        <div class="disk-head"><span class="disk-name">${esc(item.name)}</span><span class="disk-pct">${item.avg_ms} ms</span></div>
        <div class="disk-meta"><span>${esc(item.host)}</span><span>mín ${item.min_ms} · máx ${item.max_ms} ms</span></div>
      </div>`,
            )
            .join('')
        : emptyBox('Nenhum alvo respondeu.'),
    );
    const dns = result.dns || {};
    const dnsItems = dns.items || [];
    setList(
      'boost-dns',
      dnsItems.length
        ? dnsItems
            .map(
              (item) => `<div class="disk">
        <div class="disk-head"><span class="disk-name">${esc(item.name)}</span><span class="disk-pct">${item.ms !== null && item.ms !== undefined ? `${item.ms} ms` : 'sem resposta'}</span></div>
        <div class="disk-meta"><span>${esc(item.server)}</span><span>${dns.fastest && dns.fastest.server === item.server ? 'mais rápido agora' : 'DNS público'}</span></div>
      </div>`,
            )
            .join('')
        : emptyBox('DNS não respondeu.'),
    );
    const current = (result.current_dns || []).map((item) => `${item.adapter}: ${item.servers}`).join(' · ');
    setText(
      'boost-dns-note',
      `DNS atual: ${current || 'não informado'}.${dns.fastest ? ` Mais rápido na medição: ${dns.fastest.name} (${dns.fastest.ms} ms).` : ''}`,
    );
  } catch (error) {
    toast(`Falha na medição: ${error}`, 'error');
  } finally {
    state.actions.delete('boost_latency');
    setActionButtons('boost_latency', false);
  }
}

async function loadBoost() {
  if (!state.api) return;
  setList('boost-system', skeletonLines(4));
  try {
    const status = await state.api.boost_system_status();
    renderBoostSystem(status);
  } catch (error) {
    setList('boost-system', emptyBox(`Falha: ${error}`));
  }
  loadRestoreCenter();
}

function renderBoostSystem(status) {
  const data = status || {};
  if (data.error && !data.visuals) {
    setList('boost-system', emptyBox(`Falha: ${data.error}`));
    return;
  }
  const visuals = data.visuals || [];
  const describe = (name) => {
    const item = visuals.find((entry) => entry.name === name);
    if (!item) return '–';
    return item.exists ? `${name} = ${item.value}` : `${name}: padrão`;
  };
  const power = data.power || {};
  const gameMode = data.game_mode || {};
  const backups = [
    data.has_backup ? 'efeitos visuais' : null,
    data.has_power_backup ? 'energia' : null,
    data.has_game_mode_backup ? 'Game Mode' : null,
  ].filter(Boolean);
  const rows = [
    ['Efeitos visuais', describe('VisualFXSetting')],
    ['Animações de janela', describe('MinAnimate')],
    ['Aero Peek', describe('EnableAeroPeek')],
    ['Plano de energia', power.name || '–'],
    ['Game Mode', gameMode.enabled === null || gameMode.enabled === undefined ? '–' : gameMode.enabled ? 'Ligado' : 'Desligado'],
    ['Backups disponíveis', backups.join(', ') || 'nenhum'],
  ];
  setList(
    'boost-system',
    rows
      .map(([label, value]) => `<div class="info"><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`)
      .join(''),
  );
  setText('boost-backup-chip', backups.length ? `backup: ${backups.join(' + ')}` : 'sem backup');
  const restore = document.querySelector('[data-action="boost_restore"]');
  if (restore) restore.disabled = backups.length === 0;
}

async function loadRestoreCenter() {
  if (!state.api) return;
  setList('restore-center', skeletonLines(3));
  try {
    const status = await state.api.restore_center_status();
    const items = status?.items || [];
    setList(
      'restore-center',
      items.length
        ? items.map(restoreRow).join('')
        : emptyBox('Nada para restaurar agora. Quando você aplicar Boost ou pôr uma inicialização em quarentena, o item aparece aqui.'),
    );
  } catch (error) {
    setList('restore-center', emptyBox(`Falha: ${error}`));
  }
}

function restoreRow(item) {
  return `<div class="info">
    <span>${esc(item.name)} <em class="muted">${esc(item.detail || '')}</em>${item.admin ? ' <span class="chip">admin</span>' : ''}</span>
    <button class="btn btn-ghost btn-xs" data-action="restore_item" data-id="${esc(item.id)}">
      <span class="btn-label">Restaurar</span>
    </button>
  </div>`;
}

async function loadAutoPlan() {
  if (!state.api) return;
  setList('auto-plan', skeletonLines(3));
  try {
    const plan = await state.api.auto_optimize_plan();
    renderAutoPlan(plan);
  } catch (error) {
    setList('auto-plan', emptyBox(`Falha: ${error}`));
  }
}

function renderAutoPlan(plan) {
  const recommendations = plan?.recommendations || [];
  if (!recommendations.length) {
    setList('auto-plan', emptyBox(plan?.summary || 'Nada urgente agora.'));
    return;
  }
  setList(
    'auto-plan',
    recommendations
      .map((rec) => {
        const control =
          rec.action === 'goto'
            ? `data-goto="${esc(rec.page)}"`
            : `data-action="${esc(rec.action)}"`;
        return `<div class="info">
          <span>
            <strong>${esc(rec.title)}</strong>
            <span class="chip">${esc(rec.risk)} risco</span>
            <em class="muted">${esc(rec.detail)}</em>
          </span>
          <button class="btn btn-ghost btn-xs" ${control}>
            <span class="btn-label">${rec.action === 'goto' ? 'Abrir' : 'Aplicar'}</span>
          </button>
        </div>`;
      })
      .join(''),
  );
}

/* -------------------------------------------------------------- assistente */
const TOUR_PAGES = [
  'dashboard',
  'limpeza',
  'memoria',
  'processos',
  'rede',
  'seguranca',
  'vpn',
  'benchmark',
  'boost',
  'melhoria',
  'configuracoes',
];

function mascotSvg() {
  return '<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#glyph-macaco"/></svg>';
}

function welcomeChat() {
  return {
    role: 'bot',
    source: 'rules',
    text:
      'Oi! Eu sou o Laren, o macaquinho do Open. Eu conheço todas as páginas do app e leio os dados reais da sua máquina. ' +
      'Pergunte algo, use os chips ou digite "ajuda".',
    suggestions: [
      { action: 'assistant_tour', label: 'Tour guiado' },
      { prompt: 'ajuda', label: 'Guia do app' },
    ],
  };
}

function pushChat(message) {
  state.chat.push(message);
  while (state.chat.length > 50) state.chat.shift();
}

function chatMessageHtml(message) {
  const isBot = message.role === 'bot';
  const suggestions = (message.suggestions || [])
    .map((item) => {
      if (item.goto) {
        return `<button class="btn btn-ghost btn-sm" data-goto="${esc(item.goto)}"><span class="btn-label">${esc(item.label)}</span></button>`;
      }
      if (item.prompt) {
        return `<button class="btn btn-ghost btn-sm" data-assistant-prompt="${esc(item.prompt)}"><span class="btn-label">${esc(item.label)}</span></button>`;
      }
      return `<button class="btn btn-ghost btn-sm" data-action="${esc(item.action)}"><span class="btn-label">${esc(item.label)}</span></button>`;
    })
    .join('');
  const tour = message.tour
    ? `<div class="tour-controls">
        <button class="btn btn-ghost btn-sm" data-tour="prev" ${message.tour.index === 0 ? 'disabled' : ''}><span class="btn-label">Anterior</span></button>
        <button class="btn btn-primary btn-sm" data-tour="next"><span class="btn-label">${message.tour.index + 1 >= message.tour.total ? 'Concluir' : 'Próximo'}</span></button>
        <button class="btn btn-ghost btn-sm" data-tour="exit"><span class="btn-label">Sair</span></button>
      </div>`
    : '';
  const source =
    isBot && message.source
      ? `<span class="chat-source">${message.source === 'ollama' ? `Ollama · ${esc(message.model || 'modelo local')}` : 'regras locais'}</span>`
      : '';
  return `<div class="chat-msg ${message.role}${message.pending ? ' pending' : ''}">
    ${isBot ? `<span class="chat-avatar" title="Laren - assistente do Open">${mascotSvg()}</span>` : ''}
    <div class="chat-bubble">
      <div class="chat-text">${esc(message.text).replace(/\n/g, '<br>')}</div>
      ${suggestions ? `<div class="chat-suggestions">${suggestions}</div>` : ''}
      ${tour}
      ${source}
    </div>
  </div>`;
}

function renderChat() {
  setList('assistant-chat', state.chat.map(chatMessageHtml).join(''));
  const chat = document.querySelector('.assistant-chat');
  if (chat) chat.scrollTop = chat.scrollHeight;
}

async function askAssistant(question) {
  if (!state.api || state.chatBusy) return;
  const input = document.getElementById('assistant-input');
  const text = String(question ?? input?.value ?? '').trim();
  if (!text) return;
  if (input && question === undefined) {
    input.value = '';
    resizeAssistantInput();
  }
  // últimas mensagens para o Laren continuar o assunto
  const history = state.chat
    .slice(-6)
    .filter((message) => !message.pending && message.text)
    .map((message) => ({ role: message.role, text: message.text }));
  pushChat({ role: 'user', text });
  pushChat({ role: 'bot', text: 'Pensando com os dados do PC…', pending: true });
  state.chatBusy = true;
  renderChat();
  try {
    const result = await state.api.assistant_ask(text, history);
    const last = state.chat[state.chat.length - 1];
    if (!last || last.role !== 'bot') return;
    last.pending = false;
    last.text = result?.text || result?.message || 'Não consegui responder agora.';
    last.source = result?.source || 'rules';
    last.model = result?.model || null;
    last.suggestions = result?.suggestions || [];
    setText(
      'assistant-engine',
      last.source === 'ollama' ? `Ollama · ${last.model || 'modelo local'}` : 'regras locais',
    );
    if (result?.ok === false) toast(last.text, 'error');
  } catch (error) {
    const last = state.chat[state.chat.length - 1];
    if (last && last.role === 'bot') {
      last.pending = false;
      last.text = `Falha ao responder: ${error}`;
    }
  } finally {
    state.chatBusy = false;
    renderChat();
  }
}

function clearChat() {
  state.chat = [];
  pushChat(welcomeChat());
  renderChat();
  toast('Conversa limpa.', 'success');
}

function resizeAssistantInput() {
  const input = document.getElementById('assistant-input');
  if (!input) return;
  input.style.height = 'auto';
  input.style.height = `${Math.min(input.scrollHeight || 38, 140)}px`;
}

async function ensureGuide() {
  if (state.guide) return state.guide;
  if (!state.api) return [];
  try {
    const result = await state.api.assistant_guide();
    state.guide = result?.pages || [];
  } catch (error) {
    state.guide = [];
  }
  return state.guide;
}

async function loadAssistente() {
  if (!state.chat.length) pushChat(welcomeChat());
  renderChat();
  ensureGuide();
  const input = document.getElementById('assistant-input');
  if (input) input.focus();
}

function showTourStep() {
  if (!state.tour) return;
  const { order, index } = state.tour;
  clearTourHighlight();
  const key = order[index];
  const navButton = document.querySelector(`.nav-item[data-page="${key}"]`);
  if (navButton) {
    navButton.classList.add('tour-highlight');
    navButton.scrollIntoView({ block: 'nearest' });
  }
  const page = (state.guide || []).find((item) => item.key === key) || { name: key };
  pushChat({
    role: 'bot',
    source: 'rules',
    text: `Tour ${index + 1}/${order.length} · ${page.name}\n${page.summary || page.short || ''}`,
    tour: { index, total: order.length },
  });
  renderChat();
}

async function startTour() {
  await ensureGuide();
  state.tour = { order: TOUR_PAGES.slice(), index: 0 };
  showTourStep();
}

function tourNext() {
  if (!state.tour) return;
  if (state.tour.index + 1 >= state.tour.order.length) {
    finishTour();
    return;
  }
  state.tour.index += 1;
  showTourStep();
}

function tourPrev() {
  if (!state.tour || state.tour.index === 0) return;
  state.tour.index -= 1;
  showTourStep();
}

function clearTourHighlight() {
  document.querySelectorAll('.nav-item.tour-highlight').forEach((item) => item.classList.remove('tour-highlight'));
}

function finishTour() {
  clearTourHighlight();
  state.tour = null;
  pushChat({
    role: 'bot',
    source: 'rules',
    text:
      'Tour concluído! Você viu as principais páginas. Tarefas seguras para começar: reanalisar a nota no Dashboard, ' +
      'limpar temporários na Limpeza (com confirmação), medir o DNS no Boost e conferir o Defender na Segurança.',
    suggestions: [
      { goto: 'dashboard', label: 'Abrir Dashboard' },
      { goto: 'limpeza', label: 'Ir para Limpeza' },
      { goto: 'boost', label: 'Medir no Boost' },
    ],
  });
  renderChat();
}

function tourExit() {
  clearTourHighlight();
  state.tour = null;
  pushChat({ role: 'bot', source: 'rules', text: 'Tour encerrado. É só pedir "Ensina" de novo quando quiser.' });
  renderChat();
}

/* ------------------------------------------------------- Laren pela tela */
let pageBubbleTimer = null;

function hidePageBubble() {
  const bubble = document.getElementById('mascot-bubble');
  if (bubble) bubble.hidden = true;
  if (pageBubbleTimer) {
    clearTimeout(pageBubbleTimer);
    pageBubbleTimer = null;
  }
}

async function showPageBubble(page) {
  if (!settings.mascot_explain || state.tour) return;
  const bubble = document.getElementById('mascot-bubble');
  if (!bubble) return;
  const guide = await ensureGuide();
  const entry = (guide || []).find((item) => item.key === page);
  if (!entry) return;
  setText('mascot-bubble-text', entry.short);
  bubble.dataset.page = page;
  bubble.classList.toggle('static', Boolean(settings.performance_mode));
  bubble.hidden = false;
  if (pageBubbleTimer) clearTimeout(pageBubbleTimer);
  pageBubbleTimer = setTimeout(hidePageBubble, 6000);
}

function anyModalOpen() {
  return Boolean(document.querySelector('.modal-backdrop:not([hidden]), [data-modal]:not([hidden])'));
}

function setupWalkingMascot() {
  const mascot = document.getElementById('walking-mascot');
  if (!mascot) return;
  const size = 60;
  const clampPosition = (valueX, valueY) => ({
    x: Math.max(8, Math.min(valueX, window.innerWidth - size - 8)),
    y: Math.max(8, Math.min(valueY, window.innerHeight - size - 8)),
  });
  const defaultPosition = () =>
    clampPosition(window.innerWidth - size - 28, window.innerHeight - size - 28);
  const savedX = Number(settings.mascot_x);
  const savedY = Number(settings.mascot_y);
  const saved =
    Number.isFinite(savedX) && savedX >= 0 && Number.isFinite(savedY) && savedY >= 0
      ? clampPosition(savedX, savedY)
      : defaultPosition();
  let x = saved.x;
  let y = saved.y;
  let dragging = false;
  let dragMoved = false;
  const place = (animate = true) => {
    mascot.classList.toggle('no-transition', !animate);
    mascot.style.transform = `translate3d(${x}px, ${y}px, 0)`;
    if (!animate) requestAnimationFrame(() => mascot.classList.remove('no-transition'));
  };
  place();
  const schedule = () => {
    setTimeout(step, 6000 + Math.random() * 4000);
  };
  const isClearSpot = (candidateX, candidateY) => {
    const element = document.elementFromPoint(candidateX + size / 2, candidateY + size / 2);
    if (!element) return true;
    return !element.closest('input, textarea, select, button, a, label, .btn, .toggle');
  };
  const step = () => {
    if (!settings.mascot_show || dragging || anyModalOpen() || document.hidden) {
      schedule();
      return;
    }
    const margin = 16;
    let targetX = x;
    let targetY = y;
    for (let attempt = 0; attempt < 10; attempt += 1) {
      const candidateX = margin + Math.random() * Math.max(1, window.innerWidth - size - margin * 2);
      const candidateY = margin + Math.random() * Math.max(1, window.innerHeight - size - margin * 2);
      if (!isClearSpot(candidateX, candidateY)) continue;
      targetX = candidateX;
      targetY = candidateY;
      break;
    }
    mascot.classList.toggle('flip', targetX < x);
    ({ x, y } = clampPosition(targetX, targetY));
    place();
    schedule();
  };
  // Arrasto com pointer events (mouse e toque): pausa a andada e salva no fim.
  let startPointer = { x: 0, y: 0 };
  let startPosition = { x: 0, y: 0 };
  mascot.addEventListener('pointerdown', (event) => {
    if (typeof event.button === 'number' && event.button !== 0) return;
    dragging = true;
    dragMoved = false;
    startPointer = { x: event.clientX, y: event.clientY };
    startPosition = { x, y };
    mascot.classList.add('dragging');
    try {
      mascot.setPointerCapture(event.pointerId);
    } catch (error) {
      /* captura é opcional */
    }
    event.preventDefault();
  });
  mascot.addEventListener('pointermove', (event) => {
    if (!dragging) return;
    const deltaX = event.clientX - startPointer.x;
    const deltaY = event.clientY - startPointer.y;
    if (Math.abs(deltaX) + Math.abs(deltaY) > 4) dragMoved = true;
    ({ x, y } = clampPosition(startPosition.x + deltaX, startPosition.y + deltaY));
    place(false);
  });
  const endDrag = (event) => {
    if (!dragging) return;
    dragging = false;
    mascot.classList.remove('dragging');
    try {
      mascot.releasePointerCapture(event.pointerId);
    } catch (error) {
      /* já liberado */
    }
    if (dragMoved) persistSettings({ mascot_x: Math.round(x), mascot_y: Math.round(y) });
  };
  mascot.addEventListener('pointerup', endDrag);
  mascot.addEventListener('pointercancel', endDrag);
  mascot.addEventListener('click', () => {
    if (dragMoved) {
      dragMoved = false;
      return;
    }
    if (state.api) navigate('assistente');
  });
  window.addEventListener('laren-reset', () => {
    ({ x, y } = defaultPosition());
    place();
  });
  window.addEventListener('resize', () => {
    ({ x, y } = clampPosition(x, y));
    place();
  });
  schedule();
}

/* --------------------------------------------------------------- Ollama */
async function loadOllamaModels() {
  if (!state.api) return;
  const select = document.getElementById('setting-ollama-model');
  if (!select) return;
  const inputUrl = document.getElementById('setting-ollama-url');
  const url = (inputUrl?.value || settings.ollama_url || '').trim();
  if (!url) {
    setText('ollama-state', 'Sem servidor configurado (o Laren usa só as regras locais).');
    select.innerHTML = '<option value="">(nenhum modelo)</option>';
    return;
  }
  setText('ollama-state', 'Consultando o Ollama…');
  try {
    const result = await state.api.ollama_models(url);
    const models = result?.models || [];
    select.innerHTML = [
      '<option value="">(nenhum modelo)</option>',
      ...models.map((item) => `<option value="${esc(item.name)}">${esc(item.name)}</option>`),
    ].join('');
    if (settings.ollama_model && models.some((item) => item.name === settings.ollama_model)) {
      select.value = settings.ollama_model;
    }
    setText(
      'ollama-state',
      result?.ok ? `${models.length} modelo(s) encontrado(s) no Ollama.` : result?.error || 'Ollama indisponível.',
    );
  } catch (error) {
    setText('ollama-state', `Falha ao consultar o Ollama: ${error}`);
  }
}

async function ensureGameBar() {
  if (!state.api) return;
  try {
    const result = await state.api.game_bar_ensure();
    toast(result?.message || 'Game Bar verificado.', result?.ok ? 'success' : 'info');
  } catch (error) {
    toast(`Não foi possível ativar o Game Bar: ${error}`, 'error');
  }
}

/* ------------------------------------------------- overlay do Turbo (FPS) */
function startOverlayFpsReporting() {
  if (state.overlayFpsRunning || !state.api) return;
  state.overlayFpsRunning = true;
  const loop = async () => {
    if (!state.overlayFpsRunning || !state.api) return;
    const measured = await measureFps(1000);
    try {
      const result = await state.api.overlay_fps(measured.fps);
      if (!result?.active) {
        stopOverlayFpsReporting();
        return;
      }
    } catch (error) {
      stopOverlayFpsReporting();
      return;
    }
    if (state.overlayFpsRunning) state.overlayFpsTimer = setTimeout(loop, 150);
  };
  state.overlayFpsTimer = setTimeout(loop, 0);
}

function stopOverlayFpsReporting() {
  state.overlayFpsRunning = false;
  if (state.overlayFpsTimer) clearTimeout(state.overlayFpsTimer);
  state.overlayFpsTimer = null;
}

/* ------------------------------------------------------------ CT Debloat */
async function loadCtDebloat() {
  if (!state.api) return;
  setList('ct-checklist', skeletonLines(4));
  try {
    const result = await state.api.ct_steps();
    state.ctSteps = result?.steps || [];
    state.ctDone = new Set(result?.checklist || []);
    renderCtChecklist();
  } catch (error) {
    setList('ct-checklist', emptyBox(`Falha: ${error}`));
  }
}

function renderCtChecklist() {
  const steps = state.ctSteps || [];
  const done = state.ctDone || new Set();
  setList(
    'ct-checklist',
    steps.length
      ? steps
          .map(
            (step, index) => `<label class="ct-check ${done.has(step.key) ? 'done' : ''}">
        <input type="checkbox" data-ct-step="${esc(step.key)}" ${done.has(step.key) ? 'checked' : ''}>
        <span>${index + 1}. ${esc(step.text)}</span>
      </label>`,
          )
          .join('')
      : emptyBox('Nenhum passo disponível.'),
  );
  setText('ct-checklist-count', `${done.size}/${steps.length}`);
}

async function toggleCtStep(key, checked) {
  if (!state.ctDone) state.ctDone = new Set();
  if (checked) state.ctDone.add(key);
  else state.ctDone.delete(key);
  renderCtChecklist();
  try {
    await state.api.update_settings({ ct_debloat_checklist: Array.from(state.ctDone) });
  } catch (error) {
    toast(`Não foi possível salvar o checklist: ${error}`, 'error');
  }
}

function setupAssistant() {
  document.addEventListener('click', (event) => {
    const chip = event.target.closest('[data-assistant-prompt]');
    if (chip) {
      askAssistant(chip.dataset.assistantPrompt || '');
      return;
    }
    const tour = event.target.closest('[data-tour]');
    if (tour) {
      const mode = tour.dataset.tour;
      if (mode === 'next') tourNext();
      else if (mode === 'prev') tourPrev();
      else tourExit();
    }
  });
  document.addEventListener('change', (event) => {
    const step = event.target.closest('[data-ct-step]');
    if (step) toggleCtStep(step.dataset.ctStep, step.checked);
  });
  const input = document.getElementById('assistant-input');
  if (input) {
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        askAssistant();
      }
    });
    input.addEventListener('input', resizeAssistantInput);
  }
}

/* ---------------------------------------------------------------- filmes */
async function loadFilmes() {
  if (!state.api) return;
  setList('movie-services', skeletonLines(2));
  try {
    const result = await state.api.movie_services();
    state.movieServices = result?.items || [];
    if (!state.movieServices.some((item) => item.key === state.movieService)) {
      state.movieService = state.movieServices[0]?.key || 'netflix';
    }
    renderMovieServices();
    renderMovieHistory();
  } catch (error) {
    setList('movie-services', emptyBox(`Falha: ${error}`));
  }
}

function renderMovieServices() {
  const services = state.movieServices || [];
  setList(
    'movie-services',
    services.length
      ? services
          .map(
            (item) => `<button class="service-pill ${item.key === state.movieService ? 'active' : ''}" data-movie-service="${esc(item.key)}" style="--service-color:${esc(item.color)}">
        <span class="service-badge">${esc(item.initial)}</span>
        <span>${esc(item.name)}${item.deprecated ? ' (descontinuado)' : ''}${item.installed ? ' · app' : ''}</span>
      </button>`,
          )
          .join('')
      : emptyBox('Nenhum serviço disponível.'),
  );
}

async function sendMovieSearch(title, service) {
  if (!state.api) return;
  const input = document.getElementById('movie-input');
  const name = String(title ?? input?.value ?? '').trim();
  if (!name) return;
  if (title === undefined && input) input.value = '';
  const chosen = service || state.movieService;
  const embedded = Boolean(document.getElementById('movie-embedded')?.checked);
  setText('movie-reply', `Procurando "${name}"…`);
  try {
    const result = await state.api.movie_search(chosen, name, embedded);
    setText('movie-reply', result?.message || 'Não consegui abrir a busca.');
    if (result?.ok) {
      state.movieHistory = [
        { service: chosen, serviceName: result.service, title: name },
        ...(state.movieHistory || []).filter((item) => !(item.service === chosen && item.title === name)),
      ].slice(0, 5);
      renderMovieHistory();
    } else {
      toast(result?.message || 'Falha na busca.', 'error');
    }
  } catch (error) {
    setText('movie-reply', `Falha ao abrir a busca: ${error}`);
  }
}

function renderMovieHistory() {
  setList(
    'movie-history',
    (state.movieHistory || [])
      .map(
        (item, index) =>
          `<button class="chip-btn" data-movie-history="${index}">${esc(item.title)} · ${esc(item.serviceName)}</button>`,
      )
      .join(''),
  );
}

function setupFilmes() {
  document.addEventListener('click', (event) => {
    const service = event.target.closest('[data-movie-service]');
    if (service) {
      state.movieService = service.dataset.movieService;
      renderMovieServices();
      return;
    }
    const history = event.target.closest('[data-movie-history]');
    if (history) {
      const item = (state.movieHistory || [])[Number(history.dataset.movieHistory)];
      if (item) sendMovieSearch(item.title, item.service);
    }
  });
  const input = document.getElementById('movie-input');
  if (input) {
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        sendMovieSearch();
      }
    });
  }
}

/* ------------------------------------------------------ certificado do EXE */
async function loadIntegrity() {
  if (!state.api) return;
  try {
    const info = await state.api.integrity_info();
    setText('integrity-file', info.file_name || '–');
    setText('integrity-version', info.version || '–');
    setText('integrity-date', info.build_date || '–');
    setText('integrity-hash', info.sha256 || '–');
    if (info.explain) setText('integrity-explain', info.explain);
  } catch (error) {
    setText('integrity-explain', `Falha ao ler o certificado: ${error}`);
  }
}

async function checkIntegrity() {
  if (!state.api) return;
  await withBusy('integrity_check', async () => {
    const result = await state.api.integrity_check();
    const seal = result?.seal || {};
    const badge = document.getElementById('integrity-seal');
    if (badge) {
      badge.className = `vpn-status ${seal.status === 'clean' ? 'on' : seal.status === 'warn' ? 'warn' : 'off'}`;
      badge.textContent = seal.label || 'não consultado';
    }
    setText('integrity-explain', [seal.label, seal.detail].filter(Boolean).join(' - ') || '');
    const engines = result?.report?.engines || [];
    setList(
      'integrity-engines',
      engines.length
        ? engines
            .map(
              (item) => `<div class="disk">
        <div class="disk-head"><span class="disk-name">${esc(item.engine)}</span><span class="vpn-status off">${esc(item.result)}</span></div>
      </div>`,
            )
            .join('')
        : emptyBox(
            result?.has_key
              ? result?.report?.known === false
                ? 'Ainda não analisado no VirusTotal - abra o link e envie.'
                : 'Sem detecções para mostrar.'
              : 'Sem chave do VirusTotal: o link abre o relatório público (configure a chave em Configurações para ver o resumo aqui).',
          ),
    );
    toast(seal.label || 'Consulta concluída.', seal.status === 'warn' ? 'info' : 'success');
  });
}

async function copyIntegrityHash() {
  const hash = document.querySelector('[data-bind="integrity-hash"]')?.textContent?.trim() || '';
  if (!hash || hash === '–') {
    toast('Hash indisponível.', 'error');
    return;
  }
  const result = await state.api.copy_text(hash);
  report(result || { ok: true, message: 'Copiado.' });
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

/* -------------------------------------------------------------- jogos (Hydra) */
async function loadJogos(force = false) {
  if (!state.api) return;
  setList('platform-games', skeletonLines(3));
  setText('games-count', '…');
  try {
    const [hydraInfo, steamInfo] = await Promise.all([
      state.api.hydra_games(Boolean(force)),
      state.api.steam_games().catch(() => null),
    ]);
    state.games = hydraInfo?.games || [];
    state.steamGames = steamInfo?.games || [];
    state.steamFound = Boolean(steamInfo?.found);
    renderPlatformGames();
    loadGameCovers();
    loadSteamIcons();
  } catch (error) {
    setList('platform-games', emptyBox(`Falha ao ler a biblioteca: ${error}`));
    setText('games-count', '–');
  }
  loadPresentmonNote();
}

function gameCard(game) {
  return `<article class="game-card">
    <div class="game-cover" data-cover-shop="${esc(game.shop)}" data-cover-id="${esc(game.object_id)}">
      ${game.cover ? '<img alt="" loading="lazy">' : `<span>${esc((game.title || '?').slice(0, 1).toUpperCase())}</span>`}
    </div>
    <strong class="game-title" title="${esc(game.title)}">${esc(game.title)}</strong>
    <span class="game-meta">${esc(game.shop)}${game.playtime_minutes ? ` · ${Math.round(game.playtime_minutes / 60)} h` : ''}${game.favorite ? ' · ★' : ''}</span>
    <span class="game-exe" title="${esc(game.executable || '')}">${game.executable ? esc(shortPath(game.executable)) : 'executável não conhecido'}</span>
    <div class="game-actions">
      <button class="btn btn-ghost btn-xs" data-action="hydra_turbo"><span class="btn-label">Boost</span></button>
      <button class="btn btn-primary btn-xs" data-action="hydra_play" data-exe="${esc(game.executable)}" ${game.executable ? '' : 'disabled'}><span class="btn-label">Jogar</span></button>
      <button class="btn btn-ghost btn-xs" data-action="game_fps_start" data-platform="hydra" data-name="${esc(game.title)}" data-exe="${esc(game.executable)}" title="Jogar com FPS: inicia o jogo e mede o FPS real" ${game.executable ? '' : 'disabled'}><span class="btn-label">FPS ▶</span></button>
      <button class="btn btn-ghost btn-xs" data-action="game_estimate" data-name="${esc(game.title)}" data-exe="${esc(game.executable)}" title="Estimar FPS pelas suas peças"><span class="btn-label">Estimar</span></button>
    </div>
  </article>`;
}

function steamGameCard(game) {
  return `<article class="game-card">
    <div class="game-cover" data-steam-icon="${esc(game.appid)}">
      ${game.icon ? '<img alt="" loading="lazy">' : `<span>${esc((game.name || '?').slice(0, 1).toUpperCase())}</span>`}
    </div>
    <strong class="game-title" title="${esc(game.name)}">${esc(game.name)}</strong>
    <span class="game-meta">Steam · ${fmtBytes(game.size)}</span>
    <span class="game-exe" title="${esc(game.install_dir || '')}">${game.install_dir ? esc(shortPath(game.install_dir)) : 'pasta não informada'}</span>
    <div class="game-actions">
      <button class="btn btn-ghost btn-xs" data-action="hydra_turbo"><span class="btn-label">Boost</span></button>
      <button class="btn btn-primary btn-xs" data-action="steam_play" data-appid="${esc(game.appid)}"><span class="btn-label">Jogar</span></button>
      <button class="btn btn-ghost btn-xs" data-action="game_fps_start" data-platform="steam" data-appid="${esc(game.appid)}" data-name="${esc(game.name)}" data-install-dir="${esc(game.install_dir || '')}" title="Jogar com FPS: inicia o jogo e mede o FPS real"><span class="btn-label">FPS ▶</span></button>
      <button class="btn btn-ghost btn-xs" data-action="game_estimate" data-appid="${esc(game.appid)}" data-name="${esc(game.name)}" title="Estimar FPS pelas suas peças"><span class="btn-label">Estimar</span></button>
    </div>
  </article>`;
}

function renderPlatformGames() {
  const filter = state.gamesFilter.trim().toLowerCase();
  const steam = state.gamePlatform === 'steam';
  const source = steam ? state.steamGames || [] : state.games || [];
  const games = filter
    ? source.filter((game) => String(steam ? game.name : game.title).toLowerCase().includes(filter))
    : source;
  setList(
    'platform-games',
    games.length
      ? games.map(steam ? steamGameCard : gameCard).join('')
      : emptyBox(
          steam
            ? state.steamFound === false
              ? 'Steam não encontrada nesta máquina.'
              : 'Nenhum jogo da Steam encontrado.'
            : 'Nenhum jogo encontrado.',
        ),
  );
  setText('games-count', `${games.length} jogo${games.length === 1 ? '' : 's'}`);
  setText(
    'games-source',
    steam
      ? 'Leitura somente leitura da biblioteca instalada da Steam (libraryfolders.vdf + appmanifest). O Open nunca altera os arquivos da Steam.'
      : 'Leitura somente leitura da biblioteca do Hydra Launcher (LevelDB copiado para uma pasta temporária). O Open nunca escreve nos arquivos do Hydra.',
  );
  setText(
    'games-note',
    steam
      ? state.steamFound === false
        ? 'Steam não encontrada nesta máquina.'
        : `Steam: ${(state.steamGames || []).length} item(ns) instalado(s).`
      : `${(state.games || []).length} jogo(s) na biblioteca do Hydra.`,
  );
  document.querySelectorAll('[data-platform-only]').forEach((element) => {
    element.hidden = element.dataset.platformOnly !== state.gamePlatform;
  });
  document.querySelectorAll('[data-game-platform]').forEach((button) => {
    button.classList.toggle('active', button.dataset.gamePlatform === state.gamePlatform);
  });
}

async function loadGameCovers() {
  if (!state.api) return;
  const nodes = [...document.querySelectorAll('[data-cover-shop]')].filter(
    (node) => node.querySelector('img') && !node.dataset.coverDone,
  );
  for (const node of nodes.slice(0, 80)) {
    node.dataset.coverDone = '1';
    try {
      const cover = await state.api.hydra_cover(node.dataset.coverShop, node.dataset.coverId);
      if (cover?.found && cover.data_uri) node.querySelector('img').src = cover.data_uri;
    } catch (error) {
      /* capa é opcional */
    }
  }
}

async function loadSteamIcons() {
  if (!state.api) return;
  const nodes = [...document.querySelectorAll('[data-steam-icon]')].filter(
    (node) => node.querySelector('img') && !node.dataset.iconDone,
  );
  for (const node of nodes.slice(0, 80)) {
    node.dataset.iconDone = '1';
    try {
      const icon = await state.api.steam_icon(node.dataset.steamIcon);
      if (icon?.found && icon.data_uri) node.querySelector('img').src = icon.data_uri;
    } catch (error) {
      /* ícone é opcional */
    }
  }
}

async function showEstimate(appid, name, executable = '') {
  const card = document.getElementById('fps-estimate-card');
  if (!card || !state.api) return;
  state.estimateTarget = { appid: appid || '', name: name || '', executable };
  card.hidden = false;
  setText('estimate-game', name || 'jogo');
  setList('estimate-presets', skeletonLines(3));
  setText('estimate-power', 'Medindo o poder do PC (benchmark interno)…');
  setText('estimate-weight', 'Peso: calculando…');
  setList('estimate-notes', '');
  updateEstimateActions(state.estimateTarget);
  card.scrollIntoView({ block: 'start', behavior: 'smooth' });
  try {
    const weight = document.getElementById('estimate-weight')?.value || 'auto';
    const result = await state.api.steam_fps_estimate(appid || '', name || '', weight);
    renderEstimate(result);
  } catch (error) {
    setList('estimate-presets', emptyBox(`Falha na estimativa: ${error}`));
  }
}

function updateEstimateActions(target) {
  const play = document.querySelector('#fps-estimate-card [data-action="steam_play"], #fps-estimate-card [data-action="hydra_play"]');
  if (!play) return;
  if (target.appid) {
    play.dataset.action = 'steam_play';
    play.dataset.appid = target.appid;
    delete play.dataset.exe;
    play.disabled = false;
  } else {
    play.dataset.action = 'hydra_play';
    play.dataset.exe = target.executable || '';
    delete play.dataset.appid;
    play.disabled = !target.executable;
  }
}

function renderEstimate(result) {
  if (!result) return;
  if (!result.known) {
    setList('estimate-presets', emptyBox(result.message || 'Sem dados para este jogo.'));
    setText('estimate-power', '');
    setText('estimate-weight', 'Peso: desconhecido - escolha um peso acima');
    setList('estimate-notes', '');
    return;
  }
  setList(
    'estimate-presets',
    (result.presets || [])
      .map(
        (preset) => `<div class="fps-preset">
      <span class="fps-preset-label">${esc(preset.label)}</span>
      <strong class="fps-preset-range">${preset.low}-${preset.high} fps</strong>
      <div class="fps-bar"><div class="fps-fill ${preset.tone}" style="width:${Math.min(100, (preset.fps / 140) * 100)}%"></div></div>
    </div>`,
      )
      .join(''),
  );
  const power = result.power || {};
  setText(
    'estimate-power',
    `PC: ${power.cpu || 'CPU'} · ${power.gpu || 'GPU'} · ${fmtBytes(power.ram_total || 0)} · poder ${power.score ?? '–'}/100 (benchmark CPU ${power.cpu_multi ?? '–'} ops/s)`,
  );
  setText('estimate-weight', `Peso do jogo: ${result.weight_label || '–'}`);
  setList('estimate-notes', (result.notes || []).map((note) => `<li>${esc(note)}</li>`).join(''));
}

function updateFpsCapture(status) {
  const data = status || {};
  const badge = document.getElementById('fps-capture-state');
  if (badge) {
    badge.className = `vpn-status ${data.running ? 'warn' : data.summary?.ok ? 'on' : 'off'}`;
    badge.textContent = data.running ? 'capturando' : data.summary ? 'concluído' : 'parado';
  }
  setText('fps-live', data.fps ?? '–');
  setText('fps-low', data.low1 ?? '–');
  setText('fps-max', data.max ?? '–');
  setText('fps-game', data.game || '–');
  if (data.error) {
    setText('fps-note', `Erro: ${data.error}`);
  } else if (data.summary) {
    const summary = data.summary;
    setText(
      'fps-note',
      summary.ok
        ? `Resumo: média ${summary.avg_fps} fps · 1% low ${summary.low1_fps} · máx ${summary.max_fps} · ${summary.frames} quadros em ${summary.seconds} s (${summary.game}).`
        : `A captura terminou sem dados: ${summary.error || 'erro desconhecido'}.`,
    );
  } else if (data.running) {
    setText(
      'fps-note',
      `Capturando ${data.process ? `(${data.process}, PID ${data.pid})` : '(procurando o processo…)'} há ${data.elapsed || 0}s.`,
    );
  }
}

function startFpsPolling() {
  if (state.gameCaptureTimer) return;
  state.gameCaptureTimer = setInterval(async () => {
    if (!state.api) return;
    try {
      const status = await state.api.game_fps_status();
      updateFpsCapture(status);
      if (!status?.running) {
        clearInterval(state.gameCaptureTimer);
        state.gameCaptureTimer = null;
      }
    } catch (error) {
      /* ignora falha de polling */
    }
  }, 2000);
}

async function loadPresentmonNote() {
  if (!state.api) return;
  try {
    const status = await state.api.presentmon_status();
    setText(
      'presentmon-note',
      status?.installed
        ? `PresentMon: ${shortPath(status.path || '')}${status.admin ? '' : ' · sem privilégios de administrador (a captura pode falhar)'}`
        : `PresentMon não instalado. Instale com: ${status?.install_hint || 'winget install --id Intel.PresentMon -e'}`,
    );
  } catch (error) {
    setText('presentmon-note', `PresentMon: falha ao detectar (${error})`);
  }
}

function setupJogos() {
  document.addEventListener('click', (event) => {
    const platform = event.target.closest('[data-game-platform]');
    if (platform) {
      state.gamePlatform = platform.dataset.gamePlatform;
      renderPlatformGames();
      loadSteamIcons();
      loadGameCovers();
    }
  });
  const weight = document.getElementById('estimate-weight');
  if (weight) {
    weight.addEventListener('change', () => {
      if (state.estimateTarget) {
        showEstimate(state.estimateTarget.appid, state.estimateTarget.name, state.estimateTarget.executable);
      }
    });
  }
}

/* ------------------------------------------------------------- atualizações */
function compareVersions(current, latest) {
  const toParts = (value) => String(value || '').match(/\d+/g)?.map(Number) || [0];
  const left = toParts(current);
  const right = toParts(latest);
  const length = Math.max(left.length, right.length);
  for (let index = 0; index < length; index += 1) {
    const a = left[index] || 0;
    const b = right[index] || 0;
    if (a !== b) return a < b ? -1 : 1;
  }
  return 0;
}

function loadUpdateCache() {
  if (!settings.update_last_tag) return;
  const latest = String(settings.update_last_tag);
  setText('update-chip', `em cache: ${latest}`);
  setText(
    'update-status',
    `Última verificação: ${latest}${settings.update_last_check ? ` em ${String(settings.update_last_check).replace('T', ' ')}` : ''}. Clique para verificar de novo.`,
  );
}

async function checkForUpdates() {
  await withBusy('update_check', async () => {
    setText('update-chip', 'consultando…');
    const result = await state.api.check_updates(false);
    if (!result?.ok) {
      setText('update-chip', 'falhou');
      setText('update-status', result?.message || 'Não foi possível verificar agora.');
      toast(result?.message || 'Não foi possível verificar atualizações.', 'error');
      return;
    }
    const current = result.current || '?';
    const latest = result.version || '?';
    const date = result.published_at ? new Date(result.published_at).toLocaleDateString('pt-BR') : '';
    setText('update-chip', result.cached ? 'verificação em cache' : 'verificado agora');
    const download = document.querySelector('[data-action="update_download"]');
    const release = document.querySelector('[data-action="update_open_release"]');
    if (result.update_available) {
      setText('update-status', `Você está na v${current} - a mais recente é v${latest}${date ? ` (${date})` : ''}.`);
      setList(
        'update-notes',
        `<div class="disk">
          <div class="disk-head"><span class="disk-name">Notas da release</span><span class="disk-pct">v${esc(latest)}</span></div>
          <div class="disk-meta"><span>${esc((result.body || 'Sem notas.').slice(0, 600)).replace(/\n/g, '<br>')}</span></div>
        </div>`,
      );
    } else {
      setText('update-status', 'Você já está na versão mais recente ✔');
      setList('update-notes', '');
    }
    if (download) download.hidden = !result.update_available;
    if (release) release.hidden = !result.html_url;
  });
}

async function downloadUpdate() {
  await withBusy('update_download', async () => {
    setText('update-progress', 'Baixando…');
    const timer = setInterval(async () => {
      try {
        const progress = await state.api.update_download_progress();
        if (progress?.total) {
          const percent = Math.min(100, Math.round((progress.read / progress.total) * 100));
          setText('update-progress', `Baixando: ${percent}% (${fmtBytes(progress.read)} de ${fmtBytes(progress.total)})`);
        } else if (progress?.running) {
          setText('update-progress', `Baixando: ${fmtBytes(progress.read)}…`);
        }
      } catch (error) {
        /* progresso é opcional */
      }
    }, 1000);
    try {
      const result = await state.api.download_update();
      if (result?.ok) {
        setText('update-progress', result.message || '');
        toast(result.message || 'Atualização baixada.', 'success');
        const install = document.querySelector('[data-action="update_install"]');
        if (install) install.hidden = false;
        setList(
          'update-notes',
          `<div class="disk">
            <div class="disk-head"><span class="disk-name">Atualização baixada</span><span class="vpn-status on">pronta</span></div>
            <div class="disk-meta"><span>${esc(result.path || '')}</span><button class="btn btn-ghost btn-xs" data-action="open_download_folder" data-path="${esc(result.path || '')}"><span class="btn-label">Abrir pasta</span></button></div>
          </div>`,
        );
      } else {
        setText('update-progress', result?.message || 'Falha no download.');
        toast(result?.message || 'Falha no download.', 'error');
        const release = document.querySelector('[data-action="update_open_release"]');
        if (release) release.hidden = false;
      }
    } finally {
      clearInterval(timer);
    }
  });
}

async function installUpdate() {
  if (!window.confirm('Instalar a atualização agora?\n\nO app vai fechar, trocar o EXE e reabrir sozinho na nova versão.')) return;
  await withBusy('update_install', async () => {
    const result = await state.api.install_update();
    if (result?.ok) {
      setText('update-progress', result.message || 'Fechando para atualizar…');
      toast(result.message || 'Fechando para atualizar…', 'success');
    } else {
      setText('update-progress', result?.message || 'Falha ao instalar.');
      toast(result?.message || 'Falha ao instalar.', 'error');
    }
  });
}

async function chooseHydraDb() {
  await withBusy('hydra_choose_db', async () => {
    const result = await state.api.hydra_choose_db();
    if (result?.ok) {
      toast(result.message, 'success');
      await loadJogos(true);
    } else {
      toast(result?.message || 'Seleção cancelada.', 'info');
    }
  });
}

/* -------------------------------------------------------------- melhoria */
function upgradeStoreRow(store, term) {
  return `<div class="store-row">
    <div class="store-info">
      <strong>${esc(store.name)}</strong>
      <span>${esc(store.profile)} · ${esc(store.cheap_note)}</span>
    </div>
    <button class="btn btn-ghost btn-xs" data-action="open_store" data-store="${esc(store.key)}" data-term="${esc(term)}">
      <span class="btn-label">Buscar</span>
    </button>
  </div>`;
}

function upgradeBlock(item) {
  return `<div class="upgrade-item">
    <div class="upgrade-head">
      <strong>${esc(item.title)}</strong>
      <span class="price">R$ ${item.price_low}–${item.price_high} <em>estimativa dez/2026</em></span>
    </div>
    <p class="muted">Ganho esperado: ${esc(item.gain)}</p>
    <div class="store-grid">${(item.stores || []).map((store) => upgradeStoreRow(store, item.search)).join('')}</div>
    <button class="btn btn-ghost btn-xs" data-action="open_all_stores" data-term="${esc(item.search)}">
      <span class="btn-label">Abrir todas as buscas</span>
    </button>
  </div>`;
}

function renderUpgradeHardware(hardware) {
  const cpu = hardware.cpu || {};
  const memory = hardware.memory || {};
  const systemDisk = hardware.system_disk || {};
  const gpus = (hardware.gpus || []).map((gpu) => `${gpu.name}${gpu.integrated ? ' (integrada)' : ' (dedicada)'}`).join(' · ');
  const modules = (memory.modules || [])
    .map((module) => `${fmtBytes(module.capacity)} ${module.type}${module.speed ? ` ${module.speed} MHz` : ''}`)
    .join(' · ');
  const rows = [
    ['CPU', cpu.name ? `${cpu.name} (${cpu.cores}C/${cpu.threads}T${cpu.ghz ? `, ${String(cpu.ghz).replace('.', ',')} GHz` : ''})` : '–'],
    ['GPU', gpus || '–'],
    ['RAM total', fmtBytes(memory.total)],
    ['Módulos', modules || '–'],
    ['Placa-mãe', hardware.board || '–'],
    ['Disco do sistema', `${systemDisk.media || 'tipo desconhecido'}${systemDisk.health ? ` · ${systemDisk.health}` : ''}`],
  ];
  setList(
    'upgrade-hardware',
    rows.map(([label, value]) => `<div class="info"><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`).join(''),
  );
}

function renderUpgradeIssues(issues) {
  setList(
    'upgrade-issues',
    issues.length
      ? issues
          .map(
            (issue) => `<li class="threat heuristic ${issue.severity === 'alta' ? 'alto' : issue.severity === 'media' ? 'medio' : 'info'}">
        <span class="risk-badge ${issue.severity === 'alta' ? 'alto' : issue.severity === 'media' ? 'medio' : 'info'}">${esc(issue.severity)}</span>
        <div class="threat-body"><strong>${esc(issue.title)}</strong><span>${esc(issue.why)}</span></div>
      </li>`,
          )
          .join('')
      : emptyItem('Nenhuma peça limitante detectada.'),
  );
}

function renderUpgradeRecommendations(recommendations) {
  setList(
    'upgrade-recommendations',
    recommendations.length
      ? recommendations.map(upgradeBlock).join('')
      : emptyBox('Nenhuma recomendação no momento - o hardware parece adequado.'),
  );
}

function renderUpgradeNewPc(newPc) {
  if (!newPc || !newPc.needed) {
    setList(
      'upgrade-new-pc',
      `<header class="card-head"><div class="card-title"><span class="card-icon" data-gloss="info" data-tone="green"></span><h3>PC novo</h3></div><span class="chip">não necessário</span></header>
       <p class="muted">Menos de 3 peças críticas limitando: vale mais a pena melhorar esta máquina.</p>`,
    );
    enhanceIcons(document.querySelector('[data-list="upgrade-new-pc"]') || document);
    return;
  }
  setList(
    'upgrade-new-pc',
    `<header class="card-head"><div class="card-title"><span class="card-icon" data-gloss="apps" data-tone="purple"></span><h3>Talvez valha um PC novo</h3></div><span class="chip">3+ peças limitando</span></header>
     <p class="text">Com várias peças antigas, montar um PC novo pode sair melhor que trocar tudo aos poucos.</p>
     <div class="grid">${(newPc.options || [])
       .map((option) => `<div class="span-6">${upgradeBlock(option)}</div>`)
       .join('')}</div>`,
  );
  enhanceIcons(document.querySelector('[data-list="upgrade-new-pc"]') || document);
}

async function loadMelhoria(force = false) {
  if (!state.api) return;
  setList('upgrade-hardware', skeletonLines(6));
  setList('upgrade-issues', skeletonLines(3));
  setList('upgrade-recommendations', skeletonLines(3));
  setList('upgrade-warnings', skeletonLines(2));
  setList('upgrade-new-pc', '');
  try {
    const report = await state.api.improvement_info(Boolean(force));
    renderUpgradeHardware(report.hardware || {});
    renderUpgradeIssues(report.issues || []);
    renderUpgradeRecommendations(report.recommendations || []);
    renderUpgradeNewPc(report.new_pc || {});
    setList(
      'upgrade-warnings',
      (report.warnings || []).map((warning) => `<li>${esc(warning)}</li>`).join(''),
    );
    if (report.error) toast(`Melhoria: ${report.error}`, 'info');
  } catch (error) {
    setList('upgrade-hardware', emptyBox(`Falha ao detectar o hardware: ${error}`));
    setList('upgrade-issues', emptyItem('–'));
    setList('upgrade-recommendations', emptyBox('–'));
    setList('upgrade-warnings', '<li>Falha na análise.</li>');
  }
}

/* -------------------------------------------------------------- benchmark */
function infoRow(label, value) {
  return `<div class="info"><span>${esc(label)}</span><strong>${esc(value ?? '–')}</strong></div>`;
}

function renderCpuz(info) {
  const cpu = info.cpu || {};
  const clock = cpu.current_ghz
    ? `${String(cpu.current_ghz).replace('.', ',')} GHz / ${String(cpu.max_ghz || '?').replace('.', ',')} GHz`
    : null;
  setList(
    'cpuz-cpu',
    [
      ['Nome', cpu.name],
      ['Fabricante', cpu.manufacturer],
      ['Núcleos / Threads', cpu.cores ? `${cpu.cores} / ${cpu.threads}` : null],
      ['Clock atual / máximo', clock],
      ['Soquete', cpu.socket],
      ['Virtualização', cpu.virtualization === null || cpu.virtualization === undefined ? null : cpu.virtualization ? 'Habilitada' : 'Desabilitada'],
      ['Arquitetura', cpu.architecture],
      ['Cache L2', cpu.l2_bytes ? fmtBytes(cpu.l2_bytes) : null],
      ['Cache L3', cpu.l3_bytes ? fmtBytes(cpu.l3_bytes) : null],
    ]
      .filter(([, value]) => value !== null && value !== undefined && value !== '')
      .map(([label, value]) => infoRow(label, value))
      .join(''),
  );

  const modules = info.memory_modules || [];
  setList(
    'cpuz-memory',
    [
      ...modules.map((module) =>
        infoRow(
          `Módulo ${module.slot || ''}`.trim(),
          `${fmtBytes(module.capacity)} ${module.type}${module.speed ? ` ${module.speed} MHz` : ''} - ${module.manufacturer || 'fabricante n/d'}`,
        ),
      ),
      infoRow('Total instalado', fmtBytes(modules.reduce((sum, module) => sum + (module.capacity || 0), 0))),
      infoRow('Placa-mãe', info.board),
      infoRow('BIOS', info.bios),
    ].join(''),
  );

  const gpuRows = [];
  (info.gpus || []).forEach((gpu, index) => {
    gpuRows.push(infoRow(`GPU ${index + 1}`, gpu.name));
    gpuRows.push(infoRow('VRAM', gpu.vram_bytes ? fmtBytes(gpu.vram_bytes) : 'reportada pelo driver'));
    gpuRows.push(infoRow('Driver', `${gpu.driver || '–'} ${gpu.driver_date || ''}`.trim()));
    gpuRows.push(infoRow('Fabricante', gpu.vendor));
  });
  gpuRows.push(infoRow('WebGL', state.gpu.renderer || 'não inicializado (use o teste abaixo)'));
  setList('cpuz-graphics', gpuRows.join(''));
}

async function loadBenchmark() {
  if (!state.api) return;
  setList('cpuz-cpu', skeletonLines(6));
  setList('cpuz-memory', skeletonLines(4));
  setList('cpuz-graphics', skeletonLines(3));
  try {
    const info = await state.api.cpuz_info();
    if (info?.error) toast(`Informações: ${info.error}`, 'info');
    renderCpuz(info || {});
  } catch (error) {
    setList('cpuz-cpu', emptyBox(`Falha: ${error}`));
  }
  gpuSetup();
}

function setupTabs() {
  document.addEventListener('click', (event) => {
    const tab = event.target.closest('.tab[data-tab]');
    if (!tab) return;
    const group = tab.closest('.card');
    if (!group) return;
    group.querySelectorAll('.tab').forEach((item) => item.classList.toggle('active', item === tab));
    group.querySelectorAll('.tab-panel').forEach((panel) => {
      panel.classList.toggle('active', panel.dataset.panel === tab.dataset.tab);
    });
  });
}

async function runCpuBenchmark() {
  await withBusy('run_benchmark', async () => {
    const result = await state.api.run_cpu_benchmark();
    if (!result || result.ok === false) {
      report(result || { ok: false, message: 'Falha no benchmark.' });
      return;
    }
    report(result);
    renderBenchmarkResult(result);
  });
}

function renderBenchmarkResult(result) {
  state.benchmark = result;
  const max = Math.max(result.single, result.multi, 1);
  document.querySelectorAll('[data-bench="single"]').forEach((element) => {
    element.style.width = `${(result.single / max) * 100}%`;
  });
  document.querySelectorAll('[data-bench="multi"]').forEach((element) => {
    element.style.width = `${(result.multi / max) * 100}%`;
  });
  setText('bench-single', `${result.single.toLocaleString('pt-BR')} ops/s`);
  setText('bench-multi', `${result.multi.toLocaleString('pt-BR')} ops/s`);
  setText('bench-workers', `${result.workers} processos · ${String(result.speedup).replace('.', ',')}x`);
  const previous = result.previous;
  if (previous && previous.multi) {
    const delta = ((result.multi - previous.multi) / previous.multi) * 100;
    setText(
      'bench-compare',
      `Comparado à execução anterior (${String(previous.at).replace('T', ' ')}): ${delta >= 0 ? '+' : ''}${delta.toFixed(1).replace('.', ',')}% no multi.`,
    );
  } else {
    setText('bench-compare', 'Primeira medição desta máquina.');
  }
}

/* -------------------------------------------------------------- stress de CPU */
async function startStress() {
  if (!state.api) return;
  const seconds = Number(document.getElementById('stress-duration')?.value || 30);
  if (!window.confirm(CONFIRMS.stress_start(seconds))) return;
  try {
    const result = await state.api.stress_start(seconds);
    report(result);
    if (result?.ok) beginStressPolling();
  } catch (error) {
    toast(`Falha ao iniciar o stress: ${error}`, 'error');
  }
}

function beginStressPolling() {
  if (state.stress.timer) return;
  state.stress.history = [];
  setText('stress-state', 'rodando');
  fetchTemperature(true);
  state.stress.timer = setInterval(async () => {
    try {
      const status = await state.api.stress_status();
      state.stress.history.push({ cpu: status.cpu_percent, ram: status.ram_percent });
      if (state.stress.history.length > 150) state.stress.history.shift();
      drawStressChart();
      setText(
        'stress-info',
        `CPU ${Number(status.cpu_percent).toFixed(1).replace('.', ',')}% · RAM ${Number(status.ram_percent).toFixed(1).replace('.', ',')}%${status.running ? ` · ${status.remaining}s restantes` : ''}`,
      );
      if (Date.now() - state.stress.lastTempAt > 15000) fetchTemperature(false);
      if (!status.running) stopStressPolling();
    } catch (error) {
      stopStressPolling();
    }
  }, 1000);
}

function stopStressPolling() {
  if (state.stress.timer) clearInterval(state.stress.timer);
  state.stress.timer = null;
  setText('stress-state', 'parado');
}

async function stopStress() {
  if (!state.api) return;
  try {
    const result = await state.api.stress_stop();
    report(result);
  } catch (error) {
    toast(`Falha ao parar: ${error}`, 'error');
  }
  stopStressPolling();
}

async function fetchTemperature(showToast) {
  if (!state.api) return;
  state.stress.lastTempAt = Date.now();
  try {
    const temperature = await state.api.cpu_temperature();
    const current = document.querySelector('[data-bind="stress-info"]')?.textContent || '';
    if (temperature.available) {
      setText('stress-info', `${current.split(' · Temperatura')[0]} · Temperatura ${String(temperature.celsius).replace('.', ',')} °C`);
      if (showToast) toast(`Temperatura: ${temperature.celsius} °C`, 'info');
    } else {
      setText('stress-info', `${current.split(' · Temperatura')[0]} · Temperatura: sensor indisponível`);
      if (showToast) toast(`Sensor de temperatura indisponível: ${temperature.error}`, 'info');
    }
  } catch (error) {
    /* temperatura é opcional */
  }
}

function drawStressChart() {
  const canvas = document.getElementById('stress-chart');
  if (!canvas || !canvas.offsetParent) return;
  drawLineChart(canvas, state.stress.history, [
    { key: 'cpu', color: '#f43f5e' },
    { key: 'ram', color: '#8b5cf6' },
  ]);
}

/* -------------------------------------------------------------- GPU (WebGL) */
const GPU_VERTEX_SHADER = `#version 300 es
in vec2 aPosition;
void main() { gl_Position = vec4(aPosition, 0.0, 1.0); }`;

const GPU_FRAGMENT_SHADER = `#version 300 es
precision highp float;
uniform float uTime;
uniform vec2 uResolution;
out vec4 outColor;
void main() {
  vec2 uv = (gl_FragCoord.xy - 0.5 * uResolution) / uResolution.y;
  vec2 p = uv;
  float accum = 0.0;
  for (int i = 0; i < 48; i++) {
    float fi = float(i);
    p = p * 1.31 + vec2(sin(uTime * 0.31 + fi) * 0.13, cos(uTime * 0.27 + fi * 1.31) * 0.13);
    accum += sin(p.x * 11.0 + fi) * cos(p.y * 11.0 - fi) / (1.0 + length(p) * 7.0);
  }
  float glow = abs(accum);
  vec3 color = mix(vec3(0.42, 0.02, 0.08), vec3(0.95, 0.2, 0.3), glow);
  outColor = vec4(color * (0.4 + glow), 1.0);
}`;

function gpuSetup() {
  const canvas = document.getElementById('gpu-canvas');
  if (!canvas) return false;
  if (state.gpu.program) return true;
  const gl = canvas.getContext('webgl2', { antialias: false, powerPreference: 'high-performance' });
  if (!gl) {
    setText('webgl-renderer', 'WebGL2 indisponível');
    return false;
  }
  state.gpu.gl = gl;
  try {
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    state.gpu.renderer = ext
      ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL))
      : String(gl.getParameter(gl.RENDERER));
    setText('webgl-renderer', state.gpu.renderer.slice(0, 60));
  } catch (error) {
    state.gpu.renderer = '';
  }
  const compile = (type, source) => {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      throw new Error(gl.getShaderInfoLog(shader) || 'falha no shader');
    }
    return shader;
  };
  try {
    const program = gl.createProgram();
    gl.attachShader(program, compile(gl.VERTEX_SHADER, GPU_VERTEX_SHADER));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, GPU_FRAGMENT_SHADER));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      throw new Error(gl.getProgramInfoLog(program) || 'falha no link');
    }
    gl.useProgram(program);
    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const position = gl.getAttribLocation(program, 'aPosition');
    gl.enableVertexAttribArray(position);
    gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
    state.gpu.program = program;
    state.gpu.uniforms = {
      time: gl.getUniformLocation(program, 'uTime'),
      resolution: gl.getUniformLocation(program, 'uResolution'),
    };
    return true;
  } catch (error) {
    setText('webgl-renderer', `Falha no WebGL: ${error}`);
    return false;
  }
}

function startGpuTest(mode) {
  if (state.gpu.running) {
    toast('Já existe um teste de GPU rodando.', 'info');
    return;
  }
  if (!gpuSetup()) {
    toast('WebGL2 indisponível nesta máquina.', 'error');
    return;
  }
  const canvas = document.getElementById('gpu-canvas');
  const gl = state.gpu.gl;
  gl.viewport(0, 0, canvas.width, canvas.height);
  Object.assign(state.gpu, {
    running: true,
    mode,
    startTime: performance.now(),
    lastSecond: performance.now(),
    fpsHistory: [],
    frameTimes: [],
  });
  setText('gpu-fps', '–');
  setText('gpu-low', '1% low: –');
  setText('gpu-score', 'Score: –');
  setText(
    'gpu-info',
    `${mode === 'benchmark' ? 'Medindo por 10 s' : 'Stress contínuo (máx. 5 min)'} · ${canvas.width}×${canvas.height}`,
  );
  state.gpu.raf = requestAnimationFrame(gpuFrame);
}

function gpuFrame(now) {
  const gpu = state.gpu;
  if (!gpu.running) return;
  const gl = gpu.gl;
  gl.uniform1f(gpu.uniforms.time, (now - gpu.startTime) / 1000);
  gl.uniform2f(gpu.uniforms.resolution, gl.drawingBufferWidth, gl.drawingBufferHeight);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
  gpu.frameTimes.push(now);
  if (gpu.frameTimes.length > 20000) gpu.frameTimes.shift();
  if (now - gpu.lastSecond >= 1000) {
    const frames = gpu.frameTimes.filter((stamp) => stamp >= gpu.lastSecond).length;
    gpu.fpsHistory.push(frames);
    if (gpu.fpsHistory.length > 300) gpu.fpsHistory.shift();
    setText('gpu-fps', String(frames));
    drawGpuChart();
    gpu.lastSecond = now;
  }
  const elapsed = now - gpu.startTime;
  if (gpu.mode === 'benchmark' && elapsed >= 10000) {
    finishGpuBenchmark();
    return;
  }
  if (gpu.mode === 'stress' && elapsed >= 5 * 60 * 1000) {
    stopGpuTest(true);
    return;
  }
  gpu.raf = requestAnimationFrame(gpuFrame);
}

function finishGpuBenchmark() {
  const gpu = state.gpu;
  const elapsed = Math.max(1, performance.now() - gpu.startTime);
  const stamps = gpu.frameTimes;
  const deltas = [];
  for (let index = 1; index < stamps.length; index += 1) deltas.push(stamps[index] - stamps[index - 1]);
  deltas.sort((a, b) => b - a);
  const worstCount = Math.max(1, Math.round(deltas.length * 0.01));
  const worstAverage = deltas.slice(0, worstCount).reduce((sum, value) => sum + value, 0) / worstCount;
  const averageFps = (stamps.length / elapsed) * 1000;
  const lowFps = worstAverage > 0 ? 1000 / worstAverage : 0;
  gpu.running = false;
  cancelAnimationFrame(gpu.raf);
  gpu.frameTimes = [];
  setText('gpu-low', `1% low: ${lowFps.toFixed(1).replace('.', ',')} FPS`);
  setText('gpu-score', `Score: ${Math.round(averageFps)}`);
  setText('gpu-info', `Concluído em ${(elapsed / 1000).toFixed(1)} s · ${stamps.length} quadros · ${document.getElementById('gpu-canvas').width}×${document.getElementById('gpu-canvas').height}`);
  toast(`GPU: ${averageFps.toFixed(1)} FPS médios, ${lowFps.toFixed(1)} FPS no 1% low.`, 'success');
  if (state.api) {
    state.api.save_gpu_benchmark(averageFps, lowFps, gpu.renderer).catch(() => {});
  }
}

function stopGpuTest(auto = false) {
  const gpu = state.gpu;
  if (!gpu.running) return;
  gpu.running = false;
  cancelAnimationFrame(gpu.raf);
  gpu.frameTimes = [];
  setText('gpu-info', auto ? 'Stress encerrado automaticamente (limite de 5 min).' : 'Teste interrompido.');
}

function drawGpuChart() {
  const canvas = document.getElementById('gpu-chart');
  if (!canvas || !canvas.offsetParent) return;
  drawLineChart(canvas, state.gpu.fpsHistory.map((value) => ({ fps: value })), [{ key: 'fps', color: '#f43f5e' }]);
}

/* Gráfico de linhas genérico (FPS, stress) */
function drawLineChart(canvas, points, series) {
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight || 80;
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
  if (!points.length) return;
  const maxValue = Math.max(10, ...points.map((point) => Math.max(...series.map((item) => Number(point[item.key]) || 0))));
  series.forEach((item) => {
    ctx.beginPath();
    points.forEach((point, index) => {
      const x = points.length === 1 ? width / 2 : (index / (points.length - 1)) * width;
      const y = height - 2 - ((Number(point[item.key]) || 0) / maxValue) * (height - 6);
      if (index) ctx.lineTo(x, y);
      else ctx.moveTo(x, y);
    });
    ctx.strokeStyle = item.color;
    ctx.lineWidth = 1.6;
    ctx.lineJoin = 'round';
    ctx.stroke();
  });
  ctx.fillStyle = 'rgba(139, 149, 167, 0.8)';
  ctx.font = '9px "Segoe UI", sans-serif';
  ctx.fillText(String(Math.round(maxValue)), 4, 10);
}

/* -------------------------------------------------------------- navegação */
function navigate(page) {
  const button = document.querySelector(`.nav-item[data-page="${page}"]`);
  if (button) button.click();
}

function setupNav() {
  const initial = document.querySelector('.nav-item.active');
  if (initial) initial.setAttribute('aria-current', 'page');
  document.querySelectorAll('.nav-item').forEach((button) => {
    button.addEventListener('click', () => {
      const page = button.dataset.page;
      state.page = page;
      document.querySelectorAll('.nav-item').forEach((item) => {
        item.classList.toggle('active', item === button);
        if (item === button) item.setAttribute('aria-current', 'page');
        else item.removeAttribute('aria-current');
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
      if (state.gpu.running && state.gpu.mode === 'benchmark' && page !== 'benchmark') {
        stopGpuTest();
      }
      requestAnimationFrame(redrawCanvases);
      const loader = PAGE_LOADERS[page];
      if (loader) loader();
      showPageBubble(page);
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
  const gamesFilter = document.getElementById('games-filter');
  if (gamesFilter) {
    gamesFilter.addEventListener('input', () => {
      state.gamesFilter = gamesFilter.value;
      renderPlatformGames();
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
  // ao voltar pra janela, atualiza na hora em vez de esperar o próximo ciclo
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && state.api) poll();
  });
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
    loadAutoPlan();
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
  setupAssistant();
  setupFilmes();
  setupJogos();
  setupWalkingMascot();
  setupTabs();
  setupResize();
  renderAll();
  const splash = document.getElementById('splash');
  if (splash) {
    // A splash fica exatamente 5 s na tela (mesmo com o app já carregado).
    setTimeout(() => {
      splash.classList.add('splash-hide');
      setTimeout(() => splash.remove(), 450);
    }, 5000);
  }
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

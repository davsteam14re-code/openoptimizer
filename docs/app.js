/* OpenOptimizer Mobile - lógica do PWA (HTML/CSS/JS puros) */
'use strict';

(() => {
  // ------------------------------------------------------------------ helpers
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const locale = 'pt-BR';

  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

  const bind = (name, text) => {
    $$(`[data-bind="${name}"]`).forEach((el) => {
      const page = el.closest('.page');
      // modo batata: pausa updates que não são da página atual
      if (isPotato() && page && !page.classList.contains('active')) return;
      el.textContent = text;
    });
  };

  const setBar = (name, percent, tone = '') => {
    $$(`[data-bar="${name}"]`).forEach((el) => {
      el.style.width = `${clamp(percent, 0, 100)}%`;
      el.classList.toggle('warn', tone === 'warn');
      el.classList.toggle('crit', tone === 'crit');
    });
  };

  const formatNumber = (value, digits = 0) => Number(value).toLocaleString(locale, { maximumFractionDigits: digits });

  const formatBytes = (bytes) => {
    if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    const index = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
    const value = bytes / 1024 ** index;
    return `${value.toLocaleString(locale, { maximumFractionDigits: value >= 10 || index === 0 ? 0 : 1 })} ${units[index]}`;
  };

  const formatDuration = (seconds) => {
    if (!Number.isFinite(seconds) || seconds <= 0) return '';
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.round((seconds % 3600) / 60);
    return hours > 0 ? `${hours} h ${minutes} min` : `${minutes} min`;
  };

  const errorText = (error) => (error && error.message ? error.message : String(error));

  const timeoutSignal = () => {
    try {
      return AbortSignal.timeout ? AbortSignal.timeout(10000) : undefined;
    } catch {
      return undefined;
    }
  };

  const makeIcon = (id) => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', `#${id}`);
    svg.append(use);
    return svg;
  };

  const toast = (message) => {
    const region = $('#toasts');
    if (!region) return;
    const el = document.createElement('div');
    el.className = 'toast';
    el.setAttribute('role', 'status');
    el.textContent = message;
    region.append(el);
    window.setTimeout(() => {
      el.classList.add('leaving');
      window.setTimeout(() => el.remove(), 260);
    }, 3800);
  };

  // ------------------------------------------------------------------ estado
  const state = {
    battery: { level: null, charging: null },
    memoryGb: null,
    storage: { usage: null, quota: null },
    connection: { available: false, effectiveType: null, downlink: null, rtt: null, saveData: null, type: null },
    speedMbps: null,
    ping: null,
    dns: null,
    gpuFps: null,
  };

  const speedState = { controller: null };
  const gpuState = { ctx: null, mode: 'idle', raf: 0, frames: 0, lastFrames: 0, lastUi: 0, started: 0 };
  let deferredPrompt = null;
  let clearing = false;

  // ------------------------------------------------------------------ online
  function renderOnlineStatus() {
    const online = navigator.onLine;
    const status = $('#net-status');
    if (status) status.classList.toggle('offline', !online);
    bind('net-status-text', online ? 'Online' : 'Offline');
  }

  // ------------------------------------------------------------------ bateria
  async function initBattery() {
    if (typeof navigator.getBattery !== 'function') {
      bind('battery-chip', 'indisponível');
      bind('battery-level', '–');
      bind('battery-detail', 'Este navegador não expõe a bateria (comum no iPhone e no Firefox).');
      renderScore();
      return;
    }
    try {
      const battery = await navigator.getBattery();
      const render = () => {
        const level = Math.round(battery.level * 100);
        state.battery = { level, charging: battery.charging };
        bind('battery-level', `${level}%`);
        bind('battery-chip', battery.charging ? 'carregando' : 'na bateria');
        setBar('battery', level, battery.charging ? '' : level <= 15 ? 'crit' : level <= 30 ? 'warn' : '');
        const parts = [];
        if (battery.charging) {
          parts.push('Conectado à energia.');
          const time = formatDuration(battery.chargingTime);
          if (time) parts.push(`Cheia em ≈ ${time}.`);
        } else {
          const time = formatDuration(battery.dischargingTime);
          parts.push(time ? `≈ ${time} restantes (estimativa).` : 'Estimativa de descarga indisponível.');
        }
        bind('battery-detail', parts.join(' '));
        renderScore();
      };
      render();
      ['levelchange', 'chargingchange', 'chargingtimechange', 'dischargingtimechange']
        .forEach((eventName) => battery.addEventListener(eventName, render));
    } catch {
      bind('battery-chip', 'indisponível');
      bind('battery-detail', 'O navegador não liberou a leitura da bateria.');
    }
  }

  // ------------------------------------------------------------------ memória
  function renderMemory() {
    const gb = navigator.deviceMemory;
    if (typeof gb === 'number' && gb > 0) {
      state.memoryGb = gb;
      bind('memory-value', `${formatNumber(gb)} GB`);
      bind('memory-chip', 'aprox.');
      bind('memory-detail', 'RAM aproximada informada pelo navegador (arredondada e limitada a 8 GB por privacidade).');
    } else {
      bind('memory-value', '–');
      bind('memory-chip', 'indisponível');
      bind('memory-detail', 'Este navegador não informa a memória (comum no iPhone e no Firefox).');
    }
    renderScore();
  }

  // ------------------------------------------------------------------ armazenamento
  async function estimateStorage() {
    if (!navigator.storage || typeof navigator.storage.estimate !== 'function') return { usage: 0, quota: 0 };
    try {
      const { usage = 0, quota = 0 } = await navigator.storage.estimate();
      return { usage, quota };
    } catch {
      return { usage: 0, quota: 0 };
    }
  }

  async function refreshStorage() {
    if (!navigator.storage || typeof navigator.storage.estimate !== 'function') {
      bind('storage-chip', 'indisponível');
      bind('storage-value', '–');
      bind('storage-detail', 'Este navegador não informa o armazenamento do site.');
      bind('app-usage', '–');
      bind('app-available', '–');
      bind('app-storage-detail', 'Cota de armazenamento não exposta.');
      return;
    }
    const { usage, quota } = await estimateStorage();
    state.storage = { usage, quota };
    const available = Math.max(quota - usage, 0);
    const percent = quota > 0 ? (usage / quota) * 100 : 0;
    const tone = percent >= 90 ? 'crit' : percent >= 70 ? 'warn' : '';
    bind('storage-value', formatBytes(usage));
    bind('storage-chip', quota ? `${Math.round(percent)}% da cota` : '–');
    bind('storage-detail', quota
      ? `Disponível: ${formatBytes(available)} de ${formatBytes(quota)}.`
      : 'Cota não informada.');
    setBar('storage', percent, tone);
    bind('app-usage', formatBytes(usage));
    bind('app-available', formatBytes(available));
    bind('app-storage-detail', quota
      ? `O navegador reserva ${formatBytes(quota)} para este app; ${formatBytes(available)} estão livres.`
      : 'Cota indisponível.');
    setBar('app-storage', percent, tone);
    renderScore();
  }

  // ------------------------------------------------------------------ tela
  function renderScreen() {
    const dpr = window.devicePixelRatio || 1;
    const width = window.screen.width;
    const height = window.screen.height;
    const orientation = (window.screen.orientation && window.screen.orientation.type) || (width > height ? 'landscape' : 'portrait');
    bind('screen-value', `${width}×${height}`);
    bind('screen-chip', orientation.includes('landscape') ? 'paisagem' : 'retrato');
    bind('screen-detail', `DPR ${formatNumber(dpr, 2)} · ${Math.round(width * dpr)}×${Math.round(height * dpr)} px físicos · janela ${window.innerWidth}×${window.innerHeight}`);
  }

  // ------------------------------------------------------------------ conexão
  function getConnection() {
    return navigator.connection || navigator.mozConnection || navigator.webkitConnection || null;
  }

  function renderConnection() {
    const conn = getConnection();
    if (!conn) {
      state.connection = { available: false, effectiveType: null, downlink: null, rtt: null, saveData: null, type: null };
      bind('connection-chip', navigator.onLine ? 'online' : 'offline');
      bind('connection-value', '–');
      bind('connection-unit', '');
      bind('connection-detail', 'Detalhes da conexão não expostos neste navegador.');
      bind('conn-type', 'não exposto');
      bind('conn-downlink', '–');
      bind('conn-rtt', '–');
      bind('conn-savedata', '–');
      renderScore();
      renderConnectionTips();
      return;
    }
    const effectiveType = conn.effectiveType || null;
    const downlink = typeof conn.downlink === 'number' ? conn.downlink : null;
    const rtt = typeof conn.rtt === 'number' ? conn.rtt : null;
    const saveData = typeof conn.saveData === 'boolean' ? conn.saveData : null;
    state.connection = { available: true, effectiveType, downlink, rtt, saveData, type: conn.type || null };
    const labels = { 'slow-2g': 'muito lenta', '2g': '2G', '3g': '3G', '4g': '4G' };
    bind('connection-chip', labels[effectiveType] || (navigator.onLine ? 'online' : 'offline'));
    bind('connection-value', downlink ? formatNumber(downlink, 1) : '–');
    bind('connection-unit', downlink ? 'Mbps' : '');
    bind('connection-detail', [
      effectiveType ? `Tipo ${String(effectiveType).toUpperCase()}` : null,
      rtt != null ? `RTT ~${rtt} ms` : null,
    ].filter(Boolean).join(' · ') || 'Sem detalhes adicionais.');
    bind('conn-type', conn.type || effectiveType || 'não exposto');
    bind('conn-downlink', downlink ? `${formatNumber(downlink, 1)} Mbps` : '–');
    bind('conn-rtt', rtt != null ? `${rtt} ms` : '–');
    bind('conn-savedata', saveData ? 'ativada' : 'desativada');
    renderScore();
    renderConnectionTips();
  }

  function renderConnectionTips() {
    const container = $('#conn-tips');
    if (!container) return;
    const conn = getConnection();
    const tips = [];

    if (!navigator.onLine) {
      tips.push({ tone: 'bad', icon: 'i-warning', text: 'Sem internet agora. O app continua funcionando offline; os testes de rede precisam de conexão.' });
    } else {
      if (conn && ['slow-2g', '2g'].includes(conn.effectiveType)) {
        tips.push({ tone: 'bad', icon: 'i-warning', text: 'Conexão muito lenta. Testes grandes podem falhar; tente perto do roteador.' });
      } else if (conn && conn.effectiveType === '3g') {
        tips.push({ tone: 'warn', icon: 'i-warning', text: 'Conexão 3G/instável: o teste de download pode demorar.' });
      }
      if (conn && typeof conn.rtt === 'number' && conn.rtt >= 300) {
        tips.push({ tone: 'warn', icon: 'i-info', text: `Latência alta (RTT ~${conn.rtt} ms). Perto do roteador ou em outra rede deve melhorar.` });
      }
      if (conn && conn.downlink && conn.downlink < 1.5) {
        tips.push({ tone: 'warn', icon: 'i-info', text: 'Velocidade estimada baixa. Um teste de download mostra o valor real.' });
      }
      if (conn && conn.saveData) {
        tips.push({ tone: 'warn', icon: 'i-info', text: 'Economia de dados ligada no navegador: algumas imagens e recursos podem vir reduzidos.' });
      }
      if (state.ping && state.ping.avg > 150) {
        tips.push({ tone: 'warn', icon: 'i-activity', text: `Latência medida alta (${Math.round(state.ping.avg)} ms). Para jogos on-line isso pesa.` });
      }
      if (state.ping && state.ping.jitter > 60) {
        tips.push({ tone: 'warn', icon: 'i-activity', text: `Jitter alto (${Math.round(state.ping.jitter)} ms): a conexão oscila entre as amostras.` });
      }
      if (state.speedMbps != null && state.speedMbps < 5) {
        tips.push({ tone: 'warn', icon: 'i-bolt', text: `Download medido abaixo de 5 Mbps (${formatNumber(state.speedMbps, 1)} Mbps). Vídeos e atualizações vão sofrer.` });
      }
      if (state.dns) {
        const entries = Object.entries(state.dns).filter(([, value]) => value);
        const best = entries.sort((a, b) => a[1].avg - b[1].avg)[0];
        if (best && best[1].avg > 120) {
          tips.push({ tone: 'warn', icon: 'i-globe', text: 'DNS lento (> 120 ms). Trocar o DNS nos Ajustes do aparelho costuma acelerar a navegação.' });
        }
      }
      if (!tips.length) {
        tips.push({ tone: 'ok', icon: 'i-check', text: 'Nada preocupante por aqui. Rode os testes acima para medir de verdade.' });
      }
    }

    container.innerHTML = '';
    tips.forEach((tip) => {
      const el = document.createElement('div');
      el.className = `tip ${tip.tone}`;
      el.append(makeIcon(tip.icon));
      const span = document.createElement('span');
      span.textContent = tip.text;
      el.append(span);
      container.append(el);
    });
  }

  // ------------------------------------------------------------------ navegador
  function detectBrowser() {
    const ua = navigator.userAgent;
    const tests = [
      ['Edge', /Edg(?:e|A|iOS)?\/(\d+)/],
      ['Samsung Internet', /SamsungBrowser\/(\d+)/],
      ['Opera', /OPR\/(\d+)/],
      ['Firefox', /Firefox\/(\d+)/],
      ['Chrome', /Chrome\/(\d+)/],
      ['Safari', /Version\/(\d+)[\d.]*.*Safari/],
    ];
    for (const [name, pattern] of tests) {
      const match = ua.match(pattern);
      if (match) return { name, version: match[1] };
    }
    return { name: 'Navegador', version: '' };
  }

  function detectPlatform() {
    const ua = navigator.userAgent;
    if (/iPhone|iPod/.test(ua)) return 'iPhone';
    if (/iPad/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)) return 'iPad';
    if (/Android/.test(ua)) return 'Android';
    if (/Windows/.test(ua)) return 'Windows';
    if (/CrOS/.test(ua)) return 'ChromeOS';
    if (/Macintosh|Mac OS X/.test(ua)) return 'macOS';
    if (/Linux/.test(ua)) return 'Linux';
    return navigator.platform || 'Desconhecido';
  }

  function isStandalone() {
    return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
  }

  function renderBrowser() {
    const browser = detectBrowser();
    bind('browser-value', browser.name);
    bind('browser-chip', detectPlatform());
    bind('browser-detail', `${browser.name}${browser.version ? ` ${browser.version}` : ''} · ${navigator.language || '–'} · ${isStandalone() ? 'instalado como app' : 'aba do navegador'}`);
  }

  // ------------------------------------------------------------------ pontuação
  function getScoreAxes() {
    const axes = [];

    // Rede
    let netValue = null;
    let netDetail = 'sem dados';
    if (state.speedMbps != null) {
      netValue = clamp(Math.round(Math.sqrt(state.speedMbps / 100) * 100), 0, 100);
      netDetail = `${formatNumber(state.speedMbps, 1)} Mbps medidos`;
    } else if (state.connection.downlink) {
      netValue = clamp(Math.round(Math.sqrt(state.connection.downlink / 50) * 100), 0, 100);
      netDetail = `~${formatNumber(state.connection.downlink, 1)} Mbps estimados`;
    } else if (state.connection.effectiveType) {
      const fallback = { 'slow-2g': 8, '2g': 20, '3g': 45, '4g': 75 }[state.connection.effectiveType];
      netValue = fallback == null ? 40 : fallback;
      netDetail = `conexão ${String(state.connection.effectiveType).toUpperCase()} estimada`;
    } else if (navigator.onLine) {
      netValue = 50;
      netDetail = 'sem medição ainda';
    } else {
      netValue = 0;
      netDetail = 'offline';
    }
    axes.push({ key: 'net', label: 'Rede', value: netValue, detail: netDetail });

    // Bateria
    if (state.battery.level != null) {
      const value = state.battery.charging ? Math.max(state.battery.level, 90) : state.battery.level;
      axes.push({ key: 'battery', label: 'Bateria', value, detail: `${state.battery.level}%${state.battery.charging ? ' · carregando' : ''}` });
    } else {
      axes.push({ key: 'battery', label: 'Bateria', value: null, detail: 'não exposta' });
    }

    // Armazenamento
    if (state.storage.quota) {
      const free = Math.max(state.storage.quota - state.storage.usage, 0);
      axes.push({ key: 'storage', label: 'Espaço', value: Math.round((free / state.storage.quota) * 100), detail: `${formatBytes(free)} livres na cota` });
    } else {
      axes.push({ key: 'storage', label: 'Espaço', value: null, detail: 'não exposto' });
    }

    // GPU
    if (state.gpuFps != null) {
      axes.push({ key: 'gpu', label: 'GPU', value: clamp(Math.round((state.gpuFps / 60) * 100), 0, 100), detail: `${formatNumber(state.gpuFps)} FPS no WebGL` });
    } else {
      axes.push({ key: 'gpu', label: 'GPU', value: null, detail: 'rode o benchmark' });
    }

    return axes;
  }

  function renderScoreAxes(axes) {
    const container = $('#score-axes');
    if (!container) return;
    container.innerHTML = '';
    axes.forEach((axis) => {
      const row = document.createElement('div');
      row.className = 'axis-row';

      const head = document.createElement('div');
      head.className = 'axis-head';
      const label = document.createElement('span');
      label.textContent = axis.label;
      const value = document.createElement('strong');
      value.textContent = axis.value == null ? '–' : String(axis.value);
      if (axis.value != null) value.className = axis.value >= 70 ? 'green' : axis.value >= 45 ? 'amber' : 'red';
      head.append(label, value);

      const bar = document.createElement('div');
      bar.className = 'axis-bar';
      const fill = document.createElement('span');
      if (axis.value != null) fill.className = axis.value >= 70 ? 'green' : axis.value >= 45 ? 'amber' : 'red';
      fill.style.width = `${axis.value == null ? 0 : axis.value}%`;
      bar.append(fill);

      const detail = document.createElement('div');
      detail.className = 'axis-detail';
      detail.textContent = axis.detail;

      row.append(head, bar, detail);
      container.append(row);
    });
  }

  function renderRadar(axes) {
    const canvas = $('#radar');
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 20) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = rect.width;
    const height = rect.height || 230;
    const pixelWidth = Math.round(width * dpr);
    const pixelHeight = Math.round(height * dpr);
    if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
    }
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const cx = width / 2;
    const cy = height / 2 + 4;
    const radius = Math.max(20, Math.min(width, height) / 2 - 46);
    const count = axes.length;
    const angleFor = (index) => -Math.PI / 2 + (index * 2 * Math.PI) / count;
    const pointFor = (index, ratio) => {
      const angle = angleFor(index);
      return [cx + Math.cos(angle) * radius * ratio, cy + Math.sin(angle) * radius * ratio];
    };

    // grade
    for (let ring = 1; ring <= 4; ring += 1) {
      ctx.beginPath();
      for (let i = 0; i < count; i += 1) {
        const [x, y] = pointFor(i, ring / 4);
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.strokeStyle = 'rgba(255,255,255,0.08)';
      ctx.lineWidth = 1;
      ctx.stroke();
    }

    // eixos
    for (let i = 0; i < count; i += 1) {
      const [x, y] = pointFor(i, 1);
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(x, y);
      ctx.strokeStyle = 'rgba(255,255,255,0.06)';
      ctx.stroke();
    }

    // polígono
    ctx.beginPath();
    axes.forEach((axis, i) => {
      const ratio = (axis.value == null ? 0 : axis.value) / 100;
      const [x, y] = pointFor(i, ratio);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.closePath();
    const gradient = ctx.createLinearGradient(0, cy - radius, 0, cy + radius);
    gradient.addColorStop(0, 'rgba(244, 63, 94, 0.32)');
    gradient.addColorStop(1, 'rgba(190, 18, 60, 0.18)');
    ctx.fillStyle = gradient;
    ctx.fill();
    ctx.strokeStyle = '#f43f5e';
    ctx.lineWidth = 2;
    ctx.stroke();

    // pontos
    axes.forEach((axis, i) => {
      const ratio = (axis.value == null ? 0 : axis.value) / 100;
      const [x, y] = pointFor(i, ratio);
      ctx.beginPath();
      ctx.arc(x, y, 3, 0, Math.PI * 2);
      ctx.fillStyle = '#f43f5e';
      ctx.fill();
    });

    // rótulos
    ctx.font = '600 10px "Segoe UI", system-ui, sans-serif';
    ctx.fillStyle = 'rgba(139, 149, 167, 0.95)';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    axes.forEach((axis, i) => {
      const angle = angleFor(i);
      ctx.fillText(axis.label, cx + Math.cos(angle) * (radius + 24), cy + Math.sin(angle) * (radius + 18));
    });
  }

  function renderScore() {
    const axes = getScoreAxes();
    const measured = axes.filter((axis) => axis.value != null);
    const score = measured.length
      ? Math.round(measured.reduce((sum, axis) => sum + axis.value, 0) / measured.length)
      : 0;

    bind('score-value', String(score));
    bind('score-chip', `${score}/100`);
    bind('score-grade', score >= 85 ? 'Excelente' : score >= 70 ? 'Bom' : score >= 50 ? 'Regular' : 'Atenção');
    bind('score-detail', measured.length < axes.length
      ? `${axes.length - measured.length} área(s) sem medição. Rode os testes de internet e GPU.`
      : 'Todas as áreas medidas.');

    const ring = $('#score-ring-value');
    if (ring) {
      ring.style.strokeDashoffset = String(326.73 * (1 - score / 100));
      ring.classList.toggle('warn', score < 70 && score >= 45);
      ring.classList.toggle('crit', score < 45);
    }

    renderScoreAxes(axes);
    renderRadar(axes);
  }

  // ------------------------------------------------------------------ velocidade
  async function runSpeedTest() {
    if (speedState.controller) return;
    const controller = new AbortController();
    speedState.controller = controller;
    const startButton = $('#speed-start');
    const stopButton = $('#speed-stop');
    if (startButton) startButton.disabled = true;
    if (stopButton) stopButton.hidden = false;
    bind('speed-value', '–');
    bind('speed-detail', 'Baixando ~10 MB da CDN da Cloudflare…');
    setBar('speed', 0);

    const started = performance.now();
    let received = 0;
    let total = 10_000_000;
    let lastTime = started;
    let lastBytes = 0;

    try {
      const response = await fetch(`https://speed.cloudflare.com/__down?bytes=${total}&t=${Date.now()}`, {
        signal: controller.signal,
        cache: 'no-store',
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      total = Number(response.headers.get('content-length')) || total;

      if (response.body && typeof response.body.getReader === 'function') {
        const reader = response.body.getReader();
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          received += value.byteLength;
          const now = performance.now();
          if (now - lastTime >= 250) {
            const instantMbps = ((received - lastBytes) * 8) / ((now - lastTime) / 1000) / 1e6;
            bind('speed-value', formatNumber(instantMbps, 1));
            bind('speed-detail', `${formatBytes(received)} de ${formatBytes(total)} · ${formatNumber(instantMbps, 1)} Mbps agora`);
            setBar('speed', (received / total) * 100);
            lastTime = now;
            lastBytes = received;
          }
        }
      } else {
        const buffer = await response.arrayBuffer();
        received = buffer.byteLength;
      }

      const seconds = (performance.now() - started) / 1000;
      const mbps = seconds > 0 ? (received * 8) / seconds / 1e6 : 0;
      state.speedMbps = mbps;
      bind('speed-value', formatNumber(mbps, 1));
      bind('speed-detail', `${formatBytes(received)} em ${formatNumber(seconds, 1)} s. Resultado: ${formatNumber(mbps, 1)} Mbps.`);
      setBar('speed', 100);
      renderScore();
      renderConnectionTips();
    } catch (error) {
      if (error && error.name === 'AbortError') {
        bind('speed-detail', `Teste cancelado após ${formatBytes(received)}.`);
      } else {
        bind('speed-detail', `Falhou (${errorText(error)}). Verifique a conexão e tente de novo.`);
        setBar('speed', 0);
      }
    } finally {
      speedState.controller = null;
      if (startButton) startButton.disabled = false;
      if (stopButton) stopButton.hidden = true;
    }
  }

  // ------------------------------------------------------------------ latência
  function renderPingSamples(samples) {
    const containers = $$('[data-ping-samples]');
    if (!containers.length) return;
    const max = Math.max(...samples, 1);
    containers.forEach((container) => {
      const page = container.closest('.page');
      if (isPotato() && page && !page.classList.contains('active')) return;
      container.innerHTML = '';
      samples.forEach((value, index) => {
        const item = document.createElement('div');
        item.className = 'sample-bar';
        const visual = document.createElement('span');
        visual.className = 'bar-visual';
        visual.style.height = `${Math.max(3, Math.round((value / max) * 39))}px`;
        visual.title = `Amostra ${index + 1}: ${Math.round(value)} ms`;
        const label = document.createElement('small');
        label.textContent = Math.round(value);
        item.append(visual, label);
        container.append(item);
      });
    });
  }

  async function runLatencyTest() {
    const buttons = $$('[data-ping-start]');
    if (!buttons.length || buttons.some((button) => button.disabled)) return;
    buttons.forEach((button) => { button.disabled = true; });
    bind('ping-avg', '–');
    bind('ping-min', '–');
    bind('ping-max', '–');
    bind('ping-jitter', '–');
    renderPingSamples([]);

    const base = 'https://speed.cloudflare.com/__down?bytes=1000&t=';
    const samples = [];
    let useHead = true;

    try {
      const probe = await fetch(`${base}warmup-${Date.now()}`, { method: 'HEAD', cache: 'no-store', signal: timeoutSignal() });
      useHead = probe.ok;
    } catch {
      useHead = false;
    }

    for (let index = 0; index < 5; index += 1) {
      const url = `${base}${Date.now()}-${index}`;
      const started = performance.now();
      try {
        const response = await fetch(url, useHead
          ? { method: 'HEAD', cache: 'no-store', signal: timeoutSignal() }
          : { cache: 'no-store', signal: timeoutSignal() });
        if (!useHead) await response.arrayBuffer();
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        samples.push(performance.now() - started);
      } catch {
        // amostra perdida: segue com as demais
      }
      renderPingSamples(samples);
      if (samples.length) {
        const runningAvg = samples.reduce((a, b) => a + b, 0) / samples.length;
        bind('ping-avg', `${Math.round(runningAvg)} ms`);
      }
    }

    if (samples.length) {
      const avg = samples.reduce((a, b) => a + b, 0) / samples.length;
      const min = Math.min(...samples);
      const max = Math.max(...samples);
      const jitter = samples.length > 1
        ? samples.slice(1).reduce((acc, value, i) => acc + Math.abs(value - samples[i]), 0) / (samples.length - 1)
        : 0;
      state.ping = { avg, min, max, jitter };
      bind('ping-avg', `${Math.round(avg)} ms`);
      bind('ping-min', `${Math.round(min)} ms`);
      bind('ping-max', `${Math.round(max)} ms`);
      bind('ping-jitter', `${Math.round(jitter)} ms`);
      renderScore();
      renderConnectionTips();
    } else {
      bind('ping-avg', 'falhou');
      toast('Não foi possível medir a latência. Verifique a conexão.');
    }

    buttons.forEach((button) => { button.disabled = false; });
  }

  // ------------------------------------------------------------------ DNS
  const DNS_SERVERS = [
    {
      id: 'cloudflare',
      label: 'Cloudflare',
      url: (name) => `https://cloudflare-dns.com/dns-query?name=${encodeURIComponent(name)}&type=A`,
      headers: { accept: 'application/dns-json' },
    },
    {
      id: 'google',
      label: 'Google',
      url: (name) => `https://dns.google/resolve?name=${encodeURIComponent(name)}&type=A`,
      headers: {},
    },
  ];
  const DNS_NAMES = ['example.com', 'wikipedia.org', 'github.com', 'mozilla.org', 'openai.com'];

  function renderDnsResult(id, result) {
    if (!result) {
      bind(`dns-${id}`, 'falhou');
      setBar(`dns-${id}`, 0);
      return;
    }
    bind(`dns-${id}`, `${Math.round(result.avg)} ms`);
    setBar(`dns-${id}`, Math.min((result.avg / 200) * 100, 100), result.avg > 120 ? 'warn' : '');
  }

  async function runDnsBenchmark() {
    const buttons = $$('[data-dns-start]');
    if (!buttons.length || buttons.some((button) => button.disabled)) return;
    buttons.forEach((button) => { button.disabled = true; });
    bind('dns-detail', 'Consultando os resolvedores…');
    DNS_SERVERS.forEach((server) => {
      bind(`dns-${server.id}`, '…');
      setBar(`dns-${server.id}`, 0);
    });

    const results = {};
    for (const server of DNS_SERVERS) {
      const times = [];
      try {
        // aquecimento: abre TLS/conexão sem contar no tempo
        await fetch(server.url('example.org'), { cache: 'no-store', headers: server.headers, signal: timeoutSignal() });
        for (const name of DNS_NAMES) {
          const started = performance.now();
          const response = await fetch(server.url(name), { cache: 'no-store', headers: server.headers, signal: timeoutSignal() });
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          await response.json();
          times.push(performance.now() - started);
        }
        results[server.id] = {
          avg: times.reduce((a, b) => a + b, 0) / times.length,
          min: Math.min(...times),
        };
      } catch (error) {
        results[server.id] = null;
        console.warn(`DNS ${server.label} falhou:`, error);
      }
      renderDnsResult(server.id, results[server.id]);
    }

    state.dns = results;
    const ok = Object.entries(results).filter(([, value]) => value);
    if (ok.length) {
      const summary = ok.map(([id, value]) => {
        const server = DNS_SERVERS.find((item) => item.id === id);
        return `${server.label}: ${Math.round(value.avg)} ms`;
      }).join(' · ');
      const fastest = [...ok].sort((a, b) => a[1].avg - b[1].avg)[0];
      const server = DNS_SERVERS.find((item) => item.id === fastest[0]);
      bind('dns-detail', `${summary}. Mais rápido: ${server.label}.`);
      bind('dns-fastest', `DNS mais rápido agora: ${server.label} (${Math.round(fastest[1].avg)} ms).`);
    } else {
      bind('dns-detail', 'Nenhum resolvedor respondeu. Pode ser CORS bloqueado ou falta de internet.');
      bind('dns-fastest', 'DNS mais rápido agora: –');
    }
    renderConnectionTips();
    buttons.forEach((button) => { button.disabled = false; });
  }

  // ------------------------------------------------------------------ vpn
  function renderVpnAccess() {
    const installed = isStandalone();
    const locked = $('#vpn-locked');
    const unlocked = $('#vpn-unlocked');
    if (locked) locked.hidden = installed;
    if (unlocked) unlocked.hidden = !installed;
  }

  // ------------------------------------------------------------------ boost
  const PERF_KEY = 'oo-perf-mode';
  const uiFpsState = { running: false, previous: null };
  const boostGpuState = { ctx: null, running: false };

  const nextFrame = () => new Promise((resolve) => requestAnimationFrame(resolve));

  function applyPerfMode(enabled) {
    document.body.classList.toggle('perf-mode', enabled);
    const toggle = $('#perf-toggle');
    if (toggle) toggle.checked = enabled;
    try {
      localStorage.setItem(PERF_KEY, enabled ? '1' : '0');
    } catch {
      // sem localStorage (modo privado): só não persiste
    }
  }

  function restorePerfMode() {
    let enabled = false;
    try {
      enabled = localStorage.getItem(PERF_KEY) === '1';
    } catch {
      enabled = false;
    }
    applyPerfMode(enabled);
  }

  function measureUiFps(durationMs = 5000, detailBind = 'boost-fps-detail') {
    return new Promise((resolve) => {
      const deltas = [];
      let started = 0;
      let last = 0;
      let frames = 0;
      const frame = (now) => {
        if (!started) {
          started = now;
          last = now;
          requestAnimationFrame(frame);
          return;
        }
        const delta = now - last;
        last = now;
        if (delta > 0) deltas.push(delta);
        frames += 1;
        const elapsed = now - started;
        if (elapsed < durationMs) {
          bind(detailBind, `Medindo… ${((durationMs - elapsed) / 1000).toFixed(1)} s restantes`);
          requestAnimationFrame(frame);
          return;
        }
        const rates = deltas.map((dt) => 1000 / dt).sort((a, b) => a - b);
        const worst = Math.max(1, Math.ceil(rates.length * 0.01));
        const low1 = rates.slice(0, worst).reduce((sum, value) => sum + value, 0) / worst;
        resolve({ avg: frames / (elapsed / 1000), low1, frames });
      };
      requestAnimationFrame(frame);
    });
  }

  async function runUiFps() {
    if (uiFpsState.running) return;
    uiFpsState.running = true;
    const button = $('#ui-fps-start');
    if (button) button.disabled = true;
    bind('boost-fps', '…');
    bind('boost-fps-detail', 'Medindo a fluidez da interface…');
    const perf = document.body.classList.contains('perf-mode');
    const result = await measureUiFps(5000);
    uiFpsState.running = false;
    if (button) button.disabled = false;
    bind('boost-fps', formatNumber(result.avg, 1));
    bind('boost-fps-avg', `${formatNumber(result.avg, 1)} FPS`);
    bind('boost-fps-low', `${formatNumber(result.low1, 1)} FPS`);
    bind('boost-fps-frames', String(result.frames));
    bind('boost-fps-detail', perf
      ? 'Medido com o modo desempenho ativo (sem blur/sombras).'
      : 'Medido com o visual de vidro completo.');
    const previous = uiFpsState.previous;
    uiFpsState.previous = { ...result, perf };
    if (previous && previous.perf !== perf) {
      const glass = previous.perf ? result.avg : previous.avg;
      const fast = previous.perf ? previous.avg : result.avg;
      const gain = glass > 0 ? ((fast - glass) / glass) * 100 : 0;
      bind('boost-fps-compare', `Vidro: ${formatNumber(glass, 1)} FPS → desempenho: ${formatNumber(fast, 1)} FPS (${gain >= 0 ? '+' : ''}${formatNumber(gain, 0)}%).`);
      toast(`Comparação de FPS: ${gain >= 0 ? '+' : ''}${formatNumber(gain, 0)}%.`);
    } else {
      bind('boost-fps-compare', 'Para comparar: meça, ative o modo desempenho e meça de novo.');
    }
  }

  function initBoostGpuContext() {
    if (boostGpuState.ctx) return boostGpuState.ctx;
    const canvas = $('#boost-gpu-canvas');
    if (!canvas) return null;
    const gl = canvas.getContext('webgl', { alpha: false, antialias: false, depth: false, stencil: false, powerPreference: 'high-performance' })
      || canvas.getContext('experimental-webgl');
    if (!gl) return null;
    const program = createGpuProgram(gl);
    if (!program) return null;
    gl.useProgram(program);
    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const aPos = gl.getAttribLocation(program, 'a_pos');
    gl.enableVertexAttribArray(aPos);
    gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);
    boostGpuState.ctx = {
      canvas,
      gl,
      program,
      uRes: gl.getUniformLocation(program, 'u_res'),
      uTime: gl.getUniformLocation(program, 'u_time'),
    };
    return boostGpuState.ctx;
  }

  function measureGpuScale(ctx, scale, durationMs) {
    const { gl, canvas, program, uRes, uTime } = ctx;
    canvas.width = Math.max(1, Math.round(640 * scale));
    canvas.height = Math.max(1, Math.round(360 * scale));
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.useProgram(program);
    gl.uniform2f(uRes, canvas.width, canvas.height);
    gl.uniform1f(uTime, 1.0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gl.finish();
    let frames = 0;
    const started = performance.now();
    for (;;) {
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      gl.finish();
      frames += 1;
      if (performance.now() - started >= durationMs) break;
    }
    const elapsed = performance.now() - started;
    return (frames * 1000) / elapsed;
  }

  async function runGpuScales() {
    const button = $('#boost-gpu-start');
    if (!button || boostGpuState.running) return;
    const ctx = initBoostGpuContext();
    if (!ctx) {
      bind('boost-gpu-100-delta', 'sem WebGL');
      return;
    }
    boostGpuState.running = true;
    button.disabled = true;
    const results = {};
    for (const scale of [100, 75, 50]) {
      bind(`boost-gpu-${scale}`, '…');
      bind(`boost-gpu-${scale}-delta`, '');
      await nextFrame();
      results[scale] = measureGpuScale(ctx, scale / 100, 500);
      bind(`boost-gpu-${scale}`, formatNumber(results[scale]));
      await nextFrame();
    }
    const base = results[100] || 1;
    bind('boost-gpu-100-delta', 'base');
    [75, 50].forEach((scale) => {
      const gain = ((results[scale] / base) - 1) * 100;
      bind(`boost-gpu-${scale}-delta`, `${gain >= 0 ? '+' : ''}${formatNumber(gain, 0)}%`);
    });
    boostGpuState.running = false;
    button.disabled = false;
  }

  const BOOST_TARGETS = [
    {
      id: 'cf',
      label: 'Cloudflare · 1.1.1.1',
      request: () => ({
        url: `https://speed.cloudflare.com/__down?bytes=1000&t=${Date.now()}`,
        options: { method: 'HEAD', cache: 'no-store', signal: timeoutSignal() },
      }),
    },
    {
      id: 'gg',
      label: 'Google · 8.8.8.8',
      request: () => ({
        url: `https://dns.google/resolve?name=example.com&type=A&t=${Date.now()}`,
        options: { cache: 'no-store', signal: timeoutSignal() },
      }),
    },
  ];

  async function measureTargets(samplesPerTarget = 5) {
    const results = {};
    for (const target of BOOST_TARGETS) {
      const samples = [];
      for (let index = 0; index < samplesPerTarget; index += 1) {
        const { url, options } = target.request();
        const started = performance.now();
        try {
          const response = await fetch(url, options);
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          samples.push(performance.now() - started);
        } catch {
          // amostra perdida: segue com as demais
        }
      }
      if (!samples.length) {
        results[target.id] = null;
        continue;
      }
      const avg = samples.reduce((a, b) => a + b, 0) / samples.length;
      const jitter = samples.length > 1
        ? samples.slice(1).reduce((acc, value, i) => acc + Math.abs(value - samples[i]), 0) / (samples.length - 1)
        : 0;
      results[target.id] = { samples, avg, min: Math.min(...samples), max: Math.max(...samples), jitter };
    }
    return results;
  }

  async function runTargetLatency() {
    const button = $('#boost-lat-start');
    if (!button || button.disabled) return;
    button.disabled = true;
    BOOST_TARGETS.forEach((target) => {
      ['avg', 'min', 'max', 'jitter'].forEach((key) => bind(`boost-${target.id}-${key}`, '…'));
    });
    const results = await measureTargets();
    BOOST_TARGETS.forEach((target) => {
      const value = results[target.id];
      if (value) {
        bind(`boost-${target.id}-avg`, `${Math.round(value.avg)} ms`);
        bind(`boost-${target.id}-min`, `${Math.round(value.min)} ms`);
        bind(`boost-${target.id}-max`, `${Math.round(value.max)} ms`);
        bind(`boost-${target.id}-jitter`, `${Math.round(value.jitter)} ms`);
      } else {
        ['avg', 'min', 'max', 'jitter'].forEach((key) => bind(`boost-${target.id}-${key}`, 'falhou'));
      }
    });
    const entries = Object.entries(results).filter(([, value]) => value).sort((a, b) => a[1].avg - b[1].avg);
    if (entries.length) {
      const best = BOOST_TARGETS.find((target) => target.id === entries[0][0]);
      bind('boost-lat-fastest', `Mais rápido agora: ${best.label} (${Math.round(entries[0][1].avg)} ms).`);
    } else {
      bind('boost-lat-fastest', 'Nenhum alvo respondeu. Verifique a conexão.');
    }
    button.disabled = false;
  }

  // ------------------------------------------------------------------ modo batata
  const POTATO_KEY = 'oo-potato-mode';
  const AUTO_HINT_KEY = 'oo-auto-hint';
  const NET_POLL_MS = 20000;
  const netPollState = { timer: 0 };
  const potatoState = { running: false };

  const POTATO_LABELS = ['Desligado', 'Ligado', 'Supremo'];

  function potatoLevel() {
    if (document.body.classList.contains('potato-supreme')) return 2;
    return document.body.classList.contains('potato-mode') ? 1 : 0;
  }

  function isPotato() {
    return potatoLevel() >= 1;
  }

  function isSupreme() {
    return potatoLevel() === 2;
  }

  function scheduleNetPoll() {
    window.clearInterval(netPollState.timer);
    netPollState.timer = 0;
    // supremo: nenhum update periódico; a página ativa se atualiza ao navegar
    if (isSupreme()) return;
    const interval = isPotato() ? NET_POLL_MS * 2 : NET_POLL_MS;
    netPollState.timer = window.setInterval(() => {
      if (document.hidden) return;
      renderOnlineStatus();
      renderConnection();
    }, interval);
  }

  function setPotatoLevel(level, { remember = true } = {}) {
    const safe = [0, 1, 2].includes(level) ? level : 0;
    document.body.classList.toggle('potato-mode', safe >= 1);
    document.body.classList.toggle('potato-supreme', safe === 2);
    $$('[data-potato-toggle]').forEach((toggle) => {
      toggle.classList.toggle('on', safe >= 1);
      toggle.classList.toggle('supreme', safe === 2);
      toggle.setAttribute('aria-pressed', safe >= 1 ? 'true' : 'false');
      toggle.setAttribute('aria-label', `Modo batata: ${POTATO_LABELS[safe]}. Toque para alternar.`);
      const label = $('.potato-label', toggle);
      if (label) label.textContent = POTATO_LABELS[safe];
    });
    if (remember) {
      try {
        localStorage.setItem(POTATO_KEY, String(safe));
      } catch {
        // sem persistência em modo privado
      }
    }
    scheduleNetPoll();
    renderMovieHistory();
  }

  function restorePotatoMode() {
    let level = 0;
    let automatic = false;
    try {
      const raw = localStorage.getItem(POTATO_KEY);
      if (raw === null) {
        // primeira vez: decide sozinho pelas peças que o navegador expõe
        automatic = true;
        level = deviceQualityLevel();
      } else {
        level = raw === '2' ? 2 : raw === '1' ? 1 : 0;
      }
    } catch {
      level = 0;
    }
    setPotatoLevel(level, { remember: false });
    if (automatic && level > 0) {
      try {
        if (!localStorage.getItem(AUTO_HINT_KEY)) {
          localStorage.setItem(AUTO_HINT_KEY, '1');
          toast(`Modo batata automático (${POTATO_LABELS[level]}): ajustado às peças do seu aparelho. Toque no botão para mudar.`);
        }
      } catch {
        // sem localStorage: só não persiste a dica
      }
    }
  }

  function deviceQualityLevel() {
    // heurística honesta: só o que o navegador expõe (pode vir arredondado)
    const cores = navigator.hardwareConcurrency || 4;
    const memory = navigator.deviceMemory || 4;
    if (cores <= 2 || memory <= 2) return 2;
    if (cores <= 4 || memory <= 4) return 1;
    return 0;
  }

  function cyclePotatoLevel() {
    setPotatoLevel((potatoLevel() + 1) % 3);
    toast([
      'Modo batata desligado.',
      'Modo batata ligado: visual mínimo.',
      'Modo batata supremo: sem updates periódicos e histórico mínimo.',
    ][potatoLevel()]);
  }

  function ensurePotatoAccessible() {
    if (!isPotato()) return;
    const visible = $$('[data-potato-toggle]').some((toggle) => !toggle.closest('[hidden]'));
    if (!visible) setPotatoLevel(0);
  }

  function readConnectionSnapshot() {
    const conn = getConnection();
    const online = navigator.onLine;
    if (!conn) {
      return { text: online ? 'online · sem detalhes' : 'offline', type: null };
    }
    const type = conn.effectiveType || conn.type || null;
    const downlink = typeof conn.downlink === 'number' ? conn.downlink : null;
    const rtt = typeof conn.rtt === 'number' ? conn.rtt : null;
    return {
      text: [
        type ? String(type).toUpperCase() : (online ? 'online' : 'offline'),
        downlink != null ? `${formatNumber(downlink, 1)} Mbps` : null,
        rtt != null ? `${rtt} ms` : null,
      ].filter(Boolean).join(' · '),
      type,
    };
  }

  async function measureLatencySummary() {
    const results = await measureTargets();
    const values = Object.values(results).filter(Boolean);
    if (!values.length) return null;
    return {
      avg: values.reduce((sum, item) => sum + item.avg, 0) / values.length,
      jitter: values.reduce((sum, item) => sum + item.jitter, 0) / values.length,
    };
  }

  async function runPotatoBoost() {
    if (potatoState.running) return;
    potatoState.running = true;
    const buttons = $$('[data-potato-measure]');
    buttons.forEach((button) => { button.disabled = true; });
    ['fps', 'low', 'lat', 'jit', 'conn'].forEach((row) => {
      bind(`potato-${row}-before`, '…');
      bind(`potato-${row}-after`, '…');
    });
    bind('potato-summary', 'Medindo… isso leva ~30 s.');

    const wasLevel = potatoLevel();
    try {
      setPotatoLevel(0, { remember: false });
      bind('potato-measure-detail', '1/4 · visual normal: medindo FPS por 5 s…');
      await nextFrame();
      const fpsBefore = await measureUiFps(5000, 'potato-measure-detail');
      bind('potato-measure-detail', '2/4 · visual normal: testando a latência…');
      const latBefore = await measureLatencySummary();
      const connBefore = readConnectionSnapshot();

      setPotatoLevel(1, { remember: false });
      bind('potato-measure-detail', '3/4 · modo batata: medindo FPS por 5 s…');
      await nextFrame();
      const fpsAfter = await measureUiFps(5000, 'potato-measure-detail');
      bind('potato-measure-detail', '4/4 · modo batata: testando a latência…');
      const latAfter = await measureLatencySummary();
      const connAfter = readConnectionSnapshot();

      bind('potato-fps-before', `${formatNumber(fpsBefore.avg, 1)} FPS`);
      bind('potato-fps-after', `${formatNumber(fpsAfter.avg, 1)} FPS`);
      bind('potato-low-before', `${formatNumber(fpsBefore.low1, 1)} FPS`);
      bind('potato-low-after', `${formatNumber(fpsAfter.low1, 1)} FPS`);
      bind('potato-lat-before', latBefore ? `${Math.round(latBefore.avg)} ms` : 'indisponível');
      bind('potato-lat-after', latAfter ? `${Math.round(latAfter.avg)} ms` : 'indisponível');
      bind('potato-jit-before', latBefore ? `${Math.round(latBefore.jitter)} ms` : 'indisponível');
      bind('potato-jit-after', latAfter ? `${Math.round(latAfter.jitter)} ms` : 'indisponível');
      bind('potato-conn-before', connBefore.text);
      bind('potato-conn-after', connAfter.text);

      const gain = fpsBefore.avg > 0 ? ((fpsAfter.avg - fpsBefore.avg) / fpsBefore.avg) * 100 : null;
      const parts = [
        gain != null ? `${gain >= 0 ? '+' : ''}${formatNumber(gain, 0)}% FPS` : 'FPS indisponível',
        latAfter ? `${Math.round(latAfter.avg)} ms de latência` : 'latência indisponível',
        connAfter.type ? `conexão ${String(connAfter.type).toUpperCase()}` : (navigator.onLine ? 'conexão online' : 'conexão offline'),
      ];
      bind('potato-summary', `Boost: ${parts.join(' · ')}.`);
      bind('potato-measure-detail', 'Medição concluída. O modo voltou ao estado anterior.');
    } catch (error) {
      bind('potato-summary', `Medição falhou: ${errorText(error)}.`);
      bind('potato-measure-detail', 'Não foi possível medir tudo agora.');
    } finally {
      setPotatoLevel(wasLevel);
      potatoState.running = false;
      buttons.forEach((button) => { button.disabled = false; });
    }
  }

  // ------------------------------------------------------------------ celulares
  const MY_PHONES_KEY = 'oo-my-phones';
  const celularState = { myPhones: null, query: '' };

  // Catálogo embutido (offline): marca, ano aproximado, faixa de preço e specs resumidas.
  const PHONE_CATALOG = [
    { id: 'a13', brand: 'Samsung', name: 'Galaxy A13', year: 2022, price: 'R$ 700–1.100', ram: 4, storage: 32, system: 'Android 13 (One UI)', android: 13 },
    { id: 'a50', brand: 'Samsung', name: 'Galaxy A50', year: 2019, price: 'R$ 400–700 (usado)', ram: 4, storage: 64, system: 'Android 11 (One UI 3)', android: 11 },
    { id: 'moto-g06', brand: 'Motorola', name: 'Moto G06', year: 2025, price: 'R$ 800–1.200', ram: 4, storage: 128, system: 'Android 15', android: 15 },
    { id: 'redmi-15c', brand: 'Xiaomi', name: 'Redmi 15C', year: 2025, price: 'R$ 1.000–1.400', ram: 6, storage: 128, system: 'Android 15 (HyperOS)', android: 15 },
    { id: 'iphone-13', brand: 'Apple', name: 'iPhone 13', year: 2021, price: 'R$ 2.500–3.500', ram: 4, storage: 128, system: 'iOS (suporte da Apple)', android: null },
    { id: 'samsung-a36', brand: 'Samsung', name: 'Galaxy A36 5G', year: 2025, price: 'R$ 1.800–2.300', ram: 8, storage: 128, system: 'Android 15 (One UI 7)', android: 15 },
    { id: 'samsung-a56', brand: 'Samsung', name: 'Galaxy A56 5G', year: 2025, price: 'R$ 2.400–3.000', ram: 8, storage: 256, system: 'Android 15 (One UI 7)', android: 15 },
    { id: 'samsung-s24', brand: 'Samsung', name: 'Galaxy S24', year: 2024, price: 'R$ 3.500–4.500', ram: 8, storage: 256, system: 'Android 14 (One UI 6.1)', android: 14 },
    { id: 'moto-g54', brand: 'Motorola', name: 'Moto G54 5G', year: 2023, price: 'R$ 1.100–1.500', ram: 8, storage: 128, system: 'Android 13', android: 13 },
    { id: 'moto-g56', brand: 'Motorola', name: 'Moto G56 5G', year: 2025, price: 'R$ 1.600–2.000', ram: 8, storage: 256, system: 'Android 15', android: 15 },
    { id: 'moto-g86', brand: 'Motorola', name: 'Moto G86 5G', year: 2025, price: 'R$ 2.200–2.800', ram: 8, storage: 256, system: 'Android 15', android: 15 },
    { id: 'redmi-note-13', brand: 'Xiaomi', name: 'Redmi Note 13', year: 2024, price: 'R$ 1.300–1.700', ram: 8, storage: 128, system: 'Android 13 (HyperOS)', android: 13 },
    { id: 'redmi-note-14', brand: 'Xiaomi', name: 'Redmi Note 14', year: 2025, price: 'R$ 1.500–2.000', ram: 8, storage: 256, system: 'Android 14 (HyperOS)', android: 14 },
    { id: 'poco-x7', brand: 'Poco', name: 'Poco X7', year: 2025, price: 'R$ 2.000–2.600', ram: 8, storage: 256, system: 'Android 15 (HyperOS)', android: 15 },
    { id: 'realme-c73', brand: 'Realme', name: 'C73', year: 2025, price: 'R$ 900–1.200', ram: 6, storage: 128, system: 'Android 15 (realme UI)', android: 15 },
    { id: 'iphone-11', brand: 'Apple', name: 'iPhone 11', year: 2019, price: 'R$ 1.500–2.000', ram: 4, storage: 64, system: 'iOS (suporte da Apple)', android: null },
    { id: 'iphone-15', brand: 'Apple', name: 'iPhone 15', year: 2023, price: 'R$ 4.000–5.000', ram: 6, storage: 128, system: 'iOS (suporte da Apple)', android: null },
    { id: 'samsung-a15', brand: 'Samsung', name: 'Galaxy A15', year: 2024, price: 'R$ 1.000–1.300', ram: 6, storage: 128, system: 'Android 14 (One UI 6)', android: 14 },
    { id: 'moto-e14', brand: 'Motorola', name: 'Moto E14', year: 2024, price: 'R$ 500–700', ram: 2, storage: 64, system: 'Android 14 (Go)', android: 14 },
    { id: 'redmi-a5', brand: 'Xiaomi', name: 'Redmi A5', year: 2025, price: 'R$ 600–800', ram: 4, storage: 64, system: 'Android 15 (Go)', android: 15 },
    { id: 'poco-c75', brand: 'Poco', name: 'Poco C75', year: 2024, price: 'R$ 800–1.000', ram: 6, storage: 128, system: 'Android 14 (HyperOS)', android: 14 },
    { id: 'iphone-se-3', brand: 'Apple', name: 'iPhone SE (3ª geração)', year: 2022, price: 'R$ 1.800–2.400', ram: 4, storage: 64, system: 'iOS (suporte da Apple)', android: null },
    { id: 'iphone-12', brand: 'Apple', name: 'iPhone 12', year: 2020, price: 'R$ 2.500–3.000', ram: 4, storage: 64, system: 'iOS (suporte da Apple)', android: null },
    { id: 'samsung-s23', brand: 'Samsung', name: 'Galaxy S23', year: 2023, price: 'R$ 2.700–3.200', ram: 8, storage: 128, system: 'Android 13 (One UI 5.1)', android: 13 },
    { id: 'samsung-s23-fe', brand: 'Samsung', name: 'Galaxy S23 FE', year: 2023, price: 'R$ 3.000–3.500', ram: 8, storage: 128, system: 'Android 14 (One UI 6)', android: 14 },
    { id: 'iphone-14', brand: 'Apple', name: 'iPhone 14', year: 2022, price: 'R$ 3.100–3.600', ram: 6, storage: 128, system: 'iOS (suporte da Apple)', android: null },
    { id: 'moto-edge-50', brand: 'Motorola', name: 'Moto Edge 50', year: 2024, price: 'R$ 3.200–3.800', ram: 8, storage: 256, system: 'Android 14', android: 14 },
    { id: 'samsung-s24-plus', brand: 'Samsung', name: 'Galaxy S24+', year: 2024, price: 'R$ 3.800–4.400', ram: 12, storage: 256, system: 'Android 14 (One UI 6.1)', android: 14 },
    { id: 'iphone-13-pro', brand: 'Apple', name: 'iPhone 13 Pro', year: 2021, price: 'R$ 3.600–4.200', ram: 6, storage: 128, system: 'iOS (suporte da Apple)', android: null },
    { id: 'galaxy-z-flip5', brand: 'Samsung', name: 'Galaxy Z Flip5', year: 2023, price: 'R$ 4.000–4.600', ram: 8, storage: 256, system: 'Android 13 (One UI 5.1)', android: 13 },
    { id: 'iphone-15-pro', brand: 'Apple', name: 'iPhone 15 Pro', year: 2023, price: 'R$ 4.300–5.000', ram: 8, storage: 128, system: 'iOS (suporte da Apple)', android: null },
    { id: 'samsung-s24-ultra', brand: 'Samsung', name: 'Galaxy S24 Ultra', year: 2024, price: 'R$ 4.500–5.200', ram: 12, storage: 256, system: 'Android 14 (One UI 6.1)', android: 14 },
    { id: 'iphone-16', brand: 'Apple', name: 'iPhone 16', year: 2024, price: 'R$ 4.600–5.300', ram: 8, storage: 128, system: 'iOS (suporte da Apple)', android: null },
    { id: 'iphone-15-pro-max', brand: 'Apple', name: 'iPhone 15 Pro Max', year: 2023, price: 'R$ 4.800–5.500', ram: 8, storage: 256, system: 'iOS (suporte da Apple)', android: null },
  ];

  const normalizeText = (value) => String(value).toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');

  const catalogById = (id) => PHONE_CATALOG.find((model) => model.id === id) || null;

  function detectPhoneModel() {
    const ua = navigator.userAgent || '';
    if (/SM-A13\d/i.test(ua)) return 'a13';
    if (/SM-A50\d/i.test(ua)) return 'a50';
    return null;
  }

  function loadMyPhones() {
    try {
      const value = JSON.parse(localStorage.getItem(MY_PHONES_KEY) || 'null');
      if (Array.isArray(value)) return value.filter((id) => catalogById(id));
    } catch {
      // valor inválido: volta ao padrão
    }
    return ['a13', 'a50'];
  }

  function saveMyPhones() {
    try {
      localStorage.setItem(MY_PHONES_KEY, JSON.stringify(celularState.myPhones));
    } catch {
      // sem persistência em modo privado
    }
  }

  // Dicas geradas por regras a partir das specs (sem dados inventados: cada regra cita o motivo).
  function generateTips(model) {
    const tips = [];
    const isIos = model.brand === 'Apple';
    if (model.storage < 64) {
      tips.push(`Espaço apertado (${model.storage} GB): limpe o cache dos apps grandes, mova fotos para nuvem ou cartão SD e desinstale duplicados.`);
    } else if (model.storage < 128) {
      tips.push(`Armazenamento de ${model.storage} GB: evite jogos enormes e mantenha ~20% livre para o sistema respirar.`);
    } else {
      tips.push(`Armazenamento de ${model.storage} GB: espaço não é o problema; use backup em nuvem mesmo assim.`);
    }
    if (isIos) {
      tips.push('iPhone: ative “Descarregar apps” (Ajustes → App Store), otimize as fotos com iCloud e veja a saúde da bateria em Ajustes → Bateria.');
    } else if (model.android <= 11) {
      tips.push(`Android ${model.android} sem patches novos: evite apps bancários no aparelho, não instale APK fora da loja e prefira outro celular para transações.`);
    } else if (model.android <= 13) {
      tips.push(`Android ${model.android}: confira atualizações em Configurações e mantenha o Play Protect ligado - o suporte pode estar perto do fim.`);
    } else {
      tips.push('Android recente: mantenha as atualizações em dia e o Play Protect ligado.');
    }
    if (model.ram > 8) {
      tips.push(`Com ${model.ram} GB de RAM dá para jogar: feche apps em segundo plano, não carregue enquanto joga e use o modo jogo do sistema.`);
    } else if (model.ram <= 4) {
      tips.push(`Com ${model.ram} GB de RAM, menos apps ao mesmo tempo: feche os recentes antes de jogar e prefira launchers leves.`);
    }
    if (model.year <= 2020) {
      tips.push(`Aparelho de ${model.year}: avalie a bateria (se inchar, troque já) e tenha expectativas realistas com apps novos.`);
    }
    if (model.brand === 'Samsung') tips.push('Samsung: desative apps da Samsung que não usa (Configurações → Apps) e reduza animações em Opções do desenvolvedor.');
    if (model.brand === 'Xiaomi' || model.brand === 'Poco') tips.push('Xiaomi/Poco: desative anúncios do sistema (Ajustes → Senhas e segurança → Autorização e revogação → serviços de MSA) e limpe o cache no app Segurança.');
    if (model.brand === 'Motorola') tips.push('Motorola: Android quase puro; o ganho vem de remover apps pré-instalados e limpar o cache.');
    if (model.brand === 'Realme') tips.push('Realme: desative apps duplicados da realme UI e os anúncios em Configurações → Recomendações de conteúdo.');
    return tips;
  }

  function buildPhoneCard(model) {
    const card = document.createElement('article');
    card.className = 'card phone-card';
    card.dataset.phoneCard = model.id;
    const tips = generateTips(model);
    const isIos = model.brand === 'Apple';
    card.innerHTML = `
      <header class="card-head">
        <div class="card-title">
          <span class="card-icon ${isIos ? 'tone-purple' : 'tone-blue'}"><svg aria-hidden="true"><use href="#i-phone"/></svg></span>
          <h3>${model.brand} ${model.name}</h3>
        </div>
        <button class="btn btn-xs btn-ghost" type="button" data-remove-phone="${model.id}">Remover</button>
      </header>
      <div class="stat-row">
        <div class="stat"><span>RAM</span><strong>${model.ram} GB</strong></div>
        <div class="stat"><span>Armazenamento</span><strong>${model.storage} GB</strong></div>
        <div class="stat"><span>Sistema</span><strong>${model.system}</strong></div>
        <div class="stat"><span>Preço</span><strong>${model.price}</strong></div>
      </div>
      <div class="section-head between phone-card-head">
        <span class="hint">${model.year} · dicas por regra</span>
        <span class="chip" data-bind="${model.id}-progress">0/0</span>
      </div>
      <div class="bar"><span class="bar-fill" data-bar="${model.id}"></span></div>
      <div class="checklist">
        ${tips.map((tip, index) => `
          <label class="check-item">
            <input type="checkbox" data-check="${model.id}-tip-${index + 1}">
            <span class="check-box" aria-hidden="true"><svg><use href="#i-check"/></svg></span>
            <span class="check-text"><strong>Dica ${index + 1}</strong><small>${tip}</small></span>
          </label>`).join('')}
      </div>
      <div class="actions">
        <button class="btn btn-ghost btn-xs" type="button" data-check-reset="${model.id}">Zerar checklist</button>
      </div>
    `;
    return card;
  }

  function renderCatalog() {
    const container = $('#phone-catalog');
    if (!container) return;
    const mine = celularState.myPhones || [];
    const tokens = normalizeText(celularState.query).split(/\s+/).filter(Boolean);
    container.innerHTML = '';
    let visible = 0;
    PHONE_CATALOG.forEach((model) => {
      const haystack = normalizeText(`${model.brand} ${model.name}`);
      if (tokens.length && !tokens.every((token) => haystack.includes(token))) return;
      visible += 1;
      const added = mine.includes(model.id);
      const row = document.createElement('article');
      row.className = `phone-row${added ? ' added' : ''}`;
      row.innerHTML = `
        <div class="phone-row-main">
          <span class="phone-brand">${model.brand}</span>
          <strong>${model.name}</strong>
          <p class="phone-specs">${model.year} · ${model.ram} GB RAM · ${model.storage} GB · ${model.system} · ${model.price}</p>
        </div>
        ${added
          ? `<button class="btn btn-xs btn-ghost" type="button" data-remove-phone="${model.id}">Remover</button>`
          : `<button class="btn btn-xs btn-primary" type="button" data-add-phone="${model.id}">Adicionar</button>`}
      `;
      container.append(row);
    });
    bind('catalog-visible', tokens.length
      ? `${visible} de ${PHONE_CATALOG.length} modelos`
      : `${PHONE_CATALOG.length} modelos no catálogo`);
    const empty = $('#catalog-empty');
    if (empty) empty.hidden = visible > 0;
  }

  function renderMyPhones() {
    const dynamic = $('#phone-cards-dynamic');
    if (!dynamic) return;
    dynamic.innerHTML = '';
    celularState.myPhones.forEach((id) => {
      if (id === 'a13' || id === 'a50') return; // cards estáticos detalhados
      const model = catalogById(id);
      if (!model) return;
      dynamic.append(buildPhoneCard(model));
      initChecklist(id);
    });
    $$('[data-model-section]').forEach((section) => {
      section.hidden = !celularState.myPhones.includes(section.dataset.modelSection);
    });
    bind('my-phones-count', String(celularState.myPhones.length));
    const empty = $('#my-phones-empty');
    if (empty) empty.hidden = celularState.myPhones.length > 0;
    renderCatalog();
  }

  function addPhone(id) {
    if (!catalogById(id) || celularState.myPhones.includes(id)) return;
    celularState.myPhones.push(id);
    saveMyPhones();
    renderMyPhones();
    toast(`${catalogById(id).name} adicionado em Meus celulares.`);
  }

  function removePhone(id) {
    const index = celularState.myPhones.indexOf(id);
    if (index === -1) return;
    celularState.myPhones.splice(index, 1);
    saveMyPhones();
    renderMyPhones();
    // se não sobrou nenhum cartão com a pill, o modo batata não pode ficar ligado sem acesso
    ensurePotatoAccessible();
    toast(`${catalogById(id)?.name || 'Celular'} removido.`);
  }

  function resetChecklist(model) {
    saveChecks(model, []);
    $$(`[data-check^="${model}-"]`).forEach((box) => { box.checked = false; });
    renderCheckProgress(model);
    toast('Checklist zerado.');
  }

  function refreshChecklists() {
    (celularState.myPhones || []).forEach((id) => renderCheckProgress(id));
  }

  function loadChecks(model) {
    try {
      const value = JSON.parse(localStorage.getItem(`oo-check-${model}`) || '[]');
      return Array.isArray(value) ? value : [];
    } catch {
      return [];
    }
  }

  function saveChecks(model, values) {
    try {
      localStorage.setItem(`oo-check-${model}`, JSON.stringify(values));
    } catch {
      // sem persistência em modo privado
    }
  }

  function renderCheckProgress(model) {
    const boxes = $$(`[data-check^="${model}-"]`);
    const done = boxes.filter((box) => box.checked).length;
    bind(`${model}-progress`, `${done}/${boxes.length}`);
    setBar(model, boxes.length ? (done / boxes.length) * 100 : 0);
  }

  function initChecklist(model) {
    const saved = new Set(loadChecks(model));
    $$(`[data-check^="${model}-"]`).forEach((box) => {
      box.checked = saved.has(box.dataset.check);
      box.addEventListener('change', () => {
        const current = $$(`[data-check^="${model}-"]`).filter((item) => item.checked).map((item) => item.dataset.check);
        saveChecks(model, current);
        renderCheckProgress(model);
      });
    });
    renderCheckProgress(model);
  }

  function initCelulares() {
    celularState.myPhones = loadMyPhones();
    const detected = detectPhoneModel();
    if (detected) {
      const model = catalogById(detected);
      bind('celular-status', `Detectado pelo navegador: ${model.brand} ${model.name}.`);
    } else {
      bind('celular-status', 'Modelo não identificado pelo navegador (comum no Chrome do Android) - use a busca.');
    }
    document.addEventListener('click', (event) => {
      const add = event.target.closest('[data-add-phone]');
      if (add) { addPhone(add.dataset.addPhone); return; }
      const remove = event.target.closest('[data-remove-phone]');
      if (remove) { removePhone(remove.dataset.removePhone); return; }
      const reset = event.target.closest('[data-check-reset]');
      if (reset) { resetChecklist(reset.dataset.checkReset); return; }
      const see = event.target.closest('[data-see-phone]');
      if (see) openPhoneCard(see.dataset.seePhone);
    });
    const search = $('#phone-search');
    if (search) {
      search.addEventListener('input', () => {
        celularState.query = search.value;
        renderCatalog();
      });
    }
    initChecklist('a13');
    initChecklist('a50');
    renderMyPhones();
  }

  // ------------------------------------------------------------------ melhoria
  const IMPROVE_LIMIT_DEFAULT = 1900;

  function priceRange(model) {
    const numbers = [...String(model.price).matchAll(/[\d.]+/g)]
      .map((match) => Number(match[0].replace(/\./g, '')))
      .filter((value) => value >= 100);
    return { from: numbers[0] || 0, to: numbers[1] || numbers[0] || 0 };
  }

  function phoneScore(model) {
    const ram = Math.min(model.ram, 16) * 4;
    const storage = Math.min(model.storage, 512) / 16;
    const age = clamp(model.year - 2017, 0, 10) * 3;
    const system = model.android == null ? 9 : clamp(model.android - 8, 0, 8) * 2;
    return ram + storage + age + system;
  }

  function currentCatalogModel() {
    const detected = detectPhoneModel();
    if (detected) return catalogById(detected);
    const saved = (celularState.myPhones || [])[0];
    return saved ? catalogById(saved) : null;
  }

  function renderImproveDevice() {
    const model = currentCatalogModel();
    const container = $('#improve-weakness');
    if (!model) {
      bind('improve-device-chip', 'sem aparelho');
      bind('improve-device', 'Nenhum aparelho identificado. Adicione um celular em “Meus celulares” ou use a busca da aba Celulares.');
      if (container) container.innerHTML = '';
      return;
    }
    bind('improve-device-chip', model.brand);
    bind('improve-device', `${model.brand} ${model.name} · ${model.year} · ${model.system} · ${model.ram} GB RAM · ${model.storage} GB`);
    const weakness = [
      { label: 'Armazenamento', value: `${model.storage} GB`, tone: model.storage < 64 ? 'crit' : model.storage < 128 ? 'warn' : '' },
      { label: 'RAM', value: `${model.ram} GB`, tone: model.ram <= 4 ? 'crit' : model.ram < 8 ? 'warn' : '' },
      { label: 'Ano', value: String(model.year), tone: model.year <= 2020 ? 'crit' : model.year <= 2022 ? 'warn' : '' },
      { label: 'Sistema', value: model.system, tone: model.android != null && model.android <= 11 ? 'crit' : model.android != null && model.android <= 13 ? 'warn' : '' },
    ];
    if (!container) return;
    container.innerHTML = '';
    weakness.forEach((item) => {
      const stat = document.createElement('div');
      stat.className = `stat ${item.tone}`.trim();
      const label = document.createElement('span');
      label.textContent = item.label;
      const value = document.createElement('strong');
      value.textContent = item.value;
      stat.append(label, value);
      container.append(stat);
    });
  }

  function whyRecommendation(model) {
    const current = currentCatalogModel();
    const reasons = [];
    if (current && current.id !== model.id) {
      if (model.ram > current.ram) reasons.push(`${model.ram} GB de RAM (seu ${current.name} tem ${current.ram} GB)`);
      if (model.storage > current.storage) reasons.push(`${Math.max(2, Math.round(model.storage / Math.max(1, current.storage)))}× mais armazenamento (${model.storage} GB)`);
      if (model.year > current.year) reasons.push(`mais novo (${model.year} vs ${current.year})`);
      if (model.android != null && current.android != null && model.android > current.android) reasons.push(`Android ${model.android} contra ${current.android}`);
    }
    if (!reasons.length) {
      if (model.ram >= 8) reasons.push(`${model.ram} GB de RAM para jogos e vários apps`);
      if (model.storage >= 256) reasons.push(`${model.storage} GB de espaço`);
      if (model.year >= 2024) reasons.push('modelo recente');
      if (model.android == null) reasons.push('iOS com suporte da Apple');
      else if (model.android >= 14) reasons.push('sistema atualizado');
    }
    if (!reasons.length) reasons.push('a melhor pontuação dentro do seu limite');
    return reasons.slice(0, 2).join(' · ');
  }

  function buildImproveCard(model, index) {
    const card = document.createElement('article');
    card.className = 'card improve-card';
    card.dataset.improveCard = model.id;
    const query = encodeURIComponent(`${model.brand} ${model.name}`);
    const shops = [
      ['Mercado Livre', `https://lista.mercadolivre.com.br/${query}`],
      ['Amazon', `https://www.amazon.com.br/s?k=${query}`],
      ['Shopee', `https://shopee.com.br/search?keyword=${query}`],
      ['OLX', `https://www.olx.com.br/brasil?q=${query}`],
    ];
    card.innerHTML = `
      <header class="card-head">
        <div class="card-title">
          <span class="card-icon tone-green"><svg aria-hidden="true"><use href="#i-boost"/></svg></span>
          <h3>${index + 1}º · ${model.brand} ${model.name}</h3>
        </div>
        <span class="chip">${model.price}</span>
      </header>
      <p class="text">${model.ram} GB RAM · ${model.storage} GB · ${model.system} · ${model.year}</p>
      <div class="why-line"><span class="why-tag">Laren</span><span>${whyRecommendation(model)}</span></div>
      <div class="actions">
        <button class="btn btn-ghost" type="button" data-see-phone="${model.id}">Ver dicas</button>
      </div>
      <div class="shop-row">
        ${shops.map(([label, url]) => `<a class="btn btn-xs btn-ghost" href="${url}" target="_blank" rel="noopener">${label}</a>`).join('')}
      </div>
    `;
    return card;
  }

  function renderImprove() {
    const slider = $('#improve-limit');
    const limit = slider ? Number(slider.value) || IMPROVE_LIMIT_DEFAULT : IMPROVE_LIMIT_DEFAULT;
    bind('improve-limit-chip', `R$ ${formatNumber(limit)}`);
    const container = $('#improve-results');
    if (!container) return;
    container.innerHTML = '';
    const picks = PHONE_CATALOG
      .map((model) => ({ model, range: priceRange(model) }))
      .filter((item) => item.range.from > 0 && item.range.from <= limit)
      .sort((a, b) => phoneScore(b.model) - phoneScore(a.model) || a.range.from - b.range.from)
      .slice(0, 3);
    picks.forEach((item, index) => container.append(buildImproveCard(item.model, index)));
    bind('improve-count', `${picks.length} de ${PHONE_CATALOG.length}`);
    const empty = $('#improve-empty');
    if (empty) empty.hidden = picks.length > 0;
  }

  function openPhoneCard(id) {
    if (!celularState.myPhones.includes(id)) addPhone(id);
    showPage('celulares');
    const target = document.querySelector(`[data-phone-card="${id}"]`) || document.querySelector(`[data-model-section="${id}"]`);
    if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function initMelhoria() {
    $('#improve-limit')?.addEventListener('input', renderImprove);
    renderImproveDevice();
    renderImprove();
  }

  // ------------------------------------------------------------------ filmes
  const MOVIE_HISTORY_KEY = 'oo-movie-history';
  const NUVIO_STORE = 'https://play.google.com/store/apps/details?id=com.nuvio.app';
  const movieState = { service: 'netflix', fallbackTimer: 0, speechTimer: 0, searchToken: 0, hideHandler: null };

  const STREAMING_SERVICES = [
    { id: 'netflix', label: 'Netflix', color: '#e50914', scheme: 'netflix://', search: (q) => `https://www.netflix.com/search?q=${encodeURIComponent(q)}` },
    { id: 'prime', label: 'Prime Video', color: '#00a8e1', scheme: 'primevideo://', search: (q) => `https://www.primevideo.com/search?phrase=${encodeURIComponent(q)}` },
    { id: 'disney', label: 'Disney+', color: '#1f57d6', scheme: 'disneyplus://', search: (q) => `https://www.disneyplus.com/search?q=${encodeURIComponent(q)}` },
    { id: 'max', label: 'Max', color: '#7b2ff2', scheme: 'max://', search: (q) => `https://play.max.com/search?q=${encodeURIComponent(q)}` },
    { id: 'youtube', label: 'YouTube', color: '#ff0033', scheme: 'youtube://', search: (q) => `https://www.youtube.com/results?search_query=${encodeURIComponent(q)}` },
    { id: 'ytmusic', label: 'YouTube Music', color: '#ff0033', scheme: 'youtubemusic://', search: (q) => `https://music.youtube.com/search?q=${encodeURIComponent(q)}` },
    { id: 'spotify', label: 'Spotify', color: '#1db954', scheme: 'spotify://', search: (q) => `https://open.spotify.com/search/${encodeURIComponent(q)}` },
    { id: 'deezer', label: 'Deezer', color: '#a238ff', scheme: 'deezer://', search: (q) => `https://www.deezer.com/search/${encodeURIComponent(q)}` },
    { id: 'globoplay', label: 'Globoplay', color: '#e51a2d', scheme: 'globoplay://', search: (q) => `https://globoplay.globo.com/busca/?q=${encodeURIComponent(q)}` },
    { id: 'twitch', label: 'Twitch', color: '#9146ff', scheme: 'twitch://', search: (q) => `https://www.twitch.tv/search?term=${encodeURIComponent(q)}` },
    { id: 'crunchyroll', label: 'Crunchyroll', color: '#f47521', scheme: 'crunchyroll://', search: (q) => `https://www.crunchyroll.com/search?q=${encodeURIComponent(q)}` },
    { id: 'paramount', label: 'Paramount+', color: '#0064ff', scheme: 'paramountplus://', search: (q) => `https://www.paramountplus.com/search/?q=${encodeURIComponent(q)}` },
    { id: 'appletv', label: 'Apple TV+', color: '#94a3b8', scheme: 'videos://', search: (q) => `https://tv.apple.com/search?term=${encodeURIComponent(q)}` },
    { id: 'plutotv', label: 'Pluto TV', color: '#facc15', scheme: 'plutotv://', search: (q) => `https://pluto.tv/br/search?q=${encodeURIComponent(q)}` },
    { id: 'stremio', label: 'Stremio', color: '#6d28d9', scheme: 'stremio://', search: () => 'https://web.stremio.com' },
    { id: 'nuvio', label: 'Nuvio', color: '#8b5cf6', scheme: 'intent://#Intent;package=com.nuvio.app;end', search: null, store: NUVIO_STORE },
    { id: 'navegador', label: 'Navegador', color: '#cbd5e1', scheme: null, search: (q) => `https://www.google.com/search?q=${encodeURIComponent(q)}` },
  ];

  const serviceById = (id) => STREAMING_SERVICES.find((item) => item.id === id) || STREAMING_SERVICES[0];

  function setMovieService(id) {
    movieState.service = serviceById(id).id;
    $$('[data-service]').forEach((button) => {
      const active = button.dataset.service === movieState.service;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }

  const movieHistoryLimit = () => (isSupreme() ? 1 : 5);

  function loadMovieHistory() {
    try {
      const value = JSON.parse(localStorage.getItem(MOVIE_HISTORY_KEY) || '[]');
      if (!Array.isArray(value)) return [];
      return value
        .filter((item) => item && typeof item.movie === 'string' && item.movie.trim())
        .map((item) => ({ movie: item.movie.slice(0, 80), service: serviceById(item.service).id }))
        .slice(0, 5);
    } catch {
      return [];
    }
  }

  function saveMovieHistory(entries) {
    try {
      localStorage.setItem(MOVIE_HISTORY_KEY, JSON.stringify(entries.slice(0, 5)));
    } catch {
      // sem persistência em modo privado
    }
  }

  function renderMovieHistory() {
    const container = $('#movie-history');
    if (!container) return;
    container.innerHTML = '';
    const entries = loadMovieHistory().slice(0, movieHistoryLimit());
    const wrap = $('#movie-history-wrap');
    if (wrap) wrap.hidden = entries.length === 0;
    entries.forEach((entry) => {
      const service = serviceById(entry.service);
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'history-chip';
      chip.title = `${entry.movie} · ${service.label}`;
      const dot = document.createElement('span');
      dot.className = 'service-dot';
      dot.style.setProperty('--dot', service.color);
      dot.setAttribute('aria-hidden', 'true');
      chip.append(dot, document.createTextNode(entry.movie));
      chip.addEventListener('click', () => {
        const input = $('#movie-input');
        if (input) input.value = entry.movie;
        setMovieService(service.id);
        runMovieSearch(entry.movie);
      });
      container.append(chip);
    });
  }

  function pushMovieHistory(movie, service) {
    const entries = loadMovieHistory().filter((entry) => !(entry.movie === movie && entry.service === service));
    entries.unshift({ movie: movie.slice(0, 80), service });
    saveMovieHistory(entries.slice(0, movieHistoryLimit()));
    renderMovieHistory();
  }

  function cancelFallback() {
    if (movieState.fallbackTimer) {
      window.clearTimeout(movieState.fallbackTimer);
      movieState.fallbackTimer = 0;
    }
    if (movieState.hideHandler) {
      document.removeEventListener('visibilitychange', movieState.hideHandler);
      movieState.hideHandler = null;
    }
  }

  function openDeepLink(scheme, fallbackUrl) {
    cancelFallback();
    movieState.hideHandler = () => {
      if (!document.hidden) return;
      cancelFallback();
    };
    document.addEventListener('visibilitychange', movieState.hideHandler);
    movieState.fallbackTimer = window.setTimeout(() => {
      cancelFallback();
      window.location.href = fallbackUrl;
    }, 1200);
    try {
      window.location.href = scheme;
    } catch {
      cancelFallback();
      window.location.href = fallbackUrl;
    }
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch {
      // segue para o fallback
    }
    let area = null;
    try {
      area = document.createElement('textarea');
      area.value = text;
      area.setAttribute('readonly', '');
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.append(area);
      area.select();
      return document.execCommand('copy');
    } catch {
      return false;
    } finally {
      if (area) area.remove();
    }
  }

  function runMovieSearch(movie) {
    const query = String(movie || '').trim();
    if (!query) {
      bind('laren-speech', 'Me diz o nome do filme primeiro.');
      return;
    }
    const service = serviceById(movieState.service);
    const result = $('#movie-result');
    const link = $('#movie-open-web');
    const face = $('.laren-face');
    const token = ++movieState.searchToken;
    if (face) face.classList.add('lg');
    if (result) result.hidden = false;
    window.clearTimeout(movieState.speechTimer);
    pushMovieHistory(query, service.id);

    if (service.id === 'nuvio') {
      if (link) {
        link.href = NUVIO_STORE;
        link.textContent = 'Abrir a Play Store';
      }
      bind('movie-result-text', `Nuvio · “${query}”`);
      bind('laren-speech', `Copiando “${query}” e abrindo o Nuvio…`);
      copyText(query).then((copied) => {
        if (movieState.searchToken !== token) return;
        bind('laren-speech', copied
          ? `Copiei “${query}”. Abra o Nuvio e cole na busca.`
          : `Não consegui copiar: abra o Nuvio e procure por “${query}”.`);
      });
      openDeepLink(service.scheme, NUVIO_STORE);
      return;
    }

    const url = service.search ? service.search(query) : '';
    if (link) {
      link.href = url || '#';
      link.textContent = 'Abrir no navegador';
    }
    bind('movie-result-text', `${service.label} · “${query}”`);
    if (service.scheme) {
      bind('laren-speech', `Procurando “${query}” no ${service.label}…`);
      openDeepLink(service.scheme, url);
      movieState.speechTimer = window.setTimeout(() => {
        bind('laren-speech', `Se o ${service.label} não abriu, toque em “Abrir no navegador”.`);
      }, 1300);
    } else {
      bind('laren-speech', `Abrindo a busca de “${query}” no navegador…`);
      window.open(url, '_blank', 'noopener');
    }
  }

  function renderServiceChips() {
    const grid = $('#service-grid');
    if (!grid) return;
    grid.innerHTML = '';
    STREAMING_SERVICES.forEach((service) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'service-chip';
      button.dataset.service = service.id;
      button.setAttribute('aria-pressed', 'false');
      button.style.setProperty('--dot', service.color);
      const dot = document.createElement('span');
      dot.className = 'service-dot';
      dot.setAttribute('aria-hidden', 'true');
      button.append(dot, document.createTextNode(service.label));
      button.addEventListener('click', () => setMovieService(service.id));
      grid.append(button);
    });
  }

  function initFilmes() {
    renderServiceChips();
    const form = $('#movie-form');
    const input = $('#movie-input');
    if (form) {
      form.addEventListener('submit', (event) => {
        event.preventDefault();
        runMovieSearch(input ? input.value : '');
      });
    }
    $('#movie-open-web')?.addEventListener('click', cancelFallback);
    $('#movie-history-clear')?.addEventListener('click', () => {
      saveMovieHistory([]);
      renderMovieHistory();
    });
    setMovieService(movieState.service);
    renderMovieHistory();
  }

  // ------------------------------------------------------------------ laren arrastável
  const LAREN_POS_KEY = 'oo-laren-pos';
  const larenState = { pointerId: null, offsetX: 0, offsetY: 0, startX: 0, startY: 0, moved: false };

  function clampLaren(face, x, y) {
    const width = face.offsetWidth || 64;
    const height = face.offsetHeight || 64;
    return {
      x: clamp(x, 0, Math.max(0, window.innerWidth - width)),
      y: clamp(y, 0, Math.max(0, window.innerHeight - height)),
    };
  }

  function saveLarenPosition(face) {
    try {
      localStorage.setItem(LAREN_POS_KEY, JSON.stringify({
        x: Math.round(parseFloat(face.style.left) || 0),
        y: Math.round(parseFloat(face.style.top) || 0),
      }));
    } catch {
      // sem persistência em modo privado
    }
  }

  function restoreLarenPosition() {
    const face = $('.laren-face');
    if (!face) return;
    let pos = null;
    try {
      pos = JSON.parse(localStorage.getItem(LAREN_POS_KEY) || 'null');
    } catch {
      pos = null;
    }
    if (!pos || typeof pos.x !== 'number' || typeof pos.y !== 'number') return;
    face.classList.add('floating');
    const { x, y } = clampLaren(face, pos.x, pos.y);
    face.style.left = `${x}px`;
    face.style.top = `${y}px`;
  }

  function initLaren() {
    const face = $('.laren-face');
    if (!face) return;
    restoreLarenPosition();

    face.addEventListener('pointerdown', (event) => {
      if (event.pointerType === 'mouse' && event.button !== 0) return;
      const rect = face.getBoundingClientRect();
      larenState.pointerId = event.pointerId;
      larenState.offsetX = event.clientX - rect.left;
      larenState.offsetY = event.clientY - rect.top;
      larenState.startX = event.clientX;
      larenState.startY = event.clientY;
      larenState.moved = false;
      try {
        face.setPointerCapture(event.pointerId);
      } catch {
        // ponteiro sintético ou sem suporte: segue sem captura
      }
    });

    face.addEventListener('pointermove', (event) => {
      if (larenState.pointerId !== event.pointerId) return;
      if (!larenState.moved) {
        if (Math.hypot(event.clientX - larenState.startX, event.clientY - larenState.startY) < 5) return;
        // só solta do fluxo quando o arrasto começa de verdade (toque simples não muda nada)
        const rect = face.getBoundingClientRect();
        face.classList.add('floating', 'dragging');
        face.style.left = `${rect.left}px`;
        face.style.top = `${rect.top}px`;
        larenState.moved = true;
      }
      const { x, y } = clampLaren(face, event.clientX - larenState.offsetX, event.clientY - larenState.offsetY);
      face.style.left = `${x}px`;
      face.style.top = `${y}px`;
    });

    const finish = (event) => {
      if (larenState.pointerId !== event.pointerId) return;
      try {
        face.releasePointerCapture(event.pointerId);
      } catch {
        // já liberado
      }
      if (larenState.moved) {
        face.classList.remove('dragging');
        saveLarenPosition(face);
      }
      larenState.pointerId = null;
    };
    face.addEventListener('pointerup', finish);
    face.addEventListener('pointercancel', finish);

    window.addEventListener('resize', () => {
      if (!face.classList.contains('floating')) return;
      const { x, y } = clampLaren(face, parseFloat(face.style.left) || 0, parseFloat(face.style.top) || 0);
      face.style.left = `${x}px`;
      face.style.top = `${y}px`;
    });

    $('#laren-reset')?.addEventListener('click', () => {
      try {
        localStorage.removeItem(LAREN_POS_KEY);
      } catch {
        // sem localStorage: nada a limpar
      }
      face.classList.remove('floating', 'dragging');
      face.style.left = '';
      face.style.top = '';
      toast('Laren de volta ao lugar original.');
    });
  }

  // ------------------------------------------------------------------ assistente
  const ASSISTANT_TABS = [
    ['Início', 'pontuação mobile e dados do aparelho (bateria, RAM, tela, conexão)'],
    ['Internet', 'download real, latência/jitter e DNS via DoH'],
    ['VPN', 'a Open VPN: por que um PWA não liga a VPN, apps oficiais e teste antes/depois'],
    ['Boost', 'FPS da interface, modo desempenho, WebGL por resolução, latência por alvo e DNS'],
    ['Celulares', 'catálogo com busca, Meus celulares, checklists e modo batata supremo'],
    ['Melhoria', 'seu aparelho, orçamento e as 3 melhores trocas dentro do limite'],
    ['Filmes', 'abre o app ou site do streaming certo para achar filme/música'],
    ['Otimizar', 'limpeza do cache do app e benchmark/stress de GPU'],
    ['Guia', 'o que dá e o que não dá, instalação do PWA e links'],
    ['Assistente', 'eu: respostas locais por regras, sem LLM'],
  ];

  const ASSISTANT_TOPICS = [
    {
      id: 'home',
      keys: ['inicio', 'home', 'pontuacao', 'score', 'radar', 'bateria', 'memoria', 'tela', 'aparelho', 'dispositivo'],
      live: ['battery'],
      answer: 'A aba Início mostra a pontuação mobile (rede, bateria, espaço e GPU) num anel e num radar, além dos cards do aparelho: bateria, memória, armazenamento, tela, conexão e navegador. É tudo leitura: nada ali altera o celular.',
    },
    {
      id: 'internet',
      keys: ['internet', 'rede', 'velocidade', 'download', 'ping', 'dns', 'wifi', 'wi-fi', 'lenta', 'lento', 'conexao', 'sinal', 'mbps'],
      live: ['connection'],
      answer: 'A aba Internet mede o download real (10 MB da Cloudflare), a latência e o jitter com 5 amostras e compara o DNS via DoH (Cloudflare × Google). Se está lenta: teste perto do roteador, prefira Wi-Fi 5 GHz, feche apps baixando em segundo plano e rode o teste de novo.',
    },
    {
      id: 'vpn',
      keys: ['vpn', 'open vpn', 'privacidade', 'ip', 'warp', 'mullvad', 'proton'],
      live: ['connection'],
      answer: 'A aba VPN é a Open VPN: um PWA não liga nem desliga a VPN do sistema, então ela mostra o guia, apps grátis oficiais (Cloudflare WARP/1.1.1.1, Proton VPN, Mullvad) e um teste de rede antes/depois. A seção completa só aparece com o app instalado na tela inicial. A VPN do Windows é configurada na versão PC.',
    },
    {
      id: 'boost',
      keys: ['boost', 'fps', 'quadro', 'desempenho', 'performance', 'webgl', 'comparativo', 'jitter', 'latencia', '1% low'],
      live: ['connection'],
      answer: 'A aba Boost mede o FPS da própria interface (média e 1% low em 5 s), tem o modo desempenho (sem blur/sombras/animações, salvo no aparelho), compara o WebGL em 100/75/50% de resolução, testa a latência por alvo (Cloudflare/Google) e mostra o DNS mais rápido. O navegador não muda configurações do sistema: o boost atua no app.',
    },
    {
      id: 'melhoria',
      keys: ['melhoria', 'trocar', 'comprar', 'orcamento', 'limite', 'recomendacao', 'recomendar', 'upgrade', 'novo celular', 'celular novo'],
      live: [],
      answer: 'A aba Melhoria mostra os pontos fracos do seu aparelho, deixa escolher um limite de orçamento (R$ 500 a 5.000) e o Laren caça no catálogo as 3 melhores escolhas dentro dele, com “Ver dicas” e links de busca em Mercado Livre, Amazon, Shopee e OLX. Os preços são estimativas do catálogo: confira nas lojas.',
    },
    {
      id: 'celulares',
      keys: ['celular', 'celulares', 'catalogo', 'modelo', 'checklist', 'batata', 'supremo', 'galaxy', 'iphone', 'redmi', 'moto', 'a13', 'a50'],
      live: ['storage'],
      answer: () => `A aba Celulares tem um catálogo offline de ${PHONE_CATALOG.length} modelos com busca (ignora maiúsculas e acentos), “Meus celulares” com dicas geradas por regras e checklist salvo, e os cards detalhados do A13 e do A50. O Modo batata supremo tem 3 níveis: batata reduz o visual e o polling; supremo também pausa os updates periódicos e limita o histórico de Filmes.`,
    },
    {
      id: 'filmes',
      keys: ['filme', 'filmes', 'serie', 'streaming', 'netflix', 'spotify', 'youtube music', 'deezer', 'twitch', 'crunchyroll', 'paramount', 'apple tv', 'pluto', 'stremio', 'nuvio', 'musica', 'assistir'],
      live: [],
      answer: 'A aba Filmes abre o app ou site do serviço escolhido (mais de 15 opções). O Laren tenta o deep link e, se o app não abrir em ~1,2 s, cai na busca web; o botão “Abrir no navegador” está sempre disponível e as últimas 5 buscas ficam em chips. No Nuvio ele copia o nome do filme e abre o app (ou a Play Store).',
    },
    {
      id: 'tools',
      keys: ['otimizar', 'ferramenta', 'ferramentas', 'limpar', 'limpeza', 'cache', 'lixeira', 'ram', 'processo', 'benchmark', 'stress', 'gpu'],
      live: ['storage'],
      answer: 'A aba Otimizar (Ferramentas) limpa só o cache deste PWA, com tamanho antes/depois, e roda benchmark e stress de GPU WebGL. O que não dá no celular: limpar a lixeira do sistema, liberar RAM de outros apps, encerrar processos, mexer no antivírus ou no registro - isso é da versão PC.',
    },
    {
      id: 'guide',
      keys: ['guia', 'instalar', 'instalacao', 'pwa', 'offline', 'links', 'github', 'sobre', 'permissao', 'o que da'],
      live: [],
      answer: 'A aba Guia lista o que dá e o que não dá no celular, como instalar o PWA (Android/iOS), links úteis, as configurações do app e os créditos. É a explicação honesta do que o navegador permite.',
    },
    {
      id: 'assistant',
      keys: ['assistente', 'laren', 'chat', 'mascote', 'macaco', 'llm'],
      live: [],
      answer: 'Sou o Assistente: o Laren respondendo por regras locais, sem LLM e sem rede no celular. Pergunte por uma aba ou pelo app de PC e eu explico; nas abas certas eu também mostro dados ao vivo de conexão, armazenamento e bateria.',
    },
    {
      id: 'pc',
      keys: ['pc', 'computador', 'windows', 'desktop', 'versao pc'],
      live: [],
      answer: 'A versão PC (OpenOptimizer para Windows) é a que otimiza de verdade: lixeira, RAM, processos, registro, antivírus e VPN do Windows. Baixe a última release em github.com/davsteam14re-code/openoptimizer/releases/latest. Este mobile é o companheiro: mede, explica e organiza.',
    },
  ];

  const liveLines = {
    connection: () => {
      const conn = getConnection();
      if (!navigator.onLine) return 'Agora: você está offline.';
      if (!conn) return 'Agora: online (este navegador não expõe detalhes da conexão).';
      const parts = [];
      if (conn.effectiveType) parts.push(String(conn.effectiveType).toUpperCase());
      if (typeof conn.downlink === 'number') parts.push(`${formatNumber(conn.downlink, 1)} Mbps`);
      if (typeof conn.rtt === 'number') parts.push(`RTT ~${conn.rtt} ms`);
      if (state.ping) parts.push(`último teste: ${Math.round(state.ping.avg)} ms (jitter ${Math.round(state.ping.jitter)} ms)`);
      return parts.length ? `Agora: ${parts.join(' · ')}.` : '';
    },
    storage: () => {
      if (!state.storage.quota) return 'Armazenamento do app: não exposto neste navegador.';
      const used = state.storage.usage;
      const quota = state.storage.quota;
      return `Armazenamento do app agora: ${formatBytes(used)} usados de ${formatBytes(quota)} (${Math.round((used / quota) * 100)}%).`;
    },
    battery: () => {
      if (state.battery.level == null) return 'Bateria: não exposta neste navegador.';
      return `Bateria agora: ${state.battery.level}%${state.battery.charging ? ' (carregando)' : ''}.`;
    },
  };

  const TOUR_STEPS = [
    { target: 'home', text: 'Início: a pontuação do aparelho e os sensores em tempo real.' },
    { target: 'internet', text: 'Internet: teste de download, latência/jitter e DNS.' },
    { target: 'vpn', text: 'VPN: a Open VPN, com apps oficiais e teste antes/depois.' },
    { target: 'boost', text: 'Boost: FPS da interface, modo desempenho e latência por alvo.' },
    { target: 'celulares', text: 'Celulares: catálogo com busca, checklists e modo batata supremo.' },
    { target: 'melhoria', text: 'Melhoria: seu aparelho, orçamento e as melhores trocas.' },
    { target: 'filmes', text: 'Filmes: o Laren abre o app certo para achar seu filme.' },
    { target: 'tools', text: 'Otimizar: limpeza do app e benchmark de GPU.' },
    { target: 'guide', text: 'Guia: o que dá e o que não dá no celular, instalação e links.' },
    { target: 'assistant', text: 'Assistente: eu, respondendo por regras locais, sem LLM.' },
  ];

  const tourState = { step: -1 };

  function hasKey(text, key) {
    return key.length <= 3
      ? new RegExp(`(^|[^a-z0-9])${key}([^a-z0-9]|$)`).test(text)
      : text.includes(key);
  }

  function matchTopic(text) {
    let best = null;
    let bestScore = 0;
    ASSISTANT_TOPICS.forEach((topic) => {
      const score = topic.keys.reduce((sum, key) => (hasKey(text, key) ? sum + (key.length > 3 ? 2 : 1) : sum), 0);
      if (score > bestScore) {
        best = topic;
        bestScore = score;
      }
    });
    return best;
  }

  function withLiveData(topic) {
    const answer = typeof topic.answer === 'function' ? topic.answer() : topic.answer;
    const lines = (topic.live || []).map((kind) => liveLines[kind]()).filter(Boolean);
    return [answer, ...lines].join('\n');
  }

  function assistantGuide() {
    return `Mapa do app:\n${ASSISTANT_TABS.map(([name, text]) => `• ${name}: ${text}`).join('\n')}\n\nPergunte por uma aba (ex.: “o que é o Boost?”) ou sobre o app de PC.`;
  }

  function answerQuestion(question) {
    const text = String(question || '').trim();
    if (!text) return '';
    const normalized = normalizeText(text);
    if (/^(oi|ola|bom dia|boa tarde|boa noite|e ai)\b/.test(normalized)) {
      return 'Oi! Eu sou o Laren. Toque em “ajuda” para ver o mapa do app ou pergunte de uma aba.';
    }
    if (/obrigad|valeu|vlw/.test(normalized)) {
      return 'De nada! Se quiser, peça outra explicação.';
    }
    const topic = matchTopic(normalized);
    if (topic) return withLiveData(topic);
    if (/(^|\s)ajuda(\s|$)/.test(normalized) || normalized === 'help') return assistantGuide();
    return 'Não entendi essa. Tente “ajuda”, “o que é o Boost?” ou fale de uma aba (Internet, VPN, Boost, Celulares, Melhoria, Filmes, Otimizar, Guia, Assistente).';
  }

  function appendChatMessage(role, text) {
    const log = $('#chat-log');
    if (!log) return;
    const message = document.createElement('div');
    message.className = `chat-msg ${role}`;
    if (role === 'laren') {
      const avatar = document.createElement('span');
      avatar.className = 'chat-avatar';
      avatar.setAttribute('aria-hidden', 'true');
      avatar.append(makeIcon('i-laren'));
      message.append(avatar);
    }
    const bubble = document.createElement('div');
    bubble.className = 'chat-bubble';
    bubble.textContent = text;
    message.append(bubble);
    log.append(message);
    log.scrollTop = log.scrollHeight;
  }

  function sendChat(text) {
    const message = String(text || '').trim();
    if (!message) return;
    appendChatMessage('user', message);
    appendChatMessage('laren', answerQuestion(message));
  }

  function renderTour() {
    const step = TOUR_STEPS[tourState.step];
    if (!step) return;
    $$('.tab').forEach((tab) => tab.classList.toggle('tour-highlight', tab.dataset.goto === step.target));
    bind('tour-text', `${tourState.step + 1}/${TOUR_STEPS.length} · ${step.text}`);
    const next = $('#tour-next');
    if (next) next.textContent = tourState.step === TOUR_STEPS.length - 1 ? 'Concluir' : 'Próximo';
    showPage(step.target);
  }

  function startTour() {
    tourState.step = 0;
    const panel = $('#tour-panel');
    if (panel) panel.hidden = false;
    renderTour();
  }

  function nextTour() {
    if (tourState.step >= TOUR_STEPS.length - 1) {
      endTour();
      return;
    }
    tourState.step += 1;
    renderTour();
  }

  function endTour() {
    tourState.step = -1;
    const panel = $('#tour-panel');
    if (panel) panel.hidden = true;
    $$('.tab').forEach((tab) => tab.classList.remove('tour-highlight'));
  }

  function initAssistant() {
    const form = $('#chat-form');
    const input = $('#chat-input');
    const log = $('#chat-log');
    if (log && !log.children.length) {
      appendChatMessage('laren', 'Oi! Sou o Laren, o assistente local deste app. Toque em “ajuda” ou pergunte de uma aba (Boost, VPN, Celulares…).');
    }
    if (form && input) {
      form.addEventListener('submit', (event) => {
        event.preventDefault();
        sendChat(input.value);
        input.value = '';
        input.style.height = 'auto';
      });
      input.addEventListener('input', () => {
        input.style.height = 'auto';
        input.style.height = `${Math.min(input.scrollHeight, 120)}px`;
      });
      input.addEventListener('keydown', (event) => {
        const coarse = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
        if (event.key === 'Enter' && !event.shiftKey && !coarse) {
          event.preventDefault();
          form.requestSubmit();
        }
      });
    }
    $$('[data-suggest]').forEach((chip) => chip.addEventListener('click', () => {
      sendChat(chip.dataset.suggest);
      if (input) input.focus();
    }));
    $('#tour-start')?.addEventListener('click', startTour);
    $('#tour-next')?.addEventListener('click', nextTour);
    $('#tour-exit')?.addEventListener('click', endTour);
  }

  // ------------------------------------------------------------------ limpeza
  async function clearAppCache() {
    if (clearing) return;
    clearing = true;
    const before = await estimateStorage();
    let removedCaches = 0;
    try {
      if ('caches' in window) {
        const keys = await caches.keys();
        await Promise.all(keys.map((key) => caches.delete(key)));
        removedCaches = keys.length;
      }
      if ('serviceWorker' in navigator) {
        const registrations = await navigator.serviceWorker.getRegistrations();
        await Promise.all(registrations.map((registration) => registration.unregister()));
      }
    } catch (error) {
      toast(`Limpeza parcial: ${errorText(error)}`);
    }
    const after = await estimateStorage();
    const result = $('#cleanup-result');
    if (result) {
      result.hidden = false;
      result.textContent = `Antes: ${formatBytes(before.usage)} → depois: ${formatBytes(after.usage)} (${removedCaches} cache(s) removido(s)). Recarregue para reinstalar o modo offline.`;
    }
    toast('Cache do app limpo. O modo offline volta ao recarregar.');
    await refreshStorage();
    clearing = false;
  }

  // ------------------------------------------------------------------ GPU
  const GPU_VERTEX = `
attribute vec2 a_pos;
void main() {
  gl_Position = vec4(a_pos, 0.0, 1.0);
}`;

  const GPU_FRAGMENT = `
precision highp float;
uniform vec2 u_res;
uniform float u_time;
void main() {
  vec2 p = (gl_FragCoord.xy * 2.0 - u_res) / min(u_res.x, u_res.y);
  vec2 z = p;
  float acc = 0.0;
  for (int i = 0; i < 48; i++) {
    z = abs(z) / clamp(dot(z, z), 0.05, 4.0) - vec2(0.63, 0.42);
    z = clamp(z, -8.0, 8.0);
    acc += sin(z.x * 3.0 + u_time) * cos(z.y * 2.0 - u_time);
  }
  float glow = 0.5 + 0.5 * sin(acc * 0.15 + u_time);
  vec3 color = vec3(0.55 + 0.45 * glow, 0.05 + 0.08 * glow, 0.10 + 0.16 * glow);
  gl_FragColor = vec4(color, 1.0);
}`;

  function createGpuProgram(gl) {
    const compile = (type, source) => {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        console.warn('Shader falhou:', gl.getShaderInfoLog(shader));
        gl.deleteShader(shader);
        return null;
      }
      return shader;
    };
    const vertex = compile(gl.VERTEX_SHADER, GPU_VERTEX);
    const fragment = compile(gl.FRAGMENT_SHADER, GPU_FRAGMENT);
    if (!vertex || !fragment) return null;
    const program = gl.createProgram();
    gl.attachShader(program, vertex);
    gl.attachShader(program, fragment);
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      console.warn('Link do programa falhou:', gl.getProgramInfoLog(program));
      return null;
    }
    return program;
  }

  function initGpuContext() {
    const canvas = $('#gpu-canvas');
    if (!canvas) return null;
    const gl = canvas.getContext('webgl', { alpha: false, antialias: false, depth: false, stencil: false, powerPreference: 'high-performance' })
      || canvas.getContext('experimental-webgl');
    if (!gl) {
      bind('gpu-chip', 'indisponível');
      bind('gpu-detail', 'Este navegador não tem WebGL. Sem benchmark de GPU por aqui.');
      return null;
    }
    const program = createGpuProgram(gl);
    if (!program) {
      bind('gpu-chip', 'erro');
      bind('gpu-detail', 'O shader do benchmark não compilou neste aparelho.');
      return null;
    }
    gl.useProgram(program);
    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const aPos = gl.getAttribLocation(program, 'a_pos');
    gl.enableVertexAttribArray(aPos);
    gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

    let renderer = '';
    try {
      const ext = gl.getExtension('WEBGL_debug_renderer_info');
      if (ext) renderer = gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) || '';
    } catch {
      renderer = '';
    }
    if (renderer) bind('gpu-detail', `GPU: ${renderer}`);
    bind('gpu-chip', 'WebGL pronto');
    return {
      canvas,
      gl,
      program,
      uRes: gl.getUniformLocation(program, 'u_res'),
      uTime: gl.getUniformLocation(program, 'u_time'),
    };
  }

  function resizeGpuCanvas(ctx, stress) {
    const rect = ctx.canvas.getBoundingClientRect();
    if (rect.width < 2) return;
    const dpr = Math.min(window.devicePixelRatio || 1, stress ? 2 : 1);
    const width = Math.max(1, Math.round(rect.width * dpr));
    const height = Math.max(1, Math.round(rect.height * dpr));
    if (ctx.canvas.width !== width || ctx.canvas.height !== height) {
      ctx.canvas.width = width;
      ctx.canvas.height = height;
    }
  }

  function finishGpu() {
    cancelAnimationFrame(gpuState.raf);
    gpuState.mode = 'idle';
    const stop = $('#gpu-stop');
    const bench = $('#gpu-bench');
    const stress = $('#gpu-stress');
    if (stop) stop.hidden = true;
    if (bench) bench.disabled = false;
    if (stress) stress.disabled = false;
  }

  function gpuFrame(now) {
    const ctx = gpuState.ctx;
    if (!ctx || gpuState.mode === 'idle') return;
    if (!gpuState.started) {
      gpuState.started = now;
      gpuState.lastUi = now;
    }
    resizeGpuCanvas(ctx, gpuState.mode === 'stress');
    const { gl } = ctx;
    gl.viewport(0, 0, ctx.canvas.width, ctx.canvas.height);
    gl.useProgram(ctx.program);
    gl.uniform2f(ctx.uRes, ctx.canvas.width, ctx.canvas.height);
    gl.uniform1f(ctx.uTime, (now - gpuState.started) / 1000);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gpuState.frames += 1;

    const elapsed = now - gpuState.started;
    if (gpuState.mode === 'bench') {
      bind('gpu-detail', `Medindo… ${Math.max(0, 3 - elapsed / 1000).toFixed(1)} s restantes`);
      if (elapsed >= 3000) {
        const fps = gpuState.frames / (elapsed / 1000);
        state.gpuFps = fps;
        bind('gpu-fps', formatNumber(fps));
        bind('gpu-chip', 'medido');
        bind('gpu-detail', `Resultado: ${formatNumber(fps)} FPS em ${formatNumber(gpuState.frames)} quadros.`);
        finishGpu();
        renderScore();
        return;
      }
    } else if (gpuState.mode === 'stress' && now - gpuState.lastUi >= 500) {
      const fps = ((gpuState.frames - gpuState.lastFrames) * 1000) / (now - gpuState.lastUi);
      bind('gpu-fps', formatNumber(fps));
      bind('gpu-detail', 'Stress contínuo: use Parar para encerrar.');
      gpuState.lastUi = now;
      gpuState.lastFrames = gpuState.frames;
    }
    gpuState.raf = requestAnimationFrame(gpuFrame);
  }

  function startGpu(mode) {
    if (!gpuState.ctx) gpuState.ctx = initGpuContext();
    if (!gpuState.ctx) return;
    cancelAnimationFrame(gpuState.raf);
    gpuState.mode = mode;
    gpuState.frames = 0;
    gpuState.lastFrames = 0;
    gpuState.lastUi = 0;
    gpuState.started = 0;
    const stop = $('#gpu-stop');
    const bench = $('#gpu-bench');
    const stress = $('#gpu-stress');
    if (stop) stop.hidden = mode !== 'stress';
    if (bench) bench.disabled = true;
    if (stress) stress.disabled = true;
    bind('gpu-chip', mode === 'bench' ? 'benchmark' : 'stress');
    bind('gpu-fps', '–');
    gpuState.raf = requestAnimationFrame(gpuFrame);
  }

  // ------------------------------------------------------------------ instalação
  function initInstall() {
    const buttons = ['install-btn', 'install-topbar', 'vpn-install-btn']
      .map((id) => document.getElementById(id))
      .filter(Boolean);
    const stateLabel = document.getElementById('install-state');

    if (isStandalone()) {
      bind('install-chip', 'instalado');
      if (stateLabel) stateLabel.textContent = 'Você já está usando o app instalado.';
      buttons.forEach((button) => { button.hidden = true; });
    }

    window.addEventListener('beforeinstallprompt', (event) => {
      event.preventDefault();
      deferredPrompt = event;
      buttons.forEach((button) => { button.hidden = false; });
      if (stateLabel) stateLabel.textContent = 'O navegador oferece a instalação: use o botão acima.';
    });

    buttons.forEach((button) => button.addEventListener('click', async () => {
      if (!deferredPrompt) return;
      deferredPrompt.prompt();
      try {
        const choice = await deferredPrompt.userChoice;
        if (stateLabel) {
          stateLabel.textContent = choice.outcome === 'accepted'
            ? 'Instalação aceita. Procure o OpenOptimizer na tela inicial.'
            : 'Instalação dispensada. Você pode instalar pelo menu do navegador.';
        }
      } finally {
        deferredPrompt = null;
        buttons.forEach((item) => { item.hidden = true; });
      }
    }));

    window.addEventListener('appinstalled', () => {
      deferredPrompt = null;
      buttons.forEach((button) => { button.hidden = true; });
      bind('install-chip', 'instalado');
      if (stateLabel) stateLabel.textContent = 'App instalado! Abra pelo ícone na tela inicial.';
      renderVpnAccess();
    });
  }

  // ------------------------------------------------------------------ ajustes
  function initSettingsLink() {
    const button = $('#settings-link');
    const help = $('#settings-help');
    if (!button || !help) return;
    button.addEventListener('click', () => {
      help.hidden = false;
      help.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      if (/android/i.test(navigator.userAgent)) {
        // Melhor esforço: muitos navegadores bloqueiam deep links, por isso as instruções ficam visíveis.
        try {
          window.location.href = 'intent:#Intent;action=android.settings.SETTINGS;end';
        } catch {
          // sem suporte: as instruções na tela continuam valendo
        }
      }
    });
  }

  // ------------------------------------------------------------------ navegação
  const PAGE_NAMES = ['home', 'internet', 'vpn', 'boost', 'celulares', 'melhoria', 'filmes', 'tools', 'guide', 'assistant'];

  function showPage(name, { updateHash = true } = {}) {
    const target = PAGE_NAMES.includes(name) ? name : 'home';
    $$('.page').forEach((page) => page.classList.toggle('active', page.dataset.page === target));
    $$('.tab').forEach((tab) => tab.classList.toggle('active', tab.dataset.goto === target));
    if (updateHash) {
      try {
        history.replaceState(null, '', `#${target}`);
      } catch {
        // file:// pode bloquear; sem problema
      }
    }
    window.scrollTo({ top: 0, behavior: 'auto' });
    if (target !== 'tools' && gpuState.mode !== 'idle') {
      finishGpu();
      bind('gpu-detail', 'Pausado ao sair da página.');
    }
    if (target === 'home') requestAnimationFrame(renderScore);
    if (target === 'celulares') refreshChecklists();
    if (target === 'melhoria') {
      renderImproveDevice();
      renderImprove();
    }
    if (isSupreme()) {
      // supremo: sem timer periódico; a página ativa atualiza ao ser aberta
      renderOnlineStatus();
      renderConnection();
    }
  }

  function initNavigation() {
    document.addEventListener('click', (event) => {
      const trigger = event.target.closest('[data-goto]');
      if (!trigger) return;
      event.preventDefault();
      showPage(trigger.dataset.goto);
    });
    window.addEventListener('hashchange', () => showPage(window.location.hash.slice(1), { updateHash: false }));
    showPage(window.location.hash.slice(1) || 'home', { updateHash: false });
  }

  // ------------------------------------------------------------------ service worker
  function initServiceWorker() {
    const stateLabel = $('#sw-state');
    if (!('serviceWorker' in navigator)) {
      if (stateLabel) stateLabel.textContent = 'Modo offline indisponível: este navegador não suporta service worker.';
      return;
    }
    const secure = window.location.protocol === 'https'
      || ['localhost', '127.0.0.1', '::1'].includes(window.location.hostname);
    if (!secure) {
      if (stateLabel) stateLabel.textContent = 'Modo offline e instalação precisam de HTTPS (ou localhost).';
      return;
    }
    navigator.serviceWorker.register('sw.js')
      .then(() => navigator.serviceWorker.ready)
      .then(() => {
        if (stateLabel) stateLabel.textContent = 'Offline pronto: os arquivos já estão guardados no aparelho.';
      })
      .catch((error) => {
        console.warn('Service worker falhou:', error);
        if (stateLabel) stateLabel.textContent = 'Não foi possível preparar o modo offline.';
      });
  }

  // ------------------------------------------------------------------ init
  function init() {
    renderOnlineStatus();
    renderConnection();
    renderBrowser();
    renderScreen();
    renderMemory();
    initBattery();
    refreshStorage();
    renderScore();

    window.addEventListener('online', () => { renderOnlineStatus(); renderConnection(); });
    window.addEventListener('offline', () => { renderOnlineStatus(); renderConnection(); });

    let resizeTimer = 0;
    window.addEventListener('resize', () => {
      window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(() => { renderScreen(); renderScore(); }, 150);
    });
    if (window.screen.orientation && window.screen.orientation.addEventListener) {
      window.screen.orientation.addEventListener('change', renderScreen);
    }
    const conn = getConnection();
    if (conn && conn.addEventListener) conn.addEventListener('change', renderConnection);

    const refresh = $('#refresh-device');
    if (refresh) {
      refresh.addEventListener('click', async () => {
        renderScreen();
        renderConnection();
        renderBrowser();
        await refreshStorage();
        toast('Informações atualizadas.');
      });
    }

    initNavigation();
    initInstall();
    initSettingsLink();
    renderVpnAccess();
    if (window.matchMedia) {
      const standaloneQuery = window.matchMedia('(display-mode: standalone)');
      if (standaloneQuery.addEventListener) standaloneQuery.addEventListener('change', renderVpnAccess);
    }

    // Internet
    const speedStart = $('#speed-start');
    const speedStop = $('#speed-stop');
    if (speedStart) speedStart.addEventListener('click', runSpeedTest);
    if (speedStop) speedStop.addEventListener('click', () => speedState.controller?.abort());
    $$('[data-ping-start]').forEach((button) => button.addEventListener('click', runLatencyTest));
    $$('[data-dns-start]').forEach((button) => button.addEventListener('click', runDnsBenchmark));

    // Boost
    restorePerfMode();
    const perfToggle = $('#perf-toggle');
    if (perfToggle) {
      perfToggle.addEventListener('change', () => {
        applyPerfMode(perfToggle.checked);
        toast(perfToggle.checked ? 'Modo desempenho ativado: visual simplificado.' : 'Visual de vidro restaurado.');
      });
    }
    $('#ui-fps-start')?.addEventListener('click', runUiFps);
    $('#boost-gpu-start')?.addEventListener('click', runGpuScales);
    $('#boost-lat-start')?.addEventListener('click', runTargetLatency);

    // Celulares
    initCelulares();

    // Modo batata
    restorePotatoMode();
    $$('[data-potato-toggle]').forEach((toggle) => toggle.addEventListener('click', cyclePotatoLevel));
    $$('[data-potato-measure]').forEach((button) => button.addEventListener('click', runPotatoBoost));

    // Filmes
    initFilmes();
    initLaren();

    // Melhoria e Assistente
    initMelhoria();
    initAssistant();

    // Manutenção
    ['cleanup-start', 'quick-clear', 'boost-clear'].forEach((id) => {
      const button = document.getElementById(id);
      if (!button) return;
      button.addEventListener('click', async () => {
        button.disabled = true;
        try {
          await clearAppCache();
        } finally {
          button.disabled = false;
        }
      });
    });
    ['cleanup-reload', 'quick-reload', 'boost-reload'].forEach((id) => {
      document.getElementById(id)?.addEventListener('click', () => window.location.reload());
    });

    // GPU
    document.getElementById('gpu-bench')?.addEventListener('click', () => startGpu('bench'));
    document.getElementById('gpu-stress')?.addEventListener('click', () => startGpu('stress'));
    document.getElementById('gpu-stop')?.addEventListener('click', () => {
      finishGpu();
      bind('gpu-chip', 'parado');
      bind('gpu-detail', 'Stress encerrado pelo botão Parar.');
    });
    document.addEventListener('visibilitychange', () => {
      if (document.hidden && gpuState.mode !== 'idle') {
        finishGpu();
        bind('gpu-detail', 'Pausado: a página perdeu o foco.');
      }
    });

    // Feedback de toque: vibração curta (quando suportado) + estado de pressão
    document.addEventListener('pointerdown', (event) => {
      const target = event.target.closest?.('.btn, .tab, .link-btn');
      if (!target || target.disabled) return;
      target.classList.add('pressed');
      if (navigator.vibrate) navigator.vibrate(8);
    }, { passive: true });
    ['pointerup', 'pointercancel', 'pointerleave'].forEach((type) => {
      document.addEventListener(type, () => {
        document.querySelectorAll('.pressed').forEach((el) => el.classList.remove('pressed'));
      }, { passive: true });
    });

    initServiceWorker();
  }

  init();
})();

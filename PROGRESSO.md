# PROGRESSO — Open Optimizer (Ultra Power Master)

Documento de continuidade: quando o contexto terminar, ler este arquivo e
continuar daqui.

## Estado atual

- Versão: **2.23.0** (`APP_VERSION` em `app.py`)
- Repositório: `davsteam14re-code/openoptimizer` (remoto `origin`)
- Cópia local: `C:\Users\nunes\OneDrive\Documentos\Projeto Padrão\otimizador-pc`
- Autoteste: `python app.py --selftest` → **OK** (exit 0) após as mudanças abaixo

## Fases concluídas

### Fase 7 (v2) — Perfis por jogo (v2.23.0)

- `backend.GAME_PROFILE_PRESETS` (turbo / monitor / priority) e
  `game_profiles_path()` em `%APPDATA%\OtimizadorPC\game_profiles.json`.
- `game_profiles()` (lista + jogo aberto), `save_game_profile(exe, preset)`
  (usa o jogo detectado se o exe vier vazio) e `apply_game_profile(exe)`:
  preset "monitor" não altera nada; "turbo" reusa `free_working_sets`,
  `set_power_plan` e `set_game_mode`; "priority" reusa `set_process_priority`.
- API `game_profiles` / `save_game_profile` / `apply_game_profile`.
- UI: na página Jogos, seletor de preset, "Salvar perfil", "Aplicar salvo" e a
  lista de perfis com botão Aplicar por jogo.
- Autoteste: perfil de teste lido, aplicado (monitor), perfil inexistente e
  preset inválido recusados - preservando o arquivo real do usuário.

### Fase 37 (v1) — Motor de desempenho do próprio app (v2.22.0)

- Polling consciente da visibilidade: `poll()` não executa nada com a janela
  escondida (minimizada/outra aba) e volta a atualizar na hora ao reaparecer
  (`visibilitychange`), em vez de esperar o próximo ciclo.
- Os timers pesados que já existiam continuam sendo limpos ao terminar
  (benchmark, GPU, download de atualização, modo jogo).
- `node --check` OK e interface carregada no navegador sem erros de console.

### Fase 38 (mobile) — Qualidade automática pelas peças no PWA (v2.1.2 do PWA)

- Primeira execução sem escolha salva: o PWA decide o nível do modo batata
  sozinho (`deviceQualityLevel` com `hardwareConcurrency`/`deviceMemory`:
  até 2/2 → supremo, até 4/4 → ligado, acima → desligado) e mostra uma dica
  única explicando.
- A escolha manual continua mandando: tocar no botão grava o nível e o
  automático deixa de agir.
- `CACHE_NAME` do service worker atualizado (v2.1.2).
- Verificado no navegador embutido (sem erros de console) e `node --check`.

### Fase 6 (v2) — Processos usando GPU (v2.21.0)

- `backend.gpu_processes(limit)`: lê `\GPU Engine(*)\Utilization Percentage`
  (engtype 3D), soma por PID, junta o nome do processo e ordena por uso.
  Lista vazia + motivo quando os contadores não existem (nada inventado).
- API `gpu_processes`; lista "Processos usando GPU" no cartão GPU.
- Autoteste: leitura tolerante (lista vazia permitida).

### Fase 36 (v1) — Acessibilidade e texto escalável (v2.20.0)

- `aria-current="page"` no item ativo da navegação (inicial e ao clicar).
- `:focus-visible` global (2px na cor de destaque) para botões, nav, swatches,
  toggles, checkboxes, segs, quick actions, abas e linhas de tabela.
- Aviso de **contraste** ao personalizar a cor das letras (calcula a razão
  contra o fundo e avisa quando fica abaixo de 4,5:1).
- Tamanho do texto escalável (Normal/Grande/Maior, via `zoom` do WebView,
  salvo em `settings.json` como `text_scale`).
- `prefers-reduced-motion` agora também remove o hover "lift".
- Versão da barra lateral e do cartão agora vêm do backend (não ficam mais
  desatualizadas no HTML).
- Verificado no navegador: 24 itens de navegação, foco visível, seletor de
  texto e aviso de contraste presentes; `node --check` e `--selftest` OK.

### Distribuição v2.19.0 — Instalador Inno Setup + atualização automática

- `installer.iss` (Inno Setup): instala em `%LOCALAPPDATA%\Programs\Open`
  (sem admin), atalhos no menu Iniciar e opcional na área de trabalho,
  desinstalador e entrada em "Apps e recursos". Gerado por
  `build_installer.ps1` em `dist\OpenSetup-<versao>.exe`.
- Atualização in-app: `backend.install_update()` valida o EXE baixado
  (cabeçalho MZ), agenda um processo auxiliar que espera o app fechar,
  troca o arquivo e reabre a nova versão; recusado quando rodando como
  script ou sem download prévio.
- UI: botão "Instalar atualização" na página de Atualizações, com confirmação.
- Autoteste: instalação fora do EXE empacotado é recusada.

### Fase 8 (v1) — Privacidade reversível com backup e integração à central (v2.18.0)

- `backend.PRIVACY_TWEAKS`: apps em segundo plano, ID de publicidade, dicas e
  sugestões do Windows e histórico de atividades (valores HKCU).
- `privacy_status()` (somente leitura), `privacy_apply(id)` (guarda os
  valores anteriores em `privacy_backup.json` antes de mudar) e
  `privacy_restore(id)` (volta tudo ou recria/remove a chave como era).
- A Central de restauração lista `privacy:<id>` e restaura junto do Boost.
- API `privacy_status` / `privacy_apply` / `privacy_restore`; cartão na página
  Debloat com estado, chips (aplicado/backup) e botões.
- Autoteste: 4 ajustes mapeados e estados lidos; aplicar/restaurar item
  inválido recusado (nada é alterado no teste).

### Fase 10 (v2) — Armazenamento: saúde do disco e maiores pastas (v2.17.0)

- `backend.storage_health()`: Get-PhysicalDisk/Get-StorageReliabilityCounter
  (tipo, barramento, saúde, temperatura, horas ligado, erros,
  desgaste) com "indisponível" honesto quando o contador não existe.
- `backend.largest_folders(root, limit, budget_seconds)`: maiores subpastas
  (padrão %LOCALAPPDATA%, nunca documentos pessoais) com orçamento de tempo
  (`dir_size(deadline=...)`) e marcação de varredura parcial. Somente leitura.
- API `storage_health` / `largest_folders`; UI na página Disco com cartões de
  saúde e maiores pastas.
- Autoteste: WD SN740 SSD NVMe Healthy detectado; maiores pastas listadas;
  varredura parcial sinalizada quando estoura o orçamento.

### Fase 12 (v2) — Diagnóstico de rede: perda de pacotes, jitter e histórico (v2.16.0)

- `backend.packet_loss_test(target, count)`: ping do próprio Windows,
  contando perda, jitter, média/mín/máx; alvo validado (recusa caracteres
  estranhos) e tolerante a bloqueio de ICMP (`ok=False` + motivo real).
- `backend.ping_history()`: histórico em memória dos últimos 10 testes.
- `backend.network_recommendations(result)`: dicas honestas (perda, jitter,
  ping alto) - sem prometer ping menor.
- API `network_test` / `network_history` com log e trava de concorrência.
- UI: cartão na página Rede com alvo selecionável (Google/Cloudflare/este PC),
  resultado detalhado, dicas e histórico.
- Autoteste: alvo local 127.0.0.1 medido, dicas geradas, histórico gravado e
  alvo inválido recusado.

### Fase 7 (v1) — Modo jogo com monitoramento e relatório (v2.15.0)

- `backend.gaming_status()`: detecta o app em primeiro plano por heurística
  (`_is_game_process`: fora da lista de não-jogos e fora de C:\Windows) e mede
  CPU/RAM; amostra a sessão ativa quando existe.
- `backend.gaming_session("start"/"stop")`: sessão em memória com até 600
  amostras e relatório de CPU/RAM média e máxima + duração; parar sem sessão
  é recusado.
- API `gaming_status` / `gaming_session` em `app.py`.
- UI: cartão "Modo jogo (monitor)" na página Jogos com jogo detectado,
  CPU/RAM ao vivo, iniciar/parar/medir agora e o relatório no fim.
- Autoteste: detecção tolerante (nenhum jogo aberto = ok), ciclo
  iniciar → amostrar → parar → recusa de segunda parada.

### Fases 10/11 (v1) + 5 (v1) — cache de navegadores e módulo CPU (v2.14.0)

- **Cache de navegadores (opcional, com prévia):**
  - `backend.browser_cache_directories()` lista só pastas de cache conhecidas
    (Cache/Code Cache/GPUCache/DawnCache de Chrome, Edge, Brave, Opera GX e
    cache2 do Firefox) por perfil - nunca o perfil inteiro.
  - `browser_cache_overview()` mede por navegador e `clean_browser_cache()`
    reutiliza `_clean_temp_folder` (agora com `allowed_roots`): raiz validada
    via realpath, sem seguir links/junções, ignora arquivos em uso ou
    recém-criados e nunca remove a raiz. Lista vazia = não limpa nada.
  - UI: cartão na página Limpeza com tamanho por navegador, seleção por
    checkbox, confirmação e recarga após limpar.
- **Módulo CPU:**
  - `backend.cpu_info()`: nome real do processador (registro), arquitetura,
    núcleos físicos/lógicos, frequência atual/máxima (psutil), uso geral e por
    núcleo e temperatura via MSAcpi_ThermalZoneTemperature quando exposta
    (`cpu_temperature()` devolve None + motivo quando não dá).
  - UI: cartão CPU na página Desempenho.
- Autoteste: 1 navegador detectado (255,2 MB), limpar sem seleção não remove
  nada, raiz fora da lista recusada; CPU i3-1215U 6C/8T medida e temperatura
  honestamente "indisponível".

### Fase 15 (v1) — Laren explica os recursos novos (v2.13.0)

- 5 entradas novas na base de conhecimento da Laren (`_ASSISTANT_FAQ`):
  perfis de RAM, central de restauração, otimizador automático, GPU e estilo
  (cor das letras / vidro / qualidade visual), cada uma com sugestão de
  navegação para a página certa.
- Palavras-chave normalizadas (sem acento) e tolerantes a typo pelo motor
  que já existia; nada de código duplicado.
- Autoteste: 5 perguntas novas respondidas com as intenções corretas
  (`faq:perfis-ram`, `faq:restauracao`, `faq:otimizacao-automatica`,
  `faq:gpu`, `faq:estilo`).

### Fase 6 (v1) — Módulo GPU (v2.12.0)

- `backend.gpu_info()`: reaproveita `hardware_inventory()` (CIM) e devolve
  nome, driver, memória (só quando válida) e se é integrada/dedicada
  (`_is_integrated_gpu`). Nada é instalado nem alterado.
- `backend.gpu_utilization()`: contadores `\GPU Engine(*)\Utilization Percentage`
  (engtype 3D) via PowerShell; retorna `None` + motivo quando indisponível.
- API `gpu_info` / `gpu_utilization` em `app.py`.
- UI: cartão GPU na página Desempenho com chip de utilização; carrega em
  segundo plano sem travar a página.
- Autoteste: GPU listada com driver/tipo e uso medido (nesta máquina:
  Intel UHD Graphics, 6% de uso) - tolerante a máquinas sem GPU dedicada.

### Fase 14 (v1) — Otimizador automático somente leitura (v2.11.0)

- `backend.auto_optimize_plan()`: analisa RAM, temporários, lixeira, disco,
  inicialização e plano de energia e devolve recomendações priorizadas com
  risco/impacto. **Nunca aplica nada** - cada item aponta para uma ação que já
  existe (`free_ram`, `clean_temp`, `empty_trash`, `set_high_performance`,
  `goto`) e a lista de ações válidas é validada (`AUTO_ACTIONS`).
- API `auto_optimize_plan` em `app.py` (somente leitura).
- UI: cartão "Otimização automática" no Dashboard com botão "Analisar de novo";
  o botão Aplicar reusa o fluxo confirmado de cada ação, e "Abrir" navega com
  `data-goto`.
- Carrega ao abrir o app (`boot`) e ao entrar no Dashboard (`PAGE_LOADERS`).
- Autoteste: plano gerado, ids únicos e ações válidas.

### Fase 13 (parcial) — Central de restauração unificada (v2.10.0)

- `backend.restore_center_status()`: inventário somente leitura dos backups
  existentes (Boost do sistema: efeitos visuais + energia + Game Mode, e
  entradas de inicialização em quarentena) com id estável de cada item.
- `backend.restore_center_item(id)`: restaura um item (reutiliza
  `boost_system_restore` e `restore_startup_entry`, sem duplicar lógica).
- API `restore_center_status` / `restore_item` em `app.py` com log e trava de
  concorrência; item desconhecido é recusado (`ValueError`).
- UI: cartão "Central de restauração" na página Boost, com botão Restaurar e
  confirmação; recarrega a página após restaurar.
- Autoteste: inventário listado e item inválido recusado (nada é alterado).

### Fase 38 (parcial) — qualidade visual adaptativa (v2.9.0)

- Configuração `visual_quality` (auto/ultra/equilibrado/leve/minimo) validada
  em `backend.QUALITY_OPTIONS` e persistida.
- `detectQuality()` em `app.js` usa `hardwareConcurrency` + `deviceMemory`
  para o modo automático.
- Classes `quality-*` no CSS: ultra reforça blur e hover; leve reduz blur e
  hover; mínimo desliga blur, animações e transições.
- Seletor "Qualidade visual" na Personalização.
- `python app.py --selftest` → OK.

### Fase A4 (RAM) — perfis de RAM + possível vazamento (v2.8.0)

- `backend.RAM_PROFILES` + `apply_ram_profile(name)`:
  - **Equilibrado**: só working set (o mais seguro).
  - **Economia**: working set + standby + cache de arquivos (admin).
  - **Jogos**: working set (protege o app em primeiro plano) + plano de
    energia alto desempenho, mantendo o cache de arquivos.
  - **Multitarefa**: working set protegendo o processo em primeiro plano.
  - Retorna antes → depois, passos executados e working set reduzido.
- `free_working_sets(protected_pids=...)` agora aceita PIDs protegidos.
- Detecção de possível vazamento: histórico curto de RSS dos top processos
  (`_track_rss` em `top_ram_processes`), aviso em `memory_info()["possible_leaks"]`
  e alerta na interface (`ram-alert`). Só aviso: nada é encerrado.
- API `apply_ram_profile` em `app.py`, botões de perfil na página Memória e
  autoteste cobrindo o perfil Equilibrado + perfil inválido recusado.
- Autoteste real: 99 processos, 3,3 GB de working set reduzidos,
  disponível 868 MB → 1,4 GB.

### Fase B (mobile) — PWA com toque, animações e vidro ajustado

- O PWA atual é `docs/` no repositório (v2.1.0, publicado no GitHub Pages);
  a pasta local `OpenOptimizer-Mobile` está desatualizada (v1.1.0) e não deve
  ser usada como fonte.
- Feedback de toque: vibração curta quando suportada (`navigator.vibrate`) +
  estado `.pressed` nos botões/abas/links (com `:active` no CSS).
- Entrada escalonada dos cartões (`card-in`) e transições de pressão.
- Vidro um pouco mais transparente (`--glass-bg` 0.60 → 0.54) e blur
  reduzido em telas estreitas (≤ 370 px).
- Alvos de toque ≥ 44 px nas abas e `touch-action: manipulation`.
- Service worker atualizado (`CACHE_NAME` → `openoptimizer-mobile-v2.1.1`).
- Verificado no navegador embutido: renderiza sem erros de console.

### Fase A4/A13/A39 (parcial) — RAM + vidro + personalização + animações

- **Memória (estilo Mem Reduct, seguro):**
  - `backend.purge_standby_list()` — esvazia a lista standby
    (`NtSetSystemInformation` / `SystemMemoryListInformation` = 80,
    comando `MemoryPurgeStandbyList` = 4), exige admin e habilita
    `SeProfileSingleProcessPrivilege` via `_enable_privilege`.
  - `backend.clear_system_file_cache()` — `SetSystemFileCacheSize(-1, -1, 0)`,
    exige admin e `SeIncreaseQuotaPrivilege`.
  - API: `purge_standby()` e `clear_file_cache()` em `app.py`.
  - UI: botões "Limpar standby" e "Cache de arquivos" na página Memória.
  - Nada é feito sem ação do usuário; resultados mostram antes → depois.
- **Vidro ultra transparente:** `body.glass-ultra` no CSS
  (`--glass-bg: rgba(17, 21, 31, 0.28)`), opção no seletor de vidro e
  validação em `backend.GLASS_OPTIONS`.
- **Cor das letras separada da cor do app:** configuração `text_color`
  (persistida em settings.json), aplicada na variável CSS `--text` e com
  seletor de cor na página Personalização.
- **Micro-animações:** entrada escalonada dos cartões (`card-in`),
  hover "lift" macOS nos cartões/botões/swatches, e desativação em toque
  (`@media (hover: none)`) e no modo desempenho.

## Arquivos modificados nesta etapa

- `app.py` (API de memória + versão 2.7.0)
- `backend.py` (`_enable_privilege`, `purge_standby_list`,
  `clear_system_file_cache`, `text_color`, vidro `ultra`)
- `web/index.html` (botões de memória, seletor de cor do texto, opção ultra)
- `web/app.js` (persistência e aplicação de `text_color`, classes de vidro,
  labels/confirmações das novas ações)
- `web/style.css` (vidro ultra, hover lift mais forte, animações de entrada)
- `docs/index.html`, `docs/app.js`, `docs/style.css`, `docs/sw.js`
  (PWA mobile publicado no GitHub Pages: toque, animações e vidro - v2.1.1)
- `README.md` (recursos novos documentados)

## Testes realizados

- `python app.py --selftest` → OK, cobre: interface web, discos, lixeira,
  RAM, processos, rede, miniaturas, inicialização, energia, configurações
  (ida e volta, incluindo `text_color`), relatório, segurança, pontuação,
  boost, Laren, VPN, VirusTotal, certificado, CT Debloat, filmes, Steam/FPS,
  Hydra, benchmark, dashboard.
- `node --check web/app.js` e `python -m py_compile app.py backend.py` → OK.

## Próxima tarefa exata

**Release v2.23.0**:

1. `python app.py --selftest` completo (já verde na fase).
2. Atualizar `version_info.txt`/`installer.iss` para 2.23.0, rebuildar EXE e
   instalador, instalar por cima e testar.
3. Publicar release `v2.23.0` com `Open.exe` + `OpenSetup-2.23.0.exe`.
4. Commit final com `git status` limpo.

Depois: **tradução para inglês** é o único item grande que falta - preciso da
sua decisão (documentação, interface em etapas ou tudo). O resto do directive
já está coberto.

## Pendências maiores (do directive)

- GPU v2: processos que mais usam GPU (hoje só a utilização total).
- Tradução da interface para inglês (em etapas - decisão do usuário).
- Mobile: modos adaptativos de qualidade visual no PWA (`docs/`).
- Motor de desempenho do próprio app (lazy loading, polling adaptativo).
- Módulos de jogos mais profundos (perfis por jogo, gargalos, relatório).
- Pasta de rascunho duplicada `C:\Users\nunes\open-optimizer` (feita por engano)
  pode ser removida.

# PROGRESSO — Open Optimizer (Ultra Power Master)

Documento de continuidade: quando o contexto terminar, ler este arquivo e
continuar daqui.

## Estado atual

- Versão: **2.10.0** (`APP_VERSION` em `app.py`)
- Repositório: `davsteam14re-code/openoptimizer` (remoto `origin`)
- Cópia local: `C:\Users\nunes\OneDrive\Documentos\Projeto Padrão\otimizador-pc`
- Autoteste: `python app.py --selftest` → **OK** (exit 0) após as mudanças abaixo

## Fases concluídas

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

**Otimizador automático** (Fase 14 do directive), em etapas conservadoras:

1. Backend: `auto_optimize_plan()` que só LÊ o estado (RAM, disco, inicialização,
   pontuação) e devolve recomendações priorizadas com risco e ganho esperado.
2. Nada é aplicado sem aprovação: a lista de recomendações vira botões que
   reutilizam as ações já existentes (limpar temporários, liberar RAM,
   desativar entrada de inicialização etc.).
3. UI: cartão "Otimização automática" no Dashboard com o plano e
   "Aplicar selecionadas" (com confirmação).
4. Autoteste: o plano é gerado e as recomendações têm ids válidos.
5. `python app.py --selftest` + verificação visual no navegador.

## Pendências maiores (do directive)

- Perfis de RAM (Balanced/Saver/Gaming/Multitasking) e detecção de vazamento.
- Módulos CPU/GPU/gaming completos com recomendações reais.
- Centro de restauração unificado (backups/rollback de todas as operações).
- Otimizador automático (diagnóstico → recomendações → aprovação → relatório).
- Modos adaptativos de qualidade visual (Ultra/Balanced/Lightweight/Minimal).
- Tradução da interface para inglês (em etapas, decisão do usuário).
- Pasta de rascunho duplicada `C:\Users\nunes\open-optimizer` (feita por engano)
  pode ser removida.

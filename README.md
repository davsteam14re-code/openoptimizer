# Open

<p align="center">
  <img src="assets/banner.jpg" alt="Open" width="640">
</p>

**Open** (também conhecido como *Otimizador do Notebook*) é um aplicativo
desktop gratuito para Windows 10/11 que reúne limpeza, diagnóstico e ajustes
seguros do sistema em uma interface de vidro (glassmorphism) avermelhada.
Backend em **Python** (psutil + ctypes + PowerShell) e front-end em
**HTML/CSS/JS** renderizado pelo **pywebview** (WebView2).

Interface em português do Brasil, sem serviços externos: tudo roda localmente.

## Baixar

| Versão | Onde | O que é |
| --- | --- | --- |
| 💻 **PC** (Windows 10/11) | [Releases](https://github.com/davsteam14re-code/openoptimizer/releases/latest) → `OpenSetup-*.exe` | **Instalador** (recomendado): instala em `%LOCALAPPDATA%\Programs\Open`, cria atalhos e se atualiza sozinho |
| 💻 **PC portátil** | [Releases](https://github.com/davsteam14re-code/openoptimizer/releases/latest) → `Open.exe` | Executável único, sem instalar |
| 📱 **Mobile** (Android/iPhone) | [davsteam14re-code.github.io/openoptimizer](https://davsteam14re-code.github.io/openoptimizer/) | PWA instalável: internet (velocidade, latência, DNS), WebGL, limpeza do app, pontuação mobile |

No celular: abra o link no navegador e use "Instalar app" (Android) ou "Adicionar à Tela de Início" (iPhone). Funciona offline depois do primeiro carregamento.

Criado por **Davi Nunes Oliveira** para os amigos Vittor, Davi, João e Luís 👍

## Recursos

### Dashboard
- **Pontuação de desempenho** (0-100) com histórico em barras e botão de reanálise.
- **Perfil da pontuação**: radar ("roda") de 6 eixos desenhado em canvas.
- **Ações rápidas** clicáveis: liberar memória, limpeza, otimizar rede e diagnóstico.
- **Otimização automática** – plano somente leitura com recomendações
  priorizadas (RAM, temporários, lixeira, disco, inicialização e energia);
  cada sugestão reusa uma ação existente da interface e exige confirmação.
- **Ao vivo**: CPU, memória, disco e ping com anéis SVG animados, sparklines em
  canvas e valores textuais (ex.: `6,2 GB / 7,7 GB`).
- Unidades, lixeira, temporários, miniaturas, top processos e log de atividades.

### Otimização
- **Limpeza** – esvazia a lixeira (`SHQueryRecycleBinW`/`SHEmptyRecycleBinW`),
  limpa `%TEMP%` e `C:\Windows\Temp`, o cache de miniaturas/ícones
  (`thumbcache_*.db`/`iconcache_*.db`) e o cache DNS (`ipconfig /flushdns`).
  Também limpa o cache dos navegadores (Chrome, Edge, Brave, Opera GX e
  Firefox) por navegador selecionado, com prévia de tamanho e as mesmas
  travas de segurança do temporários (nunca toca perfis, senhas ou favoritos).
- **Memória** – barra segmentada (em uso/disponível), swap/pagefile
  (`psutil.swap_memory`) e commit charge (`GlobalMemoryStatusEx` via ctypes),
  histórico maior, indicador de pressão (normal/moderada/alta),
  "Liberar RAM" global (mostra antes → depois), "Liberar RAM" por processo
  (`EmptyWorkingSet` só naquele PID, respeitando a lista negra),
  "Limpar standby" (esvazia a lista standby do Windows) e "Cache de arquivos"
  (`SetSystemFileCacheSize`) – os dois últimos exigem administrador.
  Perfis de RAM (Equilibrado, Economia, Jogos, Multitarefa) e detecção
  heurística de possível vazamento de memória (só aviso, nada é encerrado).
- **Processos** – busca por nome, ordenação por coluna (RAM/CPU%/nome/PID),
  agrupamento opcional por nome, top 3 destacados, marcação de processos
  rodando de `%TEMP%`/AppData como *suspeito* (não é veredito de vírus),
  ícone de elevação, painel de detalhes (caminho, empresa/assinatura,
  linha de comando, threads, usuário, tempo de execução, abrir local do
  arquivo), soma de memória listada/selecionada e encerramento com
  confirmação dupla + lista negra. A lista atualiza a cada ~2 s com cache no
  backend.
- **Desempenho** – resolução e taxa de atualização do monitor, cartões de GPU
  (nome, driver, memória quando o Windows informa, utilização e processos que
  mais usam a GPU pelos contadores do sistema) e de CPU (núcleos, frequência,
  uso e temperatura quando o sensor é exposto), plano de energia, Game Mode e
  prioridade alta para processos com janela visível.
- **Boost** – modo desempenho da interface (desliga vidro/animações) com
  medição de FPS por `requestAnimationFrame` antes/depois e ganho em %;
  ping multi-alvo (média/mín/máx/jitter) com comparação de DNS públicos; e
  Boost do sistema reversível (efeitos visuais em HKCU com backup, Alto
  desempenho e Game Mode) com "Boost agora" e "Restaurar padrão". A
  **Central de restauração** reúne tudo que pode ser desfeito (Boost do
  sistema e inicializações em quarentena) com restauração item por item.
- **Rede** – adaptadores ativos (nome, IPv4, MAC, velocidade), DNS atual,
  latência TCP, limpeza de cache DNS e teste de perda de pacotes/jitter via
  ICMP com histórico e dicas honestas (sem prometer ping menor).

### Sistema
- **Disco** – todas as unidades fixas e removíveis com total, usado, livre e %;
  saúde dos discos físicos (tipo, SMART quando o Windows expõe) e maiores
  pastas de %LOCALAPPDATA% (somente leitura, com orçamento de tempo).
- **Apps** – programas instalados (registro Uninstall, somente leitura).
- **Sistema** – fabricante, modelo, CPU, placa-mãe, BIOS, versão do Windows,
  tempo ligado e vídeo (somente leitura).
- **Debloat** – pacotes Appx opcionais do usuário (somente leitura; nada é
  desinstalado). A página também tem os ajustes de **privacidade reversíveis**
  (apps em segundo plano, ID de publicidade, dicas do Windows e histórico de
  atividades) com backup em %APPDATA%\OtimizadorPC e restauração pela central.
- **CT Debloat** – guia da ferramenta CTT WinUtil (Chris Titus Tech): aviso de
  risco, tutorial das abas Install/Tweaks/Features/Update, checklist persistido
  e botão para criar ponto de restauração. O Open **nunca** executa o script:
  só abre o site oficial e copia o comando para você colar.
- **Atualizações** – últimas 5 atualizações (`Win32_QuickFixEngineering`) e
  reinício pendente.
- **Inicialização** – entradas Run de HKCU e HKLM com nome, comando e origem
  (somente leitura) + atalho para o Gerenciador de Tarefas.
- **Segurança** – status do Windows Defender (`Get-MpComputerStatus`),
  detecção do Malwarebytes (registro/SecurityCenter2/processo), verificação
  rápida/completa e atualização de definições do Defender, ameaças recentes
  (`Get-MpThreatDetection`) e itens suspeitos. O Open **não é um
  antivírus**: usa o que já existe na máquina.
- **VPN** – lista os perfis VPN do Windows (`rasphone.pbk`), conecta/desconecta
  via `rasdial` usando as credenciais salvas do sistema, controla de verdade o
  **Mullvad** (status, conectar/desconectar, país do relay, lockdown só
  leitura) e o **Cloudflare WARP**/"Open VPN (grátis)" pelo CLI oficial,
  detecta clientes (WireGuard, OpenVPN, Mullvad, Proton VPN) e abre o
  assistente de nova conexão. **Nenhuma senha ou dado de conta é armazenado.**
- **Jogos** – lê a biblioteca do Hydra Launcher (LevelDB em
  `%APPDATA%\hydralauncher-native\hydra-db`, cópia temporária, somente
  leitura), mostra capas locais quando existem, inicia jogos com prioridade
  alta (monitorando filhos por 30 s) e tem o **Turbo** reversível (energia +
  Game Mode + RAM, com restauração). O **Modo jogo (monitor)** detecta o app
  em primeiro plano e mede CPU/RAM, com sessão gravada e relatório
  (média/máxima) ao parar - só mede, não encerra nem altera nada.
  Perfis por jogo (Turbo / Só monitorar / Alta prioridade) salvos em
  `%APPDATA%\OtimizadorPC\game_profiles.json` e aplicados com um clique.
- **Filmes** – busca de filme/série no serviço escolhido (Netflix, Prime
  Video, Disney+, Max, YouTube, Globoplay, Star+, Navegador ou Nuvio): tenta o
  app instalado, abre numa janela dentro do Open ou no navegador. O Nuvio não
  tem busca pública: o nome é copiado e o app (ou a Play Store) é aberto.
  Histórico das últimas 5 buscas em chips.
- **Melhoria** – inventário de hardware (CIM), heurísticas de peças antigas e
  recomendações priorizadas com faixas de preço estimadas e buscas nas lojas.
- **Benchmark** – informações estilo CPU-Z (abas Processor/Memory/Graphics),
  benchmark single/multi com multiprocessing, stress de CPU com parada
  garantida e benchmark/stress de GPU via WebGL2.
- **Assistente (Laren)** – o macaquinho do Open: chat com texto livre que
  responde a partir da base de conhecimento de todas as páginas, dos dados
  reais da máquina (nota, RAM, disco, processos, limpeza, segurança, VPN) e,
  se configurado, de um modelo local via Ollama. Também explica os recursos
  novos (perfis de RAM, central de restauração, otimizador automático, GPU e
  personalização). Tem chips rápidos, histórico em memória, botão "Ensina"
  com tour guiado pela sidebar e bolhas explicando cada aba. Nada é executado
  sem clique.

### Ajustes
- **Personalização** – cor de destaque (vermelho, azul, verde, roxo, rosa,
  laranja, amarelo, ciano, verde-água ou uma cor personalizada pelo seletor de
  cor via variável CSS), cor das letras da interface, densidade
  (confortável/compacto), intensidade do vidro (leve/forte/ultra) e qualidade
  visual (automática/ultra/equilibrada/leve/efeitos mínimos), persistidas
  em `%APPDATA%\OtimizadorPC\settings.json`.
- **Configurações** – intervalo de atualização (1/2/5 s), confirmação antes de
  ações destrutivas, mostrar ping, plano de energia e exportação do relatório
  de diagnóstico `.txt` na Área de Trabalho.
- **Sobre** – informações, segurança e versão.

As operações demoradas rodam em threads no backend; a interface nunca trava.
Todas as ações destrutivas pedem confirmação antes de executar.

## Pontuação de desempenho

Cada eixo vale de 0 a 100 e a nota final é a média ponderada (arredondada):

| Eixo | Peso | Como é calculado |
| --- | --- | --- |
| Memória | 25% | `100 - % de RAM em uso` |
| Disco | 20% | `100 - % dos discos em uso` (ponderado pelo tamanho) |
| CPU | 20% | `100 - carga de CPU` (amostra de 0,5 s) |
| Limpeza | 15% | `100 - (MB de temporários + lixeira) / 25` (2,5 GB zera) |
| Segurança | 10% | 40 se o Defender está ativo + 40 se a proteção em tempo real está ligada + 20 se as assinaturas têm até 7 dias (10 caso contrário) |
| Inicialização | 10% | 100 até 3 programas no Run; cada extra desconta 8 pontos |

Notas: **85+** Excelente, **70+** Boa, **50+** Regular, abaixo disso "Precisa de atenção".
Quando um dado não está disponível (ex.: sem antivírus detectável), o eixo usa
50 pontos (valor neutro) e o detalhe mostra "indisponível".

## Estrutura

```
otimizador-pc/
├── app.py               # host pywebview + classe API + autoteste
├── backend.py           # operações de sistema (travas de segurança)
├── web/
│   ├── index.html       # interface (ícones SVG inline + vidro)
│   ├── style.css        # tema glassmorphism avermelhado
│   └── app.js           # polling, renderização, gráficos e ações
├── legacy/
│   └── app_tk.py        # aplicativo antigo em tkinter (preservado)
├── assets/              # banner, ícones
├── build_exe.ps1        # gera dist\Open.exe
├── OpenOptimizer.spec   # spec do PyInstaller
├── requirements.txt
└── README.md
```

## Requisitos

- Windows 10 ou 11 com WebView2 (já incluso no Windows 11)
- Python 3.10+ (testado com 3.14.7)
- Pacotes: `pip install -r requirements.txt` (pywebview, psutil, pyinstaller)

## Como rodar (desenvolvimento)

```powershell
cd "caminho\para\otimizador-pc"
python app.py
```

Para abrir o inspetor do WebView: `python app.py --debug`

## Autoteste (sem abrir a interface)

```powershell
python app.py --selftest
```

Cobre interface web, discos, lixeira, RAM (com swap/commit), detalhes de processo,
rede (adaptadores, DNS, flush), cache de miniaturas (com a trava de raiz),
processos protegidos, inicialização, energia, configurações (ida e volta em
arquivo temporário), relatório de diagnóstico, segurança (Defender,
Malwarebytes, suspeitos, reinício pendente), pontuação, vídeo/Game Mode e VPN
(sem conectar nada). Código de saída `0` quando tudo funciona, `1` se alguma
seção falha.

## Gerar o executável

```powershell
.\build_exe.ps1
```
O script usa PyInstaller (`--onefile --windowed --name Open
--version-file version_info.txt --add-data "web;web" --add-data "assets;assets"`)
e gera `dist\Open.exe`, um executável único que
dispensa o Python instalado. A interface web é embarcada no próprio EXE.
Ele também gera a variante em pasta `dist\Open-onedir\` (`Open.exe` +
`_internal`), que costuma sofrer menos com heurística de antivírus; o onefile
continua sendo o padrão da release.

## Gerar o instalador

```powershell
.\build_installer.ps1
```

Requer o [Inno Setup 6](https://jrsoftware.org/isinfo.php)
(`winget install JRSoftware.InnoSetup`). Gera `dist\OpenSetup-<versao>.exe`,
que instala em `%LOCALAPPDATA%\Programs\Open` (sem pedir administrador), cria
atalhos no menu Iniciar, desinstalador e registro em "Apps e recursos".

## Atualização automática

Com o app instalado, em Configurações → Atualizações: "Verificar atualizações"
consulta a última release no GitHub, "Baixar atualização" baixa o novo EXE e
"Instalar atualização" fecha o Open, troca o EXE e reabre já atualizado
(o arquivo baixado é validado antes).

## Segurança

- Nada destrutivo acontece sem confirmação (e a confirmação pode ser desligada
  nas Configurações - exceto o encerramento de processo, que sempre pede dupla
  confirmação).
- A limpeza só remove arquivos **dentro** de `%TEMP%` e `C:\Windows\Temp`; a
  raiz é validada via `realpath` a cada chamada e nunca é removida.
- O cache de miniaturas só toca `thumbcache_*.db`/`iconcache_*.db` em
  `%LOCALAPPDATA%\Microsoft\Windows\Explorer`, com validação realpath da raiz,
  sem seguir links e sem remover a raiz.
- Links e junções não são seguidos; arquivos em uso, sem permissão ou criados
  nos últimos 5 minutos são ignorados.
- A lista negra de processos impede encerrar/mudar prioridade de processos do
  sistema (System, Idle, csrss, wininit, winlogon, services, lsass, smss,
  svchost, dwm, explorer, MsMpEng, MemCompression, opencode*, python,
  OpenOptimizer) por correspondência de substring sem diferenciar maiúsculas.
- A liberação de RAM apenas reduz o working set; nenhum processo é encerrado.
- VPN: o app nunca armazena usuário/senha; usa as credenciais do Windows.
- Game Mode: o valor anterior é salvo em
  `%APPDATA%\OtimizadorPC\game_mode_backup.json` e pode ser restaurado.
- Debloat, Apps, Sistema e Atualizações são **somente leitura**.
- Entradas de inicialização só saem do Run para uma chave de backup
  (`Run-Backup-OpenOptimizer`) - nada é apagado e dá para restaurar.
- VirusTotal: a consulta por hash **não envia nada**; o envio do arquivo exige
  dupla confirmação e nunca aceita arquivos do sistema. A chave de API
  (opcional) é salva em texto puro em
  `%APPDATA%\OtimizadorPC\settings.json` e nunca é exibida de volta na
  interface nem registrada em log.
- **Certificado de integridade** (página Segurança): mostra o nome do arquivo em
  execução, a versão, a data de build e o **SHA-256 completo** (copiável) do
  EXE, com botão para o relatório público no VirusTotal. Se houver chave salva,
  consulta `GET /files/<hash>` e mostra quantos mecanismos acusaram. O selo é
  honesto: o VirusTotal **não emite certificado de limpeza** - ele agrega ~70
  antivírus e mostra o resultado público daquele fingerprint.

## Falso positivo do antivírus (PyInstaller)

Executáveis Python empacotados com PyInstaller costumam ser acusados por
heurística de machine learning - por exemplo `Trojan:Win32/Wacatac.B!ml` - sem
ter nada malicioso dentro. É um falso positivo clássico: o "B!ml" indica
veredito por modelo, não uma assinatura de vírus real. O próprio Defender local
costuma dizer "no threats".

Como conferir a integridade antes de confiar:

1. Na página **Segurança → Certificado de integridade**, copie o SHA-256 do EXE
   em execução.
2. Abra o link do VirusTotal e compare: poucas detecções em ~70 mecanismos,
   quase sempre genéricas ("Wacatac", "ML.Attribute"), é típico de empacotado.
3. Compare o hash com o do release oficial no GitHub - se for diferente, não
   execute.
4. Os metadados do EXE (Sobre → propriedades do arquivo) mostram
   `CompanyName: Davi Nunes Oliveira` e `ProductName: Open`.
5. A variante em pasta (`dist\Open-onedir`, não empacotada em onefile) costuma
   ser menos acusada. Se o antivírus apagar o arquivo, restaure-o da quarentena
   do Defender e envie o falso positivo para a Microsoft em
   [microsoft.com/wdsi](https://www.microsoft.com/en-us/wdsi/filesubmission).

## Limitações conhecidas

- Sem privilégio de administrador, "Liberar RAM" atinge apenas processos do
  próprio usuário, e algumas operações (flush DNS, mudança de plano de energia,
  verificação do Defender em certas máquinas) podem exigir administrador - o
  app avisa e mostra o erro real do Windows.
- A maior parte de `C:\Windows\Temp` exige administrador; os itens ignorados
  aparecem no log.
- Medir pastas temporárias grandes pode demorar alguns segundos; o resultado
  fica em cache (30 s) e é atualizado em segundo plano.
- O ping é aproximado (conexão TCP a hosts públicos) e pode aparecer como
  offline em redes que bloqueiam essa saída.
- A página de VPN depende de perfis já criados no Windows; conexões que exigem
  digitar senha precisam ser feitas pelo próprio Windows (o app nunca a guarda).
- A interface depende do WebView2 e de uma sessão de desktop do Windows.

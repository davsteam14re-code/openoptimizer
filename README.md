# Otimizador do Notebook

<p align="center">
  <img src="assets/banner.jpg" alt="Otimizador do Notebook" width="640">
</p>

Aplicativo desktop para Windows 10/11 que reúne limpeza e otimização rápida do
notebook em uma interface moderna: backend em **Python** (psutil + ctypes) e
front-end em **HTML/CSS/JS** renderizado pelo **pywebview** (WebView2).

Interface em português do Brasil, tema escuro, sem serviços externos: tudo roda
localmente.

## Recursos

- **Dashboard** – CPU (%), RAM (barra + histórico em canvas), discos por unidade,
  tamanho da lixeira, tamanho dos temporários e ping opcional; atualização ao
  vivo a cada ~2 segundos.
- **Limpeza** – mede e esvazia a lixeira (`SHQueryRecycleBinW` /
  `SHEmptyRecycleBinW`) e limpa `%TEMP%` e `C:\Windows\Temp`.
- **Memória** – total/em uso/disponível, top processos e botão "Liberar RAM"
  (`EmptyWorkingSet` via `psapi`; nenhum processo é encerrado).
- **Disco** – todas as unidades fixas e removíveis com total, usado, livre e
  percentual.
- **Processos** – lista ordenada por RAM com nome, PID e MB.
- **Log de atividades** – cada ação com horário, exibida na interface.

As operações demoradas rodam em threads no backend; a interface nunca trava.
Todas as ações destrutivas pedem confirmação antes de executar.

## Estrutura

```
otimizador-pc/
├── app.py            # host pywebview + classe API + autoteste
├── backend.py        # operações de sistema (travas de segurança preservadas)
├── web/
│   ├── index.html    # interface
│   ├── style.css     # tema escuro
│   └── app.js        # polling, renderização e ações
├── legacy/
│   └── app_tk.py     # aplicativo antigo em tkinter (preservado)
├── assets/
│   ├── banner.jpg    # arte de capa
│   ├── icon.png      # ícone do app
│   └── icon.ico      # ícone do EXE
├── build_exe.ps1     # gera dist\OtimizadorPC.exe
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

Para abrir o inspetor do WebView:

```powershell
python app.py --debug
```

## Autoteste (sem abrir a interface)

```powershell
python app.py --selftest
```

Imprime sistema, Python, psutil, pywebview, privilégios, discos, lixeira, RAM
com os processos mais pesados, temporários e uma chamada de exemplo da API do
dashboard. Código de saída `0` quando tudo funciona, `1` se alguma seção falha.

## Gerar o executável

```powershell
.\build_exe.ps1
```

O script usa PyInstaller (`--onefile --windowed --name OtimizadorPC
--add-data "web;web"`) e gera `dist\OtimizadorPC.exe`, um executável único que
dispensa o Python instalado. A interface web é embarcada no próprio EXE.

## Segurança

- Nada destrutivo acontece sem confirmação.
- A limpeza só remove arquivos **dentro** de `%TEMP%` e `C:\Windows\Temp`; a
  raiz é validada via `realpath` a cada chamada e nunca é removida.
- Links e junções não são seguidos; arquivos em uso, sem permissão ou criados
  nos últimos 5 minutos são ignorados.
- A liberação de RAM apenas reduz o working set; o Windows recarrega as
  páginas quando precisa e nenhum processo é encerrado.

## Limitações conhecidas

- Sem privilégio de administrador, "Liberar RAM" atinge apenas processos do
  próprio usuário e o ganho é limitado.
- A maior parte de `C:\Windows\Temp` exige administrador; os itens ignorados
  aparecem no log.
- Medir pastas temporárias grandes pode demorar alguns segundos; o resultado
  fica em cache (30 s) e é atualizado em segundo plano.
- O ping é aproximado (conexão TCP a hosts públicos) e pode aparecer como
  offline em redes que bloqueiam essa saída.
- A interface depende do WebView2 e de uma sessão de desktop do Windows.
- O aplicativo antigo em tkinter continua disponível em `legacy/app_tk.py`
  (`python legacy/app_tk.py --selftest` também funciona).

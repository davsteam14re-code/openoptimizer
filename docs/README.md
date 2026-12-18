# OpenOptimizer Mobile

Companheiro mobile do **OpenOptimizer** como PWA (web app instalável). Mostra informações do aparelho, testa internet/DNS/GPU e é honesto: **não limpa a lixeira do sistema, não libera RAM de outros apps e não encerra processos** — o sistema mobile não permite isso a sites. A otimização de verdade roda na [versão PC para Windows](https://github.com/davsteam14re-code/openoptimizer/releases/latest).

## O que tem

- **Início**: pontuação mobile (rede, bateria, espaço, GPU) com anel e radar; bateria, memória, armazenamento, tela, conexão e navegador.
- **Internet**: velocidade de download real (Mbps com progresso), latência/jitter, benchmark de DNS via DoH (Cloudflare × Google), dicas contextuais e limpeza do cache do app.
- **Open VPN**: liberada só com o app instalado (standalone). Traz apps grátis oficiais (Cloudflare WARP/1.1.1.1, Proton VPN, Mullvad), como ativar a VPN no Android/iPhone, aviso de segurança, teste de rede antes/depois e link da versão PC.
- **Boost**: FPS da própria interface (média e 1% low), modo desempenho persistente (sem blur/sombras/animações), comparativo WebGL em 100%/75%/50%, latência por alvo HTTPS, DNS mais rápido e dicas.
- **Celulares**: catálogo offline busca por marca/modelo (34 celulares com specs aproximadas, ano e preço), "Meus celulares" salvos no aparelho com dicas geradas por regras, checklist por modelo e o "Modo batata supremo" (A13 e A50): 3 níveis - batata reduz o visual e o polling; supremo também pausa os updates periódicos e limita o histórico de Filmes. Os cards detalhados dos amigos (A13 e A50) continuam lá.
- **Melhoria**: aparelho atual com pontos fracos estimados, limite de orçamento (R$ 500 a 5.000) e as 3 melhores trocas do catálogo dentro dele, com "Ver dicas" e links de busca em Mercado Livre, Amazon, Shopee e OLX.
- **Filmes**: 17 serviços (Netflix, Prime Video, Disney+, Max, YouTube, YouTube Music, Spotify, Deezer, Globoplay, Twitch, Crunchyroll, Paramount+, Apple TV+, Pluto TV, Stremio, Nuvio e Navegador), o mascote Laren pergunta o filme, tenta abrir o app por deep link com fallback para a busca web em ~1,2 s, botão "Abrir no navegador" sempre disponível e histórico das 5 últimas buscas. No Nuvio ele copia o nome do filme e tenta abrir o app (com fallback para a Play Store).
- **Otimizar**: limpeza do próprio PWA com tamanho antes/depois, benchmark e stress de GPU WebGL (com botão parar).
- **Guia**: o que dá e o que não dá no celular, instalação do PWA, links úteis e créditos.
- **Assistente**: o Laren respondendo por regras locais (sem LLM nem rede): base de conhecimento de todas as abas, dados ao vivo quando faz sentido e um mini-tour "Ensina" pelas abas.

## Como abrir

```powershell
cd otimizador-pc/mobile
python -m http.server 8000
```

Depois abra `http://localhost:8000` no navegador.

Para testar no celular na mesma rede Wi-Fi, use `http://SEU-IP:8000`. Instalação e modo offline exigem **HTTPS** (ou localhost): em HTTP simples o app abre, mas o service worker não registra. Para o PWA completo no celular, hospede em GitHub Pages/Netlify ou use um túnel HTTPS.

## Instalar no celular

- **Android (Chrome)**: menu ⋮ → **Instalar app** (ou “Adicionar à tela inicial”).
- **iPhone (Safari)**: **Compartilhar** → **Adicionar à Tela de Início**.

Depois do primeiro carregamento ele funciona offline (cache-first do service worker). Ao mudar arquivos, incremente `CACHE_NAME` em `sw.js`.

## Estrutura

```
mobile/
├── index.html
├── style.css
├── app.js
├── manifest.webmanifest
├── sw.js
├── icons/icon-192.png · icon-512.png
└── README.md
```

Sem build, sem npm: HTML, CSS e JS puros.

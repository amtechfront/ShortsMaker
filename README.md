# Shorts Maker (v1 — uso pessoal)

Web app que pega um vídeo, transcreve com Whisper, usa o Claude pra escolher os
melhores trechos, e gera Shorts verticais (9:16) com legenda queimada automaticamente.

Feito pra rodar **local, single-user**. Arquitetura já preparada pra evoluir
pra multiusuário depois (jobs isolados por `job_id`, config via env vars, nada hardcoded).

## Pré-requisitos (Windows)

### 1. Python 3.10+
Confirme com `python --version`.

### 2. FFmpeg
O projeto depende do FFmpeg estar disponível no PATH.

- Baixe o build em: https://www.gyan.dev/ffmpeg/builds/ (pegue o "release full")
- Extraia, por exemplo, em `C:\ffmpeg`
- Adicione `C:\ffmpeg\bin` na variável de ambiente `PATH` do Windows
- Confirme no terminal: `ffmpeg -version`

### 3. Chave da API Anthropic
Copie `.env.example` para `.env` e cole sua chave:
```
copy .env.example .env
```
Edite o `.env` e preencha `ANTHROPIC_API_KEY`.

## Instalação

```bash
cd Trader_bot\shorts_maker   # ou onde você colocar o projeto
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

> Nota: a primeira execução do Whisper baixa o modelo (`small` por padrão, ~500MB).
> Isso acontece automaticamente na primeira transcrição.

## Rodando

```bash
python run.py
```

Acesse **http://localhost:5000** no navegador, envie um vídeo `.mp4` e acompanhe
o progresso na página do job. Os shorts aparecem prontos pra preview e download
assim que o processamento termina.

## Estrutura

```
shorts_maker/
├── app/
│   ├── config.py          # todas as configurações (env vars)
│   ├── transcriber.py      # Whisper local, word-level timestamps
│   ├── clip_selector.py    # chama Claude pra escolher os melhores trechos
│   ├── subtitles.py        # gera legenda .ass estilo karaokê
│   ├── renderer.py         # FFmpeg: corte + reformatação 9:16 + queima legenda
│   ├── pipeline.py         # orquestra tudo
│   ├── server.py           # Flask (upload, status, resultados)
│   └── templates/
├── input/    # vídeos enviados
├── output/   # shorts gerados, organizados por job_id
├── temp/     # transcrições e arquivos intermediários
├── run.py
└── requirements.txt
```

## Limitações conhecidas da v1 (por design, pra ir rápido)

- **Crop**: usa blur de fundo + vídeo centralizado, sem detecção de rosto.
  Funciona bem pra podcast/talking-head com uma pessoa fixa no centro.
  Detecção de rosto/reframe dinâmico fica pra v2.
- **Processamento síncrono numa thread**: um vídeo de cada vez. Pra multiusuário
  isso vira fila (Celery/RQ + Redis) — o `pipeline.py` já foi escrito de forma
  desacoplada da web pra facilitar essa troca depois.
- **Estado em memória** (`JOBS` dict no `server.py`): reinicia o servidor, perde
  o histórico. Vira tabela no banco quando escalar.
- **Sem download de YouTube ainda** — só upload direto de arquivo. Se quiser,
  dá pra plugar `yt-dlp` no lugar do `request.files` facilmente.

## Custos por vídeo (aprox.)

- Whisper local: grátis (usa sua CPU/GPU)
- Claude API: poucos centavos por vídeo (a transcrição de texto é barata,
  mesmo pra vídeos de 30-60min)
- Único custo real de infra: nenhum, tudo roda na sua máquina

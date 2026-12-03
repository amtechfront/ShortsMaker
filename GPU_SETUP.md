# Usando a GTX 1660 Ti no Shorts Maker

Duas partes independentes do pipeline podem usar a GPU: **renderização de vídeo**
(FFmpeg/NVENC) e **transcrição** (Whisper/CUDA). Pode habilitar uma, a outra, ou as duas.

---

## 1. Renderização de vídeo (NVENC) -- mais fácil

### Passo 1: verificar se o FFmpeg já suporta NVENC
No PowerShell:
```powershell
ffmpeg -hide_banner -encoders | findstr nvenc
```
Se aparecer `h264_nvenc` na lista, já tá pronto. Se não aparecer nada, baixe um
build "full" do FFmpeg (com suporte a NVENC incluso), por exemplo em
https://www.gyan.dev/ffmpeg/builds/ (seção "release full"), e troque o FFmpeg
que está no seu PATH por esse.

### Passo 2: ligar no projeto
No PowerShell, antes de rodar o servidor:
```powershell
$env:VIDEO_ENCODER = "h264_nvenc"
python server.py
```
Confira no terminal se aparece `VIDEO_ENCODER: h264_nvenc` na inicialização.

### O que esperar
- A GTX 1660 Ti tem o encoder de vídeo dedicado (NVENC de 7ª geração), então a
  etapa de *codificar* o vídeo final fica bem mais rápida.
- Os filtros (blur, crop, zoom, legenda) continuam rodando na CPU -- o NVENC só
  acelera a parte de comprimir o resultado em H.264. Ainda assim, em clipes com
  `fit_blur` (que é a parte mais pesada), a diferença total costuma ser grande.
- Se o NVENC falhar por qualquer motivo (driver desatualizado, GPU ocupada), o
  sistema detecta e cai pra CPU automaticamente nesse clipe, sem travar o job.

### Se quiser voltar pra CPU
```powershell
$env:VIDEO_ENCODER = "libx264"
```
ou simplesmente não define a variável (esse já é o padrão).

---

## 2. Transcrição (Whisper na GPU) -- mais trabalhoso

O `faster-whisper` usa a biblioteca `ctranslate2` por baixo, que precisa de
CUDA + cuDNN disponíveis pro Python enxergar a GPU. No Windows, o jeito mais
simples é instalar os pacotes Python que já trazem essas bibliotecas embutidas
(sem precisar instalar o CUDA Toolkit completo da NVIDIA):

```powershell
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12 --break-system-packages
```

(ajuste `pip` pro comando certo do seu ambiente -- ex: `uv pip install ...` se
você usa uv, como indica o caminho do seu Python)

Depois, liga no projeto:
```powershell
$env:WHISPER_DEVICE = "cuda"
python server.py
```
O `config.py` já ajusta o `WHISPER_COMPUTE_TYPE` pra `float16` automaticamente
quando `WHISPER_DEVICE=cuda` (mais rápido na GPU do que `int8`, que é o ideal
pra CPU).

### O que esperar
- A GTX 1660 Ti tem 6GB de VRAM, de sobra pro modelo `small` (usa pouco mais de
  1GB). Transcrição que levava ~50 minutos em CPU (como no log de um vídeo de
  ~50min que você mandou) deve cair pra poucos minutos na GPU.
- Se der erro tipo `Could not locate cudnn_ops64_9.dll` ou similar ao iniciar
  uma transcrição, geralmente falta uma dessas DLLs no PATH -- confirme que a
  instalação dos pacotes `nvidia-*` acima terminou sem erro, e que a versão do
  CUDA delas bate com o driver da sua placa (`nvidia-smi` no terminal mostra a
  versão do driver/CUDA suportada).

### Se der problema e quiser voltar pra CPU
```powershell
$env:WHISPER_DEVICE = "cpu"
```
ou não define a variável (padrão).

---

## Resumo rápido

| Variável de ambiente | Valores | Efeito |
|---|---|---|
| `VIDEO_ENCODER` | `libx264` (padrão) / `h264_nvenc` | Codificação do vídeo final na CPU ou GPU |
| `WHISPER_DEVICE` | `cpu` (padrão) / `cuda` | Transcrição na CPU ou GPU |

Pra não ter que digitar toda vez, você pode criar um arquivo `.env` na raiz do
projeto ou um script `.bat`/`.ps1` que define essas variáveis antes de chamar
`python server.py`.

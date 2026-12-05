"""
Configuração central do Shorts Maker.
"""
import os
import tempfile
from pathlib import Path

# ==========================================
# PASTA DO PROJETO (código -- server.py, app/, templates/, etc.)
# Calculada automaticamente a partir de onde este arquivo está, então não
# importa se o projeto mora em C:\...\Workspace\shorts_maker, D:\shorts_maker
# ou qualquer outro lugar -- isso sempre aponta pro lugar certo sozinho.
# ==========================================
PROJECT_DIR = Path(__file__).resolve().parent.parent

# ==========================================
# PASTA DE DADOS PESADOS (vídeos, cache do Whisper, clipes renderizados)
# ==========================================
# Fica em D:\shorts_maker por padrão -- o disco C: não tem espaço suficiente
# pra isso. Pode ser trocada sem editar código, via variável de ambiente:
#   $env:SHORTS_MAKER_BASE_DIR = "E:\outra_pasta"
#   python server.py
BASE_DIR = Path(os.getenv("SHORTS_MAKER_BASE_DIR", "D:/shorts_maker"))

INPUT_DIR = BASE_DIR / "input"
OUTPUT_DIR = BASE_DIR / "output"  # cada job tem seu report.json aqui dentro, junto dos vídeos
TEMP_DIR = BASE_DIR / "temp"
FLASK_TEMP_DIR = BASE_DIR / "flask_temp"
HF_CACHE_DIR = BASE_DIR / "hf_cache"
SFX_DIR = BASE_DIR / "assets" / "sfx"

# Cria os diretórios se não existirem
for d in (INPUT_DIR, OUTPUT_DIR, TEMP_DIR, FLASK_TEMP_DIR, HF_CACHE_DIR, SFX_DIR):
    d.mkdir(parents=True, exist_ok=True)
    print(f"✅ Diretório criado/verificado: {d}")

# ==========================================
# FORÇA O FLASK/USAR O DIRETÓRIO D: PARA TEMP
# ==========================================
tempfile.tempdir = str(FLASK_TEMP_DIR)
os.environ['TMPDIR'] = str(FLASK_TEMP_DIR)
os.environ['TEMP'] = str(FLASK_TEMP_DIR)
os.environ['TMP'] = str(FLASK_TEMP_DIR)

# ==========================================
# FORÇA O CACHE DO HUGGING FACE (MODELOS WHISPER) PRO DISCO D:
# Precisa ser setado ANTES de importar faster_whisper/huggingface_hub
# em qualquer lugar do projeto (por isso fica aqui no config.py,
# que é importado primeiro por tudo).
# ==========================================
os.environ['HF_HOME'] = str(HF_CACHE_DIR)
os.environ['HUGGINGFACE_HUB_CACHE'] = str(HF_CACHE_DIR / "hub")
# No Windows, o huggingface_hub tenta criar symlinks ao baixar modelos e
# exige privilégio de administrador (WinError 1314). Desabilita pra evitar
# erro na primeira transcrição (baixar o modelo faster-whisper).
os.environ['HF_HUB_DISABLE_SYMLINKS'] = '1'
os.environ['SYMLINKS'] = 'false'

# ==========================================
# GLM 5.2 API (via NVIDIA)
# ==========================================
GLM_API_KEY = os.getenv("GLM_API_KEY", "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")
GLM_API_BASE = os.getenv("GLM_API_BASE", "https://integrate.api.nvidia.com/v1")
GLM_MODEL = os.getenv("GLM_MODEL", "z-ai/glm-5.3-flash")

# Timeout por chamada à IA (segundos) — mais curto que o timeout interno da API,
# pra falhar rápido e deixar o retry/chunking do clip_selector assumirem.
GLM_REQUEST_TIMEOUT_SECONDS = float(os.getenv("GLM_REQUEST_TIMEOUT_SECONDS", 90))
# Quantas vezes tentar de novo cada bloco em caso de erro/timeout/rate limit
CLIP_SELECTOR_MAX_RETRIES = int(os.getenv("CLIP_SELECTOR_MAX_RETRIES", 5))
# Tamanho de cada bloco da transcrição (em segundos) mandado por vez pra IA.
# Vídeos longos são divididos em blocos desse tamanho pra evitar timeout (erro 504)
# de mandar a transcrição inteira de uma vez.
# Limite de tokens da RESPOSTA da IA por chamada (raciocínio + JSON). Se a resposta
# vier vazia com finish_reason=length no log, suba esse valor.
CLIP_SELECTOR_MAX_TOKENS = int(os.getenv("CLIP_SELECTOR_MAX_TOKENS", 8000))
CLIP_SELECTOR_CHUNK_SECONDS = float(os.getenv("CLIP_SELECTOR_CHUNK_SECONDS", 480))
# Pausa (em segundos) entre uma chamada de bloco e a próxima, pra não estourar
# o limite de requisições por minuto da API mesmo quando os blocos anteriores
# tiveram sucesso. Vídeos longos (muitos blocos) com poucas chaves de API
# batem em rate limit (429) com um valor baixo aqui -- 15s dá bem mais folga.
CLIP_SELECTOR_CHUNK_DELAY_SECONDS = float(os.getenv("CLIP_SELECTOR_CHUNK_DELAY_SECONDS", 15))

# ==========================================
# PADRÃO DE TÍTULO/DESCRIÇÃO DO CANAL (Shorts)
# ==========================================
# Criadores que aparecem nos vídeos cortados pelo canal -- usado como lista de
# sugestão na tela de geração de legenda (o usuário ainda escolhe quais estão
# no clipe específico, já que nem todos aparecem em todo vídeo).
CHANNEL_CREATORS = [
    "Renato Cariani",
    "Julio Balestrin",
    "Toguro",
]

# Hashtags que SEMPRE devem aparecer nos shorts do YouTube desse canal,
# garantidas mesmo se a IA esquecer de incluir alguma.
CHANNEL_FIXED_HASHTAGS_YOUTUBE = ["shorts", "cortes", "renatocariani"]

# Margem máxima (segundos) que o usuário pode estender o início/fim do corte
# além do que a IA selecionou originalmente, no editor de clipe. Mantida curta
# pra reduzir risco de desalinho de legenda em trechos fora do que foi analisado.
CLIP_EDIT_PAD_SECONDS = 5

# ==========================================
# WHISPER
# ==========================================
# device="cuda" usa a GPU (bem mais rápido, mas precisa de CUDA + cuDNN
# instalados -- veja instruções no final deste arquivo). Se não tiver
# configurado, deixe "cpu" (mais lento, porém sempre funciona).
WHISPER_MODEL_SIZE = os.getenv("WHISPER_MODEL_SIZE", "small")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu")
# float16 é o compute_type recomendado pra GPU (mais rápido que int8 na GPU,
# ao contrário da CPU onde int8 é o mais rápido). Só faz efeito com device=cuda.
WHISPER_COMPUTE_TYPE = os.getenv(
    "WHISPER_COMPUTE_TYPE",
    "float16" if WHISPER_DEVICE == "cuda" else "int8"
)

# ==========================================
# REGRAS DE SELEÇÃO DE CLIPES
# ==========================================
MIN_CLIP_SECONDS = int(os.getenv("MIN_CLIP_SECONDS", 40))
MAX_CLIP_SECONDS = int(os.getenv("MAX_CLIP_SECONDS", 60))
MAX_CLIPS_PER_VIDEO = int(os.getenv("MAX_CLIPS_PER_VIDEO", 10))

# ==========================================
# ENCODER DE VÍDEO (FFmpeg)
# ==========================================
# "libx264" = CPU (padrão, sempre funciona). "h264_nvenc" = GPU NVIDIA (bem mais
# rápido em placas com encoder de vídeo dedicado, como a GTX 1660 Ti), mas exige
# um build do FFmpeg com suporte a NVENC (verifique com: ffmpeg -encoders | findstr nvenc).
VIDEO_ENCODER = os.getenv("VIDEO_ENCODER", "libx264")

# ==========================================
# FORMATO DE SAÍDA
# ==========================================
OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920
OUTPUT_FPS = 30

# ==========================================
# LEGENDAS
# ==========================================
BURN_SUBTITLES = os.getenv("BURN_SUBTITLES", "true").lower() == "true"
SUBTITLE_FONT_SIZE = int(os.getenv("SUBTITLE_FONT_SIZE", 88))
SUBTITLE_FONT_NAME = os.getenv("SUBTITLE_FONT_NAME", "Arial Black")
# Distância da legenda até a base do vídeo (em pixels, PlayResY=1920). Valor mais
# alto = legenda mais pra cima. Padrão pensado pra ficar acima da área onde
# TikTok/Reels/Shorts costumam colocar descrição, @usuário e ícones.
SUBTITLE_MARGIN_V = int(os.getenv("SUBTITLE_MARGIN_V", 320))

print("=" * 60)
print("📁 CONFIGURAÇÕES DE DIRETÓRIOS:")
print(f"   PROJECT_DIR (código + jobs.json): {PROJECT_DIR}")
print(f"   BASE_DIR (vídeos/dados pesados): {BASE_DIR}" + (" (via variável SHORTS_MAKER_BASE_DIR)" if os.getenv("SHORTS_MAKER_BASE_DIR") else " (padrão: D:\\shorts_maker)"))
print(f"   INPUT_DIR: {INPUT_DIR}")
print(f"   OUTPUT_DIR: {OUTPUT_DIR}")
print(f"   TEMP_DIR: {TEMP_DIR}")
print(f"   FLASK_TEMP_DIR: {FLASK_TEMP_DIR}")
print(f"   HF_CACHE_DIR (modelos Whisper): {HF_CACHE_DIR}")
print(f"   Python temp dir: {tempfile.gettempdir()}")
print("=" * 60)
print(f"   VIDEO_ENCODER: {VIDEO_ENCODER}")
print(f"   WHISPER_DEVICE: {WHISPER_DEVICE} (compute_type: {WHISPER_COMPUTE_TYPE})")
if VIDEO_ENCODER == "libx264" or WHISPER_DEVICE == "cpu":
    print("💡 Rodando em CPU. Veja GPU_SETUP.md pra acelerar com a GTX 1660 Ti.")
print("=" * 60)

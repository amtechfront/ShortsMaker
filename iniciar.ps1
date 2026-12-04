# iniciar.ps1 — Shorts Maker com GTX 1660 Ti
Write-Host "🎬 Iniciando Shorts Maker..." -ForegroundColor Cyan

# Renderização de vídeo: usa encoder dedicado da GPU (NVENC)
$env:VIDEO_ENCODER = "h264_nvenc"

# Transcrição: usa CPU (mais estável, não precisa de CUDA DLLs)
$env:WHISPER_DEVICE = "cpu"

Write-Host "   VIDEO_ENCODER = $env:VIDEO_ENCODER (GPU NVENC)" -ForegroundColor Green
Write-Host "   WHISPER_DEVICE = $env:WHISPER_DEVICE (CPU)" -ForegroundColor Green
Write-Host "" -ForegroundColor Cyan
Write-Host "Renderização na GPU, transcrição na CPU." -ForegroundColor Yellow
Write-Host "Para usar transcrição na GPU, instale: uv pip install nvidia-cublas-cu12 nvidia-cudnn-cu12" -ForegroundColor Yellow
Write-Host "Para voltar tudo pra CPU, rode python run.py normalmente." -ForegroundColor Yellow
Write-Host "" -ForegroundColor Cyan

python run.py

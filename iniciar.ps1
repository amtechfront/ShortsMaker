# iniciar.ps1 — Shorts Maker com GTX 1660 Ti
# Liga GPU na renderização (NVENC) e na transcrição (Whisper CUDA)

Write-Host "🎬 Iniciando Shorts Maker com GPU (GTX 1660 Ti)..." -ForegroundColor Cyan

# Renderização de vídeo: usa encoder dedicado da GPU (NVENC)
$env:VIDEO_ENCODER = "h264_nvenc"

# Transcrição: usa CUDA na GPU (precisa de nvidia-cublas-cu12 e nvidia-cudnn-cu12 instalados)
$env:WHISPER_DEVICE = "cuda"

Write-Host "   VIDEO_ENCODER = $env:VIDEO_ENCODER" -ForegroundColor Green
Write-Host "   WHISPER_DEVICE = $env:WHISPER_DEVICE" -ForegroundColor Green
Write-Host "" -ForegroundColor Cyan
Write-Host "⚠️  A GTX 1660 Ti é uma placa dedicada — usar a GPU a 100% é seguro, não vai explodir." -ForegroundColor Yellow
Write-Host "   Se quiser voltar pra CPU, é só deletar este arquivo e rodar python run.py normalmente." -ForegroundColor Yellow
Write-Host "" -ForegroundColor Cyan

python run.py

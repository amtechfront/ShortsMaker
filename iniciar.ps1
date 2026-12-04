# iniciar.ps1 — Shorts Maker com GTX 1660 Ti
Write-Host "🎬 Iniciando Shorts Maker com GPU (GTX 1660 Ti)..." -ForegroundColor Cyan

$env:VIDEO_ENCODER = "h264_nvenc"
$env:WHISPER_DEVICE = "cuda"

Write-Host "   VIDEO_ENCODER = $env:VIDEO_ENCODER" -ForegroundColor Green
Write-Host "   WHISPER_DEVICE = $env:WHISPER_DEVICE" -ForegroundColor Green
Write-Host "" -ForegroundColor Cyan
Write-Host "A GTX 1660 Ti e placa dedicada, usar a GPU e seguro." -ForegroundColor Yellow
Write-Host "Para voltar pra CPU, rode python run.py normalmente." -ForegroundColor Yellow
Write-Host "" -ForegroundColor Cyan

python run.py

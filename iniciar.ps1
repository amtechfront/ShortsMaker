# iniciar.ps1 — Shorts Maker com GTX 1660 Ti
Write-Host "🎬 Iniciando Shorts Maker com GPU (GTX 1660 Ti)..." -ForegroundColor Cyan

# Renderização de vídeo: usa encoder dedicado da GPU (NVENC)
$env:VIDEO_ENCODER = "h264_nvenc"

# Transcrição: usa CUDA na GPU
$env:WHISPER_DEVICE = "cuda"

# Adiciona as DLLs da NVIDIA do venv ao PATH do Windows (evita erro cublas64_12.dll)
$venvLib = Join-Path $PWD "venv\Lib\site-packages"
$cublasPath = Join-Path $venvLib "nvidia\cublas\bin"
$cudnnPath = Join-Path $venvLib "nvidia\cudnn\bin"

if (Test-Path $cublasPath) {
    $env:PATH = "$cublasPath;$env:PATH"
    Write-Host "   cublas PATH adicionado: $cublasPath" -ForegroundColor Green
} else {
    Write-Host "   ⚠️  cublas não encontrado em: $cublasPath" -ForegroundColor Yellow
}

if (Test-Path $cudnnPath) {
    $env:PATH = "$cudnnPath;$env:PATH"
    Write-Host "   cudnn PATH adicionado: $cudnnPath" -ForegroundColor Green
} else {
    Write-Host "   ⚠️  cudnn não encontrado em: $cudnnPath" -ForegroundColor Yellow
}

Write-Host "   VIDEO_ENCODER = $env:VIDEO_ENCODER (GPU NVENC)" -ForegroundColor Green
Write-Host "   WHISPER_DEVICE = $env:WHISPER_DEVICE (GPU CUDA)" -ForegroundColor Green
Write-Host "" -ForegroundColor Cyan
Write-Host "Renderização e transcrição na GTX 1660 Ti." -ForegroundColor Yellow
Write-Host "" -ForegroundColor Cyan

python run.py

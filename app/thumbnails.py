"""
Geração de thumbnail automático para clipes renderizados.

Extrai um frame representativo do meio do clipe e salva como JPG,
útil pra usar como capa no YouTube Shorts, TikTok, etc.
"""
import subprocess
from pathlib import Path

from app import config


def generate_clip_thumbnail(video_path: str, output_path: str | None = None,
                            width: int = 720, height: int = 1280,
                            time_offset: float | None = None) -> str:
    """
    Gera uma thumbnail (frame único) de um vídeo.

    video_path: caminho do vídeo (mp4)
    output_path: onde salvar a thumbnail. Se None, gera ao lado do vídeo
      com sufixo _thumb.jpg
    width/height: resolução da thumbnail (vertical 9:16 por padrão)
    time_offset: em que segundo capturar o frame. Se None, pega o meio do vídeo.
    """
    src = Path(video_path)
    if not src.exists():
        raise FileNotFoundError(f"Vídeo não encontrado: {video_path}")

    if output_path is None:
        output_path = str(src.parent / f"{src.stem}_thumb.jpg")

    # Se não informou offset, pega a duração e captura no meio
    if time_offset is None:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration", "-of", "default=noprint_wrappers=1:nokey=1",
             str(src)],
            capture_output=True, text=True, timeout=30
        )
        try:
            duration = float(probe.stdout.strip())
        except (ValueError, TypeError):
            duration = 0.0
        time_offset = max(duration / 2, 0.0)

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-ss", str(time_offset),
        "-i", str(src),
        "-frames:v", "1",
        "-q:v", "2",
        "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}",
        "-y", output_path,
    ]
    subprocess.run(cmd, capture_output=True, timeout=60)

    if not Path(output_path).exists() or Path(output_path).stat().st_size < 1024:
        raise RuntimeError(f"Falha ao gerar thumbnail: {output_path}")

    return output_path


def generate_thumbnail_for_clip(clip: dict, job_id: str) -> str | None:
    """
    Gera thumbnail para um clipe já renderizado.

    clip: dicionário do clipe (precisa de 'path')
    job_id: id do job (pra organizar em pasta)
    """
    clip_path = Path(clip.get("path", ""))
    if not clip_path or not clip_path.exists():
        return None

    thumb_dir = config.OUTPUT_DIR / job_id / "thumbs"
    thumb_dir.mkdir(parents=True, exist_ok=True)

    output_path = str(thumb_dir / f"{clip_path.stem}_thumb.jpg")
    try:
        generate_clip_thumbnail(str(clip_path), output_path)
        return output_path
    except Exception as e:
        print(f"⚠️ Falha ao gerar thumbnail do clipe {clip.get('title', '?')}: {e}")
        return None

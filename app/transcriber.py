# app/transcriber.py (versão com faster-whisper, salvamento incremental e transcrição por range)
import subprocess
import uuid
import json
from pathlib import Path
from faster_whisper import WhisperModel
from app import config

# Duração de cada pedaço de áudio processado por vez (segundos). O Whisper/\n# faster-whisper calcula o espectrograma do áudio INTEIRO de uma vez só antes\n# de começar a transcrever -- num vídeo de 50 minutos isso pede um array de\n# ~460MB contíguos, e se a máquina estiver com pouca RAM livre (navegador\n# aberto, etc.) a alocação falha. Cortando o áudio em pedaços de ~10 minutos\n# ANTES de mandar pro Whisper, cada chamada só precisa de uma fração disso.\nCHUNK_SECONDS = 600  # 10 minutos


def _get_audio_duration(video_path: str) -> float:
    """Pega a duração total do vídeo via ffprobe (rápido, só lê metadados)."""
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        video_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    try:
        return float(result.stdout.strip())
    except (ValueError, TypeError):
        return 0.0


def _run_ffmpeg_extract(cmd: list[str], timeout: int, expected_duration: float | None = None,
                         duration_tolerance: float = 0.5) -> tuple[bool, str]:
    """
    Roda o comando ffmpeg e retorna (output_ok, stderr_tail).
    """
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    output_path = cmd[-1]
    output_ok = Path(output_path).exists() and Path(output_path).stat().st_size > 1024
    err_tail = result.stderr.strip() if result.stderr else "(sem saída de erro do ffmpeg)"

    if output_ok and expected_duration is not None:
        actual_duration = _get_audio_duration(output_path)
        drift = expected_duration - actual_duration
        if drift > duration_tolerance:
            output_ok = False
            err_tail = (
                f"Áudio extraído ficou {drift:.2f}s mais curto que o esperado "
                f"({actual_duration:.2f}s de {expected_duration:.2f}s) -- provável perda de "
                f"pacotes corrompidos sem compensação de sincronismo. stderr: {err_tail}"
            )

    return output_ok, err_tail


def _extract_audio_chunk(video_path: str, start: float, duration: float, output_path: str):
    """
    Extrai só o áudio de um trecho do vídeo, como WAV mono 16kHz.
    Tenta em duas passadas: rápida (seek antes do -i) e robusta (seek depois do -i).
    """
    fast_cmd = [
        "ffmpeg",
        "-hide_banner",
        "-fflags", "+discardcorrupt+genpts",
        "-err_detect", "ignore_err",
        "-ss", str(start),
        "-i", video_path,
        "-t", str(duration),
        "-vn",
        "-af", "aresample=async=1:min_hard_comp=0.100000:first_pts=0",
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        "-y",
        output_path,
    ]
    output_ok, err_tail = _run_ffmpeg_extract(fast_cmd, timeout=120, expected_duration=duration)
    if output_ok:
        return

    print(f"⚠️ Extração rápida falhou no trecho {start:.0f}s-{start+duration:.0f}s. Tentando robusta...")

    robust_cmd = [
        "ffmpeg",
        "-hide_banner",
        "-fflags", "+discardcorrupt+genpts",
        "-err_detect", "ignore_err",
        "-max_error_rate", "1.0",
        "-i", video_path,
        "-ss", str(start),
        "-t", str(duration),
        "-vn",
        "-af", "aresample=async=1:min_hard_comp=0.100000:first_pts=0",
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        "-y",
        output_path,
    ]
    robust_timeout = max(180, int(start / 10) + 120)
    output_ok, err_tail = _run_ffmpeg_extract(robust_cmd, timeout=robust_timeout, expected_duration=duration)

    if not output_ok:
        raise RuntimeError(
            f"Falha ao extrair trecho de áudio ({start:.0f}s-{start+duration:.0f}s) mesmo após "
            f"tentativa robusta.\\ncomando: {' '.join(robust_cmd)}\\nstderr: {err_tail}"
        )


def _save_partial_transcript(job_temp_dir: Path, chunk_index: int, segments: list[dict], language: str | None):
    """Salva a transcrição parcial de um chunk no disco, pra não perder se der erro depois."""
    partial_path = job_temp_dir / f"transcript_chunk_{chunk_index:03d}.json"
    data = {
        "language": language or "pt",
        "chunk_index": chunk_index,
        "segments": segments,
        "partial": True,
    }
    partial_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return partial_path


def transcribe_range(video_path: str, start: float, duration: float, progress_cb=None,
                     job_temp_dir: Path | None = None, chunk_index: int | None = None) -> dict:
    """
    Transcreve um range específico do vídeo (start a start+duration) e devolve
    os segmentos com timestamps ABSOLUTOS (somado o offset `start`).

    Se job_temp_dir e chunk_index forem informados, salva parcial no disco.
    """
    def report(msg):
        print(msg)
        if progress_cb:
            progress_cb(msg)

    report(f"📝 Carregando modelo Whisper ({config.WHISPER_MODEL_SIZE})...")
    model = WhisperModel(
        config.WHISPER_MODEL_SIZE,
        device=config.WHISPER_DEVICE,
        compute_type=config.WHISPER_COMPUTE_TYPE
    )

    report(f"🎤 Transcrevendo trecho {start:.0f}s - {start + duration:.0f}s")

    chunk_wav_path = config.TEMP_DIR / f"chunk_{uuid.uuid4().hex[:8]}.wav"
    try:
        _extract_audio_chunk(video_path, start, duration, str(chunk_wav_path))

        segments, info = model.transcribe(
            str(chunk_wav_path),
            word_timestamps=True,
            language=None,
            beam_size=5
        )

        detected_language = info.language
        result_segments = []
        for seg in segments:
            segment = {
                "start": seg.start + start,
                "end": seg.end + start,
                "text": seg.text.strip(),
                "words": [
                    {
                        "word": word.word.strip(),
                        "start": word.start + start,
                        "end": word.end + start,
                    }
                    for word in seg.words
                ],
            }
            result_segments.append(segment)

        report(f"✅ Trecho concluído! {len(result_segments)} segmentos detectados.")

        if job_temp_dir is not None and chunk_index is not None:
            _save_partial_transcript(job_temp_dir, chunk_index, result_segments, detected_language)

        return {
            "language": detected_language,
            "segments": result_segments,
            "chunk_start": start,
            "chunk_end": start + duration,
        }
    finally:
        chunk_wav_path.unlink(missing_ok=True)


def transcribe_whole(video_path, progress_cb=None, job_temp_dir: Path | None = None) -> dict:
    """
    Transcreve o vídeo inteiro em chunks de CHUNK_SECONDS, salvando parcial
    a cada chunk. Mantido para compatibilidade, mas o novo pipeline usa
    transcribe_range por bloco.
    """
    def report(msg):
        print(msg)
        if progress_cb:
            progress_cb(msg)

    report(f"📝 Carregando modelo Whisper ({config.WHISPER_MODEL_SIZE})...")
    model = WhisperModel(
        config.WHISPER_MODEL_SIZE,
        device=config.WHISPER_DEVICE,
        compute_type=config.WHISPER_COMPUTE_TYPE
    )

    report(f"🎤 Transcrevendo vídeo: {video_path}")
    total_duration = _get_audio_duration(video_path)
    if total_duration <= 0:
        report("⚠️ Não foi possível determinar a duração -- transcrevendo sem dividir.")
        return _transcribe_whole(model, video_path, report)

    num_chunks = max(1, -(-int(total_duration) // CHUNK_SECONDS))
    report(f"⏳ Processando em {num_chunks} pedaço(s) de ~{CHUNK_SECONDS//60}min")

    result_segments = []
    detected_language = None
    last_reported_pct = -1

    chunk_start = 0.0
    chunk_index = 0
    while chunk_start < total_duration:
        chunk_index += 1
        chunk_duration = min(CHUNK_SECONDS, total_duration - chunk_start)
        result = transcribe_range(
            video_path, chunk_start, chunk_duration,
            progress_cb=lambda msg: progress_cb(msg) if progress_cb else None,
            job_temp_dir=job_temp_dir,
            chunk_index=chunk_index,
        )
        if detected_language is None:
            detected_language = result["language"]
        result_segments.extend(result["segments"])

        pct = int(min(chunk_start / total_duration, 1.0) * 100)
        if pct != last_reported_pct:
            last_reported_pct = pct
            report(f"⏳ {pct}% - Transcrevendo... ({chunk_start:.0f}s / {total_duration:.0f}s)")

        chunk_start += CHUNK_SECONDS

    report(f"✅ Transcrição concluída! {len(result_segments)} segmentos detectados.")
    return {
        "language": detected_language or "pt",
        "segments": result_segments
    }


def transcribe(video_path, progress_cb=None):
    """
    Transcreve o vídeo inteiro em chunks de CHUNK_SECONDS.
    Mantido para compatibilidade com app/__init__.py.
    Usa transcribe_whole internamente.
    """
    return transcribe_whole(video_path, progress_cb=progress_cb)


def _transcribe_whole(model, video_path, report):
    """Modo antigo (sem dividir) -- fallback se ffprobe falhar."""
    segments, info = model.transcribe(
        video_path,
        word_timestamps=True,
        language=None,
        beam_size=5
    )
    total_duration = info.duration or 0
    result_segments = []
    last_reported_pct = -1
    for seg in segments:
        segment = {
            "start": seg.start,
            "end": seg.end,
            "text": seg.text.strip(),
            "words": [
                {
                    "word": word.word.strip(),
                    "start": word.start,
                    "end": word.end
                }
                for word in seg.words
            ],
        }
        result_segments.append(segment)
        if total_duration > 0:
            pct = int(min(seg.end / total_duration, 1.0) * 100)
            if pct != last_reported_pct:
                last_reported_pct = pct
                report(f"⏳ {pct}% - Transcrevendo... ({seg.end:.0f}s / {total_duration:.0f}s)")
    report(f"✅ Transcrição concluída! {len(result_segments)} segmentos detectados.")
    return {
        "language": info.language,
        "segments": result_segments
    }

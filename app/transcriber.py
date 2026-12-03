# app/transcriber.py (versão com faster-whisper)
import subprocess
import uuid
from pathlib import Path
from faster_whisper import WhisperModel
from app import config

# Duração de cada pedaço de áudio processado por vez (segundos). O Whisper/
# faster-whisper calcula o espectrograma do áudio INTEIRO de uma vez só antes
# de começar a transcrever -- num vídeo de 50 minutos isso pede um array de
# ~460MB contíguos, e se a máquina estiver com pouca RAM livre (navegador
# aberto, etc.) a alocação falha. Cortando o áudio em pedaços de ~10 minutos
# ANTES de mandar pro Whisper, cada chamada só precisa de uma fração disso.
CHUNK_SECONDS = 600  # 10 minutos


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

    Se expected_duration for informado, também confere se a duração REAL do
    áudio gerado bate com o esperado (dentro de duration_tolerance segundos).
    Isso pega um problema sutil: pacotes AAC corrompidos descartados
    (-fflags +discardcorrupt) fazem o ffmpeg gerar um arquivo válido só que
    mais CURTO que o trecho pedido -- passa despercebido só olhando o
    tamanho do arquivo, mas desalinha a legenda em relação ao vídeo daquele
    ponto em diante (tudo depois do pacote descartado fica com timestamp
    adiantado, mostrando texto de um trecho errado).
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
    Extrai só o áudio de um trecho do vídeo, como WAV mono 16kHz (formato que
    o Whisper já espera internamente) -- bem mais leve e rápido de gerar do
    que reprocessar o vídeo inteiro, e evita carregar tudo de uma vez.

    Tenta em duas passadas: a primeira é rápida (seek antes do -i) e cobre a
    maioria dos vídeos, mesmo com alguns pacotes AAC corrompidos. Se o trecho
    tiver corrupção severa e essa passada não gerar áudio válido nenhum, tenta
    de novo com seek preciso (depois do -i, decodifica desde o início) e
    tolerância total a erro de pacote -- mais lento, mas recupera bem mais
    áudio em trechos muito danificados (comum em vídeos baixados do YouTube).
    """
    fast_cmd = [
        "ffmpeg",
        "-hide_banner",  # sem isso, o banner de build (versão + ~80 flags
                         # --enable-x) sozinho já passa de 1500 caracteres e
                         # engole a mensagem de erro real, não importa de
                         # quanto stderr a gente pegue
        "-fflags", "+discardcorrupt+genpts",  # ignora pacotes corrompidos em vez
                                               # de abortar (comum em áudio AAC de
                                               # vídeos baixados do YouTube)
        "-err_detect", "ignore_err",
        "-ss", str(start),
        "-i", video_path,
        "-t", str(duration),
        "-vn",  # descarta vídeo, só o áudio interessa
        "-af", "aresample=async=1:min_hard_comp=0.100000:first_pts=0",  # recompõe o
                # sincronismo com silêncio no lugar de pacotes corrompidos descartados
                # -- sem isso, o áudio fica mais curto que o trecho pedido e a legenda
                # desalinha do vídeo a partir do ponto onde algo foi descartado
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        "-y",
        output_path,
    ]
    output_ok, err_tail = _run_ffmpeg_extract(fast_cmd, timeout=120, expected_duration=duration)
    if output_ok:
        return

    print(f"⚠️ Extração rápida falhou no trecho {start:.0f}s-{start+duration:.0f}s "
          f"(provável corrupção severa de AAC). Tentando de novo com seek preciso "
          f"e tolerância total a erro...")

    # Passada 2: seek DEPOIS do -i (decodifica desde o início do vídeo até o
    # ponto de partida, mais lento porém muito mais robusto contra corrupção),
    # -max_error_rate 1.0 (aceita 100% de pacotes com erro sem abortar) e
    # aresample com correção de sincronismo pra compensar os pacotes perdidos.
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
    # timeout maior porque decodifica desde o início do vídeo até `start`
    robust_timeout = max(180, int(start / 10) + 120)
    output_ok, err_tail = _run_ffmpeg_extract(robust_cmd, timeout=robust_timeout, expected_duration=duration)

    if not output_ok:
        raise RuntimeError(
            f"Falha ao extrair trecho de áudio ({start:.0f}s-{start+duration:.0f}s) mesmo "
            f"após tentativa com seek preciso e tolerância total a erro. O trecho de áudio "
            f"original provavelmente está corrompido demais para recuperar.\n"
            f"comando: {' '.join(robust_cmd)}\n--- stderr (final) ---\n{err_tail}"
        )

    print(f"✅ Extração robusta recuperou áudio válido ({Path(output_path).stat().st_size} bytes) "
          f"para o trecho {start:.0f}s-{start+duration:.0f}s.")


def transcribe(video_path, progress_cb=None):
    """
    Transcreve vídeo usando Faster-Whisper, processando o áudio em pedaços de
    CHUNK_SECONDS por vez pra manter o uso de memória baixo (importante em
    vídeos longos ou máquinas com pouca RAM livre).
    progress_cb(str) opcional: chamado com mensagens de status,
    incluindo progresso real (% do áudio já transcrito).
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
        # Não conseguiu descobrir a duração via ffprobe -- cai pro modo antigo
        # (arquivo inteiro de uma vez), melhor do que travar sem transcrever nada.
        report("⚠️ Não foi possível determinar a duração do vídeo -- transcrevendo sem dividir em pedaços.")
        return _transcribe_whole(model, video_path, report)

    num_chunks = max(1, -(-int(total_duration) // CHUNK_SECONDS))  # ceil division
    report(f"⏳ Isso pode levar alguns minutos... (processando em {num_chunks} pedaço(s) de ~{CHUNK_SECONDS//60}min pra economizar memória)")

    chunk_dir = config.TEMP_DIR / "whisper_chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)

    result_segments = []
    detected_language = None
    last_reported_pct = -1

    chunk_start = 0.0
    chunk_index = 0
    while chunk_start < total_duration:
        chunk_index += 1
        chunk_duration = min(CHUNK_SECONDS, total_duration - chunk_start)
        chunk_wav_path = chunk_dir / f"chunk_{uuid.uuid4().hex[:8]}.wav"

        try:
            _extract_audio_chunk(video_path, chunk_start, chunk_duration, str(chunk_wav_path))

            segments, info = model.transcribe(
                str(chunk_wav_path),
                word_timestamps=True,
                language=detected_language,  # depois do 1º pedaço, trava o idioma detectado (evita trocar de idioma no meio por ruído)
                beam_size=5
            )

            if detected_language is None:
                detected_language = info.language

            for seg in segments:
                segment = {
                    "start": seg.start + chunk_start,
                    "end": seg.end + chunk_start,
                    "text": seg.text.strip(),
                    "words": []
                }
                for word in seg.words:
                    segment["words"].append({
                        "word": word.word.strip(),
                        "start": word.start + chunk_start,
                        "end": word.end + chunk_start,
                    })
                result_segments.append(segment)

                pct = int(min((seg.end + chunk_start) / total_duration, 1.0) * 100)
                if pct != last_reported_pct:
                    last_reported_pct = pct
                    report(f"⏳ {pct}% - Transcrevendo áudio... ({seg.end + chunk_start:.0f}s / {total_duration:.0f}s)")

        finally:
            # Remove o WAV temporário assim que termina esse pedaço, não precisa
            # acumular todos os pedaços em disco até o fim.
            chunk_wav_path.unlink(missing_ok=True)

        chunk_start += CHUNK_SECONDS

    report(f"✅ Transcrição concluída! {len(result_segments)} segmentos detectados.")

    return {
        "language": detected_language or "pt",
        "segments": result_segments
    }


def _transcribe_whole(model, video_path, report):
    """Modo antigo (sem dividir em pedaços) -- usado só como fallback se o ffprobe falhar."""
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
            "words": []
        }
        for word in seg.words:
            segment["words"].append({
                "word": word.word.strip(),
                "start": word.start,
                "end": word.end
            })
        result_segments.append(segment)

        if total_duration > 0:
            pct = int(min(seg.end / total_duration, 1.0) * 100)
            if pct != last_reported_pct:
                last_reported_pct = pct
                report(f"⏳ {pct}% - Transcrevendo áudio... ({seg.end:.0f}s / {total_duration:.0f}s)")

    report(f"✅ Transcrição concluída! {len(result_segments)} segmentos detectados.")

    return {
        "language": info.language,
        "segments": result_segments
    }

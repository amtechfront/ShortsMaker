import os
"""
Orquestra o pipeline completo com fluxo INTERLEAVADO por blocos de 10 min:

  bloco 1: transcreve -> seleciona clipes (IA) -> renderiza -> salva report parcial
  bloco 2: transcreve -> seleciona clipes (IA) -> renderiza -> salva report parcial
  ...

Vantagem: se der erro no bloco 5, os clipes dos blocos 1-4 já estão prontos
e salvos em disco. Não se perde mais 1 hora de transcrição por falha na IA.
"""
import json
import math
import re
import time
import traceback
import unicodedata
from pathlib import Path

from app import config
from app.transcriber import transcribe_range, CHUNK_SECONDS
from app.clip_selector import select_clips, call_llm_with_retry
from app.subtitles import save_ass_file, words_for_range
from app.renderer import cut_and_reformat
from app.thumbnails import generate_thumbnail_for_clip


def _get_audio_duration(video_path: str) -> float:
    import subprocess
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


def _fallback_clips(segments: list[dict], video_end: float, max_clips: int,
                    chunk_start: float = 0.0) -> list[dict]:
    """
    Cria clipes por tempo quando a IA falha, dentro do bloco atual
    (chunk_start até video_end, tempos absolutos do vídeo original).
    Cada clipe termina numa pausa natural da fala, entre MIN e MAX segundos.
    """
    min_s = config.MIN_CLIP_SECONDS
    max_s = config.MAX_CLIP_SECONDS
    ends = sorted(seg["end"] for seg in segments)

    clips = []
    start = chunk_start
    idx = 1
    while start < video_end and len(clips) < max_clips:
        remaining = video_end - start
        if clips and remaining < min_s:
            break
        # primeiro fim de frase que deixa o clipe com pelo menos min_s e no máximo max_s
        corte = next((e for e in ends if start + min_s <= e <= start + max_s), None)
        if corte is None:
            corte = min(start + min_s, video_end)
        corte = min(corte, video_end)
        if corte - start < min_s:
            break  # sobrou menos que o mínimo: não gera clipe curto
        clips.append({
            "start": round(start, 2),
            "end": round(corte, 2),
            "title": f"Clipe {idx}",
            "hook": "Trecho automático (IA indisponível)",
            "reason": "Seleção automática por tempo -- IA falhou ou sem resposta.",
            "category": "",
        })
        idx += 1
        start = corte

    return clips

def process_video(
    video_path: str,
    job_id: str | None = None,
    progress_cb=None,
    num_clips: int | None = None,
    tone_filter: str | None = None,
    force_retranscribe: bool = True,
    append_mode: bool = False,
    num_chunks: int | None = None,
    process_steps: list[str] | None = None,
) -> dict:
    """
    Roda o pipeline inteiro num vídeo local, em BLOCOS.

    Se num_chunks for informado, divide o vídeo nesse número exato de blocos
    (tamanho total / num_chunks). Senão, usa CHUNK_SECONDS (padrão 600s).

    process_steps: lista de etapas a executar. Valores válidos:
      - 'transcrever': roda Whisper no áudio do bloco
      - 'selecionar_clipes': chama a IA para escolher trechos
      - 'renderizar': corta, legendas e thumbnails
    Se omitido ou vazio, executa todas as três.

    Para cada bloco:
      1. Transcreve o áudio do bloco (faster-whisper) -- se 'transcrever' estiver nas etapas
      2. Salva transcrição parcial no disco
      3. Seleciona clipes do bloco com a IA (GLM/Nemotron/Google) -- se 'selecionar_clipes' estiver nas etapas
      4. Se a IA falhar, gera clipes por tempo fixo (fallback)
      5. Renderiza os clipes do bloco (corte + legenda + thumbnail) -- se 'renderizar' estiver nas etapas
      6. Salva report parcial no disco

    Se der erro no bloco N, os blocos 1..N-1 já estão renderizados e salvos.
    """
    def report(msg):
        print(f"[pipeline] {msg}")
        if progress_cb:
            progress_cb(msg)

    try:
        job_id = job_id or str(int(time.time()))
        job_output_dir = config.OUTPUT_DIR / job_id
        job_temp_dir = config.TEMP_DIR / job_id
        job_output_dir.mkdir(parents=True, exist_ok=True)
        job_temp_dir.mkdir(parents=True, exist_ok=True)

        # Etapas a executar (padrão: todas)
        steps = set(process_steps or ['transcrever', 'selecionar_clipes', 'renderizar'])

        report("🎬 Iniciando processamento do vídeo...")
        report(f"📹 Vídeo: {video_path}")
        report(f"🔧 Etapas ativas: {', '.join(sorted(steps))}")

        total_duration = _get_audio_duration(video_path)
        if total_duration <= 0:
            report("⚠️ Não foi possível determinar a duração -- processando como bloco único.")
            total_duration = CHUNK_SECONDS * 10  # assume 100 min no máximo

        effective_chunk_size = CHUNK_SECONDS
        if num_chunks and num_chunks > 0:
            effective_chunk_size = total_duration / num_chunks
            num_chunks_calc = num_chunks
        else:
            num_chunks_calc = math.ceil(total_duration / CHUNK_SECONDS)

        num_chunks = num_chunks_calc
        report(f"📦 Vídeo dividido em {num_chunks} bloco(s) de ~{effective_chunk_size/60:.1f}min cada")

        max_clips_total = num_clips or config.MAX_CLIPS_PER_VIDEO
        clips_por_bloco = max(1, max_clips_total // num_chunks) if num_chunks > 0 else max_clips_total

        existing_results = []
        index_offset = 0
        if append_mode:
            existing_report_path = job_output_dir / "report.json"
            if existing_report_path.exists():
                try:
                    existing_report = json.loads(existing_report_path.read_text(encoding="utf-8"))
                    existing_results = existing_report.get("clips", [])
                    index_offset = len(existing_results)
                except Exception as e:
                    report(f"⚠️ Não consegui ler report.json existente ({e}) -- começando do zero.")

        results = list(existing_results)

        # ==========================================
        # LOOP PRINCIPAL POR BLOCOS
        # ==========================================
        for chunk_idx in range(num_chunks):
            chunk_start = chunk_idx * effective_chunk_size
            chunk_end = min(chunk_start + effective_chunk_size, total_duration)
            chunk_dur = chunk_end - chunk_start

            if not os.path.exists(video_path):
                raise RuntimeError(
                    f"O vídeo original sumiu do disco no meio do processamento ({video_path}). "
                    "Provavelmente a pasta do job foi apagada (botão de excluir) enquanto rodava."
                )

            report("=" * 50)
            report(f"📦 BLOCO {chunk_idx + 1}/{num_chunks} ({chunk_start:.0f}s - {chunk_end:.0f}s)")

            # --- PASSO 1: Transcrever este bloco ---
            if 'transcrever' not in steps:
                report("⏭️ Pulando transcrição (etapa desmarcada)")
                segments = []
                transcript = {"segments": [], "language": "pt"}
            else:
                report("🎤 Transcrevendo áudio do bloco...")
                try:
                    chunk_result = transcribe_range(
                        video_path,
                        start=chunk_start,
                        duration=chunk_dur,
                        progress_cb=lambda msg: report(f"   {msg}"),
                        job_temp_dir=job_temp_dir,
                        chunk_index=chunk_idx,
                    )
                    transcript = chunk_result
                    segments = transcript.get("segments", [])
                except Exception as e:
                    report(f"❌ Erro ao transcrever bloco {chunk_idx + 1}: {str(e)}")
                    report(traceback.format_exc())
                    # Pula este bloco e continua com o próximo
                    continue

            # Salva transcript parcial acumulado (pra retomada futura)
            partial_path = job_temp_dir / "transcript_accumulated.json"
            try:
                # Carrega acumulado anterior se existir
                accumulated = []
                if partial_path.exists():
                    try:
                        accumulated = json.loads(partial_path.read_text(encoding="utf-8")).get("segments", [])
                    except Exception:
                        accumulated = []
                accumulated.extend(segments)
                partial_path.write_text(
                    json.dumps({"language": transcript.get("language", "pt"), "segments": accumulated},
                               ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except Exception as e:
                report(f"⚠️ Não consegui salvar transcript acumulado: {e}")

            report(f"✅ Bloco {chunk_idx + 1} transcrito ({len(segments)} segmentos)")

            # --- PASSO 2: Selecionar clipes deste bloco com a IA ---
            if 'selecionar_clipes' not in steps:
                report("⏭️ Pulando seleção de clipes com IA (etapa desmarcada)")
                clips = _fallback_clips(segments, chunk_end, clips_por_bloco, chunk_start)
                report(f"✅ {len(clips)} clipe(s) criados automaticamente (sem IA).")
            else:
                report("🧠 Pedindo pra IA selecionar os melhores trechos deste bloco...")
                clips = []
                try:
                    def clip_selector_progress(fraction, msg):
                        report(f"   {msg}")

                    clips = select_clips(
                        transcript,
                        progress_cb=clip_selector_progress,
                        max_clips_override=clips_por_bloco,
                        tone_filter=tone_filter,
                    )
                    report(f"✅ {len(clips)} clipes selecionados pela IA neste bloco.")
                except Exception as e:
                    report(f"⚠️ IA falhou na seleção deste bloco: {str(e)}")
                    clips = _fallback_clips(segments, chunk_end, clips_por_bloco, chunk_start)
                    report(f"✅ {len(clips)} clipe(s) criados automaticamente (fallback sem IA).")

            if not clips:
                report(f"⚠️ Nenhum clipe gerado para o bloco {chunk_idx + 1}, pulando.")
                continue

            # --- PASSO 3: Renderizar clipes deste bloco ---
            total_clips_bloco = len(clips)
            if 'renderizar' not in steps:
                report("⏭️ Pulando renderização (etapa desmarcada)")
                # Ainda assim salva os clipes no report sem renderizar arquivo
                for i, clip in enumerate(clips, start=1):
                    start, end = clip["start"], clip["end"]
                    title = clip.get("title", f"clip_{index_offset + i}")
                    file_number = index_offset + i
                    results.append({
                        "index": file_number - 1,
                        "file": None,
                        "path": None,
                        "start": start,
                        "end": end,
                        "duration": round(end - start, 1),
                        "title": title,
                        "hook": clip.get("hook", ""),
                        "reason": clip.get("reason", ""),
                        "words": [],
                    })
                report(f"✅ {len(clips)} clipe(s) listado(s) no report sem renderizar arquivo.")
            else:
                for i, clip in enumerate(clips, start=1):
                    try:
                        start, end = clip["start"], clip["end"]
                        title = clip.get("title", f"clip_{index_offset + i}")
                        file_number = index_offset + i

                        percent = 55 + (i / total_clips_bloco) * 40
                        report(f"🎬 Renderizando clipe {i}/{total_clips_bloco}: '{title}' ({start:.1f}s - {end:.1f}s)")
                        report(f"⏳ {int(percent)}% - Renderizando...")

                        # Gera legendas
                        ass_path = None
                        words = []
                        if config.BURN_SUBTITLES:
                            words = words_for_range(transcript, start, end)
                            ass_path = str(job_temp_dir / f"clip_{file_number}.ass")
                            save_ass_file(words, start, ass_path)

                        # Remove acentos do nome do arquivo
                        normalized_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
                        safe_title = "".join(c for c in normalized_title if c.isalnum() or c in " -_").strip().replace(" ", "_")[:50]
                        output_filename = f"{file_number:02d}_{safe_title or 'clip'}.mp4"
                        output_path = str(job_output_dir / output_filename)

                        # Renderiza o clipe
                        cut_and_reformat(
                            source_video=video_path,
                            start=start,
                            end=end,
                            output_path=output_path,
                            ass_subtitle_path=ass_path,
                        )

                        # Gera thumbnail automático
                        try:
                            generate_thumbnail_for_clip(
                                {"path": output_path, "title": title},
                                job_id,
                            )
                        except Exception as e:
                            report(f"⚠️ Falha ao gerar thumbnail do clipe {i}: {e}")

                        results.append({
                            "index": file_number - 1,
                            "file": output_filename,
                            "path": output_path,
                            "start": start,
                            "end": end,
                            "duration": round(end - start, 1),
                            "title": title,
                            "hook": clip.get("hook", ""),
                            "reason": clip.get("reason", ""),
                            "words": words,
                        })

                        report(f"✅ Clipe {i}/{total_clips_bloco} renderizado com sucesso!")

                    except Exception as e:
                        report(f"❌ Erro ao renderizar clipe {i}: {str(e)}")
                        report(traceback.format_exc())
                        continue

            index_offset += total_clips_bloco

            # --- Salva report parcial após cada bloco ---
            report_data = {
                "job_id": job_id,
                "source_video": video_path,
                "clips": results,
                "chunks_done": chunk_idx + 1,
                "total_chunks": num_chunks,
                "partial": chunk_idx + 1 < num_chunks,
            }
            (job_output_dir / "report.json").write_text(
                json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            report(f"💾 Report parcial salvo ({len(results)} clipes até agora)")

        # ==========================================
        # FINALIZAÇÃO
        # ==========================================
        report("⏳ 95% - Finalizando...")
        report("✅ Pipeline concluído com sucesso!")
        report("⏳ 100% - Processamento finalizado!")

        report_data = {
            "job_id": job_id,
            "source_video": video_path,
            "clips": results,
            "chunks_done": num_chunks,
            "total_chunks": num_chunks,
            "partial": False,
        }
        (job_output_dir / "report.json").write_text(
            json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        return report_data

    except Exception as e:
        report(f"❌ ERRO FATAL no pipeline: {str(e)}")
        report(traceback.format_exc())
        raise

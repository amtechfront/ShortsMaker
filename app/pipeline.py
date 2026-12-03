"""
Orquestra o pipeline completo:
vídeo bruto -> transcrição -> seleção de clipes (IA) -> corte -> legenda -> render final
"""
import json
import re
import time
import traceback
import unicodedata
from pathlib import Path

from app import config
from app.transcriber import transcribe
from app.clip_selector import select_clips
from app.subtitles import save_ass_file, words_for_range
from app.renderer import cut_and_reformat
from app.thumbnails import generate_thumbnail_for_clip


def process_video(
    video_path: str,
    job_id: str | None = None,
    progress_cb=None,
    num_clips: int | None = None,
    tone_filter: str | None = None,
    force_retranscribe: bool = True,
    append_mode: bool = False,
) -> dict:
    """
    Roda o pipeline inteiro num vídeo local e devolve um relatório com os
    clipes gerados. progress_cb(str) opcional pra reportar status (usado pelo Flask/SSE).

    force_retranscribe: se False e já existir um transcript.json salvo desse
      job (em TEMP_DIR/job_id/transcript.json), reaproveita ele e pula o passo
      do Whisper inteiro -- usado no reprocessamento e em "gerar mais clipes",
      pra não pagar de novo o custo (lento) de transcrever o vídeo do zero.
      Se não achar um transcript salvo, cai pro caminho normal e transcreve.
    append_mode: se True, os clipes novos são ADICIONADOS aos clipes já
      existentes no report.json desse job (em vez de substituí-los). Os
      índices e nomes de arquivo dos clipes novos continuam a partir dos que
      já existem, pra não sobrescrever nenhum clipe renderizado anteriormente.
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

        report("🎬 Iniciando processamento do vídeo...")
        report(f"📹 Vídeo: {video_path}")

        # ==========================================
        # PASSO 1: TRANSCRIÇÃO (ou reaproveitamento de transcript salvo)
        # ==========================================
        transcript_path = job_temp_dir / "transcript.json"
        transcript = None

        if not force_retranscribe and transcript_path.exists():
            try:
                transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
                report(f"♻️ Reaproveitando transcrição salva ({len(transcript['segments'])} segmentos, sem rodar o Whisper de novo)...")
                report("⏳ 30% - Transcrição reaproveitada")
            except Exception as e:
                report(f"⚠️ Não consegui ler transcript.json salvo ({e}) -- transcrevendo do zero.")
                transcript = None

        if transcript is None:
            report("🎤 Transcrevendo áudio com Whisper (isso pode demorar alguns minutos)...")
            report("⏳ 0% - Carregando modelo Whisper...")

            try:
                def transcribe_progress(msg):
                    # Reescala o progresso interno do Whisper (0-100%) pra faixa
                    # 0-30% do pipeline geral, mantendo a mensagem original no log.
                    match = re.search(r"(\d+)%", msg)
                    if match:
                        inner_pct = int(match.group(1))
                        scaled = int(inner_pct * 0.30)
                        msg = re.sub(r"\d+%", f"{scaled}%", msg, count=1)
                    report(msg)

                transcript = transcribe(video_path, progress_cb=transcribe_progress)
            except Exception as e:
                report(f"❌ Erro na transcrição: {str(e)}")
                report(traceback.format_exc())
                raise

            transcript_path.write_text(json.dumps(transcript, ensure_ascii=False, indent=2), encoding="utf-8")
            report(f"✅ Transcrição concluída ({len(transcript['segments'])} segmentos). Idioma: {transcript['language']}")
            report("⏳ 30% - Transcrição concluída")

        # ==========================================
        # PASSO 2: SELEÇÃO DE CLIPES (IA com fallback automático)
        # ==========================================
        report("🧠 Pedindo pra IA selecionar os melhores trechos...")
        report("⏳ 50% - Selecionando clipes com IA...")

        clips = []
        try:
            def clip_selector_progress(fraction, msg):
                pct = 30 + int(fraction * 25)  # faixa 30-55% do pipeline geral
                report(f"⏳ {pct}% - {msg}")

            clips = select_clips(transcript, progress_cb=clip_selector_progress, max_clips_override=num_clips, tone_filter=tone_filter)
            report(f"✅ {len(clips)} clipes selecionados pela IA.")
            report("⏳ 55% - Clipes selecionados")
        except Exception as e:
            report(f"⚠️ IA falhou na seleção de clipes: {str(e)}")
            report("🔄 Gerando clipes automaticamente por tempo fixo (sem IA) pra não perder a transcrição...")

            # Fallback: cria clipes por tempo fixo usando os segmentos da transcrição
            segments = transcript.get("segments", [])
            if not segments:
                raise RuntimeError("Transcrição vazia e IA falhou -- não há como criar clipes.")

            video_end = segments[-1]["end"] if segments else 0
            min_s = config.MIN_CLIP_SECONDS
            max_s = config.MAX_CLIP_SECONDS
            max_clips = max_clips_override or config.MAX_CLIPS_PER_VIDEO

            # Divide o vídeo em segmentos de tamanho fixo entre min_s e max_s
            clip_duration = min_s
            start = 0.0
            idx = 1
            while start < video_end and len(clips) < max_clips:
                end = min(start + clip_duration, video_end)
                if end - start < min_s and start > 0:
                    # Último pedaço muito curto -- junta no clipe anterior ou ignora
                    break

                # Tenta achar um ponto de pausa na transcrição perto do fim
                corte = end
                for seg in segments:
                    if start < seg["start"] < end:
                        corte = seg["end"]
                        break
                if corte <= start:
                    corte = end

                clips.append({
                    "start": round(start, 2),
                    "end": round(min(corte, video_end), 2),
                    "title": f"Clipe {idx}",
                    "hook": "Trecho automático (IA indisponível)",
                    "reason": "Seleção automática por tempo fixo -- IA falhou ou sem resposta.",
                    "category": "",
                })
                idx += 1
                start = min(corte, video_end)

            if not clips:
                # Fallback extremo: um clipe com todo o vídeo
                clips.append({
                    "start": 0.0,
                    "end": round(video_end, 2),
                    "title": "Vídeo completo",
                    "hook": "IA indisponível",
                    "reason": "Fallback -- vídeo inteiro como um clipe.",
                    "category": "",
                })

            report(f"✅ {len(clips)} clipes criados automaticamente (fallback sem IA).")
            report("⏳ 55% - Clipes selecionados")

        # ==========================================
        # PASSO 3: RENDERIZAÇÃO DOS CLIPES
        # ==========================================
        # Em append_mode, carrega os clipes já existentes desse job (report.json)
        # pra manter eles no resultado final e continuar a numeração a partir
        # deles, em vez de sobrescrever os arquivos já renderizados.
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
                    report(f"⚠️ Não consegui ler report.json existente pra continuar a numeração ({e}) -- começando do zero.")

        results = list(existing_results)
        total_clips = len(clips)

        for i, clip in enumerate(clips, start=1):
            try:
                start, end = clip["start"], clip["end"]
                title = clip.get("title", f"clip_{i}")
                file_number = index_offset + i  # numeração/índice contínuos em append_mode

                percent = 55 + (i / total_clips) * 40
                report(f"🎬 Renderizando clipe {i}/{total_clips}: '{title}' ({start:.1f}s - {end:.1f}s)")
                report(f"⏳ {int(percent)}% - Renderizando clipe {i}/{total_clips}...")

                # Gera legendas
                ass_path = None
                words = []
                if config.BURN_SUBTITLES:
                    words = words_for_range(transcript, start, end)
                    ass_path = str(job_temp_dir / f"clip_{file_number}.ass")
                    save_ass_file(words, start, ass_path)

                # Remove acentos (á -> a, ç -> c, etc.) ANTES de filtrar, senão o nome do
                # arquivo em disco fica com acento e diverge do secure_filename() usado
                # na rota /output do server.py -> causa 404 (tela preta) só nesses clipes.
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

                # Gera thumbnail automático do clipe renderizado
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
                
                report(f"✅ Clipe {i}/{total_clips} renderizado com sucesso!")
                
            except Exception as e:
                report(f"❌ Erro ao renderizar clipe {i}: {str(e)}")
                report(traceback.format_exc())
                # Continua com os próximos clipes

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
        }
        (job_output_dir / "report.json").write_text(
            json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        
        return report_data
        
    except Exception as e:
        report(f"❌ ERRO FATAL no pipeline: {str(e)}")
        report(traceback.format_exc())
        raise
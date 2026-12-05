"""
Blueprint de jobs: status, dados, exclusão, reprocessamento e mais clipes.
Extraído de app/server.py.
"""
from flask import Blueprint, request, jsonify, render_template, redirect, url_for
from app import config
from app.utils import (
    validate_job_id,
    get_job_or_404,
    save_jobs,
    update_progress,
    list_sfx_files,
)
from app.state import jobs
from app.pipeline import process_video
from app.clip_selector import CATEGORY_LABELS

import json
import shutil
import subprocess
import threading
import traceback
import time
from pathlib import Path
from datetime import datetime
from werkzeug.utils import secure_filename

jobs_bp = Blueprint('jobs', __name__)


@jobs_bp.route('/job/<job_id>')
def job_page(job_id):
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return error, status

    if 'log' not in job or job['log'] is None:
        job['log'] = []
    if 'progress' not in job:
        job['progress'] = 0
    if 'status' not in job:
        job['status'] = 'pending'

    result = job.get('result')
    clips = result.get('clips') if result else []
    total_clips = len(clips)

    video_start = 0
    video_end = 0
    if clips:
        video_start = clips[0].get('start', 0) if clips else 0
        video_end = clips[-1].get('end', 60) if clips else 60

    return render_template('job.html',
                         job_id=job_id,
                         job=job,
                         total_clips=total_clips)


@jobs_bp.route('/job/<job_id>/data')
def job_data(job_id):
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return jsonify({'error': error}), status

    return jsonify({
        'status': job.get('status', 'pending'),
        'progress': job.get('progress', 0),
        'log': job.get('log', []),
        'result': job.get('result'),
        'error': job.get('error'),
    })


@jobs_bp.route('/job/<job_id>/reprocess_clips', methods=['POST'])
def reprocess_clips(job_id):
    """
    Roda de novo só a seleção de clipes + renderização, reaproveitando o
    transcript.json já salvo (pula o Whisper -- bem mais rápido).
    """
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return error, status

    if job.get('status') == 'processing':
        return jsonify({'error': 'Esse job já está processando, aguarda terminar.'}), 400

    transcript_path = config.TEMP_DIR / job_id / "transcript.json"
    if not transcript_path.exists():
        return jsonify({'error': 'Não achei uma transcrição salva pra esse job -- precisa rodar do zero.'}), 400

    video_filename = job.get('video_filename')
    if not video_filename:
        return jsonify({'error': 'Não achei o vídeo original desse job.'}), 400

    video_path = config.INPUT_DIR / job_id / video_filename
    if not video_path.exists():
        return jsonify({'error': f'Vídeo original não está mais em disco ({video_path}).'}), 400

    try:
        num_clips = int(request.form.get('num_clips', config.MAX_CLIPS_PER_VIDEO))
        num_clips = max(1, min(num_clips, 20))
    except (TypeError, ValueError):
        num_clips = config.MAX_CLIPS_PER_VIDEO

    tone_filter = request.form.get('tone_filter', '').strip() or None
    if tone_filter and tone_filter not in CATEGORY_LABELS.keys():
        tone_filter = None

    jobs[job_id]['status'] = 'processing'
    jobs[job_id]['progress'] = 0
    jobs[job_id]['result'] = None
    jobs[job_id]['error'] = None
    jobs[job_id]['log'] = jobs[job_id].get('log', []) + [
        '🔁 Reprocessando clipes (transcrição reaproveitada, sem rodar o Whisper de novo)...'
    ]
    save_jobs(jobs)

    def process_background():
        try:
            result = process_video(
                video_path=str(video_path),
                job_id=job_id,
                progress_cb=lambda msg: update_progress(jobs, job_id, msg),
                num_clips=num_clips,
                tone_filter=tone_filter,
                force_retranscribe=False,
            )
            jobs[job_id]['status'] = 'done'
            jobs[job_id]['progress'] = 100
            jobs[job_id]['result'] = result
            jobs[job_id]['log'].append('✅ Reprocessamento concluído!')
            save_jobs(jobs)
        except Exception as e:
            error_msg = str(e)
            error_trace = traceback.format_exc()
            jobs[job_id]['status'] = 'error'
            jobs[job_id]['error'] = error_msg
            jobs[job_id]['log'].append(f'❌ Erro: {error_msg}')
            jobs[job_id]['log'].append(f'📋 Detalhes: {error_trace[:8000]}')
            save_jobs(jobs)
            print(f"❌ Erro no reprocessamento do job {job_id}: {error_msg}")
            print(error_trace)

    thread = threading.Thread(target=process_background)
    thread.daemon = True
    thread.start()

    return redirect(url_for('jobs.job_page', job_id=job_id))


@jobs_bp.route('/job/<job_id>/generate_more_clips', methods=['POST'])
def generate_more_clips(job_id):
    """
    Gera clipes NOVOS reaproveitando o transcript.json já salvo (pula o
    Whisper) -- SEM apagar os clipes que já existem.
    """
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return error, status

    if job.get('status') == 'processing':
        return jsonify({'error': 'Esse job já está processando, aguarda terminar.'}), 400

    transcript_path = config.TEMP_DIR / job_id / "transcript.json"
    if not transcript_path.exists():
        return jsonify({'error': 'Não achei uma transcrição salva pra esse job -- precisa rodar do zero.'}), 400

    video_filename = job.get('video_filename')
    if not video_filename:
        return jsonify({'error': 'Não achei o vídeo original desse job.'}), 400

    video_path = config.INPUT_DIR / job_id / video_filename
    if not video_path.exists():
        return jsonify({'error': f'Vídeo original não está mais em disco ({video_path}).'}), 400

    try:
        num_clips = int(request.form.get('num_clips', 10))
        num_clips = max(1, min(num_clips, 20))
    except (TypeError, ValueError):
        num_clips = 10

    tone_filter = request.form.get('tone_filter', '').strip() or None
    if tone_filter and tone_filter not in CATEGORY_LABELS.keys():
        tone_filter = None

    existing_count = len((job.get('result') or {}).get('clips', []))

    jobs[job_id]['status'] = 'processing'
    jobs[job_id]['progress'] = 0
    jobs[job_id]['log'] = jobs[job_id].get('log', []) + [
        f'➕ Gerando mais {num_clips} clipe(s) novo(s) (transcrição reaproveitada, mantendo os {existing_count} já existentes)...'
    ]
    save_jobs(jobs)

    def process_background():
        try:
            result = process_video(
                video_path=str(video_path),
                job_id=job_id,
                progress_cb=lambda msg: update_progress(jobs, job_id, msg),
                num_clips=num_clips,
                tone_filter=tone_filter,
                force_retranscribe=False,
                append_mode=True,
            )
            jobs[job_id]['status'] = 'done'
            jobs[job_id]['progress'] = 100
            jobs[job_id]['result'] = result
            jobs[job_id]['log'].append(f'✅ Mais clipes gerados! Total agora: {len(result.get("clips", []))}.')
            save_jobs(jobs)
        except Exception as e:
            error_msg = str(e)
            error_trace = traceback.format_exc()
            jobs[job_id]['status'] = 'error'
            jobs[job_id]['error'] = error_msg
            jobs[job_id]['log'].append(f'❌ Erro: {error_msg}')
            jobs[job_id]['log'].append(f'📋 Detalhes: {error_trace[:8000]}')
            save_jobs(jobs)
            print(f"❌ Erro ao gerar mais clipes do job {job_id}: {error_msg}")
            print(error_trace)

    thread = threading.Thread(target=process_background)
    thread.daemon = True
    thread.start()

    return redirect(url_for('jobs.job_page', job_id=job_id))


@jobs_bp.route('/job/<job_id>/delete', methods=['POST'])
def delete_job(job_id):
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return jsonify({'error': error}), status

    if job.get('status') == 'processing':
        return jsonify({'error': 'Esse job ainda está processando. Espere terminar antes de excluir.'}), 409

    errors = []
    for base_dir in (config.INPUT_DIR, config.OUTPUT_DIR, config.TEMP_DIR):
        job_dir = base_dir / job_id
        if job_dir.exists():
            try:
                shutil.rmtree(job_dir)
            except Exception as e:
                errors.append(f"{job_dir}: {e}")

    del jobs[job_id]
    save_jobs(jobs)

    if errors:
        print(f"⚠️ Job {job_id} removido, mas com erros ao apagar arquivos: {errors}")

    if request.headers.get('Accept', '').find('application/json') != -1 or request.is_json:
        return jsonify({'status': 'deleted', 'job_id': job_id, 'errors': errors})

    return redirect(url_for('index'))


@jobs_bp.route('/jobs/delete_all', methods=['POST'])
def delete_all_jobs():
    confirm = request.form.get('confirm', '').strip()
    if confirm != 'yes':
        return jsonify({'error': 'Confirmação necessária. Envie confirm=yes'}), 400

    for base_dir in (config.INPUT_DIR, config.OUTPUT_DIR, config.TEMP_DIR):
        if base_dir.exists():
            for job_dir in base_dir.iterdir():
                if job_dir.is_dir() and len(job_dir.name) == 8:
                    if jobs.get(job_dir.name, {}).get('status') == 'processing':
                        continue  # não apaga job que ainda está rodando
                    try:
                        shutil.rmtree(job_dir)
                    except Exception as e:
                        print(f"⚠️ Erro ao apagar {job_dir}: {e}")

    for jid in [k for k, v in jobs.items() if v.get('status') != 'processing']:
        del jobs[jid]
    save_jobs(jobs)

    return redirect(url_for('index'))


@jobs_bp.route('/status/<job_id>')
def get_status(job_id):
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return jsonify({'error': error}), status

    clips = []
    if job.get('result') and 'clips' in job['result']:
        for clip in job['result']['clips']:
            clips.append({
                'file': clip.get('file'),
                'title': clip.get('title', ''),
                'duration': clip.get('duration'),
                'start': clip.get('start'),
                'end': clip.get('end'),
                'reason': clip.get('reason', ''),
                'hook': clip.get('hook', ''),
            })

    return jsonify({
        'status': job.get('status', 'pending'),
        'progress': job.get('progress', 0),
        'message': job.get('log', [''])[-1] if job.get('log') else '',
        'clips': clips,
        'error': job.get('error'),
    })


@jobs_bp.route('/job/<job_id>/clip/<int:clip_idx>/edit', methods=['GET'])
def edit_clip_page(job_id, clip_idx):
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return error, status

    result = job.get('result')
    if not result or 'clips' not in result:
        return "Job ainda não tem clipes prontos", 400

    clips = result['clips']
    if clip_idx < 0 or clip_idx >= len(clips):
        return "Clipe não encontrado", 404

    clip = clips[clip_idx]
    total_clips = len(clips)

    # Valores padrão para clipes antigos
    clip.setdefault('crop_mode', 'fill')
    clip.setdefault('crop_pan', 0.0)
    clip.setdefault('zoom_start', 1.12)
    clip.setdefault('zoom_duration', 1.0)
    clip.setdefault('subtitle_margin_v', config.SUBTITLE_MARGIN_V)
    clip.setdefault('sfx', [])
    clip.setdefault('words', [])
    if 'path' not in clip and 'file' in clip:
        clip['path'] = str(config.OUTPUT_DIR / job_id / clip['file'])
    clip.setdefault('start', 0.0)
    clip.setdefault('end', 10.0)

    video_path = Path(clip.get('path', ''))
    try:
        if video_path.exists():
            video_path.resolve().relative_to(config.OUTPUT_DIR.resolve())
    except ValueError:
        return "Arquivo de vídeo inválido", 400

    # Janela de margem ao redor do corte escolhido pela IA
    pad_start = max(0.0, clip['start'] - config.CLIP_EDIT_PAD_SECONDS)
    pad_end = clip['end'] + config.CLIP_EDIT_PAD_SECONDS
    video_start = pad_start
    video_end = pad_end

    job_temp_dir = config.TEMP_DIR / job_id
    job_temp_dir.mkdir(parents=True, exist_ok=True)
    preview_src_path = job_temp_dir / f"preview_src_{clip_idx}.mp4"

    if not preview_src_path.exists():
        from app.renderer import make_padded_preview
        make_padded_preview(result['source_video'], pad_start, pad_end, str(preview_src_path))

    source_video_url = url_for('jobs.serve_edit_preview', job_id=job_id, clip_idx=clip_idx)

    return render_template(
        'edit_clip.html',
        job_id=job_id,
        clip_idx=clip_idx,
        clip=clip,
        total_clips=total_clips,
        video_start=video_start,
        video_end=video_end,
        sfx_files=list_sfx_files(),
        source_video_url=source_video_url,
        channel_creators=config.CHANNEL_CREATORS,
    )


@jobs_bp.route('/preview_src/<job_id>/<int:clip_idx>')
def serve_edit_preview(job_id, clip_idx):
    if not validate_job_id(job_id):
        return "Job ID inválido", 400
    preview_path = config.TEMP_DIR / job_id / f"preview_src_{clip_idx}.mp4"
    if not preview_path.exists():
        return "Preview não encontrado", 404
    try:
        preview_path.resolve().relative_to(config.TEMP_DIR.resolve())
    except ValueError:
        return "Caminho inválido", 400
    from flask import send_from_directory
    return send_from_directory(preview_path.parent, preview_path.name)

"""
Blueprint de upload de vídeos.
Extraído de app/server.py.
"""
from flask import Blueprint, request, jsonify, render_template
from app import config
from app.utils import (
    allowed_video_file,
    sanitize_filename,
    sanitize_input,
    validate_job_id,
    get_job_or_404,
    save_jobs,
    update_progress,
)
from app.state import jobs, save_jobs
from app.pipeline import process_video
from app.clip_selector import CATEGORY_LABELS

import uuid
import threading
import traceback
from datetime import datetime
from werkzeug.exceptions import ClientDisconnected

upload_bp = Blueprint('upload', __name__)

RATE_LIMIT_WINDOW = 3600
RATE_LIMIT_MAX_REQUESTS = 50
rate_limit_store = {}


def rate_limit(f):
    from functools import wraps
    import time

    @wraps(f)
    def decorated(*args, **kwargs):
        ip = request.remote_addr or 'unknown'
        now = time.time()
        key = f"{ip}:{f.__name__}"

        if key in rate_limit_store:
            requests, window_start = rate_limit_store[key]
            if now - window_start < RATE_LIMIT_WINDOW:
                if requests >= RATE_LIMIT_MAX_REQUESTS:
                    return jsonify({'error': 'Limite de requisições excedido. Tente novamente mais tarde.'}), 429
                rate_limit_store[key] = (requests + 1, window_start)
            else:
                rate_limit_store[key] = (1, now)
        else:
            rate_limit_store[key] = (1, now)

        return f(*args, **kwargs)
    return decorated


@upload_bp.route('/upload', methods=['POST'])
@rate_limit
def upload_video():
    try:
        print("=" * 60)
        print("📹 UPLOAD RECEBIDO")
        if 'video' in request.files:
            video_file = request.files['video']
            print(f"   Arquivo: {video_file.filename}")
            print(f"   Content-Type: {video_file.content_type}")
        else:
            print("   ❌ Nenhum arquivo 'video' no request")
        print(f"   Form: {dict(request.form)}")
        print("=" * 60)

        if 'video' not in request.files:
            return jsonify({'error': 'Nenhum vídeo enviado'}), 400

        video = request.files['video']
        if video.filename == '':
            return jsonify({'error': 'Nome de arquivo vazio'}), 400

        if not allowed_video_file(video.filename):
            ext = ''
            if '.' in video.filename:
                ext = video.filename.rsplit('.', 1)[1].lower()
            return jsonify({
                'error': f'Formato de vídeo não permitido: .{ext if ext else "desconhecido"}. '
                         f'Use: {", ".join(config.ALLOWED_VIDEO_EXTENSIONS)}'
            }), 400

        safe_filename = sanitize_filename(video.filename)
        if not safe_filename:
            safe_filename = f"video_{uuid.uuid4().hex[:8]}.mp4"

        job_id = str(uuid.uuid4())[:8]

        try:
            num_clips = int(request.form.get('num_clips', config.MAX_CLIPS_PER_VIDEO))
            num_clips = max(1, min(num_clips, 20))
        except (TypeError, ValueError):
            num_clips = config.MAX_CLIPS_PER_VIDEO

        try:
            num_chunks = int(request.form.get('num_chunks', ''))
            num_chunks = max(1, min(num_chunks, 20)) if num_chunks else None
        except (TypeError, ValueError):
            num_chunks = None

        tone_filter = request.form.get('tone_filter', '').strip() or None
        if tone_filter and tone_filter not in CATEGORY_LABELS.keys():
            tone_filter = None

        process_steps = request.form.getlist('process_steps')
        if not process_steps:
            process_steps = ['transcrever', 'selecionar_clipes', 'renderizar']

        job_name = sanitize_input(request.form.get('job_name', '').strip())[:80]

        video_dir = config.INPUT_DIR / job_id
        video_dir.mkdir(parents=True, exist_ok=True, mode=0o755)

        video_path = video_dir / safe_filename

        try:
            video_path.resolve().relative_to(config.INPUT_DIR.resolve())
        except ValueError:
            return jsonify({'error': 'Caminho de arquivo inválido'}), 400

        video.save(video_path)
        print(f"✅ Vídeo salvo em: {video_path}")

        tone_log = f" ({CATEGORY_LABELS[tone_filter]})" if tone_filter else ""
        chunks_log = f" | {num_chunks} blocos" if num_chunks else ""
        steps_log = f" | etapas: {', '.join(process_steps)}"
        jobs[job_id] = {
            'status': 'processing',
            'progress': 0,
            'log': ['🚀 Job criado', f'📹 Vídeo: {safe_filename}', f'🎯 Clipes desejados: {num_clips}{tone_log}{chunks_log}{steps_log}'],
            'result': None,
            'error': None,
            'video_filename': safe_filename,
            'job_name': job_name or safe_filename,
            'created_at': datetime.now().isoformat(),
            'ip': request.remote_addr,
            'user_agent': request.headers.get('User-Agent', '')[:100],
            'total_clipes': num_clips,
            'process_steps': process_steps,
        }
        save_jobs(jobs)

        def process_background():
            try:
                jobs[job_id]['log'].append('🧠 Iniciando processamento com GLM 5.2...')
                save_jobs(jobs)

                result = process_video(
                    video_path=str(video_path),
                    job_id=job_id,
                    progress_cb=lambda msg: update_progress(jobs, job_id, msg),
                    num_clips=num_clips,
                    tone_filter=tone_filter,
                    num_chunks=num_chunks,
                    process_steps=process_steps,
                )

                jobs[job_id]['status'] = 'done'
                jobs[job_id]['progress'] = 100
                jobs[job_id]['result'] = result
                jobs[job_id]['log'].append('✅ Processamento concluído!')
                save_jobs(jobs)

            except Exception as e:
                error_msg = str(e)
                error_trace = traceback.format_exc()
                jobs[job_id]['status'] = 'error'
                jobs[job_id]['error'] = error_msg
                jobs[job_id]['log'].append(f'❌ Erro: {error_msg}')
                jobs[job_id]['log'].append(f'📋 Detalhes: {error_trace[:8000]}')
                save_jobs(jobs)
                print(f"❌ Erro no job {job_id}: {error_msg}")
                print(error_trace)

        thread = threading.Thread(target=process_background)
        thread.daemon = True
        thread.start()

        return render_template('job.html', job_id=job_id, job=jobs[job_id])

    except ClientDisconnected:
        print("⚠️ Cliente desconectou durante o upload")
        return jsonify({'error': 'Conexão perdida durante o upload'}), 400
    except Exception as e:
        print(f"❌ Erro no upload: {str(e)}")
        print(traceback.format_exc())
        return jsonify({'error': str(e)}), 500

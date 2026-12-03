"""
Blueprint de clipes: edição, prévia, legendas sociais, miniaturas, download.
Extraído de app/server.py.
"""
from flask import Blueprint, request, jsonify, render_template, redirect, url_for, send_from_directory
from app import config
from app.utils import (
    validate_job_id,
    get_job_or_404,
    save_jobs,
    update_progress,
    apply_word_edits,
    sanitize_input,
    list_sfx_files,
)
from app.subtitles import save_ass_file, words_for_range
from app.clip_selector import CATEGORY_LABELS, generate_social_caption
from app.renderer import cut_and_reformat
from app.thumbnails import generate_thumbnail_for_clip

import json
import re
import subprocess
import time
import traceback
from pathlib import Path

from app.state import jobs

clips_bp = Blueprint('clips', __name__)


@clips_bp.route('/job/<job_id>/clip/<int:clip_idx>/preview', methods=['POST'])
def preview_subtitle(job_id, clip_idx):
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return jsonify({'error': error}), status

    result = job.get('result')
    if not result or 'clips' not in result:
        return jsonify({'error': 'Clipes não encontrados'}), 400

    clips = result['clips']
    if clip_idx < 0 or clip_idx >= len(clips):
        return jsonify({'error': 'Clipe não encontrado'}), 404

    clip = clips[clip_idx]

    try:
        new_start = float(request.form.get('clip_start', clip['start']))
        new_end = float(request.form.get('clip_end', clip['end']))

        min_start = max(0.0, clip['start'] - config.CLIP_EDIT_PAD_SECONDS)
        max_end = clip['end'] + config.CLIP_EDIT_PAD_SECONDS
        new_start = max(min_start, new_start)
        new_end = min(max_end, new_end)

        if new_end <= new_start:
            return jsonify({'error': 'Fim precisa ser maior que o início'}), 400

        if new_start < 0 or new_end < 0:
            return jsonify({'error': 'Tempos negativos não são permitidos'}), 400

        job_temp_dir = config.TEMP_DIR / job_id
        transcript_path = job_temp_dir / "transcript.json"

        if not transcript_path.exists():
            return jsonify({'error': 'Transcrição não encontrada'}), 400

        transcript = json.loads(transcript_path.read_text(encoding='utf-8'))
        words = words_for_range(transcript, new_start, new_end)
        words = apply_word_edits(words, request.form)

        try:
            subtitle_margin_v = int(request.form.get('subtitle_margin_v', config.SUBTITLE_MARGIN_V))
        except (TypeError, ValueError):
            subtitle_margin_v = config.SUBTITLE_MARGIN_V
        subtitle_margin_v = max(0, min(subtitle_margin_v, config.OUTPUT_HEIGHT))

        subtitle_style = request.form.get('subtitle_style', 'padrao') or 'padrao'

        ass_path = str(job_temp_dir / f"clip_{clip_idx + 1}_preview.ass")
        save_ass_file(words, new_start, ass_path, margin_v=subtitle_margin_v, style_name=subtitle_style)

        preview_path = str(job_temp_dir / f"clip_{clip_idx + 1}_preview.mp4")

        from app.renderer import _escape_path_for_ffmpeg_filter
        cmd = [
            "ffmpeg", "-ss", str(new_start), "-i", result['source_video'],
            "-t", str(new_end - new_start),
            "-filter_complex",
            f"subtitles='{_escape_path_for_ffmpeg_filter(ass_path)}':force_style='FontName={config.SUBTITLE_FONT_NAME},FontSize={config.SUBTITLE_FONT_SIZE}',"
            f"scale={config.OUTPUT_WIDTH}:{config.OUTPUT_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={config.OUTPUT_WIDTH}:{config.OUTPUT_HEIGHT}",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "35",
            "-c:a", "aac", "-b:a", "64k",
            "-y", preview_path
        ]

        subprocess.run(cmd, capture_output=True, timeout=60)

        return jsonify({
            'success': True,
            'preview_url': f"/output/{job_id}/preview_{clip_idx}.mp4"
        })

    except subprocess.TimeoutExpired:
        return jsonify({'error': 'Tempo limite excedido na geração da prévia'}), 500
    except Exception as e:
        print(f"❌ Erro na prévia: {e}")
        print(traceback.format_exc())
        return jsonify({'error': str(e), 'trace': traceback.format_exc()}), 500


@clips_bp.route('/output/<job_id>/preview_<int:clip_idx>.mp4')
def serve_preview(job_id, clip_idx):
    if not validate_job_id(job_id):
        return "Job ID inválido", 400

    job_temp_dir = config.TEMP_DIR / job_id
    filename = f"clip_{clip_idx + 1}_preview.mp4"

    file_path = job_temp_dir / filename
    if not file_path.exists():
        return "Arquivo não encontrado", 404

    try:
        file_path.resolve().relative_to(config.TEMP_DIR.resolve())
    except ValueError:
        return "Caminho inválido", 400

    return send_from_directory(job_temp_dir, filename)


@clips_bp.route('/job/<job_id>/clip/<int:clip_idx>/generate_caption', methods=['POST'])
def generate_clip_caption(job_id, clip_idx):
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return jsonify({'error': error}), status

    result = job.get('result')
    clips = result.get('clips') if result else []
    if not clips or clip_idx < 0 or clip_idx >= len(clips):
        return jsonify({'error': 'Clipe não encontrado'}), 404

    clip = clips[clip_idx]
    platform = request.form.get('platform', clip.get('platform', 'youtube'))
    if platform not in ('youtube', 'tiktok'):
        platform = 'youtube'

    creators = request.form.getlist('creators') or clip.get('creators', [])

    try:
        caption = generate_social_caption(
            words=clip.get('words', []),
            hook=clip.get('hook', ''),
            reason=clip.get('reason', ''),
            platform=platform,
            creators=creators,
        )
    except Exception as e:
        print(f"❌ Erro ao gerar legenda social do clipe {clip_idx} do job {job_id}: {e}")
        return jsonify({'error': str(e)}), 500

    clip['social_title'] = caption['title']
    clip['social_description'] = caption['description']
    clip['platform'] = platform
    clip['creators'] = creators
    save_jobs(jobs)

    return jsonify(caption), 200


@clips_bp.route('/job/<job_id>/clip/<int:clip_idx>/edit', methods=['POST'])
def edit_clip_save(job_id, clip_idx):
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return jsonify({'error': error}), status

    result = job.get('result')
    if not result or 'clips' not in result:
        return jsonify({'error': 'Job ainda não tem clipes prontos'}), 400

    clips = result['clips']
    if clip_idx < 0 or clip_idx >= len(clips):
        return jsonify({'error': 'Clipe não encontrado'}), 404

    clip = clips[clip_idx]
    action = request.form.get('action', 'render')

    if action not in ['preview', 'render', 'preview_subtitle']:
        return jsonify({'error': 'Ação inválida'}), 400

    try:
        new_start = float(request.form.get('clip_start', clip['start']))
        new_end = float(request.form.get('clip_end', clip['end']))

        min_start = max(0.0, clip['start'] - config.CLIP_EDIT_PAD_SECONDS)
        max_end = clip['end'] + config.CLIP_EDIT_PAD_SECONDS
        new_start = max(min_start, new_start)
        new_end = min(max_end, new_end)

        if new_end <= new_start:
            return jsonify({'error': 'O fim precisa ser maior que o início'}), 400

        if new_start < 0 or new_end < 0:
            return jsonify({'error': 'Tempos negativos não são permitidos'}), 400

        job_temp_dir = config.TEMP_DIR / job_id
        transcript_path = job_temp_dir / "transcript.json"
        if not transcript_path.exists():
            return jsonify({'error': 'Transcrição original não encontrada'}), 400

        transcript = json.loads(transcript_path.read_text(encoding='utf-8'))
        words = words_for_range(transcript, new_start, new_end)
        words = apply_word_edits(words, request.form)

        social_title = sanitize_input(request.form.get('social_title', '').strip())
        social_description = sanitize_input(request.form.get('social_description', '').strip())

        sfx_entries = []
        sfx_json_raw = request.form.get('sfx_json', '').strip()
        if sfx_json_raw:
            try:
                sfx_entries = json.loads(sfx_json_raw)
                for entry in sfx_entries:
                    if not entry.get('file'):
                        raise ValueError("SFX sem arquivo")
                    sfx_path = config.SFX_DIR / entry['file']
                    if not sfx_path.exists():
                        raise ValueError(f"Arquivo SFX não encontrado: {entry['file']}")
            except (json.JSONDecodeError, ValueError) as e:
                return jsonify({'error': f'SFX inválido: {str(e)}'}), 400

        try:
            subtitle_margin_v = int(request.form.get('subtitle_margin_v', clip.get('subtitle_margin_v', config.SUBTITLE_MARGIN_V)))
        except (TypeError, ValueError):
            subtitle_margin_v = clip.get('subtitle_margin_v', config.SUBTITLE_MARGIN_V)
        subtitle_margin_v = max(0, min(subtitle_margin_v, config.OUTPUT_HEIGHT))

        subtitle_style = request.form.get('subtitle_style', clip.get('subtitle_style', 'padrao')) or 'padrao'

        ass_path = None
        if config.BURN_SUBTITLES:
            ass_path = str(job_temp_dir / f"clip_{clip_idx + 1}.ass")
            save_ass_file(words, new_start, ass_path, margin_v=subtitle_margin_v, style_name=subtitle_style)

        clip['start'] = new_start
        clip['end'] = new_end
        clip['duration'] = round(new_end - new_start, 1)
        clip['words'] = words
        clip['sfx'] = sfx_entries
        clip['subtitle_margin_v'] = subtitle_margin_v
        clip['subtitle_style'] = subtitle_style

        try:
            clip['zoom_start'] = float(request.form.get('zoom_start', clip.get('zoom_start', 1.12)))
        except (TypeError, ValueError):
            clip['zoom_start'] = clip.get('zoom_start', 1.12)
        try:
            clip['zoom_duration'] = float(request.form.get('zoom_duration', clip.get('zoom_duration', 1.0)))
        except (TypeError, ValueError):
            clip['zoom_duration'] = clip.get('zoom_duration', 1.0)
        clip['zoom_start'] = max(1.0, min(clip['zoom_start'], 2.0))
        clip['zoom_duration'] = max(0.0, min(clip['zoom_duration'], 5.0))

        clip['crop_mode'] = request.form.get('crop_mode', clip.get('crop_mode', 'fill'))
        if clip['crop_mode'] not in ('fill', 'fit_blur'):
            clip['crop_mode'] = 'fill'
        try:
            clip['crop_pan'] = float(request.form.get('crop_pan', clip.get('crop_pan', 0.0)))
        except (TypeError, ValueError):
            clip['crop_pan'] = clip.get('crop_pan', 0.0)
        clip['crop_pan'] = max(-1.0, min(clip['crop_pan'], 1.0))

        new_title = sanitize_input(request.form.get('title', '').strip())
        new_hook = sanitize_input(request.form.get('hook', '').strip())
        new_reason = sanitize_input(request.form.get('reason', '').strip())
        if new_title:
            clip['title'] = new_title
        if new_hook:
            clip['hook'] = new_hook
        if new_reason:
            clip['reason'] = new_reason
        if social_title:
            clip['social_title'] = social_title
        if social_description:
            clip['social_description'] = social_description

        new_platform = request.form.get('platform', clip.get('platform', 'youtube'))
        if new_platform not in ('youtube', 'tiktok'):
            new_platform = 'youtube'
        clip['platform'] = new_platform

        if action == 'preview':
            if job_id in jobs:
                jobs[job_id]['result']['clips'][clip_idx] = clip
                save_jobs(jobs)
            return redirect(url_for('clips.edit_clip_page', job_id=job_id, clip_idx=clip_idx, saved=1))

        sfx_list = []
        for entry in sfx_entries:
            filename = entry.get('file')
            if not filename:
                continue
            sfx_path = config.SFX_DIR / filename
            if not sfx_path.exists():
                continue
            sfx_list.append({
                'path': str(sfx_path),
                'offset': float(entry.get('offset', 0)),
                'volume': float(entry.get('volume', 1.0)),
            })

        output_path = clip['path']

        try:
            Path(output_path).resolve().relative_to(config.OUTPUT_DIR.resolve())
        except ValueError:
            return jsonify({'error': 'Caminho de saída inválido'}), 400

        cut_and_reformat(
            source_video=result['source_video'],
            start=new_start,
            end=new_end,
            output_path=output_path,
            ass_subtitle_path=ass_path,
            sfx_list=sfx_list,
            zoom_start=clip['zoom_start'],
            zoom_duration=clip['zoom_duration'],
            crop_mode=clip['crop_mode'],
            crop_pan=clip['crop_pan'],
        )

        # Gera thumbnail automático do clipe editado
        try:
            generate_thumbnail_for_clip(
                {"path": output_path, "title": clip.get('title', '')},
                job_id,
            )
        except Exception as e:
            print(f"⚠️ Falha ao gerar thumbnail do clipe editado {clip_idx}: {e}")

        clip['rendered_at'] = int(time.time())

        # Invalida o preview com margem em cache
        stale_preview = job_temp_dir / f"preview_src_{clip_idx}.mp4"
        if stale_preview.exists():
            try:
                stale_preview.unlink()
            except OSError:
                pass

        if job_id not in jobs:
            return jsonify({'warning': f'Job foi apagado durante o processo, mas o vídeo foi renderizado'}), 200

        jobs[job_id]['result']['clips'][clip_idx] = clip
        save_jobs(jobs)

        return redirect(url_for('clips.clip_download_page', job_id=job_id, clip_idx=clip_idx))

    except subprocess.TimeoutExpired:
        return jsonify({'error': 'Tempo limite excedido na renderização'}), 500
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"❌ Erro ao editar clipe {clip_idx} do job {job_id}: {e}")
        print(error_trace)
        return jsonify({'error': str(e), 'trace': error_trace[:500]}), 500


@clips_bp.route('/job/<job_id>/clip/<int:clip_idx>/download')
def clip_download_page(job_id, clip_idx):
    job, error, status = get_job_or_404(jobs, job_id)
    if error:
        return error, status

    result = job.get('result')
    clips = result.get('clips') if result else []
    if not clips or clip_idx < 0 or clip_idx >= len(clips):
        return "Clipe não encontrado", 404

    clip = clips[clip_idx]
    filename = Path(clip['path']).name

    return render_template(
        'clip_download.html',
        job_id=job_id,
        clip_idx=clip_idx,
        total_clips=len(clips),
        clip=clip,
        filename=filename,
    )


@clips_bp.route('/output/<job_id>/<filename>')
def download_clip(job_id, filename):
    if not validate_job_id(job_id):
        return "Job ID inválido", 400

    from werkzeug.utils import secure_filename
    safe_filename = secure_filename(filename)
    if not safe_filename:
        return "Nome de arquivo inválido", 400

    output_dir = config.OUTPUT_DIR / job_id

    file_path = output_dir / safe_filename
    if not file_path.exists():
        return "Arquivo não encontrado", 404

    try:
        file_path.resolve().relative_to(output_dir.resolve())
    except ValueError:
        return "Caminho inválido", 400

    return send_from_directory(output_dir, safe_filename, as_attachment=True)


@clips_bp.route('/job/<job_id>/clip/<int:clip_idx>/thumbnails')
def clip_thumbnails(job_id, clip_idx):
    """Devolve a lista de URLs das miniaturas, gerando-as na primeira vez."""
    if not validate_job_id(job_id):
        return jsonify({'error': 'Job ID inválido'}), 400

    preview_path = config.TEMP_DIR / job_id / f"preview_src_{clip_idx}.mp4"
    if not preview_path.exists():
        return jsonify({'error': 'Preview não encontrado'}), 404

    out_dir = config.TEMP_DIR / job_id / f"thumbs_{clip_idx}"
    out_dir.mkdir(parents=True, exist_ok=True)

    existing = sorted(out_dir.glob("thumb_*.jpg"))
    THUMBNAIL_COUNT = 12

    if len(existing) < THUMBNAIL_COUNT:
        probe = subprocess.run(
            ["ffprobe", "-v", "error",
             "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(preview_path)],
            capture_output=True, text=True, timeout=30
        )
        try:
            duration = float(probe.stdout.strip())
        except (ValueError, TypeError):
            duration = 0.0

        if duration <= 0:
            return jsonify({'error': 'Não foi possível ler a duração do vídeo'}), 500

        step = duration / THUMBNAIL_COUNT
        for i in range(THUMBNAIL_COUNT):
            ts = min(i * step, max(duration - 0.1, 0))
            thumb_path = out_dir / f"thumb_{i:02d}.jpg"
            if thumb_path.exists():
                continue
            cmd = [
                "ffmpeg", "-ss", str(ts), "-i", str(preview_path),
                "-frames:v", "1", "-q:v", "4",
                "-vf", "scale=160:-1",
                "-y", str(thumb_path),
            ]
            subprocess.run(cmd, capture_output=True, timeout=30)

    urls = [
        url_for('clips.serve_clip_thumbnail', job_id=job_id, clip_idx=clip_idx, thumb_idx=i)
        for i in range(THUMBNAIL_COUNT)
        if (out_dir / f"thumb_{i:02d}.jpg").exists()
    ]
    return jsonify({'thumbnails': urls, 'count': len(urls)})


@clips_bp.route('/job/<job_id>/clip/<int:clip_idx>/thumbnails/<int:thumb_idx>.jpg')
def serve_clip_thumbnail(job_id, clip_idx, thumb_idx):
    if not validate_job_id(job_id):
        return "Job ID inválido", 400
    out_dir = config.TEMP_DIR / job_id / f"thumbs_{clip_idx}"
    thumb_path = out_dir / f"thumb_{thumb_idx:02d}.jpg"
    if not thumb_path.exists():
        return "Miniatura não encontrada", 404
    try:
        thumb_path.resolve().relative_to(config.TEMP_DIR.resolve())
    except ValueError:
        return "Caminho inválido", 400
    return send_from_directory(out_dir, thumb_path.name)


@clips_bp.route('/output/<job_id>/thumbs/<filename>')
def serve_clip_thumb_file(job_id, filename):
    """Serve o thumbnail automático gerado pro clipe (pasta OUTPUT_DIR/job_id/thumbs/)."""
    if not validate_job_id(job_id):
        return "Job ID inválido", 400
    from werkzeug.utils import secure_filename
    safe_filename = secure_filename(filename)
    if not safe_filename:
        return "Nome inválido", 400
    thumb_dir = config.OUTPUT_DIR / job_id / "thumbs"
    file_path = thumb_dir / safe_filename
    if not file_path.exists():
        return "Thumbnail não encontrado", 404
    try:
        file_path.resolve().relative_to(thumb_dir.resolve())
    except ValueError:
        return "Caminho inválido", 400
    return send_from_directory(thumb_dir, safe_filename)

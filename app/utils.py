"""
Utilitários compartilhados do Shorts Maker.
Extraídos de app/server.py para evitar duplicação e centralizar lógica.
"""
import re
import json
import time
from pathlib import Path

from app import config
from werkzeug.utils import secure_filename


# ==========================================
# SEGURANÇA - EXTENSÕES PERMITIDAS
# ==========================================
ALLOWED_VIDEO_EXTENSIONS = {
    '.mp4', '.mov', '.avi', '.mkv', '.webm',
    '.flv', '.wmv', '.m4v', '.mpg', '.mpeg',
    '.3gp', '.ogv', '.ts'
}
ALLOWED_AUDIO_EXTENSIONS = {'.mp3', '.wav', '.m4a', '.ogg', '.aac', '.flac'}


def allowed_video_file(filename):
    if not filename:
        return False
    if '.' not in filename:
        return False
    ext = '.' + filename.rsplit('.', 1)[1].lower()
    return ext in ALLOWED_VIDEO_EXTENSIONS


def allowed_audio_file(filename):
    if not filename:
        return False
    if '.' not in filename:
        return False
    ext = '.' + filename.rsplit('.', 1)[1].lower()
    return ext in ALLOWED_AUDIO_EXTENSIONS


def sanitize_input(text):
    """
    Sanitiza texto de entrada do usuário.
    Remove caracteres perigosos para injeção de shell/comando.
    """
    if not text:
        return text
    dangerous = ['<', '>', '&', '"', "'", ';', '|', '`', '$', '(', ')', '[', ']', '{', '}']
    for char in dangerous:
        text = text.replace(char, '')
    return text.strip()


def sanitize_filename(filename):
    safe = secure_filename(filename)
    if not safe:
        ext = ''
        if '.' in filename:
            ext = '.' + filename.rsplit('.', 1)[1].lower()
            if ext not in ALLOWED_VIDEO_EXTENSIONS and ext not in ALLOWED_AUDIO_EXTENSIONS:
                ext = '.mp4'
        safe = f"video_{__import__('uuid').uuid4().hex[:8]}{ext}"
    return safe


def validate_job_id(job_id):
    return job_id and len(job_id) == 8 and re.match(r'^[a-f0-9]{8}$', job_id) is not None


# ==========================================
# PERSISTÊNCIA DE JOBS
# ==========================================
JOBS_FILE = config.PROJECT_DIR / "jobs.json"
JOBS_LOCK = __import__('threading').Lock()


def load_jobs():
    if JOBS_FILE.exists():
        try:
            with open(JOBS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_jobs(jobs):
    try:
        with JOBS_LOCK:
            with open(JOBS_FILE, 'w', encoding='utf-8') as f:
                json.dump(jobs, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ Erro ao salvar jobs: {e}")


def get_job_or_404(jobs, job_id):
    if not validate_job_id(job_id):
        return None, "Job ID inválido", 400
    if job_id not in jobs:
        return None, "Job não encontrado", 404
    return jobs[job_id], None, None


# ==========================================
# EDIÇÃO DE PALAVRAS (bloco duplicado antes em preview/edit)
# ==========================================
def _apply_word_text_edits(words, form):
    """Aplica edições de texto nas palavras vindas do formulário."""
    for w in words:
        field_name = f"word_{w['start']}"
        edited_text = form.get(field_name)
        if edited_text is not None and edited_text.strip() != "":
            w['word'] = sanitize_input(edited_text.strip())


def apply_word_edits(words, form, removed_json_key='removed_json', added_json_key='added_words_json'):
    """
    Aplica remoções e adições de palavras vindas do formulário.
    Extraído dos blocos duplicados de /preview e /edit.
    """
    _apply_word_text_edits(words, form)

    removed_json_raw = form.get(removed_json_key, '').strip()
    if removed_json_raw:
        try:
            removed_ts = set(str(t) for t in json.loads(removed_json_raw))
            for ts in removed_ts:
                if not re.match(r'^\d+(\.\d+)?$', ts):
                    raise ValueError("Timestamp inválido")
            antes = len(words)
            words = [w for w in words if str(w['start']) not in removed_ts]
            print(f"🐛 DEBUG palavras antes: {antes}, depois do filtro: {len(words)}")
        except (json.JSONDecodeError, ValueError) as e:
            print(f"🐛 DEBUG ERRO ao processar {removed_json_key}: {e!r}")

    added_json_raw = form.get(added_json_key, '').strip()
    if added_json_raw:
        try:
            added = json.loads(added_json_raw)
            for a in added:
                if a.get('word') and a.get('start') is not None and a.get('end') is not None:
                    word = sanitize_input(str(a['word']).strip())
                    if word:
                        words.append({
                            'word': word,
                            'start': float(a['start']),
                            'end': float(a['end']),
                        })
        except (json.JSONDecodeError, ValueError, TypeError):
            pass

    words.sort(key=lambda w: w['start'])
    return words


# ==========================================
# PROGRESSO
# ==========================================
def update_progress(jobs, job_id, message):
    """
    Atualiza log e progresso de um job a partir de uma mensagem de status.
    """
    if job_id not in jobs:
        return
    safe_message = sanitize_input(message)
    jobs[job_id]['log'].append(safe_message)

    percent_match = re.search(r'(\d+)%', message)
    if percent_match:
        percent = int(percent_match.group(1))
        if 0 <= percent <= 100:
            jobs[job_id]['progress'] = percent
    else:
        msg_lower = message.lower()
        if 'transcrevendo' in msg_lower or 'whisper' in msg_lower:
            jobs[job_id]['progress'] = 20
        elif 'selecionando' in msg_lower or 'ia' in msg_lower or 'glm' in msg_lower:
            jobs[job_id]['progress'] = 50
        elif 'renderizando' in msg_lower or 'cortando' in msg_lower or 'clipe' in msg_lower:
            clip_match = re.search(r'clipe\s*(\d+)', msg_lower)
            if clip_match:
                clip_num = int(clip_match.group(1))
                # total_clipes deve ser passado pelo caller; aqui usamos 5 como fallback seguro
                total_clipes = jobs[job_id].get('total_clipes', 5)
                jobs[job_id]['progress'] = min(50 + (clip_num / total_clipes) * 40, 90)
            else:
                jobs[job_id]['progress'] = 70
        elif 'concluído' in msg_lower or 'concluida' in msg_lower:
            jobs[job_id]['progress'] = 100

    save_jobs(jobs)


# ==========================================
# SFX
# ==========================================
def list_sfx_files():
    if not config.SFX_DIR.exists():
        return []
    files = []
    for f in config.SFX_DIR.iterdir():
        if f.is_file() and f.suffix.lower() in ALLOWED_AUDIO_EXTENSIONS:
            files.append(f.name)
    return sorted(files)

"""
Shorts Maker — servidor Flask local.

Refatorado: rotas movidas para blueprints em app/routes/.
Este arquivo mantém apenas: config do app, registro de blueprints,
rota index, arquivos estáticos, favicon, error handlers e main.
"""
import os
import secrets
import traceback
from pathlib import Path

from flask import Flask, render_template, jsonify, send_from_directory
from werkzeug.exceptions import ClientDisconnected, HTTPException

from app import config
from app.state import jobs, save_jobs

JOBS_FILE = config.PROJECT_DIR / "jobs.json"

# ==========================================
# CONFIGURAÇÃO DO FLASK (RAIZ DO PROJETO)
# ==========================================
BASE_DIR = Path(__file__).parent.parent

app = Flask(
    __name__,
    template_folder=str(BASE_DIR / 'app' / 'templates'),
    static_folder=str(BASE_DIR / 'static'),
)

# SECRET_KEY vem do .env; fallback gera um novo por sessão (só dev)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', secrets.token_hex(32))
app.config['SESSION_COOKIE_SECURE'] = True
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = 86400

# Configuração de upload
app.config['UPLOAD_FOLDER'] = str(config.INPUT_DIR)
app.config['MAX_CONTENT_LENGTH'] = 2 * 1024 * 1024 * 1024
app.config['TIMEOUT'] = 600

# ==========================================
# REGISTRO DE BLUEPRINTS
# ==========================================
from app.routes.upload import upload_bp
from app.routes.jobs import jobs_bp
from app.routes.clips import clips_bp
from app.routes.settings import settings_bp
from app.routes.sfx import sfx_bp

app.register_blueprint(upload_bp)
app.register_blueprint(jobs_bp)
app.register_blueprint(clips_bp)
app.register_blueprint(settings_bp)
app.register_blueprint(sfx_bp)

# Tornar 'jobs' disponível nos templates globais se necessário
@app.context_processor
def inject_jobs():
    return {'jobs': jobs}


def create_app():
    return app


# ==========================================
# ROTA ESTÁTICA FORÇADA (PRA GARANTIR QUE O CSS CARREGA)
# ==========================================
@app.route('/static/<path:filename>')
def serve_static(filename):
    return send_from_directory(str(BASE_DIR / 'static'), filename)


# ==========================================
# ROTA PRINCIPAL
# ==========================================
@app.route('/')
def index():
    from app.clip_selector import CATEGORY_LABELS
    recent_jobs = {}
    for job_id, job in list(jobs.items())[-10:]:
        recent_jobs[job_id] = {
            'status': job.get('status', 'pending'),
            'job_name': job.get('job_name'),
            'created_at': job.get('created_at'),
        }
    return render_template('index.html',
                         jobs=recent_jobs,
                         default_num_clips=config.MAX_CLIPS_PER_VIDEO,
                         category_labels=CATEGORY_LABELS)


# ==========================================
# FAVICON
# ==========================================
@app.route('/favicon.ico')
def favicon():
    return '', 204


# ==========================================
# ERROR HANDLERS
# ==========================================
@app.errorhandler(ClientDisconnected)
def handle_client_disconnected(e):
    print("⚠️ Cliente desconectou durante o upload")
    return jsonify({'error': 'Conexão perdida durante o upload'}), 400


@app.errorhandler(HTTPException)
def handle_http_exception(e):
    return jsonify({'error': e.description}), e.code


@app.errorhandler(Exception)
def handle_exception(e):
    if isinstance(e, HTTPException):
        return e

    error_msg = str(e)
    error_trace = traceback.format_exc()
    print("=" * 60)
    print("❌ ERRO INTERNO DO SERVIDOR:")
    print(f"   Mensagem: {error_msg}")
    print("   Stacktrace completo:")
    print(error_trace)
    print("=" * 60)

    # Não expor trace em produção (debug desligado)
    return jsonify({
        'error': error_msg,
        'trace': error_trace if app.debug else None,
    }), 500


# ==========================================
# MAIN
# ==========================================
if __name__ == '__main__':
    print("=" * 60)
    print("🎬 Shorts Maker - Servidor Local (v2.0 refatorado)")
    print("=" * 60)
    print(f"📁 INPUT_DIR: {config.INPUT_DIR}")
    print(f"📁 OUTPUT_DIR: {config.OUTPUT_DIR}")
    print(f"📁 TEMP_DIR: {config.TEMP_DIR}")
    print(f"📁 FLASK_TEMP_DIR: {config.FLASK_TEMP_DIR}")
    print(f"🧠 GLM_MODEL: {config.GLM_MODEL}")
    print(f"🎤 WHISPER_MODEL: {config.WHISPER_MODEL_SIZE}")
    print(f"💾 JOBS_FILE: {JOBS_FILE}")
    print("🔒 SECURITY: Rate limiting ativo, sanitização de entrada, validação de arquivos")
    print("=" * 60)
    print("🚀 Servidor rodando em: http://localhost:5001")
    print("=" * 60)

    debug = os.getenv('FLASK_DEBUG', '0') == '1'
    try:
        app.run(debug=debug, host='127.0.0.1', port=5001, use_reloader=False, threaded=True)
    except Exception as e:
        print(f"❌ Erro ao iniciar servidor: {e}")
        traceback.print_exc()
        input("Pressione Enter para sair...")

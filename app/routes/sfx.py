"""
Blueprint de biblioteca de efeitos sonoros (SFX).
Extraído de app/server.py.
"""
from flask import Blueprint, request, jsonify, redirect, url_for, send_from_directory, render_template
from app import config
from app.utils import sanitize_filename, list_sfx_files, ALLOWED_AUDIO_EXTENSIONS
from werkzeug.utils import secure_filename
import os

sfx_bp = Blueprint('sfx', __name__)


@sfx_bp.route('/sfx', methods=['GET'])
def sfx_library():
    return render_template('sfx.html', files=list_sfx_files())


@sfx_bp.route('/sfx/upload', methods=['POST'])
def sfx_upload():
    files = request.files.getlist('audio_files')
    saved, rejected = [], []

    if len(files) > 20:
        return jsonify({'error': 'Máximo de 20 arquivos por vez'}), 400

    for f in files:
        if not f or not f.filename:
            continue
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in ALLOWED_AUDIO_EXTENSIONS:
            rejected.append(f.filename)
            continue

        safe_name = sanitize_filename(f.filename)
        if not safe_name:
            rejected.append(f.filename)
            continue

        if len(f.read()) > 50 * 1024 * 1024:
            rejected.append(f.filename)
            f.seek(0)
            continue
        f.seek(0)

        dest = config.SFX_DIR / safe_name
        f.save(dest)
        saved.append(safe_name)

    if rejected:
        print(f"⚠️ Áudios rejeitados: {rejected}")

    return redirect(url_for('sfx.sfx_library'))


@sfx_bp.route('/sfx/delete/<filename>', methods=['POST'])
def sfx_delete(filename):
    safe_name = secure_filename(filename)
    if not safe_name:
        return jsonify({'error': 'Nome inválido'}), 400

    target = config.SFX_DIR / safe_name
    if target.exists() and target.is_file():
        target.unlink()
    return redirect(url_for('sfx.sfx_library'))


@sfx_bp.route('/sfx/file/<filename>')
def sfx_serve(filename):
    safe_name = secure_filename(filename)
    if not safe_name:
        return "Nome inválido", 400

    file_path = config.SFX_DIR / safe_name
    if not file_path.exists():
        return "Arquivo não encontrado", 404

    try:
        file_path.resolve().relative_to(config.SFX_DIR.resolve())
    except ValueError:
        return "Caminho inválido", 400

    return send_from_directory(config.SFX_DIR, safe_name)

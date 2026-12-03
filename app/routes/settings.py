"""
Blueprint de configurações da API (GLM 5.2).
Extraído de app/server.py.
"""
from flask import Blueprint, request, jsonify, render_template, redirect, url_for
from app import config
from app import settings as app_settings
from app.utils import sanitize_input

settings_bp = Blueprint('settings', __name__)


@settings_bp.route('/settings', methods=['GET'])
def settings_page():
    current = app_settings.load_settings()
    return render_template(
        'settings.html',
        model=current['model'],
        masked_api_keys=app_settings.masked_api_keys(),
        api_key_models=current['api_key_models'],
        saved=request.args.get('saved') == '1',
    )


@settings_bp.route('/settings', methods=['POST'])
def settings_save():
    current = app_settings.load_settings()
    new_keys = []
    new_key_models = []
    for i in range(app_settings.MAX_API_KEYS):
        submitted = request.form.get(f'api_key_{i + 1}', '').strip()
        if submitted and not submitted.startswith(('nvapi-', 'sk-')):
            return jsonify({'error': f'Chave {i+1} parece inválida'}), 400
        new_keys.append(submitted or (current['api_keys'][i] if i < len(current['api_keys']) else ''))

        submitted_model = sanitize_input(request.form.get(f'api_key_model_{i + 1}', '').strip())
        new_key_models.append(submitted_model)

    model = sanitize_input(request.form.get('model', '').strip())
    app_settings.save_settings(api_keys=new_keys, model=model or None, api_key_models=new_key_models)

    return redirect(url_for('settings.settings_page', saved=1))

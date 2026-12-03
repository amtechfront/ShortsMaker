"""
Estado compartilhado da aplicação Shorts Maker.

Centraliza o dicionário `jobs` para evitar import circular entre
server.py e os blueprints em app/routes/.
"""
import json
import threading
from pathlib import Path

from app import config

JOBS_FILE = config.PROJECT_DIR / "jobs.json"
JOBS_LOCK = threading.Lock()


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


# Dicionário compartilhado. Preenchido no import do server.py.
jobs = load_jobs()

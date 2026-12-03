"""
Shorts Maker - App package
"""
from app.config import *
from app.transcriber import transcribe
from app.clip_selector import select_clips
from app.subtitles import save_ass_file
from app.renderer import cut_and_reformat
from app.pipeline import process_video
from app.server import create_app

__all__ = [
    'transcribe',
    'select_clips',
    'save_ass_file',
    'cut_and_reformat',
    'process_video',
    'create_app'
]
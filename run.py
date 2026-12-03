#!/usr/bin/env python
"""
Entry point do Shorts Maker.
"""
from app.server import app
import socket

def find_free_port(start_port=5001):
    """Encontra uma porta livre a partir de start_port"""
    port = start_port
    while True:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(('127.0.0.1', port))
                return port
        except OSError:
            port += 1

if __name__ == "__main__":
    port = find_free_port(5001)
    print("=" * 60)
    print("🎬 Shorts Maker - Servidor Local")
    print("=" * 60)
    print(f"🚀 Servidor rodando em: http://localhost:{port}")
    print("📌 Acesse apenas no seu computador")
    print("=" * 60)
    
    # Aumenta o timeout do socket
    import socket
    socket.setdefaulttimeout(600)  # 10 minutos
    
    app.run(
        debug=False,
        host='127.0.0.1',
        port=port,
        use_reloader=False,
        threaded=True
    )
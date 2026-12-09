"""
Point d'entrée : python run.py  →  http://127.0.0.1:5000

En production : servir derrière un reverse proxy HTTPS (nginx) avec
SESSION_COOKIE_SECURE=true et un SECRET_KEY / DEVICE_HMAC_KEY forts.
"""
import os
import socket
import sys

from securehome import create_app


def port_in_use(port: int) -> bool:
    """Vrai si un serveur écoute déjà sur ce port (par ex. un SecureHome oublié dans un autre terminal).
    Sous Windows, deux serveurs peuvent se partager le même port : les requêtes sont alors réparties
    au hasard entre les deux, et les pages s'affichent à moitié (styles manquants, liens cassés)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    if port_in_use(port):
        print(f"\n  SecureHome n'a pas démarré : le port {port} est déjà utilisé.\n"
              f"  Une autre instance tourne probablement déjà (autre terminal). Fermez-la (Ctrl+C dans son\n"
              f"  terminal), ou arrêtez toutes les instances dans PowerShell :\n"
              f"    Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object CommandLine -like '*run.py*'"
              f" | ForEach-Object {{ Stop-Process -Id $_.ProcessId }}\n", file=sys.stderr)
        sys.exit(1)

    app = create_app()
    # HTTPS si un certificat est configuré (SSL_CERT_FILE / SSL_KEY_FILE dans .env)
    cert, key = os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_KEY_FILE")
    ssl_context = (cert, key) if cert and key else None
    from securehome.auth import current_lan_ip
    scheme = "https" if ssl_context else "http"
    print(f"\n  SecureHome sur ce PC        : {scheme}://127.0.0.1:{port}", flush=True)
    if os.environ.get("HOST") == "0.0.0.0" and current_lan_ip():
        print(f"  Depuis un téléphone (Wi-Fi) : {scheme}://{current_lan_ip()}:{port}\n")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=port,
            debug=False, use_reloader=False, threaded=True, ssl_context=ssl_context)
else:
    app = create_app()     # importé par gunicorn (déploiement) : « run:app »

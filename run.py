"""
Point d'entrée : python run.py  →  http://127.0.0.1:5000

En production : servir derrière un reverse proxy HTTPS (nginx) avec
SESSION_COOKIE_SECURE=true et un SECRET_KEY / DEVICE_HMAC_KEY forts.
"""
import os

from securehome import create_app

app = create_app()

if __name__ == "__main__":
    # HTTPS si un certificat est configuré (SSL_CERT_FILE / SSL_KEY_FILE dans .env)
    cert, key = os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_KEY_FILE")
    ssl_context = (cert, key) if cert and key else None
    from securehome.auth import current_lan_ip
    port, scheme = int(os.environ.get("PORT", 5000)), "https" if ssl_context else "http"
    print(f"\n  SecureHome sur ce PC        : {scheme}://127.0.0.1:{port}", flush=True)
    if os.environ.get("HOST") == "0.0.0.0" and current_lan_ip():
        print(f"  Depuis un téléphone (Wi-Fi) : {scheme}://{current_lan_ip()}:{port}\n")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)),
            debug=False, use_reloader=False, threaded=True, ssl_context=ssl_context)

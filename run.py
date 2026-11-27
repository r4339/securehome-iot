"""
Point d'entrée : python run.py  →  http://127.0.0.1:5000

En production : servir derrière un reverse proxy HTTPS (nginx) avec
SESSION_COOKIE_SECURE=true et un SECRET_KEY / DEVICE_HMAC_KEY forts.
"""
import os

from securehome import create_app

app = create_app()

if __name__ == "__main__":
    # use_reloader=False : évite de démarrer deux fois le thread des dispositifs.
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)),
            debug=False, use_reloader=False, threaded=True)

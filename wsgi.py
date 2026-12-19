import os

from werkzeug.middleware.proxy_fix import ProxyFix

from app.factory import createApp

if len(os.environ.get("SECRET_KEY", "")) < 32:
    raise RuntimeError("Set SECRET_KEY to a random value of at least 32 characters.")

app = createApp()
app.config["SESSION_COOKIE_SECURE"] = True

proxies = int(os.environ.get("proxies", "0"))
if proxies:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies)

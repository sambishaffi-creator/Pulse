"""Serve the built React app from the Flask process (optional).

With SERVE_FRONTEND=true and a built `dist` folder, one service answers both the pages
and the /api calls. That keeps the browser on a single origin (so the login cookie just
works, with no CORS or proxy setup) and needs only one web service instead of two.
Locally and with Docker Compose the nginx container does this job instead.
"""
import os

from flask import jsonify, send_from_directory

# Same policy the nginx container sends (frontend/nginx.conf).
CSP = ("default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; "
       "script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https://res.cloudinary.com https://*.amazonaws.com; font-src 'self' data:; "
       "connect-src 'self'; worker-src 'self' blob:; manifest-src 'self';")


def register_frontend(app):
    dist = app.config.get("FRONTEND_DIST") or ""
    if not app.config.get("SERVE_FRONTEND") or not os.path.isfile(os.path.join(dist, "index.html")):
        return False
    root = os.path.realpath(dist)

    def respond(relative, cache):
        response = send_from_directory(root, relative, max_age=None)
        response.headers["Cache-Control"] = cache
        response.headers["Content-Security-Policy"] = CSP
        return response

    @app.route("/", defaults={"path": ""})
    @app.route("/<path:path>")
    def single_page_app(path):
        if path == "api" or path.startswith("api/"):
            return jsonify({"error": "Not found."}), 404              # unknown API URLs must never return HTML
        candidate = os.path.realpath(os.path.join(root, path))
        if path and candidate.startswith(root + os.sep) and os.path.isfile(candidate):
            # Files under /assets/ have a content hash in their name, so they can be cached for a year.
            if path.startswith("assets/"):
                return respond(path, "public, max-age=31536000, immutable")
            return respond(path, "no-cache")                          # sw.js, manifest, icons: always revalidate
        if "." in path.rsplit("/", 1)[-1]:
            return jsonify({"error": "Not found."}), 404              # a missing file, not a page route
        return respond("index.html", "no-cache")                      # a page route: the React app decides

    return True

"""
Serves uploaded avatar images.

This route is deliberately NOT behind @login_required: an <img src="..."> 
tag in the browser cannot attach an Authorization: Bearer header, so a
JWT-protected route would never actually load in an <img> element. Avatars
are treated as low-sensitivity, "public-if-you-know-the-URL" assets (the
same approach most consumer apps take), and the random UUID filename
assigned on upload (see app/services/avatar_service.py) means the URL
can't be guessed. Do not store anything sensitive in an avatar filename.
"""
import os
from flask import Blueprint, current_app, send_from_directory, abort

avatars_bp = Blueprint("avatars", __name__, url_prefix="/api/avatars")


@avatars_bp.get("/<path:filename>")
def get_avatar(filename):
    folder = current_app.config["AVATAR_FOLDER"]
    # send_from_directory already guards against path traversal (e.g.
    # "../../etc/passwd"), but we double-check the resolved path stays
    # inside the intended folder as defence-in-depth.
    safe_path = os.path.normpath(os.path.join(folder, filename))
    if not safe_path.startswith(os.path.normpath(folder)):
        abort(404)
    if not os.path.exists(safe_path):
        abort(404)
    return send_from_directory(folder, filename, max_age=86400)

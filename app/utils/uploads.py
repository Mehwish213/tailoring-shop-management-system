"""Safe image uploads: type, size and real file-content checks."""
import os
import uuid

from flask import current_app
from werkzeug.utils import secure_filename

SIGNATURES = {
    "png": [b"\x89PNG\r\n\x1a\n"],
    "jpg": [b"\xff\xd8\xff"],
    "jpeg": [b"\xff\xd8\xff"],
    "gif": [b"GIF87a", b"GIF89a"],
    "webp": [b"RIFF"],
}


class UploadError(ValueError):
    pass


def save_image(file_storage, subfolder):
    """Validate and save one image. Returns the path to store in the database."""
    name = secure_filename(file_storage.filename or "")
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in current_app.config["ALLOWED_IMAGE_EXTENSIONS"]:
        raise UploadError("Only PNG, JPG, GIF or WEBP images are allowed.")

    head = file_storage.read(12)
    file_storage.seek(0, os.SEEK_END)
    size = file_storage.tell()
    file_storage.seek(0)
    if size > current_app.config["MAX_IMAGE_BYTES"]:
        raise UploadError("Each image must be smaller than 5 MB.")
    valid_signature = (head.startswith(b"RIFF") and head[8:12] == b"WEBP"
                       if ext == "webp" else any(head.startswith(sig) for sig in SIGNATURES[ext]))
    if size == 0 or not valid_signature:
        raise UploadError("File content does not look like a valid image.")

    folder = os.path.join(current_app.config["UPLOAD_FOLDER"], subfolder)
    os.makedirs(folder, exist_ok=True)
    unique = "%s.%s" % (uuid.uuid4().hex, ext)
    file_storage.save(os.path.join(folder, unique))
    return "uploads/%s/%s" % (subfolder, unique)       # used with url_for('static', ...)


def save_many(file_list, subfolder):
    """Save every non-empty file in a list. Returns list of stored paths."""
    return [save_image(f, subfolder) for f in file_list if f and f.filename]

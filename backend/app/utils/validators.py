import re

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def is_valid_email(email: str) -> bool:
    return bool(email) and bool(EMAIL_RE.match(email.strip()))


_COMMON_PASSWORDS = {
    "password1", "password123", "password12", "passw0rd", "passw0rd1", "12345678a", "123456789a", "a12345678",
    "qwerty123", "qwerty12345", "abc12345", "abcd1234", "iloveyou1", "welcome1", "welcome123", "admin123",
    "letmein123", "monkey123", "dragon123", "football1", "sunshine1", "princess1", "studypulse1", "student123",
    "changeme123", "p@ssw0rd", "p@ssword1", "1q2w3e4r", "zaq12wsx", "kenya2024", "kenya2025", "nairobi123",
}


def is_valid_password(password: str) -> (bool, str):
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters long."
    # bcrypt only uses the first 72 bytes; accepting more would silently ignore the rest.
    if len(password.encode("utf-8")) > 72:
        return False, "Password must be at most 72 characters long."
    if not re.search(r"[A-Za-z]", password) or not re.search(r"[0-9]", password):
        return False, "Password must contain at least one letter and one number."
    if password.lower() in _COMMON_PASSWORDS:
        return False, "That password is too common. Please choose a less predictable one."
    if _is_breached(password):
        return False, "That password has appeared in known data breaches. Please choose a different one."
    return True, ""


def _is_breached(password: str) -> bool:
    """Have I Been Pwned range check (k-anonymity): only the first 5 characters of the
    password's SHA-1 are sent, never the password. Fails OPEN on any error so an
    outage cannot block sign-ups. Controlled by PASSWORD_BREACH_CHECK (default off in
    tests, on in production config)."""
    import hashlib
    try:
        from flask import current_app
        if not current_app.config.get("PASSWORD_BREACH_CHECK", False):
            return False
        import requests
        digest = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()
        prefix, suffix = digest[:5], digest[5:]
        resp = requests.get(f"https://api.pwnedpasswords.com/range/{prefix}", timeout=2,
                            headers={"Add-Padding": "true", "User-Agent": "StudyPulse-password-check"})
        if resp.status_code != 200:
            return False
        for line in resp.text.splitlines():
            tail, _, count = line.partition(":")
            if tail.strip() == suffix and int(count.strip() or 0) > 0:
                return True
        return False
    except Exception:  # noqa: BLE001 - never block a password change because the check failed
        return False


def allowed_file(filename: str, allowed_extensions) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in allowed_extensions


def sanitize_filename(filename: str) -> str:
    """Return a safe display name; storage never uses the client filename."""
    import os
    import unicodedata
    name = unicodedata.normalize("NFKC", os.path.basename(filename or ""))
    name = "".join(ch for ch in name if ch.isprintable() and ch not in "\x00\r\n")
    return name[:255] or "uploaded_file"


def text_field(value, max_len):
    """Return (stripped_text, error). Rejects non-strings and over-long values
    so a bad payload becomes HTTP 400 instead of a database error (HTTP 500)."""
    if value is None:
        return "", None
    if not isinstance(value, str):
        return "", "must be text"
    cleaned = value.strip()
    if len(cleaned) > max_len:
        return cleaned, f"must be {max_len} characters or fewer"
    return cleaned, None


def coerce_id(value):
    """A database id taken from a JSON body.

    Returns None when absent, the int when valid, and -1 (which can never match a
    row, so lookups give a clean "not found") for anything else: text, floats,
    booleans, negative or out-of-range numbers. This keeps bad input from reaching
    the database as a type error.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return -1
    try:
        number = int(str(value).strip())
    except ValueError:
        return -1
    return number if 0 < number <= 2_147_483_647 else -1

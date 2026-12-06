"""Versioned stdlib password hashing until the pinned runtime can adopt Argon2."""
import base64
import hashlib
import hmac
import os


ITERATIONS = 600_000


def _encode(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _decode(data):
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def hash_password(password: str):
    if len(password) < 12:
        raise ValueError("password must be at least 12 characters")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${_encode(salt)}${_encode(digest)}"


def verify_password(password: str, encoded: str):
    try:
        algorithm, iteration_text, salt_text, digest_text = encoded.split("$")
        iterations = int(iteration_text)
        if algorithm != "pbkdf2_sha256" or not 100_000 <= iterations <= 2_000_000:
            return False
        salt, expected = _decode(salt_text), _decode(digest_text)
        if len(salt) != 16 or len(expected) != 32:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


DUMMY_HASH = hash_password("invalid-example-password-never-used")

import hashlib
import os
import time
from secrets import compare_digest, token_hex

from fastapi import HTTPException


def derive(password, salt):
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600000)
    return salt + ":" + digest.hex()


def revision(db):
    with db() as conn:
        return conn.execute("SELECT revision FROM admin_auth WHERE id=1").fetchone()[0]


def limit(conn, request):
    # Vercel sets x-vercel-forwarded-for. Keep only a digest of the address.
    address = request.headers.get("x-vercel-forwarded-for") or request.client.host
    key = hashlib.sha256((request.url.path + ":" + address).encode()).hexdigest()
    now = int(time.time())
    conn.execute("DELETE FROM auth_attempts WHERE window_start <= %s", (now-600,))
    count = conn.execute("""
        INSERT INTO auth_attempts(bucket, window_start, attempts) VALUES (%s,%s,1)
        ON CONFLICT(bucket) DO UPDATE SET attempts=auth_attempts.attempts+1
        RETURNING attempts
    """, (key, now)).fetchone()[0]
    if count > 10:
        raise HTTPException(429, "Terlalu banyak percobaan. Coba lagi dalam 10 menit.")
    return key


def authenticate(db, request, username, password):
    with db() as conn:
        key = limit(conn, request)
        if username != "admin" or not 1 <= len(password) <= 128:
            return None
        version, stored = conn.execute("SELECT revision,password_hash FROM admin_auth WHERE id=1").fetchone()
        if stored is None:
            valid = compare_digest(password.encode(), os.environ["ADMIN_PASSWORD"].encode())
        else:
            valid = compare_digest(stored, derive(password, stored.split(":")[0]))
        if valid:
            conn.execute("DELETE FROM auth_attempts WHERE bucket=%s", (key,))
            return version


def recovery_codes():
    codes = os.environ.get("RECOVERY_CODES", "").split()
    if not codes or any(len(c) < 20 for c in codes):
        return []
    return codes


def parse_recovery_input(raw, codes):
    # Accept one token or the exact Vercel value, never arbitrary lists of guesses.
    if len(raw) > 512:
        return []
    value = raw.strip().removeprefix("RECOVERY_CODES=").strip().strip(chr(34) + chr(39))
    value = "".join(value.split())
    if not value or not codes:
        return []
    if compare_digest(value.encode(), "".join(codes).encode()):
        return codes
    return [c for c in codes if compare_digest(value.encode(), c.encode())]


def recover(db, request, code, password, confirmation):
    with db() as conn:
        key = limit(conn, request)
        if not 15 <= len(password) <= 128 or not password.strip():
            return "Gunakan 15 sampai 128 karakter untuk kata sandi."
        if password != confirmation:
            return "Konfirmasi kata sandi belum cocok."
        invalid = "Kode pemulihan salah atau sudah digunakan."
        codes = recovery_codes()
        if not codes:
            return "Pemulihan belum dikonfigurasi. Hubungi pengelola IRMADA."
        candidates = parse_recovery_input(code, codes)
        if not candidates:
            return "Kode salah. Salin nilai RECOVERY_CODES dari proyek irmada di Vercel."
        for candidate in candidates:
            digest = hashlib.sha256(candidate.encode()).hexdigest()
            used = conn.execute("""
                INSERT INTO used_recovery_codes(digest) VALUES (%s)
                ON CONFLICT DO NOTHING RETURNING digest
            """, (digest,)).fetchone()
            if used:
                break
        else:
            return invalid
        conn.execute("UPDATE admin_auth SET password_hash=%s, revision=revision+1 WHERE id=1",
                     (derive(password, token_hex(16)),))
        conn.execute("DELETE FROM auth_attempts WHERE bucket=%s", (key,))

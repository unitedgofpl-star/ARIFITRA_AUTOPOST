"""Segel (enkripsi) sederhana dengan pustaka bawaan Python.

Dipakai supaya isi pesan Telegram dan data kop tidak terbaca di repo publik
atau di log GitHub Actions. Kuncinya HOOK_KEY (sama dengan di Cloudflare).
Skema: aliran kunci HMAC-SHA256 (mode counter) + tag HMAC 16 byte.
Harus identik dengan fungsi seal() di cloudflare/worker.js.
"""
import base64
import hashlib
import hmac
import os


def _key(key=None):
    k = (key or os.environ.get("HOOK_KEY", "")).strip()
    if not k:
        raise RuntimeError("Secret HOOK_KEY belum diisi di GitHub (harus sama dengan HOOK_KEY di Cloudflare).")
    return k.encode()


def _stream(key, nonce, n):
    out, i = bytearray(), 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
        i += 1
    return bytes(out[:n])


def seal(data, key=None):
    k = _key(key)
    if isinstance(data, str):
        data = data.encode()
    nonce = os.urandom(16)
    ct = bytes(a ^ b for a, b in zip(data, _stream(k, nonce, len(data))))
    tag = hmac.new(k, nonce + ct + b"M", hashlib.sha256).digest()[:16]
    b = lambda x: base64.b64encode(x).decode()
    return f"v1.{b(nonce)}.{b(ct)}.{b(tag)}"


def unseal(text, key=None):
    k = _key(key)
    v, n, c, t = text.strip().split(".")
    if v != "v1":
        raise ValueError("format segel tidak dikenal")
    nonce, ct, tag = (base64.b64decode(x) for x in (n, c, t))
    if not hmac.compare_digest(tag, hmac.new(k, nonce + ct + b"M", hashlib.sha256).digest()[:16]):
        raise ValueError("segel tidak cocok: HOOK_KEY di GitHub berbeda dengan di Cloudflare")
    return bytes(a ^ b for a, b in zip(ct, _stream(k, nonce, len(ct))))

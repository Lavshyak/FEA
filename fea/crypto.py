from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .errors import unauthenticated

TOKEN_RE = re.compile(r"^fea_(act|ctl)_(\d+)_([0-9a-f]{64})$")
_AAD = b"fea-forgejo-cookie-v1"


def generate_secret() -> str:
    return secrets.token_hex(32)  # 256 bits, no underscores


def build_token(kind: str, token_id: int, secret: str) -> str:
    prefix = "act" if kind == "action" else "ctl"
    return f"fea_{prefix}_{token_id}_{secret}"


def parse_token(token: str) -> tuple[str, int, str]:
    m = TOKEN_RE.match(token or "")
    if not m:
        raise unauthenticated("Invalid FEA token")
    plane, token_id, secret = m.groups()
    kind = "action" if plane == "act" else "control"
    return kind, int(token_id), secret


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def encrypt_json(key: bytes, payload: Any) -> str:
    if len(key) != 32:
        raise ValueError("AES-GCM key must be 32 bytes")
    nonce = os.urandom(12)
    plaintext = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, _AAD)
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def decrypt_json(key: bytes, token: str) -> Any:
    if len(key) != 32:
        raise ValueError("AES-GCM key must be 32 bytes")
    raw = base64.b64decode(token.encode("ascii"))
    if len(raw) < 12 + 16:
        raise ValueError("Invalid ciphertext")
    nonce, ciphertext = raw[:12], raw[12:]
    plaintext = AESGCM(key).decrypt(nonce, ciphertext, _AAD)
    return json.loads(plaintext.decode("utf-8"))

"""Ed25519 key management, canonical QR payload signing, and offline-compatible verification."""

from __future__ import annotations

import argparse
import base64
import json
import time
from pathlib import Path
from typing import Any, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from app.core.config import get_settings


class QrVerificationError(Exception):
    """Raised when a QR payload signature, structure, or expiration check fails."""


def _private_key_from_b64(b64_str: str) -> Ed25519PrivateKey:
    raw = base64.b64decode(b64_str.strip(), validate=True)
    return Ed25519PrivateKey.from_private_bytes(raw)


def _private_key_to_b64(priv: Ed25519PrivateKey) -> str:
    raw = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return base64.b64encode(raw).decode("ascii")


def _public_key_to_b64(pub: Ed25519PublicKey) -> str:
    raw = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return base64.b64encode(raw).decode("ascii")


def _public_key_to_pem(pub: Ed25519PublicKey) -> str:
    return pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")


def load_or_init_ed25519_private_key() -> Ed25519PrivateKey:
    """Load Ed25519 private key from .env or secure local file outside git, generating on first setup."""
    settings = get_settings()
    if settings.ed25519_private_key_b64:
        return _private_key_from_b64(settings.ed25519_private_key_b64)

    key_path = Path(settings.ed25519_private_key_file)
    if key_path.exists():
        content = key_path.read_text(encoding="utf-8").strip()
        if content:
            return _private_key_from_b64(content)

    # First-time setup: generate keypair and persist outside git
    priv = Ed25519PrivateKey.generate()
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text(_private_key_to_b64(priv), encoding="utf-8")
    return priv


def get_ed25519_public_key_info() -> dict[str, str]:
    """Return active Ed25519 public key in raw Base64 (32 bytes) and SPKI PEM formats."""
    priv = load_or_init_ed25519_private_key()
    pub = priv.public_key()
    return {
        "algorithm": "Ed25519",
        "key_format": "raw-32byte-base64",
        "public_key_b64": _public_key_to_b64(pub),
        "public_key_pem": _public_key_to_pem(pub),
    }


def canonical_qr_bytes(payload_without_sig: dict[str, Any]) -> bytes:
    """Serialize unsigned QR payload deterministically for Ed25519 signing/verification."""
    return json.dumps(
        payload_without_sig,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def sign_qr_payload(payload_without_sig: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Sign a compact QR payload with Ed25519 and return (signed_dict, compact_json_str)."""
    unsigned = {k: v for k, v in payload_without_sig.items() if k != "sig"}
    priv = load_or_init_ed25519_private_key()
    sig_bytes = priv.sign(canonical_qr_bytes(unsigned))
    signed = dict(unsigned)
    signed["sig"] = base64.b64encode(sig_bytes).decode("ascii")
    # Sort keys in emitted JSON as well so canonical bytes & raw string share deterministic order
    compact_json = json.dumps(signed, sort_keys=True, separators=(",", ":"))
    return json.loads(compact_json), compact_json


def verify_qr_payload(
    qr_payload: dict[str, Any] | str,
    *,
    public_key_b64: Optional[str] = None,
    check_expiry: bool = True,
    now_ts: Optional[int] = None,
) -> dict[str, Any]:
    """Verify Ed25519 signature, payload structure, and expiration timestamp."""
    if isinstance(qr_payload, str):
        try:
            parsed = json.loads(qr_payload)
        except json.JSONDecodeError as exc:
            raise QrVerificationError("QR payload is not valid JSON.") from exc
    elif isinstance(qr_payload, dict):
        parsed = dict(qr_payload)
    else:
        raise QrVerificationError("QR payload must be a JSON object or JSON string.")

    if not isinstance(parsed, dict):
        raise QrVerificationError("QR payload must decode to a JSON object.")

    sig_b64 = parsed.get("sig")
    if not isinstance(sig_b64, str) or not sig_b64.strip():
        raise QrVerificationError("Missing Ed25519 signature ('sig') in QR payload.")

    try:
        sig_bytes = base64.b64decode(sig_b64.strip(), validate=True)
    except Exception as exc:
        raise QrVerificationError("Malformed Base64 signature in QR payload.") from exc

    if len(sig_bytes) != 64:
        raise QrVerificationError("Invalid Ed25519 signature length.")

    if public_key_b64:
        try:
            pub_raw = base64.b64decode(public_key_b64.strip(), validate=True)
            pub_key = Ed25519PublicKey.from_public_bytes(pub_raw)
        except Exception as exc:
            raise QrVerificationError("Invalid Ed25519 public key.") from exc
    else:
        pub_key = load_or_init_ed25519_private_key().public_key()

    unsigned = {k: v for k, v in parsed.items() if k != "sig"}
    try:
        pub_key.verify(sig_bytes, canonical_qr_bytes(unsigned))
    except InvalidSignature as exc:
        raise QrVerificationError("QR signature verification failed (tampered or untrusted payload).") from exc

    if check_expiry:
        exp = parsed.get("exp")
        if not isinstance(exp, (int, float)):
            raise QrVerificationError("Missing or invalid 'exp' timestamp in QR payload.")
        current_ts = now_ts if now_ts is not None else int(time.time())
        if int(exp) < current_ts:
            raise QrVerificationError("QR pass has expired.")

    return parsed


def init_keys_into_env(env_path: Optional[Path] = None) -> tuple[str, str]:
    """Generate an Ed25519 keypair and persist into .env (outside git)."""
    priv = Ed25519PrivateKey.generate()
    priv_b64 = _private_key_to_b64(priv)
    pub_b64 = _public_key_to_b64(priv.public_key())

    target = env_path or (Path(__file__).resolve().parents[2] / ".env")
    if target.exists():
        lines = target.read_text(encoding="utf-8").splitlines()
        out_lines: list[str] = []
        seen_priv = False
        seen_pub = False
        for line in lines:
            if line.startswith("ED25519_PRIVATE_KEY_B64="):
                out_lines.append(f"ED25519_PRIVATE_KEY_B64={priv_b64}")
                seen_priv = True
            elif line.startswith("ED25519_PUBLIC_KEY_B64="):
                out_lines.append(f"ED25519_PUBLIC_KEY_B64={pub_b64}")
                seen_pub = True
            else:
                out_lines.append(line)
        if not seen_priv:
            out_lines.append(f"ED25519_PRIVATE_KEY_B64={priv_b64}")
        if not seen_pub:
            out_lines.append(f"ED25519_PUBLIC_KEY_B64={pub_b64}")
        target.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    else:
        target.write_text(
            f"ED25519_PRIVATE_KEY_B64={priv_b64}\nED25519_PUBLIC_KEY_B64={pub_b64}\n",
            encoding="utf-8",
        )
    return priv_b64, pub_b64


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize Ed25519 keypair for EV FleetOS QR signing.")
    parser.add_argument("--init-keys", action="store_true", help="Generate and write Ed25519 keys to .env")
    args = parser.parse_args()
    if args.init_keys:
        _, pub = init_keys_into_env()
        print(f"Generated Ed25519 keypair into .env (public_key_b64={pub})")


if __name__ == "__main__":
    main()

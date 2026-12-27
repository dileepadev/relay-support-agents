"""The ES256 key pair that signs agent tokens (design §8.3, #155).

The agent API signs each token with the private key (`MCP_TOKEN_PRIVATE_KEY`); the MCP server
holds only the public key (`MCP_TOKEN_PUBLIC_KEY`), so it can check tokens but never mint one.
Keys are PEM text: a PKCS#8 P-256 private key and its SubjectPublicKeyInfo public key. A `\\n`
written in place of a line break, as in a one-line `.env` value, is read as one.

`make token-keys` prints a new pair as `.env` lines; tests, evals and the load test make their
own pair with `generate_key_pair`. No private key is ever committed.

SECURITY-SENSITIVE (AGENTS.md, CODEOWNERS): a change here needs a line-by-line human review.
"""

import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

CURVE = ec.SECP256R1  # ES256 is ECDSA on P-256 with SHA-256


def generate_key_pair() -> tuple[str, str]:
    """A new key pair as PEM text: (private key, public key)."""
    private = ec.generate_private_key(CURVE())
    private_pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return private_pem.decode("ascii"), public_pem(private.public_key())


def public_pem(key: ec.EllipticCurvePublicKey) -> str:
    """A public key as PEM text."""
    return key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode("ascii")


def load_private_key(pem: str) -> ec.EllipticCurvePrivateKey:
    """The signing key, or ValueError unless it is an unencrypted P-256 private key."""
    try:
        key = serialization.load_pem_private_key(_pem_bytes(pem), password=None)
    except (ValueError, TypeError) as error:
        raise ValueError("MCP_TOKEN_PRIVATE_KEY is not a PEM private key") from error
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, CURVE):
        raise ValueError("MCP_TOKEN_PRIVATE_KEY must be a P-256 (ES256) key")
    return key


def load_public_key(pem: str) -> ec.EllipticCurvePublicKey:
    """The verification key, or ValueError unless it is a P-256 public key."""
    try:
        key = serialization.load_pem_public_key(_pem_bytes(pem))
    except (ValueError, TypeError) as error:
        raise ValueError("MCP_TOKEN_PUBLIC_KEY is not a PEM public key") from error
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, CURVE):
        raise ValueError("MCP_TOKEN_PUBLIC_KEY must be a P-256 (ES256) key")
    return key


def env_line(name: str, pem: str) -> str:
    """`NAME="..."` with the line breaks written as `\\n`, for a `.env` file."""
    return f'{name}="{pem.strip().replace(chr(10), chr(92) + "n")}"'


def _pem_bytes(pem: str) -> bytes:
    return pem.replace("\\n", "\n").strip().encode("ascii")


def main() -> None:
    """Write a new key pair to stdout as `.env` lines (`make token-keys`)."""
    private, public = generate_key_pair()
    lines = (env_line("MCP_TOKEN_PRIVATE_KEY", private), env_line("MCP_TOKEN_PUBLIC_KEY", public))
    sys.stdout.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()

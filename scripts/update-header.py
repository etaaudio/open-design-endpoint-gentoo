"""The first 116 bytes of an ETA update file, which its signature covers (eta-protocol/docs/update.md), to stdout.

    update-header.py <board> <version> <public key, PEM> <system file>"""
import base64
import hashlib
import re
import struct
import sys
from pathlib import Path

board, version, pem, system = sys.argv[1:]
version = version.removeprefix("v")
if not re.fullmatch(r"\d+\.\d+\.\d+(-beta\.\d+)?", version):
    sys.exit(f"not a release's version: {version}")
der = base64.b64decode("".join(x for x in Path(pem).read_text().splitlines() if not x.startswith("-")))
if len(der) != 44:                       # an Ed25519 public key; the raw key is the last 32 bytes
    sys.exit(f"{pem}: not an Ed25519 public key")
with open(system, "rb") as f:
    digest = hashlib.file_digest(f, "sha256").digest()
sys.stdout.buffer.write(struct.pack("<8s16s16s32sI32s8s", b"ETAUPD\0\1", b"ode-os", board.encode(), version.encode(),
                                    Path(system).stat().st_size, digest, der[-32:][:8]))

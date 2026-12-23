#!/usr/bin/env python3
import os

os.chdir('D:\\A\\HCSP')

# Write licensing.py in parts
part1 = '''from __future__ import annotations
import hashlib
import hmac as hmac_mod
from . import auth_config
from .paths import LICENSE_FILE

SIG_ALGO_ED25519 = "ed25519"
SIG_ALGO_HMAC = "hmac"

CRYPTOGRAPHY_AVAILABLE = True
try:
    from cryptography.hazmat.primitives.asymmetric import ed25519 as _ed25519
    from cryptography.hazmat.primitives.serialization import Encoding
except ImportError:
    CRYPTOGRAPHY_AVAILABLE = False

'''

with open('app/core/licensing.py', 'w', encoding='utf-8') as f:
    f.write(part1)

print("Part 1 written")
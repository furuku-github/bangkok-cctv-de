"""R2 connectivity check (make r2-check). Never prints a key; never writes the landing bucket.

1. list the lake bucket       2. list the landing bucket (read only)
3. put + read + delete one object under lake/_smoke/
"""
from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone

from src import r2


def step(name: str, fn) -> bool:
    try:
        detail = fn()
        print(f"✅ {name}" + (f": {detail}" if detail else ""))
        return True
    except Exception as e:  # report and go on; messages from botocore carry no credentials
        print(f"❌ {name}: {type(e).__name__}: {str(e)[:200]}")
        return False


def main() -> int:
    if not r2.enabled():
        print(f"❌ {r2.skip_reason()}")
        return 1
    s3 = r2.client()
    lake, landing = r2.lake_bucket(), r2.landing_bucket()
    ok = [step(f"list {lake}", lambda: f"{len(r2.list_keys(s3=s3))} objects")]
    if landing:
        ok.append(step(f"list {landing} (read only)", lambda: f"{len(r2.list_keys(bucket=landing, s3=s3))} objects"))
    else:
        print("⚠️  R2_LANDING_BUCKET not set; landing not checked")

    key = f"{r2.SMOKE_PREFIX}{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_{uuid.uuid4().hex[:8]}.txt"
    body = b"r2 smoke test"

    def roundtrip():
        r2.put_bytes(body, key, "text/plain", s3)
        if r2.get_bytes(key, s3=s3) != body:
            raise r2.R2Error("read back differs")
        r2.delete_smoke(key, s3)
        if r2.exists(key, s3=s3):
            raise r2.R2Error("object still there after delete")
        return key

    ok.append(step(f"put/get/delete in {lake}/{r2.SMOKE_PREFIX}", roundtrip))
    return 0 if all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())

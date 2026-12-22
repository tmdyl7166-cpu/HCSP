from pathlib import Path
from app.core import model_download
import tempfile

# Create temp dir and file
tmp = Path(tempfile.mkdtemp(prefix="hcsp_test_"))
file = tmp / "weights.bin"
file.write_bytes(b"fake-model-weights")

digest = model_download._sha256_file(file)
print("digest:", digest)

# Create manifest without hash_source (like the test does)
manifest = {"weights.bin": {"sha256": digest, "size": file.stat().st_size}}
manifest_path = model_download.manifest_path("本地YL模型1")
manifest_path.parent.mkdir(parents=True, exist_ok=True)
manifest_path.write_text(str(manifest), "utf-8")

# Now test verify
ok, msg = model_download.verify("本地YL模型1", require_hash=True)
print("ok:", ok)
print("msg:", msg)
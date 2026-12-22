import tempfile
from pathlib import Path
from app.core import model_download

# Create temp dir structure matching the model
tmp = Path(tempfile.mkdtemp(prefix="hcsp_test_"))
flux_dir = tmp / "flux_klein_4b"
flux_dir.mkdir()

# Create a model file
file = flux_dir / "flux2_klein_4b.safetensors"
file.write_bytes(b"fake-model-weights")

digest = model_download._sha256_file(file)
print("digest:", digest)

# Create manifest without hash_source (like the test does)
# The model expects files: (("flux2_klein_4b/flux2_klein_4b.safetensors", ...),)
manifest = {"flux2_klein_4b.safetensors": {"sha256": digest, "size": file.stat().st_size}}

# Save manifest to the model's expected location
# Need to patch model_dir to point to our temp dir
original_model_dir = model_download.model_dir
model_download.model_dir = lambda key: flux_dir if key == "本地YL模型1" else original_model_dir(key)

manifest_path = model_download.manifest_path("本地YL模型1")
manifest_path.parent.mkdir(parents=True, exist_ok=True)
manifest_path.write_text(str(manifest), "utf-8")

# Now test verify with require_hash=True
ok, msg = model_download.verify("本地YL模型1", require_hash=True)
print("ok with require_hash=True (no hash_source):", ok)
print("msg:", msg)

# Now test with hash_source set
manifest2 = {"flux2_klein_4b.safetensors": {"sha256": digest, "size": file.stat().st_size, "hash_source": "trusted_catalog"}}
manifest_path2 = model_download.manifest_path("本地YL模型1")
manifest_path2.parent.mkdir(parents=True, exist_ok=True)
manifest_path2.write_text(str(manifest2), "utf-8")

ok2, msg2 = model_download.verify("本地YL模型1", require_hash=True)
print("ok with require_hash=True (hash_source=trusted_catalog):", ok2)
print("msg2:", msg2)

# Restore
model_download.model_dir = original_model_dir
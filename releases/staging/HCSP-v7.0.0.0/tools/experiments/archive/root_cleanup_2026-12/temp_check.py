from pathlib import Path
import os

models_dir = Path("D:/A/HCSP/Models")
print("Model files:")
for f in sorted(models_dir.rglob("*")):
    if f.is_file():
        print(f"  {f.relative_to(models_dir)}: exists={f.exists()}, size={f.stat().st_size if f.exists() else 0}")

print("\nSpecific files:")
emap = models_dir / "inswapper_emap.npy"
print(f"inswapper_emap.npy: exists={emap.exists()}, size={emap.stat().st_size if emap.exists() else 0}")

yunet = models_dir / "face_detection_yunet_2023mar.onnx"
print(f"face_detection_yunet_2023mar.onnx: exists={yunet.exists()}, size={yunet.stat().st_size if yunet.exists() else 0}")

arcface = models_dir / "insightface" / "arcface_w600k_r50.onnx"
print(f"arcface_w600k_r50.onnx: exists={arcface.exists()}, size={arcface.stat().st_size if arcface.exists() else 0}")

inswapper = models_dir / "inswapper_128.onnx"
print(f"inswapper_128.onnx: exists={inswapper.exists()}, size={inswapper.stat().st_size if inswapper.exists() else 0}")

gfpgan = models_dir / "gfpgan_1.4.onnx"
print(f"gfpgan_1.4.onnx: exists={gfpgan.exists()}, size={gfpgan.stat().st_size if gfpgan.exists() else 0}")
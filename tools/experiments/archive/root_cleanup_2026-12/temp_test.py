import sys
sys.path.insert(0, ".")
from app.core import models
print("MODEL_ITEMS:")
for m in models.MODEL_ITEMS:
    print(f"  {m.key}: required={m.required}, path={m.path}, expect={m.expect}")
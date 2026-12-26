import sys
sys.path.insert(0, ".")
from app.core import models
from app.core import model_manager
print("is_installed checks:")
for m in models.MODEL_ITEMS:
    installed = models.is_installed(m)
    print(f"  {m.key}: is_installed={installed}")
    
print("\ninventory:")
inv = models.inventory()
print(f"  Total items: {len(inv)}")
for item in inv:
    print(f"  {item.get('name', 'unknown')}: ready={item.get('ready', 'N/A')}, required={item.get('required', 'N/A')}, size_mb={item.get('size_mb', 'N/A')}")

print("\nModelManager describe:")
for m in models.MODEL_ITEMS:
    desc = model_manager.manager.describe(m.key)
    print(f"  {m.key}: describe={desc}")
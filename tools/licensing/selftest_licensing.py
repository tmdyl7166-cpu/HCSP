import sys
sys.path.insert(0, 'd:\\A\\HCSP\\app')
from app.core import licensing
print("licensing module dir:", dir(licensing))
print("license_status:", licensing.license_status if hasattr(licensing, 'license_status') else 'NOT FOUND')
print("ensure_licensed:", licensing.ensure_licensed if hasattr(licensing, 'ensure_licensed') else 'NOT FOUND')
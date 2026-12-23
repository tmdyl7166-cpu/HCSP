import sys
import os
sys.path.insert(0, 'd:\\A\\HCSP\\app')
from app.core import licensing
result = licensing.license_status()
print("license_status result:", result)
from pathlib import Path
from dataclasses import dataclass

# Simulate the test_runner.py location
file_path = Path(__file__).resolve()
print(f"File location: {file_path}")

parents = file_path.parents
for i, p in enumerate(parents):
    print(f"parents[{i}]: {p}")

# The test_runner.py is at HCSP/tools/test_runner.py
# So:
# parents[0] = HCSP/tools
# parents[1] = HCSP (repo root)
# parents[2] = parent of repo root

print(f"\nRepo root (parents[1]): {parents[1]}")
print(f"One above repo root (parents[2]): {parents[2]}")
print(f"Is parents[1] the repo root? {parents[1].name == '' and 'D:/A/HCSP' in str(parents[1])}")
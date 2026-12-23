from pathlib import Path

# Check current test_runner.py ROOT
file_path = Path("tools/test_runner.py").resolve()
current_root = file_path.parents[2]
correct_root = file_path.parents[1]

print(f"Current ROOT (parents[2]): {current_root}")
print(f"Correct ROOT (parents[1]): {correct_root}")
print(f"\nCurrent ROOT is repo root? {current_root.name == 'HCSP'}")
print(f"Correct ROOT is repo root? {correct_root.name == 'HCSP'}")
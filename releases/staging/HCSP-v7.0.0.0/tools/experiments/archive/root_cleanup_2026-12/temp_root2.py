from pathlib import Path

# Actual test_runner.py location
file_path = Path("tools/test_runner.py").resolve()
print(f"File location: {file_path}")

parents = file_path.parents
for i, p in enumerate(parents):
    print(f"parents[{i}]: {p}")

# The repo root should be parents[1]
repo_root = parents[1]
print(f"\nRepo root: {repo_root}")
print(f"Repo root name: {repo_root.name}")
print(f"Is this the HCSP repo? {'HCSP' in str(repo_root)}")
import py_compile
import sys, os

py_compile_dir = r'.\app'
error_files = []
ok_files = []

for root, dirs, files in os.walk(py_compile_dir):
    for f in files:
        if f.endswith('.py'):
            filepath = os.path.join(root, f)
            try:
                py_compile.compile(filepath, doraise=True)
                ok_files.append(filepath)
            except Exception as e:
                error_files.append((filepath, str(e)))

print(f"\n=== COMPILATION CHECK RESULTS ===")
print(f"OK files: {len(ok_files)}")
for f in ok_files:
    print(f"  OK: {f}")

if error_files:
    print(f"\nFAIL files: {len(error_files)}")
    for filepath, error in error_files:
        print(f"  FAIL: {filepath}")
        print(f"    Error: {error}")
else:
    print("\nAll files compiled successfully!")
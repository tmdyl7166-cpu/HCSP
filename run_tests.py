#!/usr/bin/env python
import subprocess
import sys

result = subprocess.run(
    [sys.executable, '-m', 'pytest', 'tools/tests/test_camera_lifecycle.py', '-v', '--tb=short'],
    capture_output=True, text=True, timeout=120
)

with open('test_run.log', 'w') as f:
    f.write('STDOUT:\n' + result.stdout + '\nSTDERR:\n' + result.stderr)

print('Done, output written to test_run.log')
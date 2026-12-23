#!/usr/bin/env python3
import os

os.chdir('D:\\A\\HCSP')

# Read the current main.py
with open('app/main.py', 'r', encoding='utf-8') as f:
    content = f.read()

# Find and replace the main function signature and add license check
# We need to insert the license check at the beginning of main()

# First, let's find the main function
import re

# Add the import statement if not present
if 'from .core.licensing import ensure_licensed, license_status' not in content:
    # Find the error_log import and add licensing import after it
    content = content.replace(
        'from .core.error_log import note_swallowed',
        'from .core.error_log import note_swallowed\nfrom .core.licensing import ensure_licensed, license_status'
    )

# Now find the main function and add license check at the beginning
# The main function starts with "def main() -> int:"
main_func_pattern = r'(def main\(\) -> int:.*?return app\.exec\()'

# We'll insert the license check right after the function definition starts
# But this is complex, let me just add it at the very beginning of the function body

# Let me take a simpler approach - just add the license check code at the start
# We need to find where "try:" starts in main() and insert before it

# Actually, let me just write the entire file using a different approach
# For now, let's verify the current state and make minimal changes

with open('app/main.py.new', 'w', encoding='utf-8') as f:
    f.write(content)

print("Done, wrote main.py.new")
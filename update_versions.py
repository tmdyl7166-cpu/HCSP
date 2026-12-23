#!/usr/bin/env python
# Script to update version from 6.3.2.1 to 6.3.3.0

files_to_update = [
    'packaging/version_app.txt',
    'packaging/version_installer.txt',
    'packaging/version_uninstaller.txt',
]

old_version = '6.3.2.1'
new_version = '6.3.3.0'

for filename in files_to_update:
    filepath = filename
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # Replace the version tuple and string
    content = content.replace(f'filevers=(6, 3, 2, 1)', f'filevers=(6, 3, 3, 0)')
    content = content.replace(f'prodvers=(6, 3, 2, 1)', f'prodvers=(6, 3, 3, 0)')
    content = content.replace(f"StringStruct('FileVersion', '{old_version}')", f"StringStruct('FileVersion', '{new_version}')")
    content = content.replace(f"StringStruct('ProductVersion', '{old_version}')", f"StringStruct('ProductVersion', '{new_version}')")
    
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(content)
    
    print(f'Updated {filename}')

print('All version files updated')
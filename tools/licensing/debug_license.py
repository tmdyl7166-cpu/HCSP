import os
os.chdir('D:\\A\\HCSP')
lines = open('app/core/licensing.py').readlines()
for i in range(min(150, len(lines))):
    print(f'{i+1}: {lines[i].rstrip()}')
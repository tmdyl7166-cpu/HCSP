# Script to update version in 发布说明.md from 6.3.3.0 to 7.0.0
with open('发布说明.md', 'r', encoding='utf-8') as f:
    content = f.read()

content = content.replace('6.3.3.0', '7.0.0')

with open('发布说明.md', 'w', encoding='utf-8') as f:
    f.write(content)

print('Updated 发布说明.md')
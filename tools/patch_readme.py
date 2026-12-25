# Script to update version in README.md from 6.3.3.0 to 7.0.0
with open('README.md', 'r', encoding='utf-8') as f:
    content = f.read()

content = content.replace('6.3.3.0', '7.0.0')

with open('README.md', 'w', encoding='utf-8') as f:
    f.write(content)

print('Updated README.md')
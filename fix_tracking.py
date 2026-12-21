import re

with open('app/core/tracking.py', 'r', encoding='utf-8') as f:
    content = f.read()

# Change reidentify_search_scale from 1.6 to 2.0
content = content.replace(
    'reidentify_search_scale: float = 1.6   # 保持态搜索门限（相对人脸尺寸）',
    'reidentify_search_scale: float = 2.0   # 保持态搜索门限（相对人脸尺寸），增大以适应大幅动作后的重新检测'
)

with open('app/core/tracking.py', 'w', encoding='utf-8') as f:
    f.write(content)

print('Updated reidentify_search_scale')
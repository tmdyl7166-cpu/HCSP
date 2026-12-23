"""测试安装情况"""
import sys
import os

# 添加项目路径
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "."))

from app.core.models import is_installed, swap_stack_ready, missing_required, inventory

print("=== 模型安装状态 ===")
print()

# 检查各个模型
for item in [
    ("yunet", "人脸定位"),
    ("arcface", "人脸特征"), 
    ("inswapper", "换脸推理"),
    ("gfpgan", "人脸修复")
]:
    key, name = item
    installed = is_installed(item[0]) if hasattr(item[0], '__call__') else is_installed(__import__('app.core.models', fromlist=['item_by_key']).item_by_key(key))
    print(f"{name} ({key}): {'已安装' if installed else '未安装'}")

print()
print("=== 换脸模型栈状态 ===")
print(f"换脸模型栈就绪: {swap_stack_ready()}")
print(f"缺失的必需模型: {len(missing_required())} 个")

print()
print("=== 模型清单 ===")
inv = inventory()
for m in inv:
    status = "✓" if m["ready"] else "✗"
    print(f"  {status} {m['name']}: {m['size_mb']} MB (必需: {m['required']})")
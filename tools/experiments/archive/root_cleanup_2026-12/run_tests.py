#!/usr/bin/env python
"""兼容性测试入口：重定向到 tests/ 目录下的正式测试。
用户原来的命令得以保留，但内部指向重构后的 tests/ 目录。
"""
import subprocess
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = ROOT / "tests"

def run_test(test_name: str, suite: str = "unit", **kwargs) -> dict:
    """运行指定的测试用例。
    
    Args:
        test_name: 测试文件名（不含 .py 后缀）
        suite: 套件类型，"unit", "integration", "api", 等
        **kwargs: 传递给 pytest 的额外参数
    
    Returns:
        pytest 运行结果字典
    """
    # 构造测试路径：tests/<suite>/<test_name>.py
    test_file = TESTS_DIR / suite / f"{test_name}.py"
    
    if not test_file.exists():
        print(f"测试文件不存在: {test_file}")
        return {"exit_code": 1, "output": f"测试文件不存在: {test_file}"}
    
    # 运行 pytest
    cmd = [
        sys.executable, "-m", "pytest",
        str(test_file),
        "-v", "--tb=short",
    ]
    cmd.extend(kwargs.get("pytest_args", []))
    
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=kwargs.get("timeout", 120),
        cwd=str(ROOT),
    )
    
    return {
        "exit_code": result.returncode,
        "output": result.stdout,
        "errors": result.stderr,
    }


def main():
    if len(sys.argv) < 2:
        print("用法: python run_tests.py <测试名称> [套件] [pytest参数...]")
        print("示例: python run_tests.py test_camera_lifecycle integration")
        sys.exit(1)
    
    test_name = sys.argv[1]
    suite = sys.argv[2] if len(sys.argv) > 2 else "unit"
    
    result = run_test(test_name, suite, pytest_args=sys.argv[3:])
    
    print(f"测试: {test_name} · 套件: {suite}")
    print(f"退出码: {result['exit_code']}")
    print("输出:", result["output"][-2000:] if result["output"] else "")
    if result["errors"]:
        print("错误:", result["errors"][-2000:])


if __name__ == "__main__":
    main()
@echo off
rem HCSP 测试运行批处理脚本
rem 重定向到 python -m tools.test_runner

set PYTHONPATH=%~dp0tools
python -m tools.test_runner %*

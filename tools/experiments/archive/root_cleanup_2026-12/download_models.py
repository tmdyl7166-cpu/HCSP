"""下载夜灵 AI Face Studio 所需的人脸模型"""
import sys
import os

# 添加 tools 目录到 Python 路径
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "tools"))

from model_management.fetch_models import main

if __name__ == "__main__":
    main()
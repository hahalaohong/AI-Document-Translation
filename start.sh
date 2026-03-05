#!/bin/bash

# 文档翻译系统 Docker 启动脚本

set -e

# 检查 .env 文件
if [ ! -f .env ]; then
    echo "错误：请先创建 .env 文件"
    echo "运行: cp .env.example .env 并填入 API Key"
    exit 1
fi

# 构建并启动
echo "正在构建和启动服务..."
docker-compose up -d --build

echo ""
echo "服务已启动！"
echo "访问地址: http://localhost:3005"
echo ""
echo "查看日志: docker-compose logs -f"
echo "停止服务: docker-compose down"

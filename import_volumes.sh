#!/bin/bash
# Docker Volumes 导入脚本
# 在新服务器上运行此脚本以恢复所有数据

set -e

echo "=== Docker Volumes 导入脚本 ==="
echo ""

# 检查 volume_backups 目录是否存在
if [ ! -d "volume_backups" ]; then
    echo "错误: volume_backups 目录不存在"
    exit 1
fi

# 创建 volumes
echo "1. 创建 Docker volumes..."
docker volume create document_trans_docker_backend_data
docker volume create document_trans_docker_backend_uploads
docker volume create document_trans_docker_backend_outputs
docker volume create document_trans_docker_redis_data

# 导入数据
echo ""
echo "2. 导入 backend_data..."
docker run --rm -v document_trans_docker_backend_data:/data -v "$(pwd)/volume_backups":/backup alpine tar xvf /backup/backend_data.tar -C /

echo ""
echo "3. 导入 redis_data..."
docker run --rm -v document_trans_docker_redis_data:/data -v "$(pwd)/volume_backups":/backup alpine tar xvf /backup/redis_data.tar -C /

echo ""
echo "4. 导入 backend_uploads..."
docker run --rm -v document_trans_docker_backend_uploads:/data -v "$(pwd)/volume_backups":/backup alpine tar xvf /backup/backend_uploads.tar -C /

echo ""
echo "5. 导入 backend_outputs..."
docker run --rm -v document_trans_docker_backend_outputs:/data -v "$(pwd)/volume_backups":/backup alpine tar xvf /backup/backend_outputs.tar -C /

echo ""
echo "=== 导入完成 ==="
echo ""
echo "现在可以启动服务："
echo "  docker-compose up -d"
echo ""
echo "访问地址: http://localhost:3005"

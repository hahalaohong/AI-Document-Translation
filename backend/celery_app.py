"""
Celery异步任务配置
用于处理文档翻译的后台任务队列
"""
from celery import Celery
import os

# Redis URL 配置（支持 Docker 环境）
REDIS_HOST = os.getenv('REDIS_HOST', 'localhost')

# 创建Celery实例
celery_app = Celery(
    'document_translator',
    broker=f'redis://{REDIS_HOST}:6379/0',  # Redis作为消息队列
    backend=f'redis://{REDIS_HOST}:6379/1'  # Redis作为结果存储
)

# Celery配置
celery_app.conf.update(
    task_serializer='json',
    accept_content=['json'],
    result_serializer='json',
    timezone='Asia/Shanghai',
    enable_utc=True,
    task_track_started=True,
    task_time_limit=3600,  # 任务最长执行时间1小时
    worker_prefetch_multiplier=1,  # 每个worker一次只取一个任务
    worker_max_tasks_per_child=50,  # 每个worker处理50个任务后重启
)

# 导入任务
import tasks

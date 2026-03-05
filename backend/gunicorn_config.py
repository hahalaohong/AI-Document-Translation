"""
Gunicorn 生产环境配置
"""

# 监听地址和端口
bind = "0.0.0.0:5534"

# Worker 配置 - 支持50人并发
workers = 8
worker_class = "sync"
worker_connections = 2000
timeout = 600
keepalive = 5

# 请求队列
backlog = 2048

# 日志
accesslog = "-"
errorlog = "-"
loglevel = "info"

# 进程命名
proc_name = "document_translator"

# 优雅重启
graceful_timeout = 30
max_requests = 1000
max_requests_jitter = 50

# 安全
limit_request_line = 4096
limit_request_fields = 100
limit_request_field_size = 8190

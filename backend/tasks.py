"""
Celery异步任务定义
处理文档翻译的后台任务
"""
from celery_app import celery_app
import os
import traceback
import sys
import json
import redis
import logging

# 添加当前目录到Python路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from document_translator import DocumentTranslator

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Redis客户端（用于跨进程共享进度和结果）
REDIS_HOST = os.getenv('REDIS_HOST', 'localhost')
redis_client = redis.Redis(host=REDIS_HOST, port=6379, db=0, decode_responses=True)

def update_progress(task_id, progress, message):
    """更新进度到Redis（跨进程共享）"""
    try:
        redis_client.setex(
            f'progress:{task_id}',
            3600,  # 1小时过期
            json.dumps({'progress': progress, 'message': message})
        )
        logger.info(f"任务 {task_id} 进度更新: {progress}% - {message}")
    except Exception as e:
        logger.error(f"更新进度失败: {e}")

@celery_app.task(bind=True, name='tasks.translate_document')
def translate_document_task(self, filepath, source_lang, target_lang, output_path, file_type):
    """
    异步翻译文档任务
    """
    task_id = self.request.id
    logger.info(f"开始执行翻译任务 {task_id}, 文件: {filepath}")
    
    try:
        # 创建翻译器实例（带进度更新回调）
        def progress_callback(progress, message):
            # 更新Redis进度（供前端SSE读取）
            update_progress(task_id, 15 + int(progress * 0.8), message)
            # 更新Celery任务状态
            self.update_state(
                state='PROGRESS',
                meta={'progress': 15 + int(progress * 0.8), 'message': message}
            )
        
        update_progress(task_id, 15, '开始分析文档...')
        
        translator = DocumentTranslator()
        translator.set_progress_callback(progress_callback)
        
        # 直接调用translate方法（自动识别文件类型和生成输出路径）
        logger.info(f"调用翻译器处理文件: {filepath}")
        result_path = translator.translate(filepath, source_lang, target_lang)
        
        logger.info(f"翻译完成，输出文件: {result_path}")
        update_progress(task_id, 100, '翻译完成！')
        
        # 保存结果到Redis（供下载接口读取）
        redis_client.setex(
            f'result:{task_id}',
            3600,
            json.dumps({
                'status': 'completed',
                'output_path': result_path,
                'filename': os.path.basename(filepath).replace(f"{task_id}_", "")  # 去掉task_id前缀
            })
        )
        
        return {
            'status': 'success',
            'output_path': result_path,
            'message': '翻译完成'
        }
    
    except Exception as e:
        error_msg = f"翻译失败: {str(e)}"
        logger.error(f"任务 {task_id} 失败: {error_msg}\n{traceback.format_exc()}")
        
        # 更新错误状态到Redis
        update_progress(task_id, 0, f'错误: {error_msg}')
        redis_client.setex(
            f'result:{task_id}',
            3600,
            json.dumps({
                'status': 'error',
                'error': error_msg,
                'filename': os.path.basename(filepath).replace(f"{task_id}_", "") if os.path.exists(filepath) else ""
            })
        )
        
        return {
            'status': 'error',
            'error': error_msg
        }

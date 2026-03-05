from flask import Flask, request, jsonify, send_file, Response, stream_with_context, session
from flask_cors import CORS
import os
from werkzeug.utils import secure_filename
from document_translator import DocumentTranslator
from user_manager import UserManager
from api_key_manager import APIKeyManager, require_api_key
from llm_config_manager import LLMConfigManager
from functools import wraps
import tempfile
import logging
import threading
import uuid
import json
import re
import unicodedata
import redis

# 导入Celery任务
try:
    from tasks import translate_document_task
    CELERY_ENABLED = True
except ImportError:
    CELERY_ENABLED = False
    print("警告: Celery未配置，将使用线程模式")

# Redis客户端（用于跨进程共享进度和结果）
REDIS_HOST = os.environ.get('REDIS_HOST', 'localhost')
redis_client = redis.Redis(host=REDIS_HOST, port=6379, db=0, decode_responses=True)

def safe_filename(filename):
    """安全文件名函数，保留中文字符但移除危险字符
    
    与 secure_filename 不同，此函数保留 CJK 字符（中日韩文字）
    """
    if not filename:
        return 'unnamed'
    
    # 分离文件名和扩展名
    if '.' in filename:
        name, ext = filename.rsplit('.', 1)
        ext = '.' + ext.lower()
    else:
        name = filename
        ext = ''
    
    # 移除路径分隔符和危险字符，但保留中文、日文、韩文
    # 允许的字符：字母、数字、中日韩文字、下划线、连字符、空格、括号
    # 移除：路径分隔符 / \ : * ? " < > |
    name = re.sub(r'[/\\:*?"<>|]', '', name)
    
    # 将连续空格替换为单个空格
    name = re.sub(r'\s+', ' ', name).strip()
    
    # 如果文件名为空，使用默认名
    if not name:
        name = 'unnamed'
    
    # 限制文件名长度（保留扩展名空间）
    max_name_len = 200
    if len(name) > max_name_len:
        name = name[:max_name_len]
    
    return name + ext

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app, supports_credentials=True)

# 配置密钥（用于 session）
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'your-secret-key-change-in-production')
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = False  # 开发环境设为False

# 配置上传文件夹
UPLOAD_FOLDER = 'uploads'
OUTPUT_FOLDER = 'outputs'
ALLOWED_EXTENSIONS = {'docx', 'pptx', 'xlsx', 'pdf'}

# 初始化用户管理器
user_manager = UserManager()

# 初始化API密钥管理器
api_key_manager = APIKeyManager()

# 初始化LLM配置管理器
llm_config_manager = LLMConfigManager()

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['OUTPUT_FOLDER'] = OUTPUT_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def update_progress(task_id, progress, message):
    """更新进度到Redis（跨进程共享）"""
    try:
        redis_client.setex(
            f'progress:{task_id}',
            3600,  # 1小时过期
            json.dumps({'progress': progress, 'message': message})
        )
    except Exception as e:
        logger.error(f"更新进度失败: {e}")

def get_progress(task_id):
    """从Redis获取进度"""
    try:
        data = redis_client.get(f'progress:{task_id}')
        if data:
            return json.loads(data)
        return {'progress': 0, 'message': '初始化中...'}
    except Exception as e:
        logger.error(f"获取进度失败: {e}")
        return {'progress': 0, 'message': '初始化中...'}

# ==================== 认证相关函数 ====================

def require_login(f):
    """装饰器：要求用户登录"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'username' not in session:
            return jsonify({'error': '未登录，请先登录'}), 401
        return f(*args, **kwargs)
    return decorated_function

def require_admin(f):
    """装饰器：要求管理员权限"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'username' not in session:
            return jsonify({'error': '未登录，请先登录'}), 401
        if not user_manager.is_admin(session['username']):
            return jsonify({'error': '需要管理员权限'}), 403
        return f(*args, **kwargs)
    return decorated_function

@app.route('/api/progress/<task_id>', methods=['GET'])
def get_translation_progress(task_id):
    """获取翻译进度（SSE流式推送）"""
    def generate():
        import time
        # 先发送一次初始数据
        progress_data = get_progress(task_id)
        yield f"data: {json.dumps(progress_data)}\n\n"
        
        while True:
            time.sleep(0.3)  # 每0.3秒更新一次
            progress_data = get_progress(task_id)
            yield f"data: {json.dumps(progress_data)}\n\n"
            
            # 如果进度完成或出错，结束流
            if progress_data['progress'] >= 100 or progress_data.get('error'):
                yield f"data: {json.dumps(progress_data)}\n\n"  # 最后再发送一次
                break
    
    response = Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
            'Connection': 'keep-alive',
            'Access-Control-Allow-Origin': '*',
            'Access-Control-Allow-Headers': 'Cache-Control'
        }
    )
    return response

@app.route('/api/progress-json/<task_id>', methods=['GET'])
def get_translation_progress_json(task_id):
    """获取翻译进度（JSON格式，用于轮询）"""
    progress_data = get_progress(task_id)
    return jsonify(progress_data)

def translate_in_thread(task_id, filepath, filename, source_lang, target_lang):
    """在后台线程中执行翻译（仅用于非Celery模式）"""
    try:
        update_progress(task_id, 15, '开始分析文档...')
        logger.info("开始翻译文档...")
        
        # 创建带进度回调的翻译器
        translator = DocumentTranslator()
        translator.set_progress_callback(lambda p, m: update_progress(task_id, 15 + int(p * 0.8), m))
        
        output_path = translator.translate(filepath, source_lang, target_lang)
        logger.info(f"翻译完成，输出文件: {output_path}")
        
        update_progress(task_id, 100, '翻译完成！')
        
        # 保存结果到Redis
        redis_client.setex(
            f'result:{task_id}',
            3600,
            json.dumps({
                'status': 'completed',
                'output_path': output_path,
                'filename': filename
            })
        )
    except Exception as e:
        logger.error(f"翻译错误: {str(e)}", exc_info=True)
        update_progress(task_id, 0, f'错误: {str(e)}')
        redis_client.setex(
            f'result:{task_id}',
            3600,
            json.dumps({
                'status': 'error',
                'error': str(e)
            })
        )

@app.route('/api/translate/result/<task_id>', methods=['GET'])
def get_translation_result(task_id):
    """获取翻译结果（从Redis读取）"""
    result_data = redis_client.get(f'result:{task_id}')
    
    if not result_data:
        return jsonify({'status': 'processing'}), 202
    
    result = json.loads(result_data)
    
    if result['status'] == 'error':
        # 错误时也清理文件
        try:
            filename = result.get('filename', '')
            if filename:
                input_filepath = os.path.join(app.config['UPLOAD_FOLDER'], f"{task_id}_{filename}")
                if os.path.exists(input_filepath):
                    os.remove(input_filepath)
                    logger.info(f"已删除上传文件（错误任务）: {input_filepath}")
        except Exception as e:
            logger.error(f"清理错误任务文件失败: {e}")
        
        return jsonify({'status': 'error', 'error': result['error']}), 500
    
    if result['status'] == 'completed':
        output_path = result['output_path']
        filename = result['filename']
        input_filepath = os.path.join(app.config['UPLOAD_FOLDER'], f"{task_id}_{filename}")
        
        try:
            # 检查文件是否存在
            if not os.path.exists(output_path):
                logger.error(f"输出文件不存在: {output_path}")
                return jsonify({'status': 'error', 'error': '文件不存在'}), 404
            
            # 读取文件内容到内存
            with open(output_path, 'rb') as f:
                file_data = f.read()
            
            # 立即删除文件（在发送前）
            try:
                if os.path.exists(input_filepath):
                    os.remove(input_filepath)
                    logger.info(f"已删除上传文件: {input_filepath}")
                
                if os.path.exists(output_path):
                    os.remove(output_path)
                    logger.info(f"已删除输出文件: {output_path}")
                
                # 清理Redis中的记录
                redis_client.delete(f'result:{task_id}')
                redis_client.delete(f'progress:{task_id}')
                logger.info(f"已清理Redis记录: {task_id}")
            except Exception as e:
                logger.error(f"清理文件失败: {e}")
            
            # 从内存发送文件
            from io import BytesIO
            return send_file(
                BytesIO(file_data),
                as_attachment=True,
                download_name=f"translated_{filename}",
                mimetype='application/octet-stream'
            )
            
        except Exception as e:
            logger.error(f"发送文件失败: {e}")
            return jsonify({'status': 'error', 'error': str(e)}), 500
    
    return jsonify({'status': 'processing'}), 202

# ==================== 认证接口 ====================

@app.route('/api/login', methods=['POST'])
def login():
    """用户登录"""
    try:
        data = request.get_json()
        username = data.get('username')
        password = data.get('password')
        
        if not username or not password:
            return jsonify({'error': '用户名和密码不能为空'}), 400
        
        success, result = user_manager.verify_user(username, password)
        
        if success:
            # 登录成功，设置 session
            # result 是用户字典（当 success=True 时）
            if isinstance(result, dict):
                session['username'] = username
                session['role'] = result.get('role', 'user')
            
            # 返回用户信息（不包含密码）
            user_info = user_manager.get_user(username)
            return jsonify({
                'success': True,
                'message': '登录成功',
                'user': user_info
            }), 200
        else:
            return jsonify({'error': result}), 401
    
    except Exception as e:
        logger.error(f"登录错误: {str(e)}", exc_info=True)
        return jsonify({'error': '登录失败'}), 500

@app.route('/api/logout', methods=['POST'])
def logout():
    """用户登出"""
    session.clear()
    return jsonify({'success': True, 'message': '已登出'}), 200

@app.route('/api/auth/status', methods=['GET'])
def auth_status():
    """检查登录状态"""
    if 'username' in session:
        username = session['username']
        user_info = user_manager.get_user(username)
        return jsonify({
            'authenticated': True,
            'user': user_info
        }), 200
    else:
        return jsonify({'authenticated': False}), 200

@app.route('/api/user/password', methods=['PUT'])
@require_login
def change_password():
    """用户修改自己的密码"""
    try:
        if 'username' not in session:
            return jsonify({'error': '未登录'}), 401
        
        username = session['username']
        data = request.get_json()
        old_password = data.get('old_password')
        new_password = data.get('new_password')
        
        if not old_password or not new_password:
            return jsonify({'error': '旧密码和新密码不能为空'}), 400
        
        # 验证旧密码
        success, result = user_manager.verify_user(username, old_password)
        if not success:
            return jsonify({'error': '旧密码错误'}), 400
        
        # 更新密码
        update_success, update_result = user_manager.update_user(username, password=new_password)
        
        if update_success:
            return jsonify({
                'success': True,
                'message': '密码修改成功'
            }), 200
        else:
            return jsonify({'error': update_result}), 400
    
    except Exception as e:
        logger.error(f"修改密码错误: {str(e)}", exc_info=True)
        return jsonify({'error': '修改密码失败'}), 500

# ==================== Admin 用户管理接口 ====================

@app.route('/api/admin/users', methods=['GET'])
@require_admin
def list_users():
    """获取所有用户列表（仅管理员）"""
    try:
        users = user_manager.list_users()
        return jsonify({'success': True, 'users': users}), 200
    except Exception as e:
        logger.error(f"获取用户列表错误: {str(e)}", exc_info=True)
        return jsonify({'error': '获取用户列表失败'}), 500

@app.route('/api/admin/users', methods=['POST'])
@require_admin
def create_user():
    """创建新用户（仅管理员）"""
    try:
        data = request.get_json()
        username = data.get('username')
        password = data.get('password')
        role = data.get('role', 'user')
        expiry_date = data.get('expiry_date')
        enabled = data.get('enabled', True)
        
        if not username or not password:
            return jsonify({'error': '用户名和密码不能为空'}), 400
        
        success, result = user_manager.create_user(username, password, role, expiry_date, enabled)
        
        if success:
            return jsonify({
                'success': True,
                'message': '用户创建成功',
                'user': user_manager.get_user(username)
            }), 201
        else:
            return jsonify({'error': result}), 400
    
    except Exception as e:
        logger.error(f"创建用户错误: {str(e)}", exc_info=True)
        return jsonify({'error': '创建用户失败'}), 500

@app.route('/api/admin/users/<username>', methods=['PUT'])
@require_admin
def update_user_route(username):
    """更新用户信息（仅管理员）"""
    try:
        data = request.get_json()
        password = data.get('password')
        role = data.get('role')
        expiry_date = data.get('expiry_date')
        enabled = data.get('enabled')
        
        success, result = user_manager.update_user(
            username, password=password, role=role,
            expiry_date=expiry_date, enabled=enabled
        )
        
        if success:
            return jsonify({
                'success': True,
                'message': '用户更新成功',
                'user': user_manager.get_user(username)
            }), 200
        else:
            return jsonify({'error': result}), 400
    
    except Exception as e:
        logger.error(f"更新用户错误: {str(e)}", exc_info=True)
        return jsonify({'error': '更新用户失败'}), 500

@app.route('/api/admin/users/<username>', methods=['DELETE'])
@require_admin
def delete_user_route(username):
    """删除用户（仅管理员）"""
    try:
        success, result = user_manager.delete_user(username)
        
        if success:
            return jsonify({'success': True, 'message': result}), 200
        else:
            return jsonify({'error': result}), 400
    
    except Exception as e:
        logger.error(f"删除用户错误: {str(e)}", exc_info=True)
        return jsonify({'error': '删除用户失败'}), 500

@app.route('/api/admin/users/<username>', methods=['GET'])
@require_admin
def get_user_route(username):
    """获取用户详情（仅管理员）"""
    try:
        user_info = user_manager.get_user(username)
        if user_info:
            return jsonify({'success': True, 'user': user_info}), 200
        else:
            return jsonify({'error': '用户不存在'}), 404
    except Exception as e:
        logger.error(f"获取用户详情错误: {str(e)}", exc_info=True)
        return jsonify({'error': '获取用户详情失败'}), 500

@app.route('/api/health', methods=['GET'])
def health_check():
    return jsonify({'status': 'ok'})

# ==================== 保护翻译接口 ====================

@app.route('/api/translate', methods=['POST'])
@require_login
def translate_document():
    """翻译文档（需要登录）"""
    task_id = str(uuid.uuid4())
    # 立即初始化进度，确保前端连接时能获取到
    update_progress(task_id, 0, '初始化中...')
    try:
        logger.info(f"收到翻译请求，任务ID: {task_id}")
        update_progress(task_id, 5, '正在接收文件...')
        
        if 'file' not in request.files:
            logger.warning("请求中没有文件")
            update_progress(task_id, 0, '错误：没有上传文件')
            return jsonify({'error': '没有上传文件', 'task_id': task_id}), 400
        
        file = request.files['file']
        source_lang = request.form.get('source_lang', 'auto')
        target_lang = request.form.get('target_lang', 'zh')
        
        logger.info(f"文件: {file.filename}, 源语言: {source_lang}, 目标语言: {target_lang}")
        
        if not file.filename or file.filename == '':
            logger.warning("文件名为空")
            update_progress(task_id, 0, '错误：文件名为空')
            return jsonify({'error': '文件名为空', 'task_id': task_id}), 400
        
        if not allowed_file(file.filename):
            logger.warning(f"不支持的文件格式: {file.filename}")
            update_progress(task_id, 0, '错误：不支持的文件格式')
            return jsonify({'error': '不支持的文件格式', 'task_id': task_id}), 400
        
        # 保存上传的文件
        update_progress(task_id, 10, '正在保存文件...')
        filename = safe_filename(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], f"{task_id}_{filename}")
        file.save(filepath)
        logger.info(f"文件已保存到: {filepath}")
        
        # 更新进度
        update_progress(task_id, 12, '文件已保存，准备开始翻译...')
        
        # 获取文件类型
        file_ext = filename.rsplit('.', 1)[1].lower()
        
        # 准备输出路径
        output_filename = f"translated_{filename}"
        output_path = os.path.join(app.config['OUTPUT_FOLDER'], f"{task_id}_{output_filename}")
        
        # 使用Celery异步任务（如果可用）
        if CELERY_ENABLED:
            translate_document_task.apply_async(
                args=[filepath, source_lang, target_lang, output_path, file_ext],
                task_id=task_id
            )
            logger.info(f"任务已提交到Celery队列，task_id: {task_id}")
        else:
            # 回退到线程模式
            thread = threading.Thread(
                target=translate_in_thread,
                args=(task_id, filepath, filename, source_lang, target_lang)
            )
            thread.daemon = True
            thread.start()
            logger.info(f"任务已启动（线程模式），task_id: {task_id}")
        
        return jsonify({'task_id': task_id, 'status': 'processing'}), 202
    
    except Exception as e:
        logger.error(f"翻译错误: {str(e)}", exc_info=True)
        update_progress(task_id, 0, f'错误: {str(e)}')
        return jsonify({'error': str(e), 'task_id': task_id}), 500

# ==================== 第三方 API 接口 (v1) ====================
# 这些接口使用 API Key 认证，供外部应用调用

@app.route('/api/v1/translate', methods=['POST'])
@require_api_key(api_key_manager)
def api_v1_translate():
    """
    第三方API：上传文档并提交翻译任务
    
    请求头:
        X-API-Key: 你的API密钥
    
    请求体 (multipart/form-data):
        file: 文档文件 (支持 docx, pptx, xlsx, pdf)
        source_lang: 源语言 (可选, 默认 'auto')
        target_lang: 目标语言 (必填)
    
    响应:
        {
            "task_id": "任务ID",
            "status": "processing",
            "message": "翻译任务已提交"
        }
    """
    task_id = str(uuid.uuid4())
    update_progress(task_id, 0, '初始化中...')
    
    try:
        # 记录API调用
        key_info = request.api_key_info
        
        if 'file' not in request.files:
            api_key_manager.log_api_call(
                key_id=key_info['key_id'],
                endpoint='/api/v1/translate',
                method='POST',
                status_code=400,
                ip_address=request.remote_addr,
                details={'error': '没有上传文件'}
            )
            return jsonify({'error': '没有上传文件', 'code': 'NO_FILE'}), 400
        
        file = request.files['file']
        source_lang = request.form.get('source_lang', 'auto')
        target_lang = request.form.get('target_lang')
        
        if not target_lang:
            return jsonify({'error': '未指定目标语言', 'code': 'MISSING_TARGET_LANG'}), 400
        
        if not file.filename or file.filename == '':
            return jsonify({'error': '文件名为空', 'code': 'EMPTY_FILENAME'}), 400
        
        if not allowed_file(file.filename):
            return jsonify({
                'error': '不支持的文件格式，支持: docx, pptx, xlsx, pdf',
                'code': 'UNSUPPORTED_FORMAT'
            }), 400
        
        # 保存上传的文件
        update_progress(task_id, 10, '正在保存文件...')
        filename = safe_filename(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], f"{task_id}_{filename}")
        file.save(filepath)
        
        logger.info(f"[API v1] 文件已保存: {filepath}, 任务ID: {task_id}")
        
        # 更新进度
        update_progress(task_id, 12, '文件已保存，准备开始翻译...')
        
        # 获取文件类型
        file_ext = filename.rsplit('.', 1)[1].lower()
        
        # 准备输出路径
        output_filename = f"translated_{filename}"
        output_path = os.path.join(app.config['OUTPUT_FOLDER'], f"{task_id}_{output_filename}")
        
        # 使用Celery异步任务（如果可用）
        if CELERY_ENABLED:
            translate_document_task.apply_async(
                args=[filepath, source_lang, target_lang, output_path, file_ext],
                task_id=task_id
            )
            logger.info(f"[API v1] 任务已提交到Celery队列，task_id: {task_id}")
        else:
            # 回退到线程模式
            thread = threading.Thread(
                target=translate_in_thread,
                args=(task_id, filepath, filename, source_lang, target_lang)
            )
            thread.daemon = True
            thread.start()
            logger.info(f"[API v1] 任务已启动（线程模式），task_id: {task_id}")
        
        # 记录成功的API调用
        api_key_manager.log_api_call(
            key_id=key_info['key_id'],
            endpoint='/api/v1/translate',
            method='POST',
            status_code=202,
            ip_address=request.remote_addr,
            details={
                'task_id': task_id,
                'filename': filename,
                'source_lang': source_lang,
                'target_lang': target_lang
            }
        )
        
        return jsonify({
            'task_id': task_id,
            'status': 'processing',
            'message': '翻译任务已提交'
        }), 202
    
    except Exception as e:
        logger.error(f"[API v1] 翻译错误: {str(e)}", exc_info=True)
        update_progress(task_id, 0, f'错误: {str(e)}')
        return jsonify({'error': str(e), 'code': 'INTERNAL_ERROR', 'task_id': task_id}), 500


@app.route('/api/v1/tasks/<task_id>', methods=['GET'])
@require_api_key(api_key_manager)
def api_v1_task_status(task_id):
    """
    第三方API：查询翻译任务状态
    
    请求头:
        X-API-Key: 你的API密钥
    
    响应:
        {
            "task_id": "任务ID",
            "status": "processing|completed|error",
            "progress": 0-100,
            "message": "状态消息"
        }
    """
    key_info = request.api_key_info
    
    # 获取进度信息
    progress_data = get_progress(task_id)
    
    # 获取结果信息
    result_data = redis_client.get(f'result:{task_id}')
    
    status = 'processing'
    if result_data:
        result = json.loads(result_data)
        status = result.get('status', 'processing')
    elif progress_data['progress'] >= 100:
        status = 'completed'
    elif progress_data.get('error'):
        status = 'error'
    
    response = {
        'task_id': task_id,
        'status': status,
        'progress': progress_data['progress'],
        'message': progress_data['message']
    }
    
    # 记录API调用
    api_key_manager.log_api_call(
        key_id=key_info['key_id'],
        endpoint=f'/api/v1/tasks/{task_id}',
        method='GET',
        status_code=200,
        ip_address=request.remote_addr,
        details={'task_status': status}
    )
    
    return jsonify(response), 200


@app.route('/api/v1/tasks/<task_id>/download', methods=['GET'])
@require_api_key(api_key_manager)
def api_v1_download(task_id):
    """
    第三方API：下载翻译结果
    
    请求头:
        X-API-Key: 你的API密钥
    
    响应:
        - 成功: 文件下载
        - 失败: JSON错误信息
    """
    key_info = request.api_key_info
    
    result_data = redis_client.get(f'result:{task_id}')
    
    if not result_data:
        api_key_manager.log_api_call(
            key_id=key_info['key_id'],
            endpoint=f'/api/v1/tasks/{task_id}/download',
            method='GET',
            status_code=202,
            ip_address=request.remote_addr,
            details={'status': 'still_processing'}
        )
        return jsonify({
            'status': 'processing',
            'message': '翻译任务仍在进行中'
        }), 202
    
    result = json.loads(result_data)
    
    if result['status'] == 'error':
        api_key_manager.log_api_call(
            key_id=key_info['key_id'],
            endpoint=f'/api/v1/tasks/{task_id}/download',
            method='GET',
            status_code=500,
            ip_address=request.remote_addr,
            details={'error': result.get('error')}
        )
        return jsonify({
            'status': 'error',
            'error': result.get('error', '翻译失败')
        }), 500
    
    if result['status'] == 'completed':
        output_path = result['output_path']
        filename = result['filename']
        input_filepath = os.path.join(app.config['UPLOAD_FOLDER'], f"{task_id}_{filename}")
        
        try:
            if not os.path.exists(output_path):
                return jsonify({'status': 'error', 'error': '文件不存在'}), 404
            
            # 读取文件内容到内存
            with open(output_path, 'rb') as f:
                file_data = f.read()
            
            # 清理文件
            try:
                if os.path.exists(input_filepath):
                    os.remove(input_filepath)
                if os.path.exists(output_path):
                    os.remove(output_path)
                redis_client.delete(f'result:{task_id}')
                redis_client.delete(f'progress:{task_id}')
            except Exception as e:
                logger.error(f"[API v1] 清理文件失败: {e}")
            
            # 记录成功的下载
            api_key_manager.log_api_call(
                key_id=key_info['key_id'],
                endpoint=f'/api/v1/tasks/{task_id}/download',
                method='GET',
                status_code=200,
                ip_address=request.remote_addr,
                details={'filename': filename}
            )
            
            # 从内存发送文件
            from io import BytesIO
            return send_file(
                BytesIO(file_data),
                as_attachment=True,
                download_name=f"translated_{filename}",
                mimetype='application/octet-stream'
            )
        except Exception as e:
            logger.error(f"[API v1] 发送文件失败: {e}")
            return jsonify({'status': 'error', 'error': str(e)}), 500
    
    return jsonify({'status': 'processing'}), 202


@app.route('/api/v1/languages', methods=['GET'])
@require_api_key(api_key_manager)
def api_v1_languages():
    """
    第三方API：获取支持的语言列表
    
    响应:
        {
            "languages": [
                {"code": "zh", "name": "中文"},
                {"code": "en", "name": "英语"},
                ...
            ]
        }
    """
    languages = [
        {"code": "auto", "name": "自动检测"},
        {"code": "zh", "name": "中文"},
        {"code": "en", "name": "英语"},
        {"code": "ja", "name": "日语"},
        {"code": "ko", "name": "韩语"},
        {"code": "fr", "name": "法语"},
        {"code": "de", "name": "德语"},
        {"code": "es", "name": "西班牙语"},
        {"code": "pt", "name": "葡萄牙语"},
        {"code": "ru", "name": "俄语"},
        {"code": "ar", "name": "阿拉伯语"},
        {"code": "it", "name": "意大利语"},
        {"code": "nl", "name": "荷兰语"},
        {"code": "pl", "name": "波兰语"},
        {"code": "th", "name": "泰语"},
        {"code": "vi", "name": "越南语"}
    ]
    
    return jsonify({'languages': languages}), 200


# ==================== Admin API密钥管理接口 ====================

@app.route('/api/admin/api-keys', methods=['GET'])
@require_admin
def list_api_keys():
    """获取所有API密钥列表"""
    try:
        keys = api_key_manager.list_api_keys()
        return jsonify({'success': True, 'api_keys': keys}), 200
    except Exception as e:
        logger.error(f"获取API密钥列表失败: {e}")
        return jsonify({'error': '获取API密钥列表失败'}), 500


@app.route('/api/admin/api-keys', methods=['POST'])
@require_admin
def create_api_key():
    """创建新的API密钥"""
    try:
        data = request.get_json()
        app_name = data.get('app_name')
        allowed_origins = data.get('allowed_origins', [])
        description = data.get('description', '')
        rate_limit = data.get('rate_limit', 100)
        
        if not app_name:
            return jsonify({'error': '应用名称不能为空'}), 400
        
        # 处理允许的来源（支持字符串或列表）
        if isinstance(allowed_origins, str):
            allowed_origins = [x.strip() for x in allowed_origins.split(',') if x.strip()]
        
        success, result = api_key_manager.create_api_key(
            app_name=app_name,
            allowed_origins=allowed_origins,
            description=description,
            rate_limit=rate_limit
        )
        
        if success:
            return jsonify({
                'success': True,
                'message': 'API密钥创建成功',
                'data': result
            }), 201
        else:
            return jsonify({'error': result}), 400
    
    except Exception as e:
        logger.error(f"创建API密钥失败: {e}")
        return jsonify({'error': '创建API密钥失败'}), 500


@app.route('/api/admin/api-keys/<key_id>', methods=['GET'])
@require_admin
def get_api_key_route(key_id):
    """获取单个API密钥详情"""
    try:
        key_data = api_key_manager.get_api_key(key_id)
        if key_data:
            return jsonify({'success': True, 'api_key': key_data}), 200
        else:
            return jsonify({'error': 'API密钥不存在'}), 404
    except Exception as e:
        logger.error(f"获取API密钥详情失败: {e}")
        return jsonify({'error': '获取API密钥详情失败'}), 500


@app.route('/api/admin/api-keys/<key_id>', methods=['PUT'])
@require_admin
def update_api_key_route(key_id):
    """更新API密钥信息"""
    try:
        data = request.get_json()
        
        # 处理允许的来源
        allowed_origins = data.get('allowed_origins')
        if allowed_origins is not None and isinstance(allowed_origins, str):
            allowed_origins = [x.strip() for x in allowed_origins.split(',') if x.strip()]
        
        success, result = api_key_manager.update_api_key(
            key_id=key_id,
            app_name=data.get('app_name'),
            allowed_origins=allowed_origins,
            description=data.get('description'),
            rate_limit=data.get('rate_limit'),
            enabled=data.get('enabled')
        )
        
        if success:
            return jsonify({
                'success': True,
                'message': 'API密钥更新成功',
                'api_key': api_key_manager.get_api_key(key_id)
            }), 200
        else:
            return jsonify({'error': result}), 400
    
    except Exception as e:
        logger.error(f"更新API密钥失败: {e}")
        return jsonify({'error': '更新API密钥失败'}), 500


@app.route('/api/admin/api-keys/<key_id>', methods=['DELETE'])
@require_admin
def delete_api_key_route(key_id):
    """删除API密钥"""
    try:
        success, result = api_key_manager.delete_api_key(key_id)
        
        if success:
            return jsonify({'success': True, 'message': result}), 200
        else:
            return jsonify({'error': result}), 400
    
    except Exception as e:
        logger.error(f"删除API密钥失败: {e}")
        return jsonify({'error': '删除API密钥失败'}), 500


@app.route('/api/admin/api-logs', methods=['GET'])
@require_admin
def get_api_logs():
    """获取API调用日志"""
    try:
        key_id = request.args.get('key_id')
        limit = int(request.args.get('limit', 100))
        offset = int(request.args.get('offset', 0))
        
        logs_data = api_key_manager.get_api_logs(key_id=key_id, limit=limit, offset=offset)
        return jsonify({'success': True, **logs_data}), 200
    
    except Exception as e:
        logger.error(f"获取API日志失败: {e}")
        return jsonify({'error': '获取API日志失败'}), 500


# ==================== LLM 配置管理 API ====================

@app.route('/api/admin/llm-config', methods=['GET'])
@require_admin
def get_llm_config():
    """获取 LLM 配置（API Key 脱敏）"""
    try:
        config = llm_config_manager.get_config_masked()
        return jsonify({'success': True, 'config': config}), 200
    except Exception as e:
        logger.error(f"获取LLM配置失败: {e}")
        return jsonify({'error': '获取LLM配置失败'}), 500


@app.route('/api/admin/llm-config', methods=['PUT'])
@require_admin
def update_llm_config():
    """更新 LLM 配置"""
    try:
        data = request.get_json()
        provider_name = data.get('provider_name')
        base_url = data.get('base_url')
        api_key = data.get('api_key')
        model = data.get('model')
        
        success, result = llm_config_manager.update_config(
            provider_name=provider_name,
            base_url=base_url,
            api_key=api_key,
            model=model
        )
        
        if success:
            return jsonify({'success': True, 'config': result}), 200
        else:
            return jsonify({'error': result}), 400
    
    except Exception as e:
        logger.error(f"更新LLM配置失败: {e}")
        return jsonify({'error': '更新LLM配置失败'}), 500


@app.route('/api/admin/llm-config/test', methods=['POST'])
@require_admin
def test_llm_config():
    """测试 LLM 连接"""
    try:
        import requests as http_requests
        
        # 获取测试配置（可以从请求体传入临时配置，或使用当前保存的配置）
        data = request.get_json() or {}
        
        # 如果请求体有配置则使用，否则使用保存的配置
        config = llm_config_manager.get_config()
        base_url = data.get('base_url', config.get('base_url', '')).rstrip('/')
        api_key = data.get('api_key', '')
        model = data.get('model', config.get('model', ''))
        
        # 如果传入的 api_key 包含脱敏符或为空，使用保存的 api_key
        if not api_key or '****' in api_key:
            api_key = config.get('api_key', '')
        
        if not api_key:
            return jsonify({'success': False, 'error': 'API Key 未配置'}), 400
        
        if not base_url:
            return jsonify({'success': False, 'error': 'API 地址未配置'}), 400
        
        # 发送最小化测试请求
        test_url = f"{base_url}/chat/completions"
        headers = {
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json'
        }
        payload = {
            'model': model,
            'messages': [{'role': 'user', 'content': 'hi'}],
            'max_tokens': 5
        }
        
        response = http_requests.post(test_url, json=payload, headers=headers, timeout=15)
        
        if response.status_code == 200:
            result = response.json()
            model_response = ''
            if 'choices' in result and len(result['choices']) > 0:
                model_response = result['choices'][0].get('message', {}).get('content', '')
            return jsonify({
                'success': True, 
                'message': '连接成功',
                'model_response': model_response
            }), 200
        else:
            error_msg = f"API 返回错误: {response.status_code}"
            try:
                error_detail = response.json()
                if 'error' in error_detail:
                    error_msg = error_detail['error'].get('message', error_msg)
            except:
                pass
            return jsonify({'success': False, 'error': error_msg}), 400
    
    except http_requests.exceptions.Timeout:
        return jsonify({'success': False, 'error': '连接超时，请检查 API 地址'}), 400
    except http_requests.exceptions.ConnectionError:
        return jsonify({'success': False, 'error': '无法连接到 API 服务器'}), 400
    except Exception as e:
        logger.error(f"测试LLM连接失败: {e}")
        return jsonify({'success': False, 'error': f'测试失败: {str(e)}'}), 500


if __name__ == '__main__':
    app.run(debug=True, host='127.0.0.1', port=5001)

"""
API密钥管理模块
用于管理第三方应用的API访问密钥
"""
import json
import os
import secrets
import hashlib
from datetime import datetime
from functools import wraps
from flask import request, jsonify
import logging

logger = logging.getLogger(__name__)

# 数据目录（支持持久化存储）
DATA_DIR = os.environ.get('DATA_DIR', 'data')
os.makedirs(DATA_DIR, exist_ok=True)

API_KEYS_FILE = os.path.join(DATA_DIR, 'api_keys.json')
API_LOGS_FILE = os.path.join(DATA_DIR, 'api_logs.json')

class APIKeyManager:
    def __init__(self, keys_file=API_KEYS_FILE, logs_file=API_LOGS_FILE):
        self.keys_file = keys_file
        self.logs_file = logs_file
        self.api_keys = self._load_keys()
        self.api_logs = self._load_logs()
    
    def _load_keys(self):
        """从文件加载API密钥数据"""
        if os.path.exists(self.keys_file):
            try:
                with open(self.keys_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"加载API密钥数据失败: {e}")
                return {}
        return {}
    
    def _save_keys(self):
        """保存API密钥数据到文件"""
        try:
            with open(self.keys_file, 'w', encoding='utf-8') as f:
                json.dump(self.api_keys, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            logger.error(f"保存API密钥数据失败: {e}")
            return False
    
    def _load_logs(self):
        """从文件加载API调用日志"""
        if os.path.exists(self.logs_file):
            try:
                with open(self.logs_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"加载API日志失败: {e}")
                return []
        return []
    
    def _save_logs(self):
        """保存API调用日志到文件"""
        try:
            # 只保留最近1000条日志
            if len(self.api_logs) > 1000:
                self.api_logs = self.api_logs[-1000:]
            
            with open(self.logs_file, 'w', encoding='utf-8') as f:
                json.dump(self.api_logs, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            logger.error(f"保存API日志失败: {e}")
            return False
    
    def _hash_key(self, api_key):
        """对API密钥进行哈希处理（用于存储）"""
        return hashlib.sha256(api_key.encode()).hexdigest()
    
    def _generate_key_id(self):
        """生成唯一的密钥ID"""
        return f"key_{secrets.token_hex(8)}"
    
    def create_api_key(self, app_name, allowed_origins=None, description='', rate_limit=100):
        """
        创建新的API密钥
        
        参数:
            app_name: 应用名称
            allowed_origins: 允许的来源URL列表（可选，空表示不限制）
            description: 描述信息
            rate_limit: 每小时请求限制（默认100次）
        
        返回:
            (成功标志, API密钥或错误信息)
            注意：API密钥只在创建时返回一次，之后无法再次获取
        """
        key_id = self._generate_key_id()
        
        # 生成API密钥（格式：dt_live_随机字符串）
        raw_key = f"dt_live_{secrets.token_urlsafe(32)}"
        key_hash = self._hash_key(raw_key)
        
        # 密钥前缀（用于显示，帮助用户识别）
        key_prefix = raw_key[:12] + '...'
        
        key_data = {
            'key_id': key_id,
            'key_hash': key_hash,
            'api_key': raw_key,  # 存储完整密钥，方便用户随时复制
            'key_prefix': key_prefix,
            'app_name': app_name,
            'allowed_origins': allowed_origins or [],
            'description': description,
            'rate_limit': rate_limit,
            'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'last_used_at': None,
            'enabled': True,
            'usage_count': 0
        }
        
        self.api_keys[key_id] = key_data
        
        if self._save_keys():
            # 返回原始密钥
            return True, {
                'key_id': key_id,
                'api_key': raw_key,  # 完整的API密钥
                'key_prefix': key_prefix,
                'app_name': app_name
            }
        else:
            return False, "保存API密钥失败"
    
    def verify_api_key(self, api_key, origin=None):
        """
        验证API密钥
        
        参数:
            api_key: 待验证的API密钥
            origin: 请求来源（可选）
        
        返回:
            (成功标志, 密钥信息或错误信息)
        """
        if not api_key:
            return False, "未提供API密钥"
        
        # 每次验证前重新加载数据（确保多进程环境下数据一致性）
        self.api_keys = self._load_keys()
        
        key_hash = self._hash_key(api_key)
        
        # 查找匹配的密钥
        for key_id, key_data in self.api_keys.items():
            if key_data['key_hash'] == key_hash:
                # 检查是否启用
                if not key_data.get('enabled', True):
                    return False, "API密钥已被禁用"
                
                # 检查来源限制
                allowed_origins = key_data.get('allowed_origins', [])
                if allowed_origins and origin:
                    origin_matched = False
                    for allowed in allowed_origins:
                        if allowed == '*' or origin.startswith(allowed):
                            origin_matched = True
                            break
                    if not origin_matched:
                        return False, f"来源 {origin} 不在允许列表中"
                
                # 更新使用统计
                key_data['last_used_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                key_data['usage_count'] = key_data.get('usage_count', 0) + 1
                self._save_keys()
                
                return True, key_data
        
        return False, "无效的API密钥"
    
    def log_api_call(self, key_id, endpoint, method, status_code, ip_address=None, details=None):
        """记录API调用日志"""
        log_entry = {
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'key_id': key_id,
            'endpoint': endpoint,
            'method': method,
            'status_code': status_code,
            'ip_address': ip_address,
            'details': details
        }
        
        self.api_logs.append(log_entry)
        self._save_logs()
    
    def get_api_key(self, key_id):
        """获取API密钥信息（不包含哈希值）"""
        # 每次都从文件重新加载，确保数据一致性
        self.api_keys = self._load_keys()
        
        if key_id not in self.api_keys:
            return None
        
        key_data = self.api_keys[key_id].copy()
        key_data.pop('key_hash', None)  # 不返回哈希值
        return key_data
    
    def list_api_keys(self):
        """列出所有API密钥（不包含哈希值）"""
        # 每次都从文件重新加载，确保数据一致性
        self.api_keys = self._load_keys()
        
        keys_list = []
        for key_id, key_data in self.api_keys.items():
            key_info = key_data.copy()
            key_info.pop('key_hash', None)
            keys_list.append(key_info)
        
        # 按创建时间倒序排列
        keys_list.sort(key=lambda x: x.get('created_at', ''), reverse=True)
        return keys_list
    
    def update_api_key(self, key_id, app_name=None, allowed_origins=None, 
                       description=None, rate_limit=None, enabled=None):
        """更新API密钥信息"""
        if key_id not in self.api_keys:
            return False, "API密钥不存在"
        
        key_data = self.api_keys[key_id]
        
        if app_name is not None:
            key_data['app_name'] = app_name
        if allowed_origins is not None:
            key_data['allowed_origins'] = allowed_origins
        if description is not None:
            key_data['description'] = description
        if rate_limit is not None:
            key_data['rate_limit'] = rate_limit
        if enabled is not None:
            key_data['enabled'] = enabled
        
        if self._save_keys():
            return True, key_data
        else:
            return False, "保存失败"
    
    def delete_api_key(self, key_id):
        """删除API密钥"""
        if key_id not in self.api_keys:
            return False, "API密钥不存在"
        
        del self.api_keys[key_id]
        
        if self._save_keys():
            return True, "删除成功"
        else:
            return False, "删除失败"
    
    def get_api_logs(self, key_id=None, limit=100, offset=0):
        """
        获取API调用日志
        
        参数:
            key_id: 按密钥ID过滤（可选）
            limit: 返回数量限制
            offset: 偏移量
        """
        logs = self.api_logs.copy()
        
        # 按密钥ID过滤
        if key_id:
            logs = [log for log in logs if log.get('key_id') == key_id]
        
        # 倒序排列（最新的在前）
        logs.reverse()
        
        # 分页
        total = len(logs)
        logs = logs[offset:offset + limit]
        
        return {
            'logs': logs,
            'total': total,
            'limit': limit,
            'offset': offset
        }


def require_api_key(api_key_manager):
    """
    装饰器：要求API密钥认证
    
    使用方式:
        @require_api_key(api_key_manager)
        def my_api_endpoint():
            ...
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            # 从请求头获取API密钥（支持多种格式）
            api_key = (
                request.headers.get('X-API-Key') or 
                request.headers.get('X-Api-Key') or
                request.headers.get('x-api-key') or
                request.headers.get('Authorization', '').replace('Bearer ', '')
            )
            
            # 清理 API Key（去除首尾空白和换行符）
            if api_key:
                api_key = api_key.strip()
            
            # 调试日志
            logger.info(f"[API认证] 路径: {request.path}, 方法: {request.method}")
            logger.info(f"[API认证] 收到的API Key: '{api_key[:20]}...' (长度: {len(api_key) if api_key else 0})")
            logger.info(f"[API认证] 请求头 X-API-Key: {request.headers.get('X-API-Key', 'None')[:30] if request.headers.get('X-API-Key') else 'None'}...")
            
            if not api_key:
                logger.warning(f"[API认证] 未提供API密钥，所有请求头: {dict(request.headers)}")
                return jsonify({'error': '未提供API密钥', 'code': 'MISSING_API_KEY'}), 401
            
            # 获取请求来源
            origin = request.headers.get('Origin') or request.headers.get('Referer', '')
            
            # 验证API密钥
            success, result = api_key_manager.verify_api_key(api_key, origin)
            
            if not success:
                # 记录失败的请求
                logger.warning(f"[API认证] 验证失败: {result}, API Key前20字符: '{api_key[:20] if api_key else 'None'}'")
                api_key_manager.log_api_call(
                    key_id='unknown',
                    endpoint=request.path,
                    method=request.method,
                    status_code=401,
                    ip_address=request.remote_addr,
                    details={'error': result}
                )
                return jsonify({'error': result, 'code': 'INVALID_API_KEY'}), 401
            
            logger.info(f"[API认证] 验证成功: {result.get('app_name', 'Unknown')}")
            
            # 将密钥信息存储到请求上下文中
            request.api_key_info = result
            
            return f(*args, **kwargs)
        return decorated_function
    return decorator

"""
用户管理模块
使用 JSON 文件存储用户数据（生产环境建议使用数据库）
"""
import json
import os
from datetime import datetime, date
from werkzeug.security import generate_password_hash, check_password_hash
import logging

logger = logging.getLogger(__name__)

# 数据目录（支持持久化存储）
DATA_DIR = os.environ.get('DATA_DIR', 'data')
os.makedirs(DATA_DIR, exist_ok=True)

USERS_FILE = os.path.join(DATA_DIR, 'users.json')

# 默认管理员账户
DEFAULT_ADMIN = {
    'username': 'admin',
    'password': 'admin123',  # 首次启动时会被加密
    'role': 'admin',
    'expiry_date': '2099-12-31',  # 默认永久有效
    'created_at': datetime.now().strftime('%Y-%m-%d'),
    'enabled': True
}

class UserManager:
    def __init__(self, users_file=USERS_FILE):
        self.users_file = users_file
        self._file_mtime = 0  # 文件修改时间戳
        self.users = self._load_users()
        self._ensure_admin_exists()
    
    def _load_users(self):
        """从文件加载用户数据"""
        if os.path.exists(self.users_file):
            try:
                # 记录文件修改时间
                self._file_mtime = os.path.getmtime(self.users_file)
                with open(self.users_file, 'r', encoding='utf-8') as f:
                    users_data = json.load(f)
                    return users_data
            except Exception as e:
                logger.error(f"加载用户数据失败: {e}")
                return {}
        return {}
    
    def _reload_if_changed(self):
        """检查文件是否被其他进程修改，如果是则重新加载"""
        if os.path.exists(self.users_file):
            try:
                current_mtime = os.path.getmtime(self.users_file)
                if current_mtime > self._file_mtime:
                    logger.info("检测到用户数据文件变化，重新加载")
                    self.users = self._load_users()
            except Exception as e:
                logger.error(f"检查文件变化失败: {e}")
    
    def _save_users(self):
        """保存用户数据到文件"""
        try:
            with open(self.users_file, 'w', encoding='utf-8') as f:
                json.dump(self.users, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            logger.error(f"保存用户数据失败: {e}")
            return False
    
    def _ensure_admin_exists(self):
        """确保管理员账户存在"""
        if 'admin' not in self.users:
            logger.info("创建默认管理员账户")
            hashed_password = generate_password_hash(DEFAULT_ADMIN['password'])
            self.users['admin'] = {
                'username': 'admin',
                'password_hash': hashed_password,
                'role': 'admin',
                'expiry_date': DEFAULT_ADMIN['expiry_date'],
                'created_at': DEFAULT_ADMIN['created_at'],
                'enabled': True
            }
            self._save_users()
        else:
            # 如果存在但密码是明文，则加密
            admin = self.users['admin']
            if 'password_hash' not in admin and 'password' in admin:
                logger.info("加密管理员密码")
                admin['password_hash'] = generate_password_hash(admin['password'])
                del admin['password']
                self._save_users()
    
    def verify_user(self, username, password):
        """验证用户登录"""
        self._reload_if_changed()  # 确保数据是最新的
        if username not in self.users:
            return False, "用户不存在"
        
        user = self.users[username]
        
        # 检查账户是否启用
        if not user.get('enabled', True):
            return False, "账户已被禁用"
        
        # 检查有效期
        expiry_date_str = user.get('expiry_date')
        if expiry_date_str:
            try:
                expiry_date = datetime.strptime(expiry_date_str, '%Y-%m-%d').date()
                if date.today() > expiry_date:
                    return False, f"账户已过期（有效期至 {expiry_date_str}）"
            except Exception as e:
                logger.error(f"解析有效期日期失败: {e}")
        
        # 验证密码
        password_hash = user.get('password_hash')
        if not password_hash:
            # 兼容旧格式（明文密码）
            if user.get('password') == password:
                # 升级为加密密码
                user['password_hash'] = generate_password_hash(password)
                if 'password' in user:
                    del user['password']
                self._save_users()
                return True, user
            return False, "密码错误"
        
        if check_password_hash(password_hash, password):
            return True, user
        else:
            return False, "密码错误"
    
    def create_user(self, username, password, role='user', expiry_date=None, enabled=True):
        """创建新用户（仅管理员）"""
        self._reload_if_changed()  # 确保数据是最新的
        if username in self.users:
            return False, "用户已存在"
        
        hashed_password = generate_password_hash(password)
        user_data = {
            'username': username,
            'password_hash': hashed_password,
            'role': role,
            'expiry_date': expiry_date or '2099-12-31',
            'created_at': datetime.now().strftime('%Y-%m-%d'),
            'enabled': enabled
        }
        
        self.users[username] = user_data
        if self._save_users():
            return True, user_data
        else:
            return False, "保存用户失败"
    
    def update_user(self, username, password=None, role=None, expiry_date=None, enabled=None):
        """更新用户信息（仅管理员）"""
        self._reload_if_changed()  # 确保数据是最新的
        if username not in self.users:
            return False, "用户不存在"
        
        user = self.users[username]
        
        if password:
            user['password_hash'] = generate_password_hash(password)
        
        if role is not None:
            user['role'] = role
        
        if expiry_date is not None:
            user['expiry_date'] = expiry_date
        
        if enabled is not None:
            user['enabled'] = enabled
        
        if self._save_users():
            return True, user
        else:
            return False, "保存用户失败"
    
    def delete_user(self, username):
        """删除用户（仅管理员，不能删除自己）"""
        self._reload_if_changed()  # 确保数据是最新的
        if username not in self.users:
            return False, "用户不存在"
        
        if username == 'admin':
            return False, "不能删除管理员账户"
        
        del self.users[username]
        if self._save_users():
            return True, "删除成功"
        else:
            return False, "删除失败"
    
    def get_user(self, username):
        """获取用户信息（不包含密码）"""
        self._reload_if_changed()  # 确保数据是最新的
        if username not in self.users:
            return None
        
        user = self.users[username].copy()
        user.pop('password_hash', None)
        user.pop('password', None)
        return user
    
    def list_users(self):
        """列出所有用户（不包含密码）"""
        self._reload_if_changed()  # 确保数据是最新的
        users_list = []
        for username, user in self.users.items():
            user_info = user.copy()
            user_info['username'] = username
            user_info.pop('password_hash', None)
            user_info.pop('password', None)
            users_list.append(user_info)
        return users_list
    
    def is_admin(self, username):
        """检查用户是否为管理员"""
        self._reload_if_changed()  # 确保数据是最新的
        if username not in self.users:
            return False
        return self.users[username].get('role') == 'admin'

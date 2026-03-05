"""
LLM 配置管理模块
使用 JSON 文件存储 LLM 配置数据
"""
import json
import os
from datetime import datetime
import logging

logger = logging.getLogger(__name__)

# 数据目录（支持持久化存储）
DATA_DIR = os.environ.get('DATA_DIR', 'data')
os.makedirs(DATA_DIR, exist_ok=True)

LLM_CONFIG_FILE = os.path.join(DATA_DIR, 'llm_config.json')

# 默认配置（从环境变量读取，兼容现有部署）
DEFAULT_CONFIG = {
    'provider_name': '硅基流动',
    'base_url': os.environ.get('SILICONFLOW_BASE_URL', 'https://api.siliconflow.cn/v1'),
    'api_key': os.environ.get('SILICONFLOW_API_KEY', ''),
    'model': os.environ.get('SILICONFLOW_MODEL', 'Qwen/Qwen2.5-72B-Instruct'),
    'updated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
}


class LLMConfigManager:
    def __init__(self, config_file=LLM_CONFIG_FILE):
        self.config_file = config_file
        self._file_mtime = 0  # 文件修改时间戳
        self.config = self._load_config()
        self._ensure_default_config()
    
    def _load_config(self):
        """从文件加载配置数据"""
        if os.path.exists(self.config_file):
            try:
                # 记录文件修改时间
                self._file_mtime = os.path.getmtime(self.config_file)
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    config_data = json.load(f)
                    return config_data
            except Exception as e:
                logger.error(f"加载 LLM 配置失败: {e}")
                return {}
        return {}
    
    def _reload_if_changed(self):
        """检查文件是否被其他进程修改，如果是则重新加载"""
        if os.path.exists(self.config_file):
            try:
                current_mtime = os.path.getmtime(self.config_file)
                if current_mtime > self._file_mtime:
                    logger.info("检测到 LLM 配置文件变化，重新加载")
                    self.config = self._load_config()
            except Exception as e:
                logger.error(f"检查配置文件变化失败: {e}")
    
    def _save_config(self):
        """保存配置数据到文件"""
        try:
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
            # 更新文件修改时间
            self._file_mtime = os.path.getmtime(self.config_file)
            return True
        except Exception as e:
            logger.error(f"保存 LLM 配置失败: {e}")
            return False
    
    def _ensure_default_config(self):
        """确保配置存在，如果不存在则使用默认值"""
        if not self.config:
            logger.info("创建默认 LLM 配置")
            self.config = DEFAULT_CONFIG.copy()
            self._save_config()
        else:
            # 确保所有必要字段都存在
            updated = False
            for key, default_value in DEFAULT_CONFIG.items():
                if key not in self.config:
                    self.config[key] = default_value
                    updated = True
            if updated:
                self._save_config()
    
    def _mask_api_key(self, api_key):
        """对 API Key 进行脱敏处理"""
        if not api_key:
            return ''
        if len(api_key) <= 8:
            return '****'
        # 显示前4位 + **** + 后4位
        return f"{api_key[:4]}****{api_key[-4:]}"
    
    def get_config(self):
        """获取完整配置（含 API Key 明文，仅供后端内部使用）"""
        self._reload_if_changed()
        return self.config.copy()
    
    def get_config_masked(self):
        """获取脱敏配置（前端显示用）"""
        self._reload_if_changed()
        config = self.config.copy()
        config['api_key'] = self._mask_api_key(config.get('api_key', ''))
        return config
    
    def update_config(self, provider_name=None, base_url=None, api_key=None, model=None):
        """更新配置"""
        self._reload_if_changed()
        
        if provider_name is not None:
            self.config['provider_name'] = provider_name
        
        if base_url is not None:
            # 确保 URL 格式正确（移除末尾斜杠）
            self.config['base_url'] = base_url.rstrip('/')
        
        if api_key is not None:
            # 如果 API Key 包含 ****（脱敏符），则不更新（保留原值）
            if '****' not in api_key:
                self.config['api_key'] = api_key
        
        if model is not None:
            self.config['model'] = model
        
        # 更新时间戳
        self.config['updated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        if self._save_config():
            return True, self.get_config_masked()
        else:
            return False, "保存配置失败"
    
    def get_api_url(self):
        """获取完整的 API URL（用于发送请求）"""
        self._reload_if_changed()
        base_url = self.config.get('base_url', '').rstrip('/')
        return f"{base_url}/chat/completions"
    
    def get_api_key(self):
        """获取 API Key（内部使用）"""
        self._reload_if_changed()
        return self.config.get('api_key', '')
    
    def get_model(self):
        """获取模型名称"""
        self._reload_if_changed()
        return self.config.get('model', 'Qwen/Qwen2.5-72B-Instruct')
    
    def get_base_url(self):
        """获取 API 基础 URL"""
        self._reload_if_changed()
        return self.config.get('base_url', 'https://api.siliconflow.cn/v1').rstrip('/')

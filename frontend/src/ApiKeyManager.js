import React, { useState, useEffect, useContext } from 'react';
import axios from 'axios';
import { LanguageContext } from './App';
import { getTranslation } from './i18n';
import './ApiKeyManager.css';

function ApiKeyManager() {
  const language = useContext(LanguageContext);
  const [apiKeys, setApiKeys] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  
  // 新建API密钥表单
  const [showAddForm, setShowAddForm] = useState(false);
  const [newKey, setNewKey] = useState({
    app_name: '',
    allowed_origins: '',
    description: '',
    rate_limit: 100,
    enabled: true
  });
  
  // 编辑API密钥
  const [editingKey, setEditingKey] = useState(null);
  
  // 新创建的密钥（用于显示一次性密钥）
  const [createdKey, setCreatedKey] = useState(null);
  
  // 日志查看
  const [showLogs, setShowLogs] = useState(false);
  const [logs, setLogs] = useState([]);
  const [logsLoading, setLogsLoading] = useState(false);
  const [selectedKeyId, setSelectedKeyId] = useState(null);

  useEffect(() => {
    loadApiKeys();
  }, []);

  const loadApiKeys = async () => {
    try {
      setLoading(true);
      setError('');
      const response = await axios.get('/api/admin/api-keys', {
        withCredentials: true
      });
      if (response.data.success) {
        setApiKeys(response.data.api_keys);
      }
    } catch (err) {
      // 不清空已有数据，只显示错误
      if (err.response?.status === 401) {
        setError('登录已过期，请重新登录');
      } else {
        setError(err.response?.data?.error || getTranslation(language, 'apiKeys.error'));
      }
    } finally {
      setLoading(false);
    }
  };

  const handleCreateKey = async (e) => {
    e.preventDefault();
    setError('');
    setSuccess('');

    try {
      const response = await axios.post('/api/admin/api-keys', {
        ...newKey,
        allowed_origins: newKey.allowed_origins.split('\n').filter(x => x.trim())
      }, {
        withCredentials: true
      });
      
      if (response.data.success) {
        setCreatedKey(response.data.data);
        setNewKey({
          app_name: '',
          allowed_origins: '',
          description: '',
          rate_limit: 100,
          enabled: true
        });
        setShowAddForm(false);
        loadApiKeys();
      }
    } catch (err) {
      setError(err.response?.data?.error || getTranslation(language, 'apiKeys.error'));
    }
  };

  const handleUpdateKey = async (e) => {
    e.preventDefault();
    setError('');
    setSuccess('');

    try {
      const updateData = {
        app_name: editingKey.app_name,
        allowed_origins: editingKey.allowed_origins,
        description: editingKey.description,
        rate_limit: editingKey.rate_limit,
        enabled: editingKey.enabled
      };

      const response = await axios.put(`/api/admin/api-keys/${editingKey.key_id}`, updateData, {
        withCredentials: true
      });
      
      if (response.data.success) {
        setSuccess(getTranslation(language, 'apiKeys.updateSuccess'));
        setEditingKey(null);
        loadApiKeys();
      }
    } catch (err) {
      setError(err.response?.data?.error || getTranslation(language, 'apiKeys.error'));
    }
  };

  const handleDeleteKey = async (keyId) => {
    if (!window.confirm(getTranslation(language, 'apiKeys.deleteConfirm'))) {
      return;
    }

    try {
      const response = await axios.delete(`/api/admin/api-keys/${keyId}`, {
        withCredentials: true
      });
      
      if (response.data.success) {
        setSuccess(getTranslation(language, 'apiKeys.deleteSuccess'));
        loadApiKeys();
      }
    } catch (err) {
      setError(err.response?.data?.error || getTranslation(language, 'apiKeys.error'));
    }
  };

  const startEdit = (key) => {
    setEditingKey({
      ...key,
      allowed_origins: (key.allowed_origins || []).join('\n')
    });
  };

  const copyToClipboard = async (text) => {
    try {
      await navigator.clipboard.writeText(text);
      setSuccess(getTranslation(language, 'apiKeys.keyCopied'));
      setTimeout(() => setSuccess(''), 3000);
    } catch (err) {
      console.error('复制失败:', err);
    }
  };

  const loadLogs = async (keyId = null) => {
    try {
      setLogsLoading(true);
      setSelectedKeyId(keyId);
      const params = keyId ? `?key_id=${keyId}` : '';
      const response = await axios.get(`/api/admin/api-logs${params}`, {
        withCredentials: true
      });
      if (response.data.success) {
        setLogs(response.data.logs);
      }
    } catch (err) {
      console.error('加载日志失败:', err);
    } finally {
      setLogsLoading(false);
    }
  };

  const viewLogs = (keyId) => {
    loadLogs(keyId);
    setShowLogs(true);
  };

  const formatDate = (dateStr) => {
    if (!dateStr) return getTranslation(language, 'apiKeys.never');
    return dateStr;
  };

  return (
    <div className="api-key-manager">
      {error && <div className="alert alert-error">{error}</div>}
      {success && <div className="alert alert-success">{success}</div>}

      {/* 显示新创建的密钥 */}
      {createdKey && (
        <div className="created-key-modal">
          <div className="created-key-content">
            <h3>{getTranslation(language, 'apiKeys.createSuccess')}</h3>
            <div className="key-warning">
              {getTranslation(language, 'apiKeys.keyWarning')}
            </div>
            <div className="key-display">
              <code>{createdKey.api_key}</code>
              <button 
                onClick={() => copyToClipboard(createdKey.api_key)}
                className="btn btn-copy"
              >
                {getTranslation(language, 'apiKeys.copyKey')}
              </button>
            </div>
            <button 
              onClick={() => setCreatedKey(null)}
              className="btn btn-primary"
            >
              {getTranslation(language, 'apiKeys.logsClose')}
            </button>
          </div>
        </div>
      )}

      <div className="api-actions">
        <button 
          onClick={() => setShowAddForm(!showAddForm)} 
          className="btn btn-primary"
        >
          {showAddForm ? getTranslation(language, 'apiKeys.cancel') : getTranslation(language, 'apiKeys.addKey')}
        </button>
        <button onClick={loadApiKeys} className="btn btn-secondary">
          {getTranslation(language, 'admin.refreshList')}
        </button>
        <button onClick={() => viewLogs(null)} className="btn btn-secondary">
          {getTranslation(language, 'apiKeys.viewLogs')}
        </button>
      </div>

      {/* 创建API密钥表单 */}
      {showAddForm && (
        <div className="api-form">
          <h3>{getTranslation(language, 'apiKeys.createKey')}</h3>
          <form onSubmit={handleCreateKey}>
            <div className="form-row">
              <label>{getTranslation(language, 'apiKeys.appNameLabel')}</label>
              <input
                type="text"
                value={newKey.app_name}
                onChange={(e) => setNewKey({ ...newKey, app_name: e.target.value })}
                required
                className="form-input"
                placeholder={getTranslation(language, 'apiKeys.appNamePlaceholder')}
              />
            </div>
            <div className="form-row">
              <label>{getTranslation(language, 'apiKeys.allowedOriginsLabel')}</label>
              <textarea
                value={newKey.allowed_origins}
                onChange={(e) => setNewKey({ ...newKey, allowed_origins: e.target.value })}
                className="form-input form-textarea"
                placeholder={getTranslation(language, 'apiKeys.allowedOriginsPlaceholder')}
                rows={3}
              />
            </div>
            <div className="form-row">
              <label>{getTranslation(language, 'apiKeys.descriptionLabel')}</label>
              <input
                type="text"
                value={newKey.description}
                onChange={(e) => setNewKey({ ...newKey, description: e.target.value })}
                className="form-input"
                placeholder={getTranslation(language, 'apiKeys.descriptionPlaceholder')}
              />
            </div>
            <div className="form-row">
              <label>{getTranslation(language, 'apiKeys.rateLimitLabel')}</label>
              <input
                type="number"
                value={newKey.rate_limit}
                onChange={(e) => setNewKey({ ...newKey, rate_limit: parseInt(e.target.value) || 100 })}
                className="form-input"
                min={0}
              />
            </div>
            <button type="submit" className="btn btn-primary">
              {getTranslation(language, 'apiKeys.createKey')}
            </button>
          </form>
        </div>
      )}

      {/* API密钥列表 */}
      {loading ? (
        <div className="loading">{getTranslation(language, 'apiKeys.loading')}</div>
      ) : apiKeys.length === 0 ? (
        <div className="no-data">{getTranslation(language, 'apiKeys.noKeys')}</div>
      ) : (
        <div className="api-keys-table-container">
          <table className="api-keys-table">
            <thead>
              <tr>
                <th>{getTranslation(language, 'apiKeys.appName')}</th>
                <th>{getTranslation(language, 'apiKeys.keyPrefix')}</th>
                <th>{getTranslation(language, 'apiKeys.allowedOrigins')}</th>
                <th>{getTranslation(language, 'apiKeys.usageCount')}</th>
                <th>{getTranslation(language, 'apiKeys.lastUsedAt')}</th>
                <th>{getTranslation(language, 'apiKeys.status')}</th>
                <th>{getTranslation(language, 'apiKeys.actions')}</th>
              </tr>
            </thead>
            <tbody>
              {apiKeys.map((key) => (
                <tr key={key.key_id}>
                  <td>
                    <div className="app-name">{key.app_name}</div>
                    {key.description && (
                      <div className="description">{key.description}</div>
                    )}
                  </td>
                  <td>
                    <code className="key-prefix">{key.key_prefix}</code>
                    <button 
                      onClick={() => copyToClipboard(key.api_key || key.key_prefix)}
                      className="btn-copy-small"
                      title={getTranslation(language, 'apiKeys.copyKey')}
                    >
                      📋
                    </button>
                  </td>
                  <td>
                    {key.allowed_origins && key.allowed_origins.length > 0 ? (
                      <div className="origins-list">
                        {key.allowed_origins.map((origin, idx) => (
                          <span key={idx} className="origin-tag">{origin}</span>
                        ))}
                      </div>
                    ) : (
                      <span className="no-limit">{getTranslation(language, 'apiKeys.noLimit')}</span>
                    )}
                  </td>
                  <td>{key.usage_count || 0}</td>
                  <td>{formatDate(key.last_used_at)}</td>
                  <td>
                    <span className={`badge ${key.enabled ? 'badge-success' : 'badge-danger'}`}>
                      {key.enabled ? getTranslation(language, 'apiKeys.enabled') : getTranslation(language, 'apiKeys.disabled')}
                    </span>
                  </td>
                  <td>
                    <button onClick={() => copyToClipboard(key.key_id)} className="btn-small btn-copy-id" title="复制密钥ID">
                      ID
                    </button>
                    <button onClick={() => startEdit(key)} className="btn-small btn-edit">
                      {getTranslation(language, 'apiKeys.edit')}
                    </button>
                    <button onClick={() => viewLogs(key.key_id)} className="btn-small btn-view">
                      {getTranslation(language, 'apiKeys.viewLogs')}
                    </button>
                    <button onClick={() => handleDeleteKey(key.key_id)} className="btn-small btn-delete">
                      {getTranslation(language, 'apiKeys.delete')}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* 编辑API密钥弹窗 */}
      {editingKey && (
        <div className="modal">
          <div className="modal-content">
            <h3>{getTranslation(language, 'apiKeys.updateKey')}: {editingKey.app_name}</h3>
            <form onSubmit={handleUpdateKey}>
              <div className="form-row">
                <label>{getTranslation(language, 'apiKeys.appNameLabel')}</label>
                <input
                  type="text"
                  value={editingKey.app_name}
                  onChange={(e) => setEditingKey({ ...editingKey, app_name: e.target.value })}
                  required
                  className="form-input"
                />
              </div>
              <div className="form-row">
                <label>{getTranslation(language, 'apiKeys.allowedOriginsLabel')}</label>
                <textarea
                  value={editingKey.allowed_origins}
                  onChange={(e) => setEditingKey({ ...editingKey, allowed_origins: e.target.value })}
                  className="form-input form-textarea"
                  rows={3}
                />
              </div>
              <div className="form-row">
                <label>{getTranslation(language, 'apiKeys.descriptionLabel')}</label>
                <input
                  type="text"
                  value={editingKey.description || ''}
                  onChange={(e) => setEditingKey({ ...editingKey, description: e.target.value })}
                  className="form-input"
                />
              </div>
              <div className="form-row">
                <label>{getTranslation(language, 'apiKeys.rateLimitLabel')}</label>
                <input
                  type="number"
                  value={editingKey.rate_limit}
                  onChange={(e) => setEditingKey({ ...editingKey, rate_limit: parseInt(e.target.value) || 100 })}
                  className="form-input"
                  min={0}
                />
              </div>
              <div className="form-row">
                <label>
                  <input
                    type="checkbox"
                    checked={editingKey.enabled}
                    onChange={(e) => setEditingKey({ ...editingKey, enabled: e.target.checked })}
                  />
                  {getTranslation(language, 'apiKeys.enabledLabel')}
                </label>
              </div>
              <div className="form-actions">
                <button type="submit" className="btn btn-primary">
                  {getTranslation(language, 'apiKeys.save')}
                </button>
                <button type="button" onClick={() => setEditingKey(null)} className="btn btn-secondary">
                  {getTranslation(language, 'apiKeys.cancel')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* 日志查看弹窗 */}
      {showLogs && (
        <div className="modal logs-modal">
          <div className="modal-content modal-large">
            <h3>{getTranslation(language, 'apiKeys.logsTitle')}</h3>
            {logsLoading ? (
              <div className="loading">{getTranslation(language, 'apiKeys.loading')}</div>
            ) : logs.length === 0 ? (
              <div className="no-data">{getTranslation(language, 'apiKeys.logsNoData')}</div>
            ) : (
              <div className="logs-table-container">
                <table className="logs-table">
                  <thead>
                    <tr>
                      <th>{getTranslation(language, 'apiKeys.logsTime')}</th>
                      <th>{getTranslation(language, 'apiKeys.logsKeyId')}</th>
                      <th>{getTranslation(language, 'apiKeys.logsEndpoint')}</th>
                      <th>{getTranslation(language, 'apiKeys.logsMethod')}</th>
                      <th>{getTranslation(language, 'apiKeys.logsStatus')}</th>
                      <th>{getTranslation(language, 'apiKeys.logsIp')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {logs.map((log, idx) => (
                      <tr key={idx}>
                        <td>{log.timestamp}</td>
                        <td><code>{log.key_id}</code></td>
                        <td><code>{log.endpoint}</code></td>
                        <td><span className={`method-${log.method.toLowerCase()}`}>{log.method}</span></td>
                        <td>
                          <span className={`status-${Math.floor(log.status_code / 100)}xx`}>
                            {log.status_code}
                          </span>
                        </td>
                        <td>{log.ip_address}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="form-actions">
              <button onClick={() => setShowLogs(false)} className="btn btn-secondary">
                {getTranslation(language, 'apiKeys.logsClose')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default ApiKeyManager;

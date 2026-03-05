import React, { useState, useEffect, useContext } from 'react';
import axios from 'axios';
import { LanguageContext } from './App';
import { getTranslation } from './i18n';
import './AdminPanel.css';

function LLMSettings() {
  const language = useContext(LanguageContext);
  const [config, setConfig] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  
  // 编辑模式
  const [isEditing, setIsEditing] = useState(false);
  const [editConfig, setEditConfig] = useState({
    provider_name: '',
    base_url: '',
    api_key: '',
    model: ''
  });
  
  // 测试连接
  const [isTesting, setIsTesting] = useState(false);
  const [testResult, setTestResult] = useState(null);
  
  // 显示/隐藏 API Key
  const [showApiKey, setShowApiKey] = useState(false);

  useEffect(() => {
    loadConfig();
  }, []);

  const loadConfig = async () => {
    try {
      setLoading(true);
      setError('');
      const response = await axios.get('/api/admin/llm-config', {
        withCredentials: true
      });
      if (response.data.success) {
        setConfig(response.data.config);
      }
    } catch (err) {
      if (err.response?.status === 401) {
        setError('登录已过期，请重新登录');
      } else {
        setError(err.response?.data?.error || '加载配置失败');
      }
    } finally {
      setLoading(false);
    }
  };

  const handleEdit = () => {
    setEditConfig({
      provider_name: config?.provider_name || '',
      base_url: config?.base_url || '',
      api_key: '', // 不显示脱敏值，让用户输入新值或留空
      model: config?.model || ''
    });
    setIsEditing(true);
    setError('');
    setSuccess('');
    setTestResult(null);
  };

  const handleCancel = () => {
    setIsEditing(false);
    setEditConfig({
      provider_name: '',
      base_url: '',
      api_key: '',
      model: ''
    });
    setTestResult(null);
  };

  const handleSave = async (e) => {
    e.preventDefault();
    setError('');
    setSuccess('');

    try {
      const response = await axios.put('/api/admin/llm-config', editConfig, {
        withCredentials: true
      });
      
      if (response.data.success) {
        setConfig(response.data.config);
        setSuccess(getTranslation(language, 'llmSettings.saveSuccess'));
        setIsEditing(false);
        setEditConfig({
          provider_name: '',
          base_url: '',
          api_key: '',
          model: ''
        });
      }
    } catch (err) {
      setError(err.response?.data?.error || getTranslation(language, 'llmSettings.saveFailed'));
    }
  };

  const handleTestConnection = async () => {
    setIsTesting(true);
    setTestResult(null);
    setError('');

    try {
      // 使用编辑中的配置进行测试（如果在编辑模式）
      const testConfig = isEditing ? {
        base_url: editConfig.base_url || config?.base_url,
        api_key: editConfig.api_key || '', // 如果为空，后端会使用保存的值
        model: editConfig.model || config?.model
      } : {};

      const response = await axios.post('/api/admin/llm-config/test', testConfig, {
        withCredentials: true
      });
      
      if (response.data.success) {
        setTestResult({
          success: true,
          message: getTranslation(language, 'llmSettings.testSuccess'),
          response: response.data.model_response
        });
      } else {
        setTestResult({
          success: false,
          message: response.data.error || getTranslation(language, 'llmSettings.testFailed')
        });
      }
    } catch (err) {
      setTestResult({
        success: false,
        message: err.response?.data?.error || getTranslation(language, 'llmSettings.testFailed')
      });
    } finally {
      setIsTesting(false);
    }
  };

  if (loading) {
    return <div className="loading">{getTranslation(language, 'common.loading')}</div>;
  }

  return (
    <div className="llm-settings">
      <div className="section-header">
        <h2>{getTranslation(language, 'llmSettings.title')}</h2>
        {!isEditing && (
          <button className="btn btn-primary" onClick={handleEdit}>
            {getTranslation(language, 'llmSettings.edit')}
          </button>
        )}
      </div>

      {error && <div className="error-message">{error}</div>}
      {success && <div className="success-message">{success}</div>}

      {isEditing ? (
        // 编辑模式
        <form onSubmit={handleSave} className="config-form">
          <div className="form-group">
            <label>{getTranslation(language, 'llmSettings.providerName')}：</label>
            <input
              type="text"
              value={editConfig.provider_name}
              onChange={(e) => setEditConfig({...editConfig, provider_name: e.target.value})}
              placeholder={getTranslation(language, 'llmSettings.providerNamePlaceholder')}
            />
          </div>

          <div className="form-group">
            <label>{getTranslation(language, 'llmSettings.baseUrl')}：</label>
            <input
              type="text"
              value={editConfig.base_url}
              onChange={(e) => setEditConfig({...editConfig, base_url: e.target.value})}
              placeholder={getTranslation(language, 'llmSettings.baseUrlPlaceholder')}
            />
          </div>

          <div className="form-group">
            <label>{getTranslation(language, 'llmSettings.apiKey')}：</label>
            <div className="input-with-button">
              <input
                type={showApiKey ? "text" : "password"}
                value={editConfig.api_key}
                onChange={(e) => setEditConfig({...editConfig, api_key: e.target.value})}
                placeholder={getTranslation(language, 'llmSettings.apiKeyPlaceholder')}
              />
              <button 
                type="button" 
                className="btn btn-small"
                onClick={() => setShowApiKey(!showApiKey)}
              >
                {showApiKey ? getTranslation(language, 'llmSettings.hideApiKey') : getTranslation(language, 'llmSettings.showApiKey')}
              </button>
            </div>
            <small className="form-hint">
              {config?.api_key ? `当前: ${config.api_key}` : getTranslation(language, 'llmSettings.notConfigured')}
            </small>
          </div>

          <div className="form-group">
            <label>{getTranslation(language, 'llmSettings.model')}：</label>
            <input
              type="text"
              value={editConfig.model}
              onChange={(e) => setEditConfig({...editConfig, model: e.target.value})}
              placeholder={getTranslation(language, 'llmSettings.modelPlaceholder')}
            />
          </div>

          <div className="form-actions">
            <button type="submit" className="btn btn-primary">
              {getTranslation(language, 'llmSettings.save')}
            </button>
            <button type="button" className="btn btn-secondary" onClick={handleCancel}>
              {getTranslation(language, 'llmSettings.cancel')}
            </button>
            <button 
              type="button" 
              className="btn btn-test"
              onClick={handleTestConnection}
              disabled={isTesting}
            >
              {isTesting ? getTranslation(language, 'llmSettings.testing') : getTranslation(language, 'llmSettings.testConnection')}
            </button>
          </div>

          {testResult && (
            <div className={`test-result ${testResult.success ? 'success' : 'error'}`}>
              <span className="test-icon">{testResult.success ? '✓' : '✗'}</span>
              <span className="test-message">{testResult.message}</span>
              {testResult.response && (
                <div className="test-response">
                  <small>模型响应: {testResult.response}</small>
                </div>
              )}
            </div>
          )}
        </form>
      ) : (
        // 查看模式
        <div className="config-display">
          <div className="config-item">
            <span className="config-label">{getTranslation(language, 'llmSettings.providerName')}：</span>
            <span className="config-value">{config?.provider_name || '-'}</span>
          </div>

          <div className="config-item">
            <span className="config-label">{getTranslation(language, 'llmSettings.baseUrl')}：</span>
            <span className="config-value">{config?.base_url || '-'}</span>
          </div>

          <div className="config-item">
            <span className="config-label">{getTranslation(language, 'llmSettings.apiKey')}：</span>
            <span className="config-value">
              {config?.api_key ? (
                <span className="api-key-masked">{config.api_key}</span>
              ) : (
                <span className="not-configured">{getTranslation(language, 'llmSettings.notConfigured')}</span>
              )}
            </span>
          </div>

          <div className="config-item">
            <span className="config-label">{getTranslation(language, 'llmSettings.model')}：</span>
            <span className="config-value">{config?.model || '-'}</span>
          </div>

          <div className="config-item">
            <span className="config-label">{getTranslation(language, 'llmSettings.updatedAt')}：</span>
            <span className="config-value">{config?.updated_at || '-'}</span>
          </div>

          <div className="config-actions">
            <button 
              className="btn btn-test"
              onClick={handleTestConnection}
              disabled={isTesting}
            >
              {isTesting ? getTranslation(language, 'llmSettings.testing') : getTranslation(language, 'llmSettings.testConnection')}
            </button>
          </div>

          {testResult && (
            <div className={`test-result ${testResult.success ? 'success' : 'error'}`}>
              <span className="test-icon">{testResult.success ? '✓' : '✗'}</span>
              <span className="test-message">{testResult.message}</span>
              {testResult.response && (
                <div className="test-response">
                  <small>模型响应: {testResult.response}</small>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default LLMSettings;

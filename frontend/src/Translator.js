import React, { useState, useContext } from 'react';
import axios from 'axios';
import './App.css';
import { LanguageContext } from './App';
import { getTranslation } from './i18n';

const LANGUAGES = [
  { code: 'auto', name: '自动检测', nameJa: '自動検出' },
  { code: 'zh', name: '中文', nameJa: '中国語' },
  { code: 'en', name: '英语', nameJa: '英語' },
  { code: 'ja', name: '日语', nameJa: '日本語' },
  { code: 'ko', name: '韩语', nameJa: '韓国語' },
  { code: 'fr', name: '法语', nameJa: 'フランス語' },
  { code: 'de', name: '德语', nameJa: 'ドイツ語' },
  { code: 'es', name: '西班牙语', nameJa: 'スペイン語' },
  { code: 'ru', name: '俄语', nameJa: 'ロシア語' },
  { code: 'it', name: '意大利语', nameJa: 'イタリア語' },
];

function Translator({ currentUser, onLogout, onViewChange }) {
  const language = useContext(LanguageContext);
  const [file, setFile] = useState(null);
  const [sourceLang, setSourceLang] = useState('auto');
  const [targetLang, setTargetLang] = useState('zh');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [progress, setProgress] = useState(0);
  const [progressMessage, setProgressMessage] = useState('');
  const [taskId, setTaskId] = useState(null);
  const [showChangePassword, setShowChangePassword] = useState(false);
  const [oldPassword, setOldPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [passwordError, setPasswordError] = useState('');
  const [passwordSuccess, setPasswordSuccess] = useState('');

  const handleFileChange = (e) => {
    const selectedFile = e.target.files[0];
    if (selectedFile) {
      const allowedExtensions = ['.docx', '.pptx', '.xlsx', '.pdf'];
      const fileExtension = selectedFile.name.toLowerCase().substring(selectedFile.name.lastIndexOf('.'));

      if (allowedExtensions.includes(fileExtension)) {
        setFile(selectedFile);
        setError('');
        setSuccess('');
      } else {
        setError(getTranslation(language, 'translator.errorFileFormat'));
        setFile(null);
      }
    }
  };

  const handleTranslate = async () => {
    if (!file) {
      setError(getTranslation(language, 'translator.errorNoFile'));
      return;
    }

    setLoading(true);
    setError('');
    setSuccess('');
    setProgress(0);
    setProgressMessage('准备开始翻译...');
    setTaskId(null);

    // 轮询翻译结果的函数（必须在 pollProgress 之前定义，因为 pollProgress 会调用它）
    const pollTranslationResult = async (taskId) => {
      const maxAttempts = 60; // 最多尝试60次（5分钟）
      let attempts = 0;
      
      const poll = async () => {
        try {
          const response = await axios.get(`/api/translate/result/${taskId}`, {
            responseType: 'blob',
            timeout: 5000,
            withCredentials: true
          });
          
          if (response.status === 200 && response.data instanceof Blob) {
            // 翻译完成，下载文件
            const url = window.URL.createObjectURL(response.data);
            const link = document.createElement('a');
            link.href = url;
            link.setAttribute('download', `translated_${file.name}`);
            document.body.appendChild(link);
            link.click();
            link.remove();
            window.URL.revokeObjectURL(url);
            
            setProgress(100);
            setProgressMessage(getTranslation(language, 'translator.progress'));
            setSuccess(getTranslation(language, 'translator.success'));
            setFile(null);
            document.getElementById('file-input').value = '';
            setLoading(false);
            
            // 延迟清除进度
            setTimeout(() => {
              setProgress(0);
              setProgressMessage('');
            }, 3000);
          } else if (response.status === 202) {
            // 仍在处理中，继续轮询
            attempts++;
            if (attempts < maxAttempts) {
              setTimeout(poll, 2000); // 每2秒轮询一次
            } else {
              setError('翻译超时，请重试');
              setLoading(false);
            }
          }
        } catch (err) {
          if (err.response?.status === 401) {
            setError(getTranslation(language, 'login.loginError'));
            onLogout();
            return;
          }
          if (err.response?.status === 500) {
            // 翻译出错
            const reader = new FileReader();
            reader.onload = () => {
              try {
                const errorData = JSON.parse(reader.result);
                setError(errorData.error || '翻译失败');
              } catch {
                setError('翻译失败');
              }
            };
            reader.readAsText(err.response.data);
            setLoading(false);
          } else {
            // 网络错误，继续重试
            attempts++;
            if (attempts < maxAttempts) {
              setTimeout(poll, 2000);
            } else {
              setError('连接超时，请检查网络');
              setLoading(false);
            }
          }
        }
      };
      
      // 开始轮询
      setTimeout(poll, 1000); // 1秒后开始第一次轮询
    };

    // 轮询进度的函数（必须在使用之前定义）
    const pollProgress = async (taskId) => {
      const maxAttempts = 1800; // 最多尝试1800次（30分钟，支持超长文档翻译）
      let attempts = 0;
      let consecutiveErrors = 0; // 连续错误计数
      const maxConsecutiveErrors = 15; // 连续错误超过15次才停止（更宽容）
      let lastProgress = 0; // 记录上次的进度，用于检测是否卡住
      let lastUpdateTime = Date.now(); // 记录上次进度更新时间
      let lastMessage = ''; // 记录上次的消息，用于检测是否卡住
      
      const poll = async () => {
        try {
          const response = await axios.get(`/api/progress-json/${taskId}`, {
            timeout: 5000, // 增加超时时间到5秒
            withCredentials: true
          });
          
          // 成功获取到响应，重置连续错误计数
          consecutiveErrors = 0;
          
          if (response.data) {
            const data = response.data;
            const currentProgress = data.progress || 0;
            const currentMessage = data.message || '处理中...';
            console.log('轮询获取进度:', data);
            setProgress(currentProgress);
            setProgressMessage(currentMessage);
            
            // 检测进度是否卡住（20分钟内进度和消息都不变，给大文件翻译更多时间）
            // 只要消息有更新或者进度有变化，就重置更新时间
            const now = Date.now();
            
            // 如果进度或消息有更新，重置更新时间
            if (currentProgress !== lastProgress || currentMessage !== lastMessage) {
              lastProgress = currentProgress;
              lastMessage = currentMessage;
              lastUpdateTime = now;
            } else if (currentProgress < 100) {
              // 进度和消息都没变化，但仍在处理中，检查是否超过20分钟
              const timeSinceUpdate = now - lastUpdateTime;
              if (timeSinceUpdate > 20 * 60 * 1000) { // 20分钟 = 1200秒 = 1200000毫秒
                setError('翻译进度长时间无更新（超过20分钟），可能已中断。请重新尝试或联系管理员');
                setLoading(false);
                return;
              }
              // 继续等待（因为可能是正常的长耗时翻译，比如大量文本的并发翻译）
            }
            
            if (data.progress >= 100) {
              pollTranslationResult(taskId);
              return;
            }
            
            if (data.error) {
              setError(data.message || '翻译失败');
              setLoading(false);
              return;
            }
          }
          
          attempts++;
          if (attempts < maxAttempts) {
            setTimeout(poll, 1000); // 每1秒轮询一次
          } else {
            setError('进度更新超时，请检查网络连接或联系管理员');
            setLoading(false);
          }
        } catch (err) {
          consecutiveErrors++;
          console.error('轮询进度错误:', err, `连续错误: ${consecutiveErrors}/${maxConsecutiveErrors}`);
          
          // 只有连续错误超过阈值才停止
          if (consecutiveErrors >= maxConsecutiveErrors) {
            setError('无法获取进度信息，连接可能已断开');
            setLoading(false);
            return;
          }
          
          attempts++;
          if (attempts < maxAttempts) {
            // 网络错误时稍长一点间隔再重试
            setTimeout(poll, 2000);
          } else {
            setError('进度更新超时，请检查网络连接');
            setLoading(false);
          }
        }
      };
      
      setTimeout(poll, 500);
    };

    try {
      const formData = new FormData();
      formData.append('file', file);
      formData.append('source_lang', sourceLang);
      formData.append('target_lang', targetLang);

      // 发送翻译请求，获取task_id（添加 withCredentials）
      // 注意：不要手动设置 Content-Type，axios 会自动为 FormData 设置正确的
      // multipart/form-data 并附带 boundary 参数
      const startResponse = await axios.post('/api/translate', formData, {
        withCredentials: true,
        timeout: 600000, // 10分钟上传超时
        onUploadProgress: (progressEvent) => {
          if (progressEvent.total) {
            const uploadPercent = Math.round((progressEvent.loaded / progressEvent.total) * 100);
            setProgressMessage(`正在上传文件... ${uploadPercent}%`);
          } else {
            setProgressMessage(`正在上传文件... ${Math.round(progressEvent.loaded / 1024)}KB`);
          }
        }
      });

      const actualTaskId = startResponse.data.task_id;
      setTaskId(actualTaskId);
      console.log('任务ID:', actualTaskId);

      // 使用轮询方式获取进度（更可靠，支持认证）
      // EventSource 在跨域和认证方面可能有问题，直接使用轮询
      pollProgress(actualTaskId);

    } catch (err) {
      if (err.response?.status === 401) {
        setError('未登录或登录已过期，请重新登录');
        onLogout();
        return;
      }
      if (err.response?.data) {
        const errorData = err.response.data;
        setError(errorData.error || '翻译失败，请重试');
        setProgressMessage(`错误: ${errorData.error || '翻译失败'}`);
      } else {
        setError(err.message || '翻译失败，请重试');
        setProgressMessage('翻译失败');
      }
      setLoading(false);
    }
  };

  // 修改密码的处理函数
  const handleChangePassword = async (e) => {
    e.preventDefault();
    setPasswordError('');
    setPasswordSuccess('');

    if (!oldPassword || !newPassword || !confirmPassword) {
      setPasswordError(getTranslation(language, 'changePassword.errorEmpty'));
      return;
    }

    if (newPassword !== confirmPassword) {
      setPasswordError(getTranslation(language, 'changePassword.errorMismatch'));
      return;
    }

    if (newPassword.length < 6) {
      setPasswordError(getTranslation(language, 'changePassword.errorLength'));
      return;
    }

    try {
      const response = await axios.put('/api/user/password', {
        old_password: oldPassword,
        new_password: newPassword
      }, {
        withCredentials: true
      });

      if (response.data.success) {
        setPasswordSuccess(getTranslation(language, 'changePassword.success'));
        setOldPassword('');
        setNewPassword('');
        setConfirmPassword('');
        setTimeout(() => {
          setShowChangePassword(false);
          setPasswordSuccess('');
        }, 2000);
      }
    } catch (err) {
      if (err.response?.data?.error) {
        setPasswordError(err.response.data.error);
      } else {
        setPasswordError('修改密码失败，请重试');
      }
    }
  };

  return (
    <div className="App">
      <div className="container">
        <div className="header-bar">
          <h1 className="title">{getTranslation(language, 'translator.title')}</h1>
          <div className="header-actions">
            <span className="user-info">{getTranslation(language, 'translator.currentUser')}: {currentUser?.username}</span>
            <button onClick={() => setShowChangePassword(true)} className="change-password-button">
              {getTranslation(language, 'translator.changePassword')}
            </button>
            {currentUser?.role === 'admin' && (
              <button onClick={() => onViewChange('admin')} className="admin-button">
                {getTranslation(language, 'translator.userManagement')}
              </button>
            )}
            <button onClick={onLogout} className="logout-button">
              {getTranslation(language, 'translator.logout')}
            </button>
          </div>
        </div>
        
        <p className="subtitle">{getTranslation(language, 'translator.subtitle')}</p>

        <div className="upload-section">
          <div className="file-upload">
            <input
              id="file-input"
              type="file"
              accept=".docx,.pptx,.xlsx,.pdf"
              onChange={handleFileChange}
              className="file-input"
            />
            <label htmlFor="file-input" className="file-label">
              {file ? file.name : getTranslation(language, 'translator.fileInput')}
            </label>
          </div>
        </div>

        <div className="language-section">
          <div className="language-selector">
            <label htmlFor="source-lang">{getTranslation(language, 'translator.sourceLang')}</label>
            <select
              id="source-lang"
              value={sourceLang}
              onChange={(e) => setSourceLang(e.target.value)}
              className="select-input"
            >
              {LANGUAGES.map(lang => (
                <option key={lang.code} value={lang.code}>
                  {language === 'ja' ? (lang.nameJa || lang.name) : lang.name}
                </option>
              ))}
            </select>
          </div>

          <div className="language-selector">
            <label htmlFor="target-lang">{getTranslation(language, 'translator.targetLang')}</label>
            <select
              id="target-lang"
              value={targetLang}
              onChange={(e) => setTargetLang(e.target.value)}
              className="select-input"
            >
              {LANGUAGES.filter(lang => lang.code !== 'auto').map(lang => (
                <option key={lang.code} value={lang.code}>
                  {language === 'ja' ? (lang.nameJa || lang.name) : lang.name}
                </option>
              ))}
            </select>
          </div>
        </div>

        {error && <div className="error-message">{error}</div>}
        {success && <div className="success-message">{success}</div>}

        {/* 进度条 */}
        {loading && (
          <div className="progress-section">
            <div className="progress-bar-container">
              <div 
                className="progress-bar" 
                style={{ width: `${progress}%` }}
              ></div>
            </div>
            <div className="progress-text">
              {progressMessage || getTranslation(language, 'translator.progress')} ({progress}%)
            </div>
          </div>
        )}

        <button
          onClick={handleTranslate}
          disabled={loading || !file}
          className="translate-button"
        >
          {loading ? getTranslation(language, 'translator.translating') : getTranslation(language, 'translator.translateButton')}
        </button>

        <div className="info-section">
          <h3>{getTranslation(language, 'translator.instructionsTitle')}</h3>
          <ul>
            <li>{getTranslation(language, 'translator.instruction1')}</li>
            <li>{getTranslation(language, 'translator.instruction2')}</li>
            <li>{getTranslation(language, 'translator.instruction3')}</li>
          </ul>
        </div>
      </div>

      {/* 修改密码对话框 */}
      {showChangePassword && (
        <div className="modal" onClick={(e) => {
          if (e.target.className === 'modal') {
            setShowChangePassword(false);
            setPasswordError('');
            setPasswordSuccess('');
            setOldPassword('');
            setNewPassword('');
            setConfirmPassword('');
          }
        }}>
          <div className="modal-content" onClick={(e) => e.stopPropagation()}>
            <h3>{getTranslation(language, 'changePassword.title')}</h3>
            <form onSubmit={handleChangePassword}>
              <div className="form-row">
                <label>{getTranslation(language, 'changePassword.oldPassword')}</label>
                <input
                  type="password"
                  value={oldPassword}
                  onChange={(e) => setOldPassword(e.target.value)}
                  className="form-input"
                  placeholder={getTranslation(language, 'changePassword.oldPasswordPlaceholder')}
                  required
                />
              </div>
              <div className="form-row">
                <label>{getTranslation(language, 'changePassword.newPassword')}</label>
                <input
                  type="password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  className="form-input"
                  placeholder={getTranslation(language, 'changePassword.newPasswordPlaceholder')}
                  required
                  minLength={6}
                />
              </div>
              <div className="form-row">
                <label>{getTranslation(language, 'changePassword.confirmPassword')}</label>
                <input
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className="form-input"
                  placeholder={getTranslation(language, 'changePassword.confirmPasswordPlaceholder')}
                  required
                />
              </div>
              {passwordError && <div className="error-message">{passwordError}</div>}
              {passwordSuccess && <div className="success-message">{passwordSuccess}</div>}
              <div className="form-actions">
                <button type="submit" className="btn btn-primary">{getTranslation(language, 'changePassword.save')}</button>
                <button
                  type="button"
                  onClick={() => {
                    setShowChangePassword(false);
                    setPasswordError('');
                    setPasswordSuccess('');
                    setOldPassword('');
                    setNewPassword('');
                    setConfirmPassword('');
                  }}
                  className="btn btn-secondary"
                >
                  {getTranslation(language, 'changePassword.cancel')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

export default Translator;

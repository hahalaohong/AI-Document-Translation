import React, { useState, useContext } from 'react';
import axios from 'axios';
import './Login.css';
import { LanguageContext } from './App';
import { getTranslation } from './i18n';

function Login({ onLoginSuccess, onLanguageChange }) {
  const language = useContext(LanguageContext);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setLoading(true);

    try {
      const response = await axios.post('/api/login', {
        username,
        password
      }, {
        withCredentials: true
      });

      if (response.data.success) {
        // 登录成功，通知父组件
        onLoginSuccess(response.data.user);
      }
    } catch (err) {
      if (err.response && err.response.data) {
        setError(err.response.data.error || getTranslation(language, 'login.loginError'));
      } else {
        setError(getTranslation(language, 'login.networkError'));
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-container">
      <div className="login-box">
        {/* 语言切换按钮 */}
        <div className="language-switcher">
          <button
            type="button"
            className={`lang-button ${language === 'zh' ? 'active' : ''}`}
            onClick={() => onLanguageChange('zh')}
          >
            中文
          </button>
          <button
            type="button"
            className={`lang-button ${language === 'ja' ? 'active' : ''}`}
            onClick={() => onLanguageChange('ja')}
          >
            日本語
          </button>
        </div>

        <h1 className="login-title">
          <div>{getTranslation(language, 'login.title')}</div>
          <div>{getTranslation(language, 'login.subtitle')}</div>
        </h1>
        <p className="login-subtitle">{getTranslation(language, 'login.subtitle2')}</p>
        
        <form onSubmit={handleSubmit} className="login-form">
          <div className="form-group">
            <label htmlFor="username">{getTranslation(language, 'login.username')}</label>
            <input
              id="username"
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="form-input"
              placeholder={getTranslation(language, 'login.usernamePlaceholder')}
              required
              autoFocus
            />
          </div>

          <div className="form-group">
            <label htmlFor="password">{getTranslation(language, 'login.password')}</label>
            <input
              id="password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="form-input"
              placeholder={getTranslation(language, 'login.passwordPlaceholder')}
              required
            />
          </div>

          {error && <div className="error-message">{error}</div>}

          <button
            type="submit"
            disabled={loading}
            className="login-button"
          >
            {loading ? getTranslation(language, 'login.loggingIn') : getTranslation(language, 'login.loginButton')}
          </button>
        </form>
      </div>
    </div>
  );
}

export default Login;

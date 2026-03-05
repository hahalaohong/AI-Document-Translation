import React, { useState, useEffect, createContext, useContext } from 'react';
import axios from 'axios';
import './App.css';
import Login from './Login';
import AdminPanel from './AdminPanel';
import Translator from './Translator';
import { getTranslation } from './i18n';

// 创建语言上下文
export const LanguageContext = createContext('zh');

function App() {
  // 从localStorage获取保存的语言设置，默认为中文
  const [language, setLanguage] = useState(() => {
    const savedLang = localStorage.getItem('app_language');
    return savedLang || 'zh';
  });
  const [authenticated, setAuthenticated] = useState(false);
  const [loading, setLoading] = useState(true);
  const [currentUser, setCurrentUser] = useState(null);
  const [view, setView] = useState('translator'); // 'translator' or 'admin'

  useEffect(() => {
    checkAuthStatus();
  }, []);

  const checkAuthStatus = async () => {
    try {
      const response = await axios.get('/api/auth/status', {
        withCredentials: true
      });
      
      if (response.data.authenticated) {
        setAuthenticated(true);
        setCurrentUser(response.data.user);
      } else {
        setAuthenticated(false);
        setCurrentUser(null);
      }
    } catch (err) {
      console.error('检查登录状态失败:', err);
      setAuthenticated(false);
      setCurrentUser(null);
    } finally {
      setLoading(false);
    }
  };

  const handleLoginSuccess = (user) => {
    setAuthenticated(true);
    setCurrentUser(user);
    if (user.role === 'admin') {
      setView('translator'); // 管理员默认显示翻译页面
    } else {
      setView('translator');
    }
  };

  const handleLogout = async () => {
    try {
      await axios.post('/api/logout', {}, {
        withCredentials: true
      });
    } catch (err) {
      console.error('登出失败:', err);
    } finally {
      setAuthenticated(false);
      setCurrentUser(null);
      setView('translator');
    }
  };

  // 切换语言
  const handleLanguageChange = (newLang) => {
    setLanguage(newLang);
    localStorage.setItem('app_language', newLang);
  };

  if (loading) {
    return (
      <LanguageContext.Provider value={language}>
        <div style={{ 
          display: 'flex', 
          justifyContent: 'center', 
          alignItems: 'center', 
          height: '100vh',
          fontSize: '18px',
          color: '#666'
        }}>
          {getTranslation(language, 'common.loading')}
        </div>
      </LanguageContext.Provider>
    );
  }

  if (!authenticated) {
    return (
      <LanguageContext.Provider value={language}>
        <Login onLoginSuccess={handleLoginSuccess} onLanguageChange={handleLanguageChange} />
      </LanguageContext.Provider>
    );
  }

  // 已登录，显示主界面
  return (
    <LanguageContext.Provider value={language}>
      <div className="App">
        {view === 'admin' ? (
          <AdminPanel currentUser={currentUser} onLogout={handleLogout} onViewChange={setView} />
        ) : (
          <Translator currentUser={currentUser} onLogout={handleLogout} onViewChange={setView} />
        )}
      </div>
    </LanguageContext.Provider>
  );
}

export default App;

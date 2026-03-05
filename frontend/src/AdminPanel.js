import React, { useState, useEffect, useContext } from 'react';
import axios from 'axios';
import './AdminPanel.css';
import { LanguageContext } from './App';
import { getTranslation } from './i18n';
import ApiKeyManager from './ApiKeyManager';
import LLMSettings from './LLMSettings';

function AdminPanel({ currentUser, onLogout, onViewChange }) {
  const language = useContext(LanguageContext);
  const [activeTab, setActiveTab] = useState('users'); // 'users', 'apiKeys', or 'llmSettings'
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  
  // 新增用户表单
  const [showAddForm, setShowAddForm] = useState(false);
  const [newUser, setNewUser] = useState({
    username: '',
    password: '',
    role: 'user',
    expiry_date: '2026-12-01',
    enabled: true
  });
  
  // 编辑用户
  const [editingUser, setEditingUser] = useState(null);

  useEffect(() => {
    loadUsers();
  }, []);

  const loadUsers = async () => {
    try {
      setLoading(true);
      const response = await axios.get('/api/admin/users', {
        withCredentials: true
      });
      if (response.data.success) {
        setUsers(response.data.users);
      }
    } catch (err) {
      if (err.response && err.response.status === 401) {
        // 未登录或已过期，跳转到登录页
        onLogout();
      } else {
        setError(err.response?.data?.error || getTranslation(language, 'admin.error'));
      }
    } finally {
      setLoading(false);
    }
  };

  const handleCreateUser = async (e) => {
    e.preventDefault();
    setError('');
    setSuccess('');

    try {
      const response = await axios.post('/api/admin/users', newUser, {
        withCredentials: true
      });
      
      if (response.data.success) {
        setSuccess(getTranslation(language, 'admin.createUser'));
        setNewUser({
          username: '',
          password: '',
          role: 'user',
          expiry_date: '2026-12-01',
          enabled: true
        });
        setShowAddForm(false);
        loadUsers();
      }
    } catch (err) {
      setError(err.response?.data?.error || getTranslation(language, 'admin.error'));
    }
  };

  const handleUpdateUser = async (e) => {
    e.preventDefault();
    setError('');
    setSuccess('');

    try {
      const updateData = {};
      if (editingUser.password) updateData.password = editingUser.password;
      if (editingUser.role !== undefined) updateData.role = editingUser.role;
      if (editingUser.expiry_date !== undefined) updateData.expiry_date = editingUser.expiry_date;
      if (editingUser.enabled !== undefined) updateData.enabled = editingUser.enabled;

      const response = await axios.put(`/api/admin/users/${editingUser.username}`, updateData, {
        withCredentials: true
      });
      
      if (response.data.success) {
        setSuccess(getTranslation(language, 'admin.updateUser'));
        setEditingUser(null);
        loadUsers();
      }
    } catch (err) {
      setError(err.response?.data?.error || getTranslation(language, 'admin.error'));
    }
  };

  const handleDeleteUser = async (username) => {
    const confirmMsg = getTranslation(language, 'admin.deleteConfirm');
    if (!window.confirm(`${confirmMsg.replace('该用户', `用户 "${username}"`)}`)) {
      return;
    }

    try {
      const response = await axios.delete(`/api/admin/users/${username}`, {
        withCredentials: true
      });
      
      if (response.data.success) {
        setSuccess(getTranslation(language, 'common.success'));
        loadUsers();
      }
    } catch (err) {
      setError(err.response?.data?.error || getTranslation(language, 'admin.error'));
    }
  };

  const startEdit = (user) => {
    setEditingUser({
      username: user.username,
      password: '',
      role: user.role,
      expiry_date: user.expiry_date || '2026-12-01',
      enabled: user.enabled !== undefined ? user.enabled : true
    });
  };

  const checkExpiry = (expiryDate) => {
    if (!expiryDate) return getTranslation(language, 'admin.expiryStatusNormal');
    const today = new Date();
    const expiry = new Date(expiryDate);
    if (expiry < today) {
      return getTranslation(language, 'admin.expiryStatusExpired');
    }
    return getTranslation(language, 'admin.expiryStatusNormal');
  };

  return (
    <div className="admin-panel">
      <div className="admin-header">
        <h1>{activeTab === 'users' ? getTranslation(language, 'admin.tabUsers') : activeTab === 'apiKeys' ? getTranslation(language, 'admin.tabApiKeys') : getTranslation(language, 'admin.tabLLMSettings')}</h1>
        <div className="admin-header-right">
          <span className="current-user">{getTranslation(language, 'admin.currentUser')}: {currentUser?.username}</span>
          {onViewChange && (
            <button onClick={() => onViewChange('translator')} className="back-button">
              {getTranslation(language, 'admin.back')}
            </button>
          )}
          <button onClick={onLogout} className="logout-button">{getTranslation(language, 'translator.logout')}</button>
        </div>
      </div>

      {/* Tab导航 */}
      <div className="admin-tabs">
        <button 
          className={`tab-button ${activeTab === 'users' ? 'active' : ''}`}
          onClick={() => setActiveTab('users')}
        >
          {getTranslation(language, 'admin.tabUsers')}
        </button>
        <button 
          className={`tab-button ${activeTab === 'apiKeys' ? 'active' : ''}`}
          onClick={() => setActiveTab('apiKeys')}
        >
          {getTranslation(language, 'admin.tabApiKeys')}
        </button>
        <button 
          className={`tab-button ${activeTab === 'llmSettings' ? 'active' : ''}`}
          onClick={() => setActiveTab('llmSettings')}
        >
          {getTranslation(language, 'admin.tabLLMSettings')}
        </button>
      </div>

      {activeTab === 'users' ? (
        <>
          {error && <div className="alert alert-error">{error}</div>}
          {success && <div className="alert alert-success">{success}</div>}

          <div className="admin-actions">
            <button onClick={() => setShowAddForm(!showAddForm)} className="btn btn-primary">
              {showAddForm ? getTranslation(language, 'admin.cancel') : getTranslation(language, 'admin.addUser')}
            </button>
            <button onClick={loadUsers} className="btn btn-secondary">{getTranslation(language, 'admin.refreshList')}</button>
          </div>

          {showAddForm && (
            <div className="user-form">
              <h3>{getTranslation(language, 'admin.addUser')}</h3>
              <form onSubmit={handleCreateUser}>
                <div className="form-row">
                  <label>{getTranslation(language, 'admin.username')}：</label>
                  <input
                    type="text"
                    value={newUser.username}
                    onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
                    required
                    className="form-input"
                  />
                </div>
                <div className="form-row">
                  <label>{getTranslation(language, 'admin.password')}：</label>
                  <input
                    type="password"
                    value={newUser.password}
                    onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                    required
                    className="form-input"
                  />
                </div>
                <div className="form-row">
                  <label>{getTranslation(language, 'admin.roleLabel')}</label>
                  <select
                    value={newUser.role}
                    onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}
                    className="form-input"
                  >
                    <option value="user">{getTranslation(language, 'admin.roleUser')}</option>
                    <option value="admin">{getTranslation(language, 'admin.roleAdmin')}</option>
                  </select>
                </div>
                <div className="form-row">
                  <label>{getTranslation(language, 'admin.expiryDateLabel')}</label>
                  <input
                    type="date"
                    value={newUser.expiry_date}
                    onChange={(e) => setNewUser({ ...newUser, expiry_date: e.target.value })}
                    className="form-input"
                  />
                </div>
                <div className="form-row">
                  <label>
                    <input
                      type="checkbox"
                      checked={newUser.enabled}
                      onChange={(e) => setNewUser({ ...newUser, enabled: e.target.checked })}
                    />
                    {getTranslation(language, 'admin.enabledLabel')}
                  </label>
                </div>
                <button type="submit" className="btn btn-primary">{getTranslation(language, 'admin.createUser')}</button>
              </form>
            </div>
          )}

          {loading ? (
            <div className="loading">{getTranslation(language, 'admin.loading')}</div>
          ) : (
            <div className="users-table-container">
              <table className="users-table">
                <thead>
                  <tr>
                    <th>{getTranslation(language, 'admin.username')}</th>
                    <th>{getTranslation(language, 'admin.role')}</th>
                    <th>{getTranslation(language, 'admin.expiryDate')}</th>
                    <th>{getTranslation(language, 'admin.status')}</th>
                    <th>创建时间</th>
                    <th>{getTranslation(language, 'admin.actions')}</th>
                  </tr>
                </thead>
                <tbody>
                  {users.map((user) => (
                    <tr key={user.username}>
                      <td>{user.username}</td>
                      <td>
                        <span className={`badge ${user.role === 'admin' ? 'badge-admin' : 'badge-user'}`}>
                          {user.role === 'admin' ? getTranslation(language, 'admin.roleAdmin') : getTranslation(language, 'admin.roleUser')}
                        </span>
                      </td>
                      <td>{user.expiry_date || getTranslation(language, 'admin.expiryStatusPermanent')}</td>
                      <td>
                        <span className={`badge ${user.enabled && checkExpiry(user.expiry_date) === getTranslation(language, 'admin.expiryStatusNormal') ? 'badge-success' : 'badge-danger'}`}>
                          {!user.enabled ? getTranslation(language, 'admin.expiryStatusDisabled') : checkExpiry(user.expiry_date)}
                        </span>
                      </td>
                      <td>{user.created_at || '-'}</td>
                      <td>
                        <button onClick={() => startEdit(user)} className="btn-small btn-edit">{getTranslation(language, 'admin.edit')}</button>
                        {user.username !== 'admin' && (
                          <button onClick={() => handleDeleteUser(user.username)} className="btn-small btn-delete">{getTranslation(language, 'admin.delete')}</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {editingUser && (
            <div className="modal">
              <div className="modal-content">
                <h3>{getTranslation(language, 'admin.updateUser')}: {editingUser.username}</h3>
                <form onSubmit={handleUpdateUser}>
                  <div className="form-row">
                    <label>{getTranslation(language, 'admin.newPasswordLabel')}</label>
                    <input
                      type="password"
                      value={editingUser.password}
                      onChange={(e) => setEditingUser({ ...editingUser, password: e.target.value })}
                      className="form-input"
                      placeholder={getTranslation(language, 'admin.newPasswordPlaceholder')}
                    />
                  </div>
                  <div className="form-row">
                    <label>{getTranslation(language, 'admin.roleLabel')}</label>
                    <select
                      value={editingUser.role}
                      onChange={(e) => setEditingUser({ ...editingUser, role: e.target.value })}
                      className="form-input"
                    >
                      <option value="user">{getTranslation(language, 'admin.roleUser')}</option>
                      <option value="admin">{getTranslation(language, 'admin.roleAdmin')}</option>
                    </select>
                  </div>
                  <div className="form-row">
                    <label>{getTranslation(language, 'admin.expiryDateLabel')}</label>
                    <input
                      type="date"
                      value={editingUser.expiry_date}
                      onChange={(e) => setEditingUser({ ...editingUser, expiry_date: e.target.value })}
                      className="form-input"
                    />
                  </div>
                  <div className="form-row">
                    <label>
                      <input
                        type="checkbox"
                        checked={editingUser.enabled}
                        onChange={(e) => setEditingUser({ ...editingUser, enabled: e.target.checked })}
                      />
                      {getTranslation(language, 'admin.enabledLabel')}
                    </label>
                  </div>
                  <div className="form-actions">
                    <button type="submit" className="btn btn-primary">{getTranslation(language, 'admin.save')}</button>
                    <button type="button" onClick={() => setEditingUser(null)} className="btn btn-secondary">{getTranslation(language, 'admin.cancel')}</button>
                  </div>
                </form>
              </div>
            </div>
          )}
        </>
      ) : activeTab === 'apiKeys' ? (
        <ApiKeyManager />
      ) : (
        <LLMSettings />
      )}
    </div>
  );
}

export default AdminPanel;

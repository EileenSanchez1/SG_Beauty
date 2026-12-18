import { useEffect, useState } from 'react';
import { useApp } from '../context/AppContext';
import { api } from '../utils/api';
import Modal from '../components/Modal';
import { Lock } from '../utils/icons';

const EMPTY = { id: null, username: '', full_name: '', password: '', role: 'vendedor', active: true };

export default function Users() {
  const { fail, toast, isAdmin, user } = useApp();
  const [users, setUsers] = useState([]);
  const [show, setShow] = useState(false);
  const [form, setForm] = useState(EMPTY);

  const load = () => api('/users').then(setUsers).catch(fail);
  useEffect(() => { if (isAdmin()) load(); }, []);

  if (!isAdmin()) {
    return <div className="empty"><div className="big"><Lock size={42} strokeWidth={1.5} style={{color:"var(--plum-soft)"}} /></div><p>Solo el admin puede gestionar usuarios</p></div>;
  }

  const remove = async u => {
    if (!confirm(`¿Eliminar a «${u.full_name}»?\nSi ya hizo ventas u otros movimientos, solo se le quita el acceso.`)) return;
    try {
      const r = await api(`/users/${u.id}`, { method: 'DELETE' });
      toast(r.deleted ? 'Usuario eliminado' : 'Tenía movimientos: quedó inactivo y ya no puede entrar');
      load();
    } catch (e) { fail(e); }
  };

  const save = async () => {
    if (!form.username.trim() || !form.full_name.trim()) return toast('Escribe el usuario y el nombre', 'err');
    if ((!form.id || form.password) && form.password.length < 6) return toast('La contraseña debe tener mínimo 6 caracteres', 'err');
    try {
      const { id, ...body } = form;
      await api(id ? `/users/${id}` : '/users', { method: id ? 'PUT' : 'POST', body });
      toast(id ? 'Usuario actualizado' : 'Usuario creado');
      setShow(false);
      setForm(EMPTY);
      load();
    } catch (e) { fail(e); }
  };

  return (
    <>
      <div className="spread mb">
        <h3>Usuarios del sistema</h3>
        <button className="btn primary" onClick={() => { setForm(EMPTY); setShow(true); }}>+ Nuevo usuario</button>
      </div>
      <div className="card">
        <table className="table">
          <thead>
            <tr><th>Usuario</th><th>Nombre</th><th>Rol</th><th>Estado</th><th></th></tr>
          </thead>
          <tbody>
            {users.map(u => (
              <tr key={u.id}>
                <td><code>{u.username}</code></td>
                <td>{u.full_name}</td>
                <td>{u.role === 'admin' ? 'Administradora' : 'Vendedora'}</td>
                <td>{u.active ? <span className="badge ok">Activo</span> : <span className="badge">Inactivo</span>}</td>
                <td><button className="btn sm" onClick={() => { setForm({ ...u, password: '' }); setShow(true); }}>Editar</button>{' '}
                  {u.id !== user?.id && <button className="btn sm danger" onClick={() => remove(u)}>Eliminar</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {show && (
        <Modal title={form.id ? 'Editar usuario' : 'Nuevo usuario'} onClose={() => setShow(false)}>
          <div className="field">
            <label>Usuario</label>
            <input className="input" disabled={!!form.id} value={form.username} onChange={e => setForm(f => ({ ...f, username: e.target.value }))} />
          </div>
          <div className="field">
            <label>Nombre completo</label>
            <input className="input" value={form.full_name} onChange={e => setForm(f => ({ ...f, full_name: e.target.value }))} />
          </div>
          <div className="field">
            <label>{form.id ? 'Nueva contraseña (vacía = no cambia)' : 'Contraseña (mínimo 6)'}</label>
            <input className="input" type="password" autoComplete="new-password" value={form.password} onChange={e => setForm(f => ({ ...f, password: e.target.value }))} />
          </div>
          <div className="field">
            <label>Rol</label>
            <select className="input" disabled={form.id === user?.id} value={form.role} onChange={e => setForm(f => ({ ...f, role: e.target.value }))}>
              <option value="vendedor">Vendedora</option>
              <option value="admin">Administradora</option>
            </select>
          </div>
          {form.id && form.id !== user?.id && (
            <label className="gap"><input type="checkbox" checked={form.active} onChange={e => setForm(f => ({ ...f, active: e.target.checked }))} /> Puede entrar al sistema</label>
          )}
          <div className="foot">
            <button className="btn" onClick={() => setShow(false)}>Cancelar</button>
            <button className="btn primary" onClick={save}>{form.id ? 'Guardar' : 'Crear'}</button>
          </div>
        </Modal>
      )}
    </>
  );
}
import { useEffect, useState } from 'react';
import { useApp } from '../context/AppContext';
import { api } from '../utils/api';
import { Lock, Plus, Layers, FileSpreadsheet } from '../utils/icons';
import Modal from '../components/Modal';
import ImportCategories from './ImportCategories';

export default function Categories() {
  const { fail, toast, isAdmin, loadCategories, categories } = useApp();
  const [list, setList] = useState([]);
  const [form, setForm] = useState(null);
  const [showImport, setShowImport] = useState(false);

  const load = () => api('/categories').then(setList).catch(fail);
  useEffect(() => { load(); }, []);

  if (!isAdmin()) {
    return (
      <div className="empty">
        <div className="big"><Lock size={42} strokeWidth={1.5} style={{ color: 'var(--plum-soft)' }} /></div>
        <p>Solo el admin gestiona categorías</p>
      </div>
    );
  }

  const openNew = () => {
    setForm({ id: null, name: '' });
  };

  const openEdit = c => setForm({ id: c.id, name: c.name });

  const remove = async c => {
    const note = c.products ? `\nSus ${c.products} producto(s) quedarán sin categoría, no se borran.` : '';
    if (!confirm(`¿Eliminar la categoría «${c.name}»?${note}`)) return;
    try {
      await api(`/categories/${c.id}`, { method: 'DELETE' });
      toast('Categoría eliminada');
      load();
      loadCategories?.();
    } catch (e) { fail(e); }
  };

  const save = async () => {
    if (!form.name.trim()) return toast('Escribe el nombre de la categoría', 'err');
    try {
      if (form.id) {
        await api(`/categories/${form.id}`, {
          method: 'PUT',
          body: { name: form.name.trim() },
        });
        toast('Categoría actualizada');
      } else {
        await api('/categories', {
          method: 'POST',
          body: { name: form.name.trim() },
        });
        toast('Categoría creada');
      }
      setForm(null);
      load();
      loadCategories?.();
    } catch (e) { fail(e); }
  };

  return (
    <>
      <div className="spread mb">
        <p className="muted">
          Organiza tus productos por tipo.
          Si eliminas una categoría, sus productos no se borran: quedan sin categoría.
        </p>
        <div className="gap">
          <button className="btn" onClick={() => setShowImport(true)}><FileSpreadsheet size={16} /> Importar Excel</button>
          <button className="btn primary" onClick={openNew}><Plus size={16} style={{ marginRight: 6 }} /> Nueva categoría</button>
        </div>
      </div>
      <div className="card">
        <table className="table">
          <thead>
            <tr>
              <th>Nombre</th>
              <th>Productos</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {list.map(c => (
              <tr key={c.id}>
                <td><b>{c.name}</b></td>
                <td>{c.products}</td>
                <td>
                  {!c.system && (
                    <div className="gap">
                      <button className="btn sm" onClick={() => openEdit(c)}>Editar</button>
                      <button className="btn sm danger" onClick={() => remove(c)}>Eliminar</button>
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!list.length && (
          <div className="empty">
            <div className="big"><Layers size={42} strokeWidth={1.5} style={{ color: 'var(--plum-soft)' }} /></div>
            <p>Sin categorías</p>
          </div>
        )}
      </div>

      {showImport && <ImportCategories onClose={() => setShowImport(false)} onDone={() => { load(); loadCategories?.(); }} />}

      {form && (
        <Modal title={form.id ? 'Editar categoría' : 'Nueva categoría'} onClose={() => setForm(null)}>
          <div className="field">
            <label>Nombre</label>
            <input className="input" value={form.name} onChange={e => setForm(f => ({ ...f, name: e.target.value }))} placeholder="Ej. Maquillaje" />
          </div>
          <div className="foot">
            <button className="btn" onClick={() => setForm(null)}>Cancelar</button>
            <button className="btn primary" onClick={save}>Guardar</button>
          </div>
        </Modal>
      )}
    </>
  );
}

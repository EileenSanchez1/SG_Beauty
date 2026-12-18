import { useEffect, useState, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { api, download, getToken } from '../utils/api';
import { money, matchProduct, findByCode } from '../utils/format';
import Modal from '../components/Modal';
import SearchSelect from '../components/SearchSelect';
import CameraScanner, { CameraButton } from '../components/CameraScanner';
import ImportProducts from './ImportProducts';
import { Droplets, ShoppingBag, FileSpreadsheet } from '../utils/icons';

const emptyForm = {
  name: '', size: '', category_id: '', supplier_id: '', price: '', cost: '', stock: 0, min_stock: 5,
  barcode: '', hasCode: true,
};

const CODE_FILTERS = [['', 'Todos'], ['con', 'Con código'], ['sin', 'Sin código']];

export default function Products() {
  const { categories, toast, fail, isAdmin, loadCategories } = useApp();
  const [products, setProducts] = useState([]);
  const [suppliers, setSuppliers] = useState([]);
  const [q, setQ] = useState('');
  const [camera, setCamera] = useState(false);
  const [codeFilter, setCodeFilter] = useState('');
  const [params, setParams] = useSearchParams();
  const [showInactive, setShowInactive] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [showImport, setShowImport] = useState(false);
  const [edit, setEdit] = useState(null);
  const [form, setForm] = useState(emptyForm);
  const [preview, setPreview] = useState(null);
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef(null);
  const nameRef = useRef(null);

  const load = () => api('/products?all=1').then(setProducts).catch(fail);
  const loadSuppliers = () => api('/suppliers').then(rows => setSuppliers((rows || []).filter(s => s.active !== false))).catch(fail);

  useEffect(() => {
    load();
    loadCategories?.();
    loadSuppliers();
  }, []);

  // Desde el punto de venta: «Registrar producto» con el código que se acaba de leer
  useEffect(() => {
    const code = params.get('codigo');
    if (!code || !categories.length || !isAdmin()) return;
    openNew(code);
    setParams({}, { replace: true });
  }, [params, categories]);

  const filtered = products.filter(p => {
    if (!showInactive && !p.active) return false;
    if (codeFilter === 'con' && !p.barcode) return false;
    if (codeFilter === 'sin' && p.barcode) return false;
    return matchProduct(p, q) || findByCode([p], q);
  });

  const openNew = (code = '') => {
    setEdit(null);
    setForm({ ...emptyForm, barcode: code, category_id: categories[0]?.id || '' });
    setPreview(null);
    setFile(null);
    setShowForm(true);
  };

  const openEdit = p => {
    setEdit(p);
    setForm({
      name: p.name,
      size: p.size || '',
      category_id: p.category_id || '',
      supplier_id: p.supplier_id || '',
      price: p.price,
      cost: p.cost ?? '',
      stock: p.stock,
      min_stock: p.min_stock,
      barcode: p.barcode || '',
      hasCode: !!p.barcode,
    });
    setPreview(p.image || null);
    setFile(null);
    setShowForm(true);
  };

  const onPickFile = e => {
    const f = e.target.files?.[0];
    if (!f) return;
    if (!f.type.startsWith('image/')) return toast('Solo imágenes', 'err');
    if (f.size > 10 * 1024 * 1024) return toast('Máximo 10 MB', 'err');
    setFile(f);
    setPreview(URL.createObjectURL(f));
  };

  const uploadImage = async (productId) => {
    if (!file) return null;
    const fd = new FormData();
    fd.append('file', file);
    const token = getToken();
    const res = await fetch(`/api/products/${productId}/image`, {
      method: 'POST',
      headers: token ? { Authorization: 'Bearer ' + token } : {},
      body: fd,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || 'No se pudo subir la foto');
    return data.image;
  };

  const save = async () => {
    if (!form.name.trim()) return toast('Escribe el nombre', 'err');
    if (!form.category_id) return toast('Elige categoría', 'err');
    if (!(Number(form.price) > 0)) return toast('Escribe el precio de venta', 'err');
    if (form.hasCode && !form.barcode.trim()) return toast('Pasa el lector por el empaque o elige «Sin código»', 'err');
    setBusy(true);
    try {
      const body = {
        name: form.name.trim(),
        size: form.size.trim(),
        category_id: Number(form.category_id),
        supplier_id: form.supplier_id ? Number(form.supplier_id) : null,
        supplier: '',
        price: Number(form.price) || 0,
        cost: form.cost !== '' ? Number(form.cost) : 0,
        stock: Number(form.stock) || 0,
        min_stock: Number(form.min_stock) || 0,
        barcode: form.hasCode ? form.barcode.trim() : null,
        active: edit ? edit.active : true,
      };
      let productId = edit?.id;
      if (edit) {
        await api(`/products/${edit.id}`, { method: 'PUT', body: { ...body, stock: edit.stock } });
        toast('Producto actualizado');
      } else {
        const created = await api('/products', { method: 'POST', body });
        productId = created.id;
        toast('Producto creado');
      }
      if (file && productId) await uploadImage(productId);
      setShowForm(false);
      setFile(null);
      load();
      loadSuppliers();
    } catch (e) { fail(e); }
    finally { setBusy(false); }
  };

  const toggle = async p => {
    try {
      await api(`/products/${p.id}/set-active`, { method: 'POST', body: { active: !p.active } });
      toast(p.active ? 'Desactivado' : 'Activado');
      load();
    } catch (e) { fail(e); }
  };

  return (
    <>
      <div className="spread mb">
        <div className="gap" style={{ flexWrap: 'wrap' }}>
          <div className="search" style={{ maxWidth: 280 }}>
            <input className="input" placeholder="Nombre, gramaje, código…" value={q} onChange={e => setQ(e.target.value)} />
          </div>
          <button type="button" className={`chip ${showInactive ? 'on' : ''}`} onClick={() => setShowInactive(v => !v)}>
            {showInactive ? 'Incluye inactivos' : 'Solo activos'}
          </button>
          {CODE_FILTERS.map(([k, n]) => (
            <button key={k} type="button" className={`chip ${codeFilter === k ? 'on' : ''}`} onClick={() => setCodeFilter(k)}>{n}</button>
          ))}
        </div>
        {isAdmin() && (
          <div className="gap">
            <button className="btn ghost" onClick={() => download('/products/import/template.xlsx', 'plantilla_productos.xlsx').catch(fail)}>
              Descargar plantilla
            </button>
            <button className="btn" onClick={() => setShowImport(true)}>
              <FileSpreadsheet size={16} style={{ marginRight: 6 }} /> Importar Excel
            </button>
            <button className="btn primary" onClick={() => openNew()}>+ Nuevo producto</button>
          </div>
        )}
      </div>

      <div className="card">
        <table className="table">
          <thead>
            <tr>
              <th></th>
              <th>Nombre</th>
              <th>Gramaje</th>
              <th>Código de barras</th>
              <th>Categoría</th>
              <th>Proveedor</th>
              <th>Precio</th>
              {isAdmin() && <th>Costo</th>}
              <th>Stock</th>
              <th>Estado</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {filtered.map(p => (
              <tr key={p.id} className={!p.active ? 'muted' : ''}>
                <td>
                  <div className="thumb" style={{ width: 56, height: 56 }}>
                    {p.image ? <img src={p.image} alt="" /> : <ShoppingBag size={18} strokeWidth={1.5} style={{ color: 'var(--plum-soft)' }} />}
                  </div>
                </td>
                <td>
                  <b>{p.name}</b>
                  {p.low && p.active && <div><span className="badge red">Por surtir</span></div>}
                </td>
                <td>{p.size || '—'}</td>
                <td>{p.barcode ? <code>{p.barcode}</code> : <span className="badge gold">Sin código</span>}</td>
                <td>{p.category}</td>
                <td>{p.supplier || '—'}</td>
                <td>{money(p.price)}</td>
                {isAdmin() && <td>{p.cost != null ? money(p.cost) : '—'}</td>}
                <td><span className={`badge ${p.low ? 'red' : ''}`}>{p.stock}</span></td>
                <td>{p.active ? <span className="badge ok">Activo</span> : <span className="badge">Inactivo</span>}</td>
                <td>
                  {isAdmin() && (
                    <div className="gap">
                      <button className="btn sm" onClick={() => openEdit(p)}>Editar</button>
                      <button className="btn sm ghost" onClick={() => toggle(p)}>{p.active ? 'Desactivar' : 'Activar'}</button>
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!filtered.length && (
          <div className="empty">
            <div className="big"><Droplets size={42} strokeWidth={1.5} style={{ color: 'var(--plum-soft)' }} /></div>
            <p>Sin productos</p>
          </div>
        )}
      </div>

      {showForm && (
        <Modal title={edit ? 'Editar producto' : 'Nuevo producto'} onClose={() => !busy && !camera && setShowForm(false)} wide>
          <div className="grid g2">
            <div className="field" style={{ gridColumn: '1 / -1' }}>
              <label>Foto</label>
              <div className="gap" style={{ alignItems: 'center' }}>
                <div className="thumb" style={{ width: 96, height: 96, borderRadius: 16 }}>
                  {preview ? <img src={preview} alt="" /> : <ShoppingBag size={28} strokeWidth={1.5} style={{ color: 'var(--plum-soft)' }} />}
                </div>
                <div>
                  <input ref={fileRef} type="file" accept="image/*" style={{ display: 'none' }} onChange={onPickFile} />
                  <button type="button" className="btn" onClick={() => fileRef.current?.click()}>{preview ? 'Cambiar foto' : 'Subir foto'}</button>
                </div>
              </div>
            </div>
            <div className="field" style={{ gridColumn: '1 / -1' }}>
              <label>Código de barras</label>
              <div className="chips">
                <button type="button" className={`chip ${form.hasCode ? 'on' : ''}`} onClick={() => setForm(f => ({ ...f, hasCode: true }))}>Con código</button>
                <button type="button" className={`chip ${!form.hasCode ? 'on' : ''}`} onClick={() => setForm(f => ({ ...f, hasCode: false }))}>Sin código</button>
              </div>
              {form.hasCode ? (
                <div style={{ display: 'flex', gap: 8 }}>
                <input className="input" autoFocus value={form.barcode} placeholder="Pasa el lector por el empaque o escribe el número"
                  onChange={e => setForm(f => ({ ...f, barcode: e.target.value }))}
                  onKeyDown={e => e.key === 'Enter' && nameRef.current?.focus()} />
                <CameraButton onClick={() => setCamera(true)} />
                </div>
              ) : (
                <p className="muted small" style={{ margin: 0 }}>En el punto de venta se busca por nombre y gramaje.</p>
              )}
            </div>
            <div className="field">
              <label>Nombre</label>
              <input className="input" ref={nameRef} value={form.name} onChange={e => setForm(f => ({ ...f, name: e.target.value }))} />
            </div>
            <div className="field">
              <label>Gramaje / contenido</label>
              <input className="input" value={form.size} placeholder="Ej. 250 g, 500 ml, 12 und" onChange={e => setForm(f => ({ ...f, size: e.target.value }))} />
            </div>
            <SearchSelect
              label="Categoría"
              options={categories}
              value={form.category_id}
              onChange={id => setForm(f => ({ ...f, category_id: id }))}
              placeholder="Buscar categoría…"
              getLabel={c => c.name}
            />
            <div className="field">
              <label>Precio venta</label>
              <input className="input" type="number" value={form.price} onChange={e => setForm(f => ({ ...f, price: e.target.value }))} />
            </div>
            <div className="field">
              <label>Precio proveedor (costo)</label>
              <input className="input" type="number" value={form.cost} onChange={e => setForm(f => ({ ...f, cost: e.target.value }))} />
            </div>
            <SearchSelect
              label="Proveedor"
              options={suppliers}
              value={form.supplier_id}
              onChange={id => setForm(f => ({ ...f, supplier_id: id }))}
              placeholder="Buscar proveedor…"
              getLabel={s => s.name}
            />
            {!edit && (
              <div className="field">
                <label>Stock actual</label>
                <input className="input" type="number" value={form.stock} onChange={e => setForm(f => ({ ...f, stock: e.target.value }))} />
              </div>
            )}
            <div className="field">
              <label>Stock mínimo (alerta surtir)</label>
              <input className="input" type="number" value={form.min_stock} onChange={e => setForm(f => ({ ...f, min_stock: e.target.value }))} />
            </div>
          </div>
          {edit && (
            <p className="muted" style={{ fontSize: 13 }}>
              Para subir stock usa <b>Inventario → Entrada</b>.
              Los proveedores se gestionan en el menú <b>Proveedores</b>.
            </p>
          )}
          <div className="foot">
            <button className="btn" disabled={busy} onClick={() => setShowForm(false)}>Cancelar</button>
            <button className="btn primary" disabled={busy} onClick={save}>{busy ? 'Guardando…' : 'Guardar'}</button>
          </div>
        </Modal>
      )}

      {camera && (
        <CameraScanner onClose={() => setCamera(false)} onCode={code => { setForm(f => ({ ...f, barcode: code })); setCamera(false); }} />
      )}

      {showImport && (
        <ImportProducts
          onClose={() => setShowImport(false)}
          onDone={() => { load(); loadSuppliers(); loadCategories?.(); }}
        />
      )}
    </>
  );
}

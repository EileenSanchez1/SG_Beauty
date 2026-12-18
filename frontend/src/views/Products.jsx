import { Fragment, useEffect, useState, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { api, download, getToken } from '../utils/api';
import { money, matchProduct, findByCode, parsePrice } from '../utils/format';
import Modal from '../components/Modal';
import MoneyInput from '../components/MoneyInput';
import SearchSelect from '../components/SearchSelect';
import CameraScanner, { CameraButton } from '../components/CameraScanner';
import ImageCropper from '../components/ImageCropper';
import ImportProducts from './ImportProducts';
import { Droplets, ShoppingBag, FileSpreadsheet } from '../utils/icons';

const emptyForm = {
  name: '', size: '', category_id: '', supplier_id: '', price: '', cost: '', stock: 0, min_stock: 5,
  barcode: '', hasCode: true,
};

const CODE_FILTERS = [['', 'Todos'], ['con', 'Con código'], ['sin', 'Sin código']];

/** Avisa a POS, Inventario y demás que recarguen productos (foto, precio, etc.). */
const notifyProductsChanged = () => {
  try { window.dispatchEvent(new CustomEvent('products-updated')); } catch {}
};

export default function Products() {
  const { categories, toast, fail, isAdmin, loadCategories } = useApp();
  const [products, setProducts] = useState([]);
  const [suppliers, setSuppliers] = useState([]);
  const [q, setQ] = useState('');
  const [codeFor, setCodeFor] = useState(null);
  const [newCode, setNewCode] = useState('');
  const [codeCam, setCodeCam] = useState(false);
  const [camera, setCamera] = useState(false);
  const [catFilter, setCatFilter] = useState('');
  const [picked, setPicked] = useState(() => new Set());
  const photoRef = useRef(null);
  const photoFor = useRef(null);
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
  // Recorte de foto (lista rápida o formulario)
  const [cropFile, setCropFile] = useState(null);
  const [cropMode, setCropMode] = useState(null); // 'quick' | 'form'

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
    if (catFilter && String(p.category_id) !== String(catFilter)) return false;
    if (codeFilter === 'con' && !p.barcode) return false;
    if (codeFilter === 'sin' && p.barcode) return false;
    return matchProduct(p, q) || findByCode([p], q);
  });

  // La lista se acomoda sola por categoría; lo que falta por organizar va primero
  const noCat = categories.find(c => c.system);
  const pending = noCat ? products.filter(p => p.active && p.category_id === noCat.id).length : 0;
  const groups = [];
  [...filtered]
    .sort((a, b) => (b.category_id === noCat?.id) - (a.category_id === noCat?.id)
      || a.category.localeCompare(b.category, 'es') || a.name.localeCompare(b.name, 'es'))
    .forEach(p => {
      const g = groups[groups.length - 1];
      if (g?.id === p.category_id) g.items.push(p);
      else groups.push({ id: p.category_id, name: p.category, items: [p] });
    });
  const chosen = filtered.filter(p => picked.has(p.id));  // solo lo que se ve en pantalla
  const pick = (items, on) => setPicked(prev => {
    const next = new Set(prev);
    items.forEach(p => (on ? next.add(p.id) : next.delete(p.id)));
    return next;
  });

  const setCategory = async (items, categoryId) => {
    try {
      const r = await api('/products/bulk/category', { method: 'POST', body: { ids: items.map(p => p.id), category_id: Number(categoryId) } });
      toast(`${items.length === 1 ? items[0].label : `${r.updated} productos`} → ${r.category}`, 'ok');
      setPicked(new Set());
      load();
      loadCategories?.();
    } catch (e) { fail(e); }
  };

  /** Pone el código a un producto que se subió sin él. En el celular abre la cámara de una vez. */
  const askCode = p => {
    setCodeFor(p);
    setNewCode('');
    setCodeCam(window.matchMedia('(hover:none)').matches);
  };

  const saveCode = async code => {
    setCodeCam(false);
    if (!code.trim()) return toast('Escribe o lee el código', 'err');
    setNewCode(code);
    try {
      const up = await api(`/products/${codeFor.id}/barcode`, { method: 'POST', body: { barcode: code.trim() } });
      setProducts(list => list.map(x => (x.id === up.id ? up : x)));
      setCodeFor(null);
      toast(`${up.label}: código ${up.barcode} guardado`, 'ok');
      notifyProductsChanged();
    } catch (e) { fail(e); }
  };

  const setSupplier = async (items, supplierId) => {
    try {
      const r = await api('/products/bulk/supplier', { method: 'POST', body: { ids: items.map(p => p.id), supplier_id: Number(supplierId) || null } });
      toast(`${items.length === 1 ? items[0].label : `${r.updated} productos`} → ${r.supplier}`, 'ok');
      setPicked(new Set());
      load();
      notifyProductsChanged();
    } catch (e) { fail(e); }
  };

  const remove = async items => {
    const what = items.length === 1 ? `«${items[0].label}»` : `${items.length} productos`;
    if (!confirm(`¿Eliminar ${what}? No se puede deshacer.\nLos que ya tienen ventas no se borran: quedan inactivos.`)) return;
    try {
      const r = await api('/products/bulk/delete', { method: 'POST', body: { ids: items.map(p => p.id) } });
      toast([r.deleted && `${r.deleted} eliminado(s)`, r.deactivated && `${r.deactivated} con ventas: quedaron inactivos`].filter(Boolean).join(' · '));
      setPicked(new Set());
      load();
      loadCategories?.();
    } catch (e) { fail(e); }
  };

  const onPhoto = e => {
    const f = e.target.files?.[0];
    e.target.value = '';
    if (!f || !photoFor.current) return;
    if (!f.type.startsWith('image/')) return toast('Solo imágenes', 'err');
    if (f.size > 10 * 1024 * 1024) return toast('Máximo 10 MB', 'err');
    setCropMode('quick');
    setCropFile(f);
  };

  const openNew = (code = '') => {
    setEdit(null);
    setForm({ ...emptyForm, barcode: code });
    setPreview(null);
    setFile(null);
    setShowForm(true);
  };

  const openEdit = p => {
    setEdit(p);
    setForm({
      name: p.name,
      size: p.size || '',
      category_id: p.category_id === noCat?.id ? '' : p.category_id,
      supplier_id: p.supplier_id || '',
      price: p.price ? String(p.price) : '',
      cost: p.cost != null && p.cost !== '' ? String(p.cost) : '',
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
    e.target.value = '';
    if (!f) return;
    if (!f.type.startsWith('image/')) return toast('Solo imágenes', 'err');
    if (f.size > 10 * 1024 * 1024) return toast('Máximo 10 MB', 'err');
    setCropMode('form');
    setCropFile(f);
  };

  const uploadImage = async (productId, f) => {
    const fd = new FormData();
    fd.append('file', f);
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

  const onCropConfirm = async cropped => {
    const mode = cropMode;
    setCropFile(null);
    setCropMode(null);
    if (mode === 'form') {
      setFile(cropped);
      setPreview(URL.createObjectURL(cropped));
      return;
    }
    // quick: subir ya
    if (!photoFor.current) return;
    try {
      setBusy(true);
      const image = await uploadImage(photoFor.current, cropped);
      const id = photoFor.current;
      setProducts(list => list.map(x => (x.id === id ? { ...x, image } : x)));
      toast('Foto guardada', 'ok');
      notifyProductsChanged();
    } catch (err) { fail(err); }
    finally { setBusy(false); }
  };

  const save = async () => {
    if (!form.name.trim()) return toast('Escribe el nombre', 'err');
    const priceVal = parsePrice(form.price);
    if (!(priceVal > 0)) return toast('Escribe el precio de venta (ej. 130000 o 130.000)', 'err');
    if (form.hasCode && !form.barcode.trim()) return toast('Pasa el lector por el empaque o elige «Sin código»', 'err');
    setBusy(true);
    try {
      const body = {
        name: form.name.trim(),
        size: form.size.trim(),
        category_id: form.category_id ? Number(form.category_id) : null,
        supplier_id: form.supplier_id ? Number(form.supplier_id) : null,
        supplier: '',
        price: priceVal,
        cost: form.cost !== '' ? parsePrice(form.cost) : 0,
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
      if (file && productId) await uploadImage(productId, file);
      setShowForm(false);
      setFile(null);
      load();
      loadSuppliers();
      notifyProductsChanged();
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
          <select className="input" style={{ width: 'auto', maxWidth: 220 }} value={catFilter} onChange={e => setCatFilter(e.target.value)} aria-label="Filtrar por categoría">
            <option value="">Todas las categorías</option>
            {categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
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

      {isAdmin() && pending > 0 && String(catFilter) !== String(noCat.id) && (
        <div className="card flat mb spread" style={{ background: 'var(--warn-bg)', borderColor: 'var(--gold)', padding: '12px 16px' }}>
          <span><b>{pending}</b> producto{pending === 1 ? '' : 's'} sin categoría. Elígela en la lista y se acomodan solos.</span>
          <button className="btn sm" onClick={() => setCatFilter(String(noCat.id))}>Ver solo esos</button>
        </div>
      )}

      {chosen.length > 0 && (
        <div className="card flat mb spread pickbar">
          <b>{chosen.length} seleccionado{chosen.length === 1 ? '' : 's'}</b>
          <div className="gap">
            <select className="input" style={{ width: 'auto' }} value="" onChange={e => e.target.value && setCategory(chosen, e.target.value)} aria-label="Categoría para los seleccionados">
              <option value="">Ponerles categoría…</option>
              {categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
            <select className="input" style={{ width: 'auto' }} value="" onChange={e => e.target.value && setSupplier(chosen, e.target.value)} aria-label="Proveedor para los seleccionados">
              <option value="">Ponerles proveedor…</option>
              {suppliers.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
            <button className="btn danger" onClick={() => remove(chosen)}>Eliminar</button>
            <button className="btn ghost" onClick={() => setPicked(new Set())}>Quitar selección</button>
          </div>
        </div>
      )}

      <input ref={photoRef} type="file" accept="image/*" style={{ display: 'none' }} onChange={onPhoto} />
      <div className="card">
        <table className="table plist">
          <thead>
            <tr>
              {isAdmin() && <th><input type="checkbox" aria-label="Seleccionar todos" checked={filtered.length > 0 && chosen.length === filtered.length} onChange={e => pick(filtered, e.target.checked)} /></th>}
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
            {groups.map(g => (
              <Fragment key={g.id}>
              <tr className="grouprow">
                {isAdmin() && <td><input type="checkbox" aria-label={`Seleccionar ${g.name}`} checked={g.items.every(p => picked.has(p.id))} onChange={e => pick(g.items, e.target.checked)} /></td>}
                <td colSpan={11}><b>{g.name}</b> <span className="muted small">({g.items.length})</span></td>
              </tr>
              {g.items.map(p => (
              <tr key={p.id} className={!p.active ? 'muted' : ''}>
                {isAdmin() && <td><input type="checkbox" aria-label={`Seleccionar ${p.label}`} checked={picked.has(p.id)} onChange={e => pick([p], e.target.checked)} /></td>}
                <td>
                  <div
                    className="thumb"
                    style={{ width: 56, height: 56, cursor: isAdmin() ? 'pointer' : undefined }}
                    title={isAdmin() ? (p.image ? 'Cambiar foto' : 'Poner foto') : undefined}
                    onClick={() => { if (isAdmin()) { photoFor.current = p.id; photoRef.current?.click(); } }}
                  >
                    {p.image ? <img src={p.image} alt="" /> : <ShoppingBag size={18} strokeWidth={1.5} style={{ color: 'var(--plum-soft)' }} />}
                  </div>
                </td>
                <td>
                  <b>{p.name}</b>
                  {p.low && p.active && <div><span className="badge red">Por surtir</span></div>}
                </td>
                <td>{p.size || '—'}</td>
                <td>
                  {p.barcode ? <code>{p.barcode}</code>
                    : isAdmin() ? <button type="button" className="btn sm" onClick={() => askCode(p)}>+ Poner código</button>
                      : <span className="badge gold">Sin código</span>}
                </td>
                <td>
                  {isAdmin() ? (
                    <select
                      className={`input catsel ${p.category_id === noCat?.id ? 'todo' : ''}`}
                      value={p.category_id}
                      aria-label={`Categoría de ${p.label}`}
                      onChange={e => setCategory(picked.has(p.id) ? chosen : [p], e.target.value)}
                    >
                      {categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>
                  ) : p.category}
                </td>
                <td>
                  {isAdmin() ? (
                    <select
                      className={`input catsel ${!p.supplier ? 'todo' : ''}`}
                      value={p.supplier_id || ''}
                      aria-label={`Proveedor de ${p.label}`}
                      onChange={e => setSupplier(picked.has(p.id) ? chosen : [p], e.target.value)}
                    >
                      <option value="">{p.supplier && !p.supplier_id ? p.supplier : 'Sin proveedor'}</option>
                      {p.supplier_id && !suppliers.some(s => s.id === p.supplier_id) && <option value={p.supplier_id}>{p.supplier}</option>}
                      {suppliers.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
                    </select>
                  ) : (p.supplier || '—')}
                </td>
                <td>{money(p.price)}</td>
                {isAdmin() && <td>{p.cost != null ? money(p.cost) : '—'}</td>}
                <td><span className={`badge ${p.low ? 'red' : ''}`}>{p.stock}</span></td>
                <td>{p.active ? <span className="badge ok">Activo</span> : <span className="badge">Inactivo</span>}</td>
                <td>
                  {isAdmin() && (
                    <div className="gap">
                      <button className="btn sm" onClick={() => openEdit(p)}>Editar</button>
                      <button className="btn sm ghost" onClick={() => toggle(p)}>{p.active ? 'Desactivar' : 'Activar'}</button>
                      <button className="btn sm danger" onClick={() => remove([p])}>Eliminar</button>
                    </div>
                  )}
                </td>
              </tr>
              ))}
              </Fragment>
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
              options={categories.filter(c => !c.system)}
              value={form.category_id}
              onChange={id => setForm(f => ({ ...f, category_id: id }))}
              placeholder="Sin categoría"
              getLabel={c => c.name}
            />
            <div className="field">
              <label>Precio venta</label>
              <MoneyInput placeholder="130000" value={form.price} onChange={v => setForm(f => ({ ...f, price: v }))} />
            </div>
            <div className="field">
              <label>Precio proveedor (costo)</label>
              <MoneyInput placeholder="80000" value={form.cost} onChange={v => setForm(f => ({ ...f, cost: v }))} />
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

      {codeFor && !codeCam && (
        <Modal title="Poner código de barras" onClose={() => setCodeFor(null)}>
          <p style={{ marginTop: 0 }}><b>{codeFor.label}</b></p>
          <div className="field">
            <label>Código</label>
            <div style={{ display: 'flex', gap: 8 }}>
              <input className="input" autoFocus value={newCode} placeholder="Pasa el lector o escribe el número"
                onChange={e => setNewCode(e.target.value)} onKeyDown={e => e.key === 'Enter' && saveCode(newCode)} />
              <CameraButton onClick={() => setCodeCam(true)} />
            </div>
          </div>
          <div className="foot">
            <button className="btn" onClick={() => setCodeFor(null)}>Cancelar</button>
            <button className="btn primary" onClick={() => saveCode(newCode)}>Guardar</button>
          </div>
        </Modal>
      )}
      {codeFor && codeCam && <CameraScanner title={codeFor.label} onClose={() => setCodeCam(false)} onCode={saveCode} />}

      {showImport && (
        <ImportProducts
          suppliers={suppliers}
          onClose={() => setShowImport(false)}
          onOrganize={() => { setShowImport(false); setQ(''); setCodeFilter(''); setCatFilter(String(noCat?.id || '')); }}
          onDone={() => { load(); loadSuppliers(); loadCategories?.(); notifyProductsChanged(); }}
        />
      )}

      {cropFile && (
        <ImageCropper
          file={cropFile}
          onConfirm={onCropConfirm}
          onCancel={() => { setCropFile(null); setCropMode(null); }}
        />
      )}
    </>
  );
}

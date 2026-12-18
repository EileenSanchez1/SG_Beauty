import { useEffect, useRef, useState } from 'react';
import { useApp } from '../context/AppContext';
import { api, download as downloadFile } from '../utils/api';
import { findByCode, matchProduct } from '../utils/format';
import Modal from '../components/Modal';
import MoneyInput from '../components/MoneyInput';
import CameraScanner, { CameraButton } from '../components/CameraScanner';
import { AlertTriangle, ClipboardList, Package, Download, MessageCircle } from '../utils/icons';

export default function Inventory() {
  const { fail, toast, isAdmin } = useApp();
  const [products, setProducts] = useState([]);
  // Vendedora entra directo a "por agotarse"
  const [lowOnly, setLowOnly] = useState(!isAdmin());

  const [q, setQ] = useState('');
  const [move, setMove] = useState(null); // { p, kind: 'entrada' | 'ajuste', qty, cost, note }
  const [camera, setCamera] = useState(false);
  const [busy, setBusy] = useState(false);
  const scanRef = useRef(null);

  useEffect(() => {
    const load = () => api('/products?all=1').then(setProducts).catch(fail);
    load();
    const onUpd = () => load();
    const onVis = () => { if (document.visibilityState === 'visible') load(); };
    window.addEventListener('products-updated', onUpd);
    document.addEventListener('visibilitychange', onVis);
    return () => {
      window.removeEventListener('products-updated', onUpd);
      document.removeEventListener('visibilitychange', onVis);
    };
  }, [fail]);

  const list = products.filter(p => p.active && (!lowOnly || p.low) && (matchProduct(p, q) || findByCode([p], q)));

  const openMove = (p, kind) => setMove({ p, kind, qty: kind === 'ajuste' ? String(p.stock) : '', cost: '', note: '' });

  // Al llegar mercancía: pasa el lector y se abre la entrada de ese producto
  const onScan = e => {
    if (e.key !== 'Enter' || !q.trim()) return;
    const active = products.filter(p => p.active);
    const hits = active.filter(p => matchProduct(p, q));
    const p = findByCode(active, q) || (hits.length === 1 ? hits[0] : null);
    if (p && isAdmin()) { openMove(p, 'entrada'); setQ(''); }
    else if (!p && !hits.length) { toast(`«${q.trim()}» no está registrado`, 'err'); setQ(''); }
  };

  const saveMove = async () => {
    const n = move.qty === '' ? NaN : Number(move.qty);
    const entry = move.kind === 'entrada';
    if (!Number.isInteger(n) || n < (entry ? 1 : 0)) return toast('Escribe una cantidad válida', 'err');
    setBusy(true);
    try {
      const body = entry
        ? { product_id: move.p.id, qty: n, unit_cost: move.cost === '' ? null : Number(move.cost), note: move.note.trim() }
        : { product_id: move.p.id, new_stock: n, note: move.note.trim() || 'Ajuste de inventario' };
      const up = await api(entry ? '/inventory/entry' : '/inventory/adjust', { method: 'POST', body });
      setProducts(ps => ps.map(x => (x.id === up.id ? up : x)));
      toast(`${up.label}: ahora hay ${up.stock}`, 'ok');
      setMove(null);
      setTimeout(() => scanRef.current?.focus(), 0);
    } catch (e) { fail(e); }
    finally { setBusy(false); }
  };
  const orderList = products.filter(p => p.low && p.active);

  const printOrder = () => {
    const text = orderList.map(p =>
      `${p.label} · stock ${p.stock} (mín ${p.min_stock}) · pedir ~${Math.max(p.min_stock * 2 - p.stock, p.min_stock)} · ${p.supplier || ''}`
    ).join('\n');
    navigator.clipboard?.writeText(text).then(() => toast('Lista copiada al portapapeles'));
  };

  const download = async (path, name) => {
    try {
      await downloadFile(path, name);
      toast('Archivo descargado');
    } catch (e) { fail(e); }
  };

  const alertBoss = async () => {
    try {
      const r = await api('/alerts/low-stock-whatsapp');
      if (!r.count) return toast('No hay productos por agotarse');
      if (!r.url) return toast('Configura el celular del jefe en Configuración (boss_phone)', 'err');
      window.open(r.url, '_blank');
      toast(`WhatsApp listo: ${r.count} producto(s) por surtir`);
    } catch (e) { fail(e); }
  };

  return (
    <>
      <div className="card mb" style={{ background: orderList.length ? 'var(--rose-50)' : undefined }}>
        <h3 style={{ marginTop: 0, display: 'flex', alignItems: 'center', gap: 8 }}>
          <AlertTriangle size={20} /> Stock bajo — avisar al jefe
        </h3>
        <p className="muted" style={{ fontSize: 14 }}>
          Productos con stock ≤ mínimo (ej. 5). Admin y vendedora pueden enviarle al jefe un WhatsApp
          para recordar surtir.
        </p>
        {orderList.length ? (
          <p><b>{orderList.length}</b> producto(s) por surtir ahora.</p>
        ) : (
          <p className="muted">Todo el inventario está por encima del mínimo.</p>
        )}
        <button className="btn primary" onClick={alertBoss} disabled={!orderList.length}>
          <MessageCircle size={16} style={{ marginRight: 6 }} />
          Enviar advertencia por WhatsApp al jefe
        </button>
      </div>

      <div className="spread mb">
        <div className="gap">
          <div className="search" style={{ minWidth: 260 }}>
            <input className="input" ref={scanRef} value={q} onChange={e => setQ(e.target.value)} onKeyDown={onScan}
              placeholder={isAdmin() ? 'Escanea para dar entrada o busca…' : 'Escanea o busca por nombre…'} />
          </div>
          <CameraButton onClick={() => setCamera(true)} />
          <button type="button" className={`chip ${!lowOnly ? 'on' : ''}`} onClick={() => setLowOnly(false)}>Todos</button>
          <button type="button" className={`chip ${lowOnly ? 'on' : ''}`} onClick={() => setLowOnly(true)}>
            <AlertTriangle size={14} style={{ marginRight: 4 }} /> Por agotarse
          </button>
        </div>
        <div className="gap" style={{ flexWrap: 'wrap' }}>
          {isAdmin() && (
            <>
              <button className="btn" onClick={() => download('/export/inventory.xlsx', 'inventario.xlsx')}>
                <Download size={14} style={{ marginRight: 4 }} /> Excel inventario
              </button>
              <button className="btn" onClick={() => download('/export/order.xlsx', 'pedido_proveedores.xlsx')} disabled={!orderList.length}>
                <Download size={14} style={{ marginRight: 4 }} /> Excel pedido
              </button>
            </>
          )}
          <button className="btn" onClick={printOrder} disabled={!orderList.length}>
            <ClipboardList size={16} style={{ marginRight: 6 }} /> Lista de pedido
          </button>
        </div>
      </div>

      <div className="card">
        <table className="table">
          <thead>
            <tr>
              <th>Producto</th>
              <th>Código de barras</th>
              <th>Categoría</th>
              <th>Proveedor</th>
              <th>Stock</th>
              <th>Mínimo</th>
              <th>Estado</th>
              {isAdmin() && <th></th>}
            </tr>
          </thead>
          <tbody>
            {list.map(p => (
              <tr key={p.id}>
                <td><b>{p.name}</b>{p.size && <div className="muted small">{p.size}</div>}</td>
                <td>{p.barcode ? <code>{p.barcode}</code> : <span className="badge gold">Sin código</span>}</td>
                <td>{p.category}</td>
                <td>{p.supplier || '—'}</td>
                <td>{p.stock}</td>
                <td>{p.min_stock}</td>
                <td>{p.low ? <span className="badge red">Por surtir</span> : <span className="badge ok">OK</span>}</td>
                {isAdmin() && (
                  <td>
                    <div className="gap">
                      <button className="btn sm" onClick={() => openMove(p, 'entrada')}>+ Entrada</button>
                      <button className="btn sm ghost" onClick={() => openMove(p, 'ajuste')}>Ajustar</button>
                    </div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        {!list.length && (
          <div className="empty">
            <div className="big"><Package size={42} strokeWidth={1.5} style={{ color: 'var(--plum-soft)' }} /></div>
            <p>Sin productos en este filtro</p>
          </div>
        )}
      </div>

      {camera && (
        <CameraScanner
          onClose={() => setCamera(false)}
          onCode={code => {
            const p = findByCode(products.filter(x => x.active), code);
            setCamera(false);
            if (!p) toast(`«${code}» no está registrado`, 'err');
            else if (isAdmin()) openMove(p, 'entrada');
            else { setLowOnly(false); setQ(code); }
          }}
        />
      )}

      {move && (
        <Modal title={move.kind === 'entrada' ? 'Entrada de mercancía' : 'Ajustar stock'} onClose={() => !busy && setMove(null)}>
          <p style={{ marginTop: 0 }}><b>{move.p.label}</b> <span className="muted">· hay {move.p.stock}</span></p>
          <div className="field">
            <label>{move.kind === 'entrada' ? 'Unidades que llegaron' : 'Unidades que hay realmente'}</label>
            <input className="input" type="number" min={0} autoFocus value={move.qty} onChange={e => setMove(m => ({ ...m, qty: e.target.value }))} />
          </div>
          {move.kind === 'entrada' && (
            <div className="field">
              <label>Nuevo costo por unidad (solo si cambió)</label>
              <MoneyInput value={move.cost} placeholder={String(move.p.cost ?? '')} onChange={v => setMove(m => ({ ...m, cost: v }))} />
            </div>
          )}
          <div className="field">
            <label>Nota (opcional)</label>
            <input className="input" maxLength={200} value={move.note} onChange={e => setMove(m => ({ ...m, note: e.target.value }))}
              placeholder={move.kind === 'entrada' ? 'Ej. factura 123' : 'Ej. producto dañado, conteo físico'} />
          </div>
          <div className="foot">
            <button className="btn" disabled={busy} onClick={() => setMove(null)}>Cancelar</button>
            <button className="btn primary" disabled={busy} onClick={saveMove}>{busy ? 'Guardando…' : 'Guardar'}</button>
          </div>
        </Modal>
      )}
    </>
  );
}

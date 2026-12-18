import { useState } from 'react';
import { useApp } from '../context/AppContext';
import { api, download } from '../utils/api';
import { money } from '../utils/format';
import Modal from '../components/Modal';
import SearchSelect from '../components/SearchSelect';

const MODES = [
  ['omitir', 'No tocarlos', 'Solo se crean los productos nuevos.'],
  ['sumar', 'Sumar stock', 'Suma las unidades del Excel y actualiza costo y precio.'],
  ['actualizar', 'Actualizar datos', 'Cambia nombre, gramaje, categoría, costo y precio, y pone el código si no tenía. No toca el stock.'],
];

const ACTIONS = {
  crear: ['ok', 'Nuevo'],
  sumar: ['gold', 'Suma stock'],
  actualizar: ['gold', 'Actualiza'],
  omitir: ['', 'Se omite'],
  error: ['red', 'Error'],
};

const MAX_ROWS = 300;

/** Carga masiva: primero revisa el Excel y muestra qué va a pasar; solo guarda al confirmar. */
export default function ImportProducts({ suppliers = [], onClose, onDone, onOrganize }) {
  const { categories, toast, fail } = useApp();
  const [file, setFile] = useState(null);
  const [cat, setCat] = useState('');
  const [sup, setSup] = useState('');
  const [min, setMin] = useState(5);
  const [mode, setMode] = useState('omitir');
  const [newCats, setNewCats] = useState(false);
  const [review, setReview] = useState(null);
  const [only, setOnly] = useState('');
  const [busy, setBusy] = useState(false);

  const change = fn => v => { fn(v); setReview(null); };

  const send = async dryRun => {
    if (!file) return toast('Selecciona el archivo Excel', 'err');
    setBusy(true);
    try {
      const form = new FormData();
      form.append('file', file);
      if (cat) form.append('category_id', String(cat));
      if (sup) form.append('supplier_id', String(sup));
      form.append('min_stock', String(Math.max(0, parseInt(min) || 0)));
      form.append('mode', mode);
      form.append('create_categories', String(newCats));
      form.append('dry_run', String(dryRun));
      const r = await api('/products/import', { method: 'POST', form });
      setReview(r);
      setOnly(r.counts.error ? 'error' : '');
      if (!dryRun) {
        toast(`Carga lista: ${r.message}`, 'ok');
        onDone?.();
      }
    } catch (e) { fail(e); }
    finally { setBusy(false); }
  };

  const toSave = review ? review.counts.crear + review.counts.sumar + review.counts.actualizar : 0;
  const saved = review && !review.dry_run;
  const rows = review ? review.rows.filter(r => !only || r.action === only) : [];

  return (
    <Modal title="Importar productos desde Excel" onClose={() => !busy && onClose()} wide>
      {!saved && (
        <>
          <p className="muted" style={{ marginTop: 0 }}>
            Una fila por producto y tamaño. Si el producto tiene código de barras escríbelo en su columna; si no, déjala vacía.{' '}
            <button type="button" className="btn sm" onClick={() => download('/products/import/template.xlsx', 'plantilla_productos.xlsx').catch(fail)}>
              Descargar plantilla
            </button>
          </p>
          <div className="field">
            <label>Archivo .xlsx</label>
            <input className="input" type="file" accept=".xlsx,.xlsm" onChange={e => change(setFile)(e.target.files?.[0] || null)} />
          </div>
          <div className="grid g2">
            <SearchSelect
              label="Categoría para las filas que no la traen (opcional)"
              options={categories.filter(c => !c.system)}
              value={cat}
              onChange={change(setCat)}
              placeholder="Sin categoría"
              getLabel={c => c.name}
            />
            <SearchSelect
              label="Proveedor para las filas que no lo traen (opcional)"
              options={suppliers}
              value={sup}
              onChange={change(setSup)}
              placeholder="Sin proveedor"
            />
            <div className="field">
              <label>Stock mínimo si la fila no lo trae</label>
              <input className="input" type="number" min={0} value={min} onChange={e => change(setMin)(e.target.value)} />
            </div>
          </div>
          <div className="field">
            <label>Si un producto ya existe</label>
            <div className="chips">
              {MODES.map(([k, n]) => (
                <button key={k} type="button" className={`chip ${mode === k ? 'on' : ''}`} onClick={() => change(setMode)(k)}>{n}</button>
              ))}
            </div>
            <span className="muted small">{MODES.find(m => m[0] === mode)[2]}</span>
          </div>
          <div className="field">
            <label>Si la categoría del Excel no existe</label>
            <div className="chips">
              <button type="button" className={`chip ${!newCats ? 'on' : ''}`} onClick={() => change(setNewCats)(false)}>Subir sin categoría</button>
              <button type="button" className={`chip ${newCats ? 'on' : ''}`} onClick={() => change(setNewCats)(true)}>Crear la categoría</button>
            </div>
          </div>
        </>
      )}

      {review && (
        <div className="mt">
          <p style={{ margin: '0 0 8px' }}>
            <b>{saved ? 'Guardado: ' : 'Revisión: '}{review.message}</b>
            <span className="muted"> · {review.with_code} con código, {review.without_code} sin código</span>
          </p>
          {review.uncategorized > 0 && (
            <div className="card flat mb spread" style={{ background: 'var(--warn-bg)', borderColor: 'var(--gold)', padding: '12px 16px' }}>
              <span><b>{review.uncategorized}</b> {saved ? 'quedaron sin categoría.' : 'van a quedar sin categoría. Se la pones después en la lista.'}</span>
              {saved && <button type="button" className="btn sm" onClick={onOrganize}>Ponerles categoría</button>}
            </div>
          )}
          {review.no_supplier > 0 && (
            <p className="muted small"><b>{review.no_supplier}</b> sin proveedor. {saved ? 'Elígelo en la lista de productos.' : 'Puedes elegir uno arriba, o hacerlo después en la lista de productos.'}</p>
          )}
          {review.new_categories.length > 0 && (
            <div className="gap mb">
              <span className="muted small">{saved ? 'Categorías creadas:' : 'Categorías que se crearán:'}</span>
              {review.new_categories.map(c => <span key={c} className="badge gold">{c}</span>)}
            </div>
          )}
          <div className="chips mb">
            {[['', 'Todas', review.rows.length], ...Object.entries(ACTIONS).map(([k, [, n]]) => [k, n, review.counts[k]])]
              .filter(([k, , n]) => !k || n > 0)
              .map(([k, n, c]) => (
                <button key={k} type="button" className={`chip ${only === k ? 'on' : ''}`} onClick={() => setOnly(k)}>{n} ({c})</button>
              ))}
          </div>
          <div className="tablewrap" style={{ maxHeight: 320, overflow: 'auto' }}>
            <table className="table">
              <thead>
                <tr><th>Fila</th><th>Código</th><th>Producto</th><th>Categoría</th><th>Proveedor</th><th>Precio</th><th>Stock</th><th>Resultado</th></tr>
              </thead>
              <tbody>
                {rows.slice(0, MAX_ROWS).map(r => (
                  <tr key={r.row}>
                    <td>{r.row}</td>
                    <td>{r.barcode ? <code>{r.barcode}</code> : <span className="muted">Sin código</span>}</td>
                    <td><b>{r.name || '—'}</b>{r.size && <div className="muted small">{r.size}</div>}</td>
                    <td>{r.category || '—'}</td>
                    <td>{r.supplier || <span className="muted">Sin proveedor</span>}</td>
                    <td>{r.price != null ? money(r.price) : '—'}</td>
                    <td>{r.stock}</td>
                    <td style={{ whiteSpace: 'normal' }}>
                      <span className={`badge ${ACTIONS[r.action][0]}`}>{ACTIONS[r.action][1]}</span>
                      {r.messages.map((m, i) => <div key={i} className="small muted">{m}</div>)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > MAX_ROWS && <p className="muted small">Se muestran las primeras {MAX_ROWS} de {rows.length} filas.</p>}
          {!saved && review.counts.error > 0 && (
            <p className="muted small">Las filas con error no se guardan. Corrígelas en el Excel y vuelve a subirlo, o guarda ahora las demás.</p>
          )}
        </div>
      )}

      <div className="foot">
        <button className="btn" disabled={busy} onClick={onClose}>{saved ? 'Cerrar' : 'Cancelar'}</button>
        {!saved && (
          <button className={`btn ${review ? '' : 'primary'}`} disabled={busy || !file} onClick={() => send(true)}>
            {busy && !review ? 'Revisando…' : review ? 'Revisar otra vez' : 'Revisar archivo'}
          </button>
        )}
        {!saved && review && (
          <button className="btn primary" disabled={busy || !toSave} onClick={() => send(false)}>
            {busy ? 'Guardando…' : `Guardar ${toSave} producto${toSave === 1 ? '' : 's'}`}
          </button>
        )}
      </div>
    </Modal>
  );
}

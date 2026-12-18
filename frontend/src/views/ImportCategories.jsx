import { useState } from 'react';
import { useApp } from '../context/AppContext';
import { api, download } from '../utils/api';
import Modal from '../components/Modal';

const ACTIONS = { crear: ['ok', 'Nueva'], omitir: ['', 'Se omite'], error: ['red', 'Error'] };

/** Carga masiva de categorías: al elegir el archivo se revisa solo; se guarda al confirmar. */
export default function ImportCategories({ onClose, onDone }) {
  const { toast, fail } = useApp();
  const [file, setFile] = useState(null);
  const [review, setReview] = useState(null);
  const [busy, setBusy] = useState(false);

  const send = async (f, dryRun) => {
    setBusy(true);
    try {
      const form = new FormData();
      form.append('file', f);
      form.append('dry_run', String(dryRun));
      const r = await api('/categories/import', { method: 'POST', form });
      if (dryRun) return setReview(r);
      toast(`${r.counts.crear} categoría(s) creadas`, 'ok');
      onDone?.();
      onClose();
    } catch (e) { setReview(null); fail(e); }
    finally { setBusy(false); }
  };

  const pick = e => {
    const f = e.target.files?.[0] || null;
    setFile(f);
    setReview(null);
    if (f) send(f, true);
  };

  const n = review?.counts.crear || 0;

  return (
    <Modal title="Importar categorías desde Excel" onClose={() => !busy && onClose()}>
      <p className="muted" style={{ marginTop: 0 }}>
        Una categoría por fila, solo el nombre. Las que ya existen no se duplican.{' '}
        <button type="button" className="btn sm" onClick={() => download('/categories/import/template.xlsx', 'plantilla_categorias.xlsx').catch(fail)}>
          Descargar plantilla
        </button>
      </p>
      <div className="field">
        <label>Archivo .xlsx</label>
        <input className="input" type="file" accept=".xlsx,.xlsm" disabled={busy} onChange={pick} />
      </div>
      {review && (
        <div className="tablewrap" style={{ maxHeight: 320, overflow: 'auto' }}>
          <table className="table">
            <thead><tr><th>Fila</th><th>Categoría</th><th>Resultado</th></tr></thead>
            <tbody>
              {review.rows.map(r => (
                <tr key={r.row}>
                  <td>{r.row}</td>
                  <td><b>{r.name || '—'}</b></td>
                  <td style={{ whiteSpace: 'normal' }}>
                    <span className={`badge ${ACTIONS[r.action][0]}`}>{ACTIONS[r.action][1]}</span>
                    {r.messages.map((m, i) => <div key={i} className="small muted">{m}</div>)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="foot">
        <button className="btn" disabled={busy} onClick={onClose}>Cancelar</button>
        <button className="btn primary" disabled={busy || !n} onClick={() => send(file, false)}>
          {busy ? 'Un momento…' : `Guardar ${n} categoría${n === 1 ? '' : 's'}`}
        </button>
      </div>
    </Modal>
  );
}

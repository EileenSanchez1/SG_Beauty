import { useEffect, useRef, useState } from 'react';

/** Select con buscador (categoría / proveedor) */
export default function SearchSelect({ label, options, value, onChange, placeholder = 'Buscar…', getLabel, getValue }) {
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const valOf = getValue || (o => o.id);
  const labOf = getLabel || (o => o.name);

  useEffect(() => {
    const close = e => {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, []);

  const selected = options.find(o => String(valOf(o)) === String(value));
  const filtered = options.filter(o => {
    if (!q.trim()) return true;
    return labOf(o).toLowerCase().includes(q.toLowerCase());
  });

  return (
    <div className="field" ref={ref} style={{ position: 'relative' }}>
      <label>{label}</label>
      <button
        type="button"
        className="input"
        style={{ textAlign: 'left', cursor: 'pointer', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}
        onClick={() => { setOpen(v => !v); setQ(''); }}
      >
        <span>{selected ? labOf(selected) : (placeholder || 'Seleccionar…')}</span>
        <span style={{ opacity: 0.5 }}>▾</span>
      </button>
      {open && (
        <div
          style={{
            position: 'absolute', zIndex: 50, left: 0, right: 0, top: '100%',
            background: '#fff', border: '1px solid var(--line)', borderRadius: 12,
            boxShadow: '0 8px 24px rgba(0,0,0,.12)', maxHeight: 260, overflow: 'auto', marginTop: 4,
          }}
        >
          <div style={{ padding: 8, position: 'sticky', top: 0, background: '#fff' }}>
            <input
              className="input"
              autoFocus
              value={q}
              onChange={e => setQ(e.target.value)}
              placeholder={placeholder}
              onClick={e => e.stopPropagation()}
            />
          </div>
          <button
            type="button"
            className="btn ghost"
            style={{ width: '100%', justifyContent: 'flex-start', borderRadius: 0 }}
            onClick={() => { onChange(''); setOpen(false); }}
          >
            — Sin seleccionar —
          </button>
          {filtered.map(o => (
            <button
              key={valOf(o)}
              type="button"
              className="btn ghost"
              style={{
                width: '100%', justifyContent: 'flex-start', borderRadius: 0,
                background: String(valOf(o)) === String(value) ? 'var(--rose-50)' : undefined,
                fontWeight: String(valOf(o)) === String(value) ? 700 : 500,
              }}
              onClick={() => { onChange(valOf(o)); setOpen(false); }}
            >
              {labOf(o)}
            </button>
          ))}
          {!filtered.length && <p className="muted" style={{ padding: 12, margin: 0 }}>Sin resultados</p>}
        </div>
      )}
    </div>
  );
}

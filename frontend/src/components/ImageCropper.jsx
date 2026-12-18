import { useEffect, useRef, useState } from 'react';

/** Zoom con el que la foto entra completa en el cuadro (con bordes blancos si no es cuadrada). */
const fitZoom = img => Math.min(img.width, img.height) / Math.max(img.width, img.height);

/** Dibuja la foto en un cuadro de `side` píxeles según el zoom y el desplazamiento. */
function paint(ctx, img, side, zoom, offset) {
  const base = Math.min(img.width, img.height) / zoom; // lado de la foto que se ve
  const start = (len, off) => (base >= len ? (len - base) / 2 : Math.max(0, Math.min(len - base, (len - base) / 2 + off)));
  const k = side / base;
  ctx.fillStyle = '#fff';
  ctx.fillRect(0, 0, side, side);
  ctx.drawImage(img, -start(img.width, offset.x) * k, -start(img.height, offset.y) * k, img.width * k, img.height * k);
}

/**
 * Ajusta la foto a un cuadrado con zoom y desplazamiento. Empieza mostrándola completa.
 * Funciona en celular y escritorio (rueda, pinch aproximado con botones, arrastre).
 */
export default function ImageCropper({ file, onConfirm, onCancel }) {
  const canvasRef = useRef(null);
  const imgRef = useRef(null);
  const [ready, setReady] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [minZoom, setMinZoom] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const drag = useRef(null);
  const size = 320; // área de recorte visible

  useEffect(() => {
    if (!file) return;
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      imgRef.current = img;
      setReady(true);
      setMinZoom(fitZoom(img));
      setZoom(fitZoom(img));
      setOffset({ x: 0, y: 0 });
    };
    img.onerror = () => onCancel?.();
    img.src = url;
    return () => URL.revokeObjectURL(url);
  }, [file]);

  useEffect(() => {
    if (!ready || !imgRef.current || !canvasRef.current) return;
    const img = imgRef.current;
    const c = canvasRef.current;
    const ctx = c.getContext('2d');
    paint(ctx, img, size, zoom, offset);
  }, [ready, zoom, offset]);

  const onPointerDown = e => {
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { x: e.clientX, y: e.clientY, ox: offset.x, oy: offset.y };
  };
  const onPointerMove = e => {
    if (!drag.current || !imgRef.current) return;
    const img = imgRef.current;
    const minSide = Math.min(img.width, img.height);
    const scale = (minSide / zoom) / size;
    const dx = (e.clientX - drag.current.x) * scale;
    const dy = (e.clientY - drag.current.y) * scale;
    setOffset({ x: drag.current.ox - dx, y: drag.current.oy - dy });
  };
  const onPointerUp = () => { drag.current = null; };

  const confirm = () => {
    if (!imgRef.current) return;
    const img = imgRef.current;
    const out = document.createElement('canvas');
    out.width = 600;
    out.height = 600;
    const ctx = out.getContext('2d');
    paint(ctx, img, 600, zoom, offset);
    out.toBlob(blob => {
      if (!blob) return onCancel?.();
      const cropped = new File([blob], (file?.name || 'producto').replace(/\.\w+$/, '') + '.jpg', { type: 'image/jpeg' });
      onConfirm?.(cropped);
    }, 'image/jpeg', 0.88);
  };

  return (
    <div className="overlay" style={{ zIndex: 60 }} onMouseDown={e => e.target === e.currentTarget && onCancel?.()}>
      <div className="modal" role="dialog" style={{ width: 'min(400px, 100%)' }}>
        <div className="mh">
          <h2>Ajustar foto</h2>
          <button className="x" type="button" onClick={onCancel}>✕</button>
        </div>
        <p className="muted" style={{ fontSize: 13, marginBottom: 10 }}>
          La foto entra completa. Si quieres acercarla, usa el zoom y arrástrala para centrarla.
        </p>
        <div
          style={{
            width: size, height: size, margin: '0 auto', borderRadius: 16, overflow: 'hidden',
            touchAction: 'none', cursor: 'grab', background: '#fff', border: '2px solid var(--rose-200)',
          }}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
        >
          <canvas ref={canvasRef} width={size} height={size} style={{ display: 'block', width: '100%', height: '100%' }} />
        </div>
        <div className="field" style={{ marginTop: 14 }}>
          <label>Zoom</label>
          <input
            type="range"
            min={minZoom}
            max="3"
            step="any"
            value={zoom}
            onChange={e => setZoom(Number(e.target.value))}
            style={{ width: '100%' }}
          />
        </div>
        <div className="foot">
          <button type="button" className="btn" onClick={onCancel}>Cancelar</button>
          <button type="button" className="btn primary" onClick={confirm} disabled={!ready}>Usar foto</button>
        </div>
      </div>
    </div>
  );
}

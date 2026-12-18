import { useEffect, useRef, useState } from 'react';

/**
 * Recorta la foto a un cuadrado centrado con zoom y desplazamiento.
 * Funciona en celular y escritorio (rueda, pinch aproximado con botones, arrastre).
 */
export default function ImageCropper({ file, onConfirm, onCancel }) {
  const canvasRef = useRef(null);
  const imgRef = useRef(null);
  const [ready, setReady] = useState(false);
  const [zoom, setZoom] = useState(1);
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
      setZoom(1);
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
    const minSide = Math.min(img.width, img.height);
    const base = minSide / zoom;
    const cx = img.width / 2 + offset.x;
    const cy = img.height / 2 + offset.y;
    const sx = Math.max(0, Math.min(img.width - base, cx - base / 2));
    const sy = Math.max(0, Math.min(img.height - base, cy - base / 2));
    ctx.fillStyle = '#1a0a12';
    ctx.fillRect(0, 0, size, size);
    ctx.drawImage(img, sx, sy, base, base, 0, 0, size, size);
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
    const minSide = Math.min(img.width, img.height);
    const base = minSide / zoom;
    const cx = img.width / 2 + offset.x;
    const cy = img.height / 2 + offset.y;
    const sx = Math.max(0, Math.min(img.width - base, cx - base / 2));
    const sy = Math.max(0, Math.min(img.height - base, cy - base / 2));
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, 600, 600);
    ctx.drawImage(img, sx, sy, base, base, 0, 0, 600, 600);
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
          <h2>Recortar foto</h2>
          <button className="x" type="button" onClick={onCancel}>✕</button>
        </div>
        <p className="muted" style={{ fontSize: 13, marginBottom: 10 }}>
          Arrastra para centrar el producto. Usa el zoom para acercar o alejar.
        </p>
        <div
          style={{
            width: size, height: size, margin: '0 auto', borderRadius: 16, overflow: 'hidden',
            touchAction: 'none', cursor: 'grab', background: '#1a0a12', border: '2px solid var(--rose-200)',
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
            min="1"
            max="3"
            step="0.05"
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

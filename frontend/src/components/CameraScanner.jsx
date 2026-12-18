import { useEffect, useRef, useState } from 'react';
import { Camera } from 'lucide-react';
import Modal from './Modal';

/** Botón para leer con la cámara (celular, tablet o webcam). */
export function CameraButton({ onClick }) {
  return (
    <button type="button" className="btn" onClick={onClick} title="Leer con la cámara" aria-label="Leer con la cámara">
      <Camera size={18} />
    </button>
  );
}

const ERRORS = {
  NotAllowedError: 'No hay permiso para usar la cámara. Actívalo en el candado junto a la dirección de la página y vuelve a intentar.',
  NotFoundError: 'Este equipo no tiene cámara.',
  NotReadableError: 'Otra aplicación está usando la cámara. Ciérrala y vuelve a intentar.',
};

let audio;
function beep(ok) {
  navigator.vibrate?.(ok ? 80 : [60, 60, 60]);
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    const o = audio.createOscillator();
    const g = audio.createGain();
    o.frequency.value = ok ? 1100 : 300;
    g.gain.value = 0.15;
    o.connect(g).connect(audio.destination);
    o.start();
    o.stop(audio.currentTime + 0.12);
  } catch { /* sin sonido */ }
}

/**
 * Lee códigos de barras con la cámara. onCode(code) puede devolver { ok, text } para mostrar el resultado.
 * continuous: sigue leyendo (venta); si no, entrega una lectura y quien lo abrió lo cierra.
 */
export default function CameraScanner({ onCode, onClose, continuous, title = 'Leer con la cámara' }) {
  const videoRef = useRef(null);
  const onCodeRef = useRef(onCode);
  onCodeRef.current = onCode;
  const [error, setError] = useState('');
  const [last, setLast] = useState(null);

  useEffect(() => {
    let stop = false;
    let timer;
    let stream;

    (async () => {
      if (!navigator.mediaDevices?.getUserMedia) {
        setError('La cámara solo funciona en la página publicada (https) y en un navegador actualizado.');
        return;
      }
      try {
        const [zxing, media] = await Promise.all([
          import('@zxing/library'),
          navigator.mediaDevices.getUserMedia({
            audio: false,
            video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } },
          }),
        ]);
        stream = media;
        const video = videoRef.current;
        if (stop || !video) { stream.getTracks().forEach(t => t.stop()); return; }
        video.srcObject = stream;
        await video.play();

        const F = zxing.BarcodeFormat;
        const reader = new zxing.MultiFormatReader();
        reader.setHints(new Map([
          [zxing.DecodeHintType.POSSIBLE_FORMATS, [F.EAN_13, F.EAN_8, F.UPC_A, F.UPC_E, F.CODE_128, F.CODE_39, F.QR_CODE]],
          [zxing.DecodeHintType.TRY_HARDER, true],
        ]));
        const canvas = document.createElement('canvas');
        const ctx = canvas.getContext('2d', { willReadFrequently: true });
        let candidate = '';
        let done = '';
        let seenAt = 0;

        const tick = async () => {
          if (stop) return;
          const w = video.videoWidth;
          const h = video.videoHeight;
          if (w && h) {
            // Solo la franja central, que es lo que se ve en el recuadro
            const cw = Math.round(w * 0.9);
            const ch = Math.round(h * 0.5);
            canvas.width = cw;
            canvas.height = ch;
            ctx.drawImage(video, (w - cw) / 2, (h - ch) / 2, cw, ch, 0, 0, cw, ch);
            let code = '';
            try {
              const src = new zxing.HTMLCanvasElementLuminanceSource(canvas);
              code = reader.decodeWithState(new zxing.BinaryBitmap(new zxing.HybridBinarizer(src))).getText().trim();
            } catch { /* este cuadro no tenía código */ }
            const now = Date.now();
            if (code) {
              // Dos lecturas iguales seguidas evitan errores; y el mismo empaque quieto no se suma varias veces
              const repeated = code === done && now - seenAt < 2500;
              if (code === done) seenAt = now;
              if (code === candidate && !repeated) {
                done = code;
                candidate = '';
                const r = (await onCodeRef.current(code)) || { ok: true, text: code };
                seenAt = Date.now();
                beep(r.ok);
                if (stop || !continuous) return;
                setLast(r);
              } else {
                candidate = code;
              }
            }
          }
          timer = setTimeout(tick, 120);
        };
        tick();
      } catch (e) {
        if (!stop) setError(ERRORS[e.name] || 'No se pudo abrir la cámara. Cierra y vuelve a intentar.');
      }
    })();

    return () => {
      stop = true;
      clearTimeout(timer);
      stream?.getTracks().forEach(t => t.stop());
    };
  }, [continuous]);

  return (
    <Modal title={title} onClose={onClose}>
      {error ? <p>{error}</p> : (
        <>
          <div className="camera">
            <video ref={videoRef} muted playsInline />
            <i />
          </div>
          <p className={`cam-msg ${last ? (last.ok ? 'ok' : 'bad') : ''}`} aria-live="polite">
            {last ? last.text : 'Pon las barras dentro del recuadro, a unos 15 cm y con buena luz.'}
          </p>
          {continuous && <p className="muted small center" style={{ margin: 0 }}>Para sumar otra unidad del mismo, aparta el producto y vuelve a mostrarlo.</p>}
        </>
      )}
      <div className="foot"><button className="btn primary" onClick={onClose}>{continuous ? 'Terminar' : 'Cerrar'}</button></div>
    </Modal>
  );
}

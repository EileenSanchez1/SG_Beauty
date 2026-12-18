import { useDeferredValue, useEffect, useMemo, useState, useRef, useCallback } from 'react';
import { Link } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { api } from '../utils/api';
import { money, METHODS, surchargeRate, LIST_REASON, findByCode, matchProduct } from '../utils/format';
import { Sparkles, ShoppingCart, ShoppingBag } from '../utils/icons';
import Modal from '../components/Modal';
import MoneyInput from '../components/MoneyInput';
import CameraScanner, { CameraButton } from '../components/CameraScanner';

const REASONS = ['Promoción', 'Ajuste', 'Otro'];
const PAGE = 60;

export default function Pos() {
  const { cash, categories, settings, setSettings, toast, fail, isAdmin } = useApp();
  const [products, setProducts] = useState([]);
  const [cart, setCart] = useState(new Map());
  const [cat, setCat] = useState(0);
  const [q, setQ] = useState('');
  const [showPay, setShowPay] = useState(false);
  const [paying, setPaying] = useState(false);
  const [camera, setCamera] = useState(false);
  const [missing, setMissing] = useState('');   // último código leído que no está registrado
  const [limit, setLimit] = useState(PAGE);
  const cartRef = useRef(cart);
  cartRef.current = cart;
  const [payData, setPayData] = useState({ method: 'efectivo', received: '', discount: '', reason: '', customer_name: '', customer_phone: '' });
  const scanRef = useRef(null);
  const rate = parseFloat(settings.tax_rate || 0);

  useEffect(() => {
    const load = () => api('/products').then(setProducts).catch(fail);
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

  const focusScan = () => {
    if (window.matchMedia('(hover:hover)').matches) scanRef.current?.focus();
  };

  useEffect(() => { focusScan(); }, []);

  // El lector escribe como un teclado: si el cursor no está en un campo, lo mandamos al buscador
  useEffect(() => {
    if (showPay || camera) return;
    const onKey = e => {
      if (e.ctrlKey || e.altKey || e.metaKey || e.key.length !== 1 || e.key === ' ') return;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName)) return;
      scanRef.current?.focus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [showPay, camera]);

  const canOversell = isAdmin() && settings.allow_negative_stock === '1';

  const add = useCallback((p) => {
    if (!cash) {
      toast('La caja está cerrada', 'err');
      return false;
    }
    const qty = (cartRef.current.get(p.id)?.qty || 0) + 1;
    if (qty > p.stock && !canOversell) {
      toast(p.stock > 0 ? `Solo hay ${p.stock} unidades de ${p.label}` : `${p.label} está agotado`, 'err');
      focusScan();
      return false;
    }
    const next = new Map(cartRef.current);
    next.set(p.id, { p, qty });
    cartRef.current = next; // lecturas seguidas muy rápidas ven siempre la cantidad al día
    setCart(next);
    setMissing('');
    focusScan();
    return true;
  }, [cash, toast, canOversell]);

  const dq = useDeferredValue(q); // filtrar no frena la escritura del lector
  const filtered = useMemo(
    () => products.filter(p => (!cat || p.category_id === cat) && matchProduct(p, dq)),
    [products, cat, dq],
  );
  useEffect(() => { setLimit(PAGE); }, [cat, dq]);

  const lines = [...cart.values()];
  const sub = lines.reduce((a, l) => a + l.qty * l.p.price, 0);
  const listRate = parseFloat(settings.list_discount) || 0;
  const isList = payData.reason === LIST_REASON;
  // El descuento es uno solo, sobre toda la venta (no por producto)
  const disc = isList ? Math.round(sub * listRate / 100) : payData.reason ? Math.min(Number(payData.discount) || 0, sub) : 0;
  const net = sub - disc;
  const tax = Math.round(net * rate / 100);
  const feeRate = surchargeRate(settings, payData.method);
  const finance = Math.round(net * feeRate / 100);
  const total = net + tax + finance;

  /** Busca el código en lo ya cargado y, si no está, en el servidor. Devuelve el producto o null. */
  const addByCode = async code => {
    const known = findByCode(products, code);
    if (known) return add(known) ? known : null;
    try {
      // Puede ser un producto que acaban de registrar desde otro equipo
      const fresh = await api(`/products/code/${encodeURIComponent(code)}`);
      setProducts(list => [...list.filter(x => x.id !== fresh.id), fresh]);
      return add(fresh) ? fresh : null;
    } catch (err) {
      if (err.status === 404) setMissing(code);
      else fail(err);
      return null;
    }
  };

  const onCamera = async code => {
    setMissing('');
    const p = await addByCode(code);
    return p
      ? { ok: true, text: `${p.label} · ${money(p.price)} · van ${cartRef.current.get(p.id)?.qty}` }
      : { ok: false, text: `No se agregó el código ${code}` };
  };

  const onScanKey = async e => {
    if (e.key !== 'Enter' && e.key !== 'Tab') return; // hay lectores que terminan con Tab
    const code = e.target.value.trim();
    if (!code) return;
    const known = findByCode(products, code);
    if (e.key === 'Tab' && !known) return;
    e.preventDefault();
    if (known) {
      setQ('');
      add(known);
      return;
    }
    if (/^\d{6,}$/.test(code)) {
      setQ(''); // deja el campo limpio para la siguiente lectura
      addByCode(code);
      return;
    }
    const hits = products.filter(x => matchProduct(x, code));
    if (hits.length === 1) {
      setQ('');
      add(hits[0]);
    } else if (hits.length) {
      toast(`Hay ${hits.length} productos parecidos: elige el gramaje correcto`);
    } else {
      toast(`No encontré «${code}»`, 'err');
    }
  };

  const doPay = async () => {
    if (!cash) return toast('La caja está cerrada', 'err');
    if (!lines.length || paying) return;
    if (payData.reason && !isList && !(Number(payData.discount) > 0)) {
      return toast('Escribe el valor del descuento o elige «Sin descuento»', 'err');
    }
    if (!isList && Number(payData.discount) > sub) return toast('El descuento no puede ser mayor que la venta', 'err');
    if (payData.method === 'efectivo' && Number(payData.received) > 0 && Number(payData.received) < total) {
      return toast(`Faltan ${money(total - Number(payData.received))}`, 'err');
    }
    setPaying(true);
    try {
      const body = {
        items: lines.map(l => ({ product_id: l.p.id, qty: l.qty })),
        method: payData.method,
        discount: disc,
        discount_reason: disc > 0 ? payData.reason : '',
        // Nunca enviar null: el backend exige número (0 si no es efectivo)
        received: payData.method === 'efectivo'
          ? (Number(payData.received) > 0 ? Number(payData.received) : total)
          : total,
        expected_total: total,
        customer_name: (payData.customer_name || '').trim(),
        customer_phone: (payData.customer_phone || '').trim(),
      };
      const sale = await api('/sales', { method: 'POST', body });
      const phone = payData.customer_phone;
      toast(`Venta #${sale.number} registrada · stock descontado 💖`);
      if (sale.low_stock?.length) {
        const names = sale.low_stock.map(x => `${x.name} (quedan ${x.stock})`).join(', ');
        setTimeout(() => toast(`Avisar surtido al admin: ${names}`, 'err'), 600);
      }
      setCart(new Map());
      setShowPay(false);
      setPayData({ method: 'efectivo', received: '', discount: '', reason: '', customer_name: '', customer_phone: '' });
      // Refresh products stock
      const prods = await api('/products');
      setProducts(prods);
      if (sale) {
        const text = `Comprobante Nº ${String(sale.number).padStart(5, '0')} · ${money(sale.total)}`;
        toast(text, 'ok');
        // Envío por WhatsApp en 1 clic (propuesta)
        if (phone) {
          let p = String(phone).replace(/\D/g, '');
          if (p.length === 10) p = '57' + p;
          const itemsTxt = (sale.items || []).map(i =>
            `• ${i.name} x${i.qty} = ${money(i.line_total ?? i.qty * i.unit_price)}`
          ).join('\n');
          const msg = [
            `*Comprobante Nº ${String(sale.number).padStart(5, '0')}*`,
            itemsTxt,
            '',
            sale.discount ? `Descuento: -${money(sale.discount)}${sale.discount_reason ? ` (${sale.discount_reason})` : ''}` : null,
            sale.finance_fee ? `Recargo ${METHODS[sale.method]?.[1] || sale.method} ${sale.finance_rate}%: +${money(sale.finance_fee)}` : null,
            `*TOTAL: ${money(sale.total)}*`,
            `Pago: ${METHODS[sale.method]?.[1] || sale.method}`,
            '',
            '_Documento interno · Gracias por tu compra 💖_',
          ].filter(Boolean).join('\n');
          window.open(`https://wa.me/${p}?text=${encodeURIComponent(msg)}`, '_blank');
          try {
            await api(`/sales/${sale.id}/whatsapp-sent`, { method: 'POST', body: { phone } });
          } catch (_) {}
        }
      }
    } catch (e) {
      fail(e);
      // Precio, stock o impuesto cambiaron desde otro equipo: trae lo actual al carrito
      try {
        const [prods, sets] = await Promise.all([api('/products'), api('/settings')]);
        const byId = new Map(prods.map(p => [p.id, p]));
        setProducts(prods);
        setSettings(sets);
        setCart(prev => new Map([...prev].filter(([id]) => byId.has(id)).map(([id, l]) => [id, { ...l, p: byId.get(id) }])));
      } catch (_) {}
    } finally {
      setPaying(false);
    }
  };

  return (
    <>
      {!cash && (
        <div className="card mb" style={{ background: 'var(--danger-bg)', borderColor: '#ffc3ca' }}>
          <b>La caja está cerrada.</b>{' '}
          Ábrela para poder registrar las ventas de hoy. No olvides cerrarla al final del día.{' '}
          <Link to="/cash"><u>Abrir caja</u></Link>
        </div>
      )}
      <div className="pos">
        <div>
          <div className="scanbar">
            <div className="search" style={{ flex: 1 }}>
              <input
                className="input"
                ref={scanRef}
                placeholder="Escanea el código de barras o escribe el nombre…"
                autoComplete="off"
                value={q}
                onChange={e => setQ(e.target.value)}
                onKeyDown={onScanKey}
              />
            </div>
            <CameraButton onClick={() => setCamera(true)} />
            <button className="btn ghost" onClick={() => { setQ(''); focusScan(); }} title="Limpiar">✕</button>
          </div>
          {missing && (
            <div className="card flat mb spread" style={{ background: 'var(--warn-bg)', borderColor: 'var(--gold)', padding: '12px 16px' }}>
              <span>El código <b>{missing}</b> no está registrado. Búscalo por el nombre{isAdmin() ? ' o regístralo:' : '.'}</span>
              <div className="gap">
                {isAdmin() && <Link className="btn sm" to={`/products?codigo=${encodeURIComponent(missing)}`}>Registrar producto</Link>}
                <button className="btn sm ghost" onClick={() => { setMissing(''); focusScan(); }}>Cerrar</button>
              </div>
            </div>
          )}
          <div className="chips">
            <button className={`chip ${!cat ? 'on' : ''}`} onClick={() => setCat(0)}><Sparkles size={14} strokeWidth={2} style={{marginRight:4}} /> Todo</button>
            {categories.filter(c => !c.system || products.some(p => p.category_id === c.id)).map(c => (
              <button key={c.id} className={`chip ${cat === c.id ? 'on' : ''}`} onClick={() => setCat(c.id)}>
                {c.name}
              </button>
            ))}
          </div>
          <div className="catalog">
            {filtered.slice(0, limit).map(p => (
              <button
                key={p.id}
                className={`pcard ${p.low ? 'low' : ''} ${p.stock <= 0 ? 'out' : ''}`}
                onClick={() => add(p)}
                disabled={p.stock <= 0 && !canOversell}
              >
                <div className="thumb">{p.image ? <img src={p.image} alt="" /> : <ShoppingBag size={40} strokeWidth={1.5} style={{color:'var(--plum-soft)'}} />}</div>
                <div className="info">
                  <b>{p.name}</b>
                  {p.size && <span className="badge">{p.size}</span>}
                  <span className="price">{money(p.price)}</span>
                  <span className={`stock ${p.low ? 'red' : ''}`}>{p.stock} und</span>
                </div>
              </button>
            ))}
            {!filtered.length && <div className="empty"><div className="big">🔍</div><p>Sin productos que coincidan</p></div>}
          </div>
          {filtered.length > limit && (
            <div className="center mt">
              <button className="btn ghost" onClick={() => setLimit(n => n + PAGE)}>Ver más ({filtered.length - limit})</button>
            </div>
          )}
        </div>
        <div className="card cart" id="carrito">
          <div className="spread">
            <h3 style={{display:"flex",alignItems:"center",gap:8}}><ShoppingCart size={18} strokeWidth={2} /> Carrito</h3>
            <button className="btn sm danger" onClick={() => setCart(new Map())}>Vaciar</button>
          </div>
          <div className="cart-lines">
            {lines.length ? lines.map(l => (
              <div className="line" key={l.p.id}>
                <div>
                  <div className="nm">{l.p.name}</div>
                  {l.p.size && <span className="badge">{l.p.size}</span>}
                  <div className="small muted">{money(l.p.price)} c/u</div>
                </div>
                <div className="right"><b>{money(l.qty * l.p.price)}</b></div>
                <div className="qty">
                  <button onClick={() => {
                    setCart(prev => {
                      const next = new Map(prev);
                      const cur = next.get(l.p.id);
                      if (cur.qty <= 1) next.delete(l.p.id);
                      else next.set(l.p.id, { ...cur, qty: cur.qty - 1 });
                      return next;
                    });
                  }}>−</button>
                  <span>{l.qty}</span>
                  <button onClick={() => add(l.p)}>+</button>
                </div>
                <div className="right">
                  <button className="btn sm danger" onClick={() => {
                    setCart(prev => {
                      const next = new Map(prev);
                      next.delete(l.p.id);
                      return next;
                    });
                  }}>✕</button>
                </div>
              </div>
            )) : (
              <div className="empty"><div className="big"><ShoppingCart size={42} strokeWidth={1.5} style={{color:"var(--plum-soft)"}} /></div><p>Toca un producto o escanea un código para empezar</p></div>
            )}
          </div>
          <div className="totals">
            <div className="r muted"><span>Artículos</span><span>{lines.reduce((a, l) => a + l.qty, 0)}</span></div>
            <div className="r"><span>Subtotal</span><span>{money(sub)}</span></div>
            {rate > 0 && <div className="r muted"><span>Impuesto {rate}%</span><span>{money(tax)}</span></div>}
            <div className="r grand"><span>Total</span><span>{money(total)}</span></div>
          </div>
          <button className="btn primary big mt" style={{ width: '100%' }} disabled={!lines.length || !cash} onClick={() => setShowPay(true)}>
            Cobrar 💖
          </button>
        </div>
      </div>

      {lines.length > 0 && !showPay && !camera && (
        <div className="cartbar">
          <button className="btn ghost" onClick={() => document.getElementById('carrito')?.scrollIntoView({ behavior: 'smooth' })}>
            <ShoppingCart size={18} /> {lines.reduce((a, l) => a + l.qty, 0)}
          </button>
          <button className="btn primary" disabled={!cash} onClick={() => setShowPay(true)}>Cobrar {money(total)}</button>
        </div>
      )}

      {camera && <CameraScanner continuous onCode={onCamera} onClose={() => setCamera(false)} />}

      {showPay && (
        <Modal title="Cobrar venta" onClose={() => setShowPay(false)} wide>
          <div className="field">
            <label>Método de pago</label>
            <div className="chips">
              {Object.entries(METHODS).map(([k, [_, name]]) => (
                <button key={k} type="button" className={`chip ${payData.method === k ? 'on' : ''}`} onClick={() => setPayData(d => ({ ...d, method: k }))}>
                  {name}{surchargeRate(settings, k) > 0 && ` +${surchargeRate(settings, k)}%`}
                </button>
              ))}
            </div>
          </div>
          {payData.method === 'efectivo' && (
            <div className="field">
              <label>Recibido</label>
              <MoneyInput value={payData.received} onChange={v => setPayData(d => ({ ...d, received: v }))} placeholder={String(total)} />
              {Number(payData.received) > 0 && (
                <p className="muted small" style={{ margin: 0 }}>
                  {Number(payData.received) >= total
                    ? <>Cambio: <b>{money(Number(payData.received) - total)}</b></>
                    : <>Faltan <b>{money(total - Number(payData.received))}</b></>}
                </p>
              )}
            </div>
          )}
          <div className="field">
            <label>Descuento a toda la venta</label>
            <div className="chips">
              {[['', 'Sin descuento'], ...(listRate > 0 ? [[LIST_REASON, `${LIST_REASON} −${listRate}%`]] : []), ...REASONS.map(r => [r, r])].map(([k, n]) => (
                <button key={k} type="button" className={`chip ${payData.reason === k ? 'on' : ''}`} onClick={() => setPayData(d => ({ ...d, reason: k, discount: '' }))}>{n}</button>
              ))}
            </div>
          </div>
          {payData.reason && !isList && (
            <div className="field">
              <label>Valor que se descuenta del total</label>
              <MoneyInput autoFocus value={payData.discount} placeholder="15000" onChange={v => setPayData(d => ({ ...d, discount: v }))} />
            </div>
          )}
          <div className="field">
            <label>Cliente (opcional)</label>
            <input className="input" value={payData.customer_name} onChange={e => setPayData(d => ({ ...d, customer_name: e.target.value }))} placeholder="Nombre" />
          </div>
          <div className="field">
            <label>Celular (WhatsApp)</label>
            <input className="input" value={payData.customer_phone} onChange={e => setPayData(d => ({ ...d, customer_phone: e.target.value }))} placeholder="3001234567" />
          </div>
          <div className="paysum">
            <div><span>Subtotal</span><b>{money(sub)}</b></div>
            {disc > 0 && <div><span>Descuento{isList ? ` ${listRate}%` : ''} ({payData.reason})</span><b>−{money(disc)}</b></div>}
            {tax > 0 && <div><span>Impuesto {rate}%</span><b>+{money(tax)}</b></div>}
            {finance > 0 && <div><span>Recargo {METHODS[payData.method][1]} {feeRate}%</span><b>+{money(finance)}</b></div>}
            <div className="tot"><span>Total a cobrar</span><b>{money(total)}</b></div>
          </div>
          <div className="foot">
            <button className="btn" onClick={() => setShowPay(false)}>Cancelar</button>
            <button className="btn primary" disabled={paying} onClick={doPay}>{paying ? 'Guardando…' : `Confirmar · ${money(total)}`}</button>
          </div>
        </Modal>
      )}
    </>
  );
}

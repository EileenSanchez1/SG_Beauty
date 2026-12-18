export const money = n => {
  n = Math.round(Number(n || 0));
  return (n < 0 ? '-' : '') + '$' + Math.abs(n).toLocaleString('es-CO');
};

export const fdate = s =>
  s ? new Date(s).toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) : '';

export const ftime = s =>
  s ? new Date(s).toLocaleTimeString('es-CO', { hour: '2-digit', minute: '2-digit' }) : '';

export const fdt = s => (s ? `${fdate(s)} ${ftime(s)}` : '');

export const today = () => {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 10);
};

export const addDays = (iso, n) => {
  const d = new Date(iso + 'T12:00:00');
  d.setDate(d.getDate() + n);
  return d.toISOString().slice(0, 10);
};

/** Texto sin tildes ni mayúsculas, para buscar. */
export const plain = s => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

/** Busca todas las palabras en cualquier orden: «shampoo 500» encuentra «Shampoo Profesional 500 ml». */
export const matchProduct = (p, q) => {
  const words = plain(q).split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = plain([p.name, p.size, p.size?.replace(/\s+/g, ''), p.barcode, p.supplier, p.category].join(' '));
  return words.every(w => hay.includes(w));
};

/** Igual que el servidor: Excel y algunos lectores quitan o ponen ceros a la izquierda. */
const codeKey = c => {
  if (!/^\d+$/.test(c)) return c;
  const k = c.replace(/^0+/, '');
  return k.length >= 6 ? k : c;
};

export const findByCode = (products, raw) => {
  const code = String(raw || '').trim();
  if (!code) return undefined;
  const k = codeKey(code);
  return products.find(p => p.barcode === code)
    || products.find(p => p.barcode && codeKey(p.barcode) === k);
};

/** Enteros: quita puntos de miles y todo lo que no sea dígito. Sirve para 130.000 o 130000. */
export const num = v => parseInt(String(v).replace(/[^\d-]/g, ''), 10) || 0;

/** Precio en pesos: acepta 130000, 130.000, 130,000. Sin centavos. */
export const parsePrice = v => {
  const s = String(v ?? '').trim();
  if (!s) return 0;
  return parseInt(s.replace(/[^\d]/g, ''), 10) || 0;
};

export const METHODS = {
  efectivo: ['💵', 'Efectivo'],
  nequi: ['💜', 'Nequi'],
  daviplata: ['🔴', 'Daviplata'],
  tarjeta: ['💳', 'Tarjeta'],
  qr: ['📱', 'QR'],
  addi: ['➕', 'Addi'],
  sistecredito: ['🏦', 'Sistecrédito'],
};

/** Métodos con recargo 8% sobre el neto (después de descuentos). */
/** Porcentaje de recargo según el método de pago (se cambia en Configuración). */
export const surchargeRate = (settings, method) => {
  const key = { addi: 'finance_surcharge', sistecredito: 'finance_surcharge', tarjeta: 'card_surcharge' }[method];
  return key ? parseFloat(settings[key]) || 0 : 0;
};
export const LIST_REASON = 'Cliente lista'


export const KINDS = {
  cadena: ['cadena', 'Cadena diaria'],
  ahorro: ['ahorro', 'Ahorro del jefe'],
  aseo: ['aseo', 'Aseo / tinto'],
  gasto: ['gasto', 'Gasto'],
  propina: ['propina', 'Propina'],
  proveedor: ['proveedor', 'Pago a proveedor'],
  otro: ['otro', 'Otro'],
};

export const MOVE_KINDS = {
  entrada: 'Entrada',
  venta: 'Venta',
  ajuste: 'Ajuste',
  anulacion: 'Anulación',
  devolucion: 'Devolución',
};

export const NAV = [
  ['dashboard', 'dashboard', 'Inicio', true],
  ['pos', 'pos', 'Punto de venta', false],
  ['sep', 'Inventario'],
  ['products', 'products', 'Productos', true],
  ['categories', 'categories', 'Categorías', true],
  ['inventory', 'inventory', 'Inventario y pedidos', false],
  ['movements', 'movements', 'Movimientos stock', true],
  ['suppliers', 'suppliers', 'Proveedores', true],
  ['sep', 'Dinero'],
  ['cash', 'cash', 'Caja chica y gastos', false],
  ['close', 'close', 'Cierre de caja', false],
  ['sales', 'sales', 'Comprobantes', false],
  ['reports', 'reports', 'Reportes', true],
  ['sep', 'Sistema', true],
  ['audit', 'audit', 'Auditoría', true],
  ['users', 'users', 'Usuarios y roles', true],
  ['settings', 'settings', 'Configuración', true],
];

export const TITLES = {
  dashboard: 'Inicio',
  pos: 'Punto de venta',
  products: 'Productos',
  categories: 'Categorías',
  inventory: 'Inventario y pedidos',
  movements: 'Movimientos de inventario',
  suppliers: 'Proveedores',
  cash: 'Caja chica y gastos',
  close: 'Cierre de caja',
  sales: 'Comprobantes',
  reports: 'Reportes',
  audit: 'Auditoría',
  users: 'Usuarios y roles',
  settings: 'Configuración',
};

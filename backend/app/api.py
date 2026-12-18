import io, json, time, uuid
from datetime import date, datetime, timedelta
from xml.sax.saxutils import escape

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, File, Query, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, joinedload

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable

from .db import get_db
from .models import *
from .catalog import (MAX_MONEY, MAX_QTY, MODES, analyze, analyze_categories, barcode_variants, categories_template, uncategorized, NO_CATEGORY,
                      clean_barcode, find_by_code, full_name, next_category_code, next_sku, norm_size, product_label, read_rows, supplier_for, template_xlsx, text_key)
from .security import current_user, admin_only, hash_password, verify_password, make_token

router = APIRouter(prefix="/api")
METHODS = ["efectivo", "nequi", "daviplata", "tarjeta", "qr", "addi", "sistecredito"]
# Recargo por método de pago: método → ajuste de Configuración con el porcentaje
SURCHARGE_SETTING = {"addi": "finance_surcharge", "sistecredito": "finance_surcharge", "tarjeta": "card_surcharge"}
LIST_REASON = "Cliente lista"  # este motivo descuenta solo el porcentaje de Configuración
PERCENT_SETTINGS = {"tax_rate": "Impuesto", "list_discount": "Descuento de lista", "card_surcharge": "Recargo de tarjeta",
                    "finance_surcharge": "Recargo de Addi y Sistecrédito"}
MOVE_KINDS = ["cadena", "ahorro", "aseo", "gasto", "propina", "proveedor", "otro"]

DEFAULT_SETTINGS = {
    "business_name": "Distribuidora de Belleza",
    "boss_phone": "",
    "business_whatsapp": "",  # WhatsApp Business del local (Opción A)
    "tax_rate": "0",
    "list_discount": "5",
    "card_surcharge": "6",
    "finance_surcharge": "10",
    "receipt_footer": "¡Gracias por tu compra! 💖",
    "allow_negative_stock": "0",  # 0 = no vender sin stock (admin puede forzar)
}


# ───────────── helpers ─────────────
def iso(d):
    return d.isoformat(timespec="seconds") if d else None


def pct(amount: int, rate: float) -> int:
    """Porcentaje en pesos; la mitad redondea hacia arriba, igual que en la pantalla de cobro."""
    return int(amount * rate / 100 + 0.5)


def get_settings(db):
    s = dict(DEFAULT_SETTINGS)
    for r in db.scalars(select(Setting)):
        s[r.key] = r.value
    return s


def log_audit(db: Session, user: User | None, action: str, entity: str = "", entity_id: int | None = None, detail: str = ""):
    db.add(AuditLog(
        user_id=user.id if user else None,
        username=user.username if user else "",
        action=action, entity=entity, entity_id=entity_id, detail=detail[:2000],
    ))


def log_stock(db: Session, product: Product, qty: int, kind: str, user: User | None,
              ref_type: str = "", ref_id: int | None = None, note: str = ""):
    """qty positivo = entra a bodega; negativo = sale."""
    product.stock = int(product.stock) + int(qty)
    db.add(InventoryMovement(
        product_id=product.id, qty=qty, kind=kind, ref_type=ref_type, ref_id=ref_id,
        note=note, stock_after=product.stock, user_id=user.id if user else None,
    ))



def product_out(p: Product, admin: bool):
    sup_name = p.supplier or ""
    if getattr(p, "supplier_id", None) and getattr(p, "supplier_rel", None):
        sup_name = p.supplier_rel.name
    d = dict(
        id=p.id, sku=p.sku, barcode=p.barcode, name=p.name, size=p.size, label=product_label(p), category_id=p.category_id,
        category=p.category.name if p.category else "", category_code=p.category.code if p.category else None,
        origin=p.origin, supplier=sup_name,
        supplier_id=getattr(p, "supplier_id", None),
        price=p.price, stock=p.stock, min_stock=p.min_stock, image=p.image, active=p.active,
        low=p.stock <= p.min_stock,
    )
    if admin:
        d["cost"] = p.cost
    return d


def sale_surcharge(s: Sale) -> int:
    if s.surcharge is not None:
        return s.surcharge
    # ventas anteriores a este cambio: solo Addi y Sistecrédito tenían recargo, del 8 %
    return pct((s.subtotal or 0) - (s.discount or 0), 8) if s.method in ("addi", "sistecredito") else 0


def sale_out(s: Sale, admin: bool):
    items = []
    for i in s.items:
        it = dict(sku=i.sku, name=i.name, qty=i.qty, unit_price=i.unit_price, line_total=i.qty * i.unit_price)
        if admin:
            it["unit_cost"] = i.unit_cost
        items.append(it)
    net = (s.subtotal or 0) - (s.discount or 0)
    finance_fee = sale_surcharge(s)
    return dict(
        id=s.id, number=s.number, method=s.method, subtotal=s.subtotal, discount=s.discount,
        discount_reason=s.discount_reason, tax=s.tax, finance_fee=finance_fee,
        finance_rate=round(finance_fee * 100 / net) if net else 0, total=s.total, received=s.received,
        change=max(0, s.received - s.total) if s.method == "efectivo" and s.received else 0,
        customer_name=s.customer_name, customer_phone=s.customer_phone, status=s.status,
        whatsapp_sent_at=iso(getattr(s, "whatsapp_sent_at", None)),
        whatsapp_phone=getattr(s, "whatsapp_phone", "") or "",
        created_at=iso(s.created_at), seller=s.user.full_name if s.user else "", items=items,
    )


def session_summary(db: Session, cs: CashSession):
    sales = db.scalars(select(Sale).where(Sale.session_id == cs.id, Sale.status == "ok")).all()
    by_method = {m: 0 for m in METHODS}
    for s in sales:
        by_method[s.method] = by_method.get(s.method, 0) + s.total
    moves = db.scalars(select(CashMovement).where(CashMovement.session_id == cs.id)
                       .order_by(CashMovement.created_at.desc())).all()
    gastos = sum(m.amount for m in moves)
    ventas = sum(by_method.values())
    efectivo_esperado = cs.base + by_method["efectivo"] - gastos
    return dict(
        id=cs.id, status=cs.status, base=cs.base, opened_at=iso(cs.opened_at), closed_at=iso(cs.closed_at),
        n_sales=len(sales), ventas_total=ventas, by_method=by_method,
        descuentos=sum(s.discount for s in sales), gastos=gastos,
        total_formula=cs.base + ventas - gastos,           # Ventas + Base − Gastos (según propuesta)
        efectivo_esperado=efectivo_esperado,               # solo billetes/monedas que debe haber en la caja
        digital=ventas - by_method["efectivo"],            # Nequi + Daviplata + Tarjeta
        counted_cash=cs.counted_cash,
        diferencia=(cs.counted_cash - (cs.expected_cash if cs.expected_cash is not None else efectivo_esperado))
        if cs.counted_cash is not None else None,
        notes=cs.notes,
        movements=[dict(id=m.id, kind=m.kind, amount=m.amount, concept=m.concept, created_at=iso(m.created_at)) for m in moves],
    )


def open_session(db) -> CashSession | None:
    return db.scalar(select(CashSession).where(CashSession.status == "abierta").order_by(CashSession.id.desc()))


def parse_day(s: str | None, default: date) -> date:
    try:
        return date.fromisoformat(s) if s else default
    except ValueError:
        raise HTTPException(400, "Fecha inválida (AAAA-MM-DD)")


# ───────────── auth ─────────────
class LoginIn(BaseModel):
    username: str
    password: str


def user_out(u: User):
    return dict(id=u.id, username=u.username, full_name=u.full_name, role=u.role, active=u.active)


LOGIN_FAILS: dict[str, list[float]] = {}  # freno simple a intentos repetidos de contraseña


@router.post("/auth/login")
def login(data: LoginIn, request: Request, db: Session = Depends(get_db)):
    who = f"{request.client.host if request.client else ''}|{data.username.strip().lower()[:50]}"
    fails = [t for t in LOGIN_FAILS.get(who, []) if time.time() - t < 300]
    if len(fails) >= 8:
        raise HTTPException(429, "Demasiados intentos. Espera 5 minutos y vuelve a probar")
    u = db.scalar(select(User).where(func.lower(User.username) == data.username.strip().lower()))
    if not u or not u.active or not verify_password(data.password, u.password_hash):
        if len(LOGIN_FAILS) > 5000:
            LOGIN_FAILS.clear()
        LOGIN_FAILS[who] = fails + [time.time()]
        raise HTTPException(401, "Usuario o contraseña incorrectos")
    LOGIN_FAILS.pop(who, None)
    return dict(token=make_token(u), user=user_out(u))


@router.get("/auth/me")
def me(u: User = Depends(current_user)):
    return user_out(u)


# ───────────── usuarios ─────────────
class UserIn(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    full_name: str = Field(min_length=1, max_length=120)
    role: str = "vendedor"
    password: str = ""
    active: bool = True


@router.get("/users")
def users(db: Session = Depends(get_db), _: User = Depends(admin_only)):
    return [user_out(u) for u in db.scalars(select(User).order_by(User.id))]


@router.post("/users")
def user_create(d: UserIn, db: Session = Depends(get_db), _: User = Depends(admin_only)):
    if d.role not in ("admin", "vendedor"):
        raise HTTPException(400, "Rol inválido")
    if len(d.password) < 6:
        raise HTTPException(400, "La contraseña debe tener mínimo 6 caracteres")
    if db.scalar(select(User).where(func.lower(User.username) == d.username.strip().lower())):
        raise HTTPException(400, "Ese usuario ya existe")
    u = User(username=d.username.strip(), full_name=d.full_name.strip(), role=d.role,
             password_hash=hash_password(d.password), active=d.active)
    db.add(u); db.commit()
    return user_out(u)


@router.put("/users/{uid}")
def user_update(uid: int, d: UserIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "No existe")
    if uid == me.id and (d.role != "admin" or not d.active):
        raise HTTPException(400, "No puedes quitarte tu propio acceso de administrador")
    if d.role not in ("admin", "vendedor"):
        raise HTTPException(400, "Rol inválido")
    u.full_name, u.role, u.active = d.full_name.strip(), d.role, d.active
    if d.password:
        if len(d.password) < 6:
            raise HTTPException(400, "La contraseña debe tener mínimo 6 caracteres")
        u.password_hash = hash_password(d.password)
    db.commit()
    return user_out(u)


@router.delete("/users/{uid}")
def user_delete(uid: int, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    """Borra un usuario creado por error. Si ya trabajó en el sistema solo se le quita el acceso."""
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "No existe")
    if uid == me.id:
        raise HTTPException(400, "No puedes eliminar tu propio usuario")
    used = any(db.scalar(select(col).where(col == uid).limit(1)) for col in (
        Sale.user_id, CashSession.opened_by, CashMovement.user_id, StockEntry.user_id, InventoryMovement.user_id, AuditLog.user_id))
    log_audit(db, me, "user_deactivate" if used else "user_delete", "user", uid, u.username)
    if used:
        u.active = False
    else:
        db.delete(u)
    db.commit()
    return dict(deleted=not used)


# ───────────── configuración ─────────────
@router.get("/settings")
def settings_get(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return get_settings(db)


@router.put("/settings")
def settings_put(d: dict, db: Session = Depends(get_db), _: User = Depends(admin_only)):
    for k, v in d.items():
        if k not in DEFAULT_SETTINGS:
            continue
        if k in PERCENT_SETTINGS:
            try:
                n = float(str(v).replace(",", ".") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= 100:
                raise HTTPException(400, f"{PERCENT_SETTINGS[k]}: escribe un porcentaje entre 0 y 100")
            v = f"{n:g}"
        row = db.get(Setting, k)
        if row:
            row.value = str(v)
        else:
            db.add(Setting(key=k, value=str(v)))
    db.commit()
    return get_settings(db)


# ───────────── categorías ─────────────
class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


def cat_out(c: Category, products: int = 0):
    return dict(id=c.id, name=c.name, system=c.code == NO_CATEGORY, products=products)


def category_name(db: Session, name: str, cid: int | None = None) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(400, "Escribe el nombre de la categoría")
    if any(c.id != cid and text_key(c.name) == text_key(name) for c in db.scalars(select(Category))):
        raise HTTPException(400, f"Ya existe la categoría «{name}»")
    return name


@router.get("/categories")
def categories(db: Session = Depends(get_db), _: User = Depends(current_user)):
    uncategorized(db)
    db.commit()
    n = dict(db.execute(select(Product.category_id, func.count()).group_by(Product.category_id)).all())
    rows = sorted(db.scalars(select(Category)), key=lambda c: (c.code == NO_CATEGORY, text_key(c.name)))
    return [cat_out(c, n.get(c.id, 0)) for c in rows]


@router.post("/categories")
def category_create(d: CategoryIn, db: Session = Depends(get_db), _: User = Depends(admin_only)):
    c = Category(code=next_category_code(set(db.scalars(select(Category.code)))), name=category_name(db, d.name))
    db.add(c); db.commit()
    return cat_out(c)


@router.get("/categories/import/template.xlsx")
def categories_import_template(_: User = Depends(admin_only)):
    return _xlsx_response(categories_template(), "plantilla_categorias.xlsx")


@router.post("/categories/import")
def categories_import(file: UploadFile = File(...), dry_run: bool = Form(False),
                      db: Session = Depends(get_db), me: User = Depends(admin_only)):
    """Carga masiva de categorías. Las que ya existen no se duplican ni se cambian."""
    data = file.file.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise HTTPException(400, "El Excel no puede pesar más de 2 MB")
    try:
        items = analyze_categories(db, data)
        new = [i for i in items if i["action"] == "crear"]
        if not dry_run:
            used = set(db.scalars(select(Category.code)))
            db.add_all([Category(code=next_category_code(used), name=i["name"]) for i in new])
            log_audit(db, me, "categories_import", "category", None, f"{len(new)} categorías cargadas")
            db.commit()
    except ValueError as e:
        raise HTTPException(400, str(e))
    n = {a: sum(i["action"] == a for i in items) for a in ("crear", "omitir", "error")}
    return dict(dry_run=dry_run, counts=n, rows=items)


@router.put("/categories/{cid}")
def category_update(cid: int, d: CategoryIn, db: Session = Depends(get_db), _: User = Depends(admin_only)):
    c = db.get(Category, cid)
    if not c:
        raise HTTPException(404, "No existe")
    if c.code == NO_CATEGORY:
        raise HTTPException(400, "«Sin categoría» no se puede cambiar")
    c.name = category_name(db, d.name, cid)
    db.commit()
    return cat_out(c)


@router.delete("/categories/{cid}")
def category_delete(cid: int, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    """Borra la categoría. Sus productos no se pierden: quedan «Sin categoría»."""
    c = db.get(Category, cid)
    if not c:
        raise HTTPException(404, "No existe")
    if c.code == NO_CATEGORY:
        raise HTTPException(400, "«Sin categoría» no se puede eliminar")
    target = uncategorized(db)
    moved = db.execute(update(Product).where(Product.category_id == cid).values(category_id=target.id)).rowcount
    name = c.name
    db.delete(c)
    log_audit(db, me, "category_delete", "category", cid, f"{name} ({moved} productos quedaron sin categoría)")
    db.commit()
    return dict(moved=moved)


# ───────────── productos ─────────────
class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    size: str = Field("", max_length=40)
    category_id: int | None = None  # vacío = «Sin categoría»
    barcode: str | None = None
    origin: str = "propio"
    supplier: str = Field("", max_length=120)
    supplier_id: int | None = None
    cost: int = Field(0, ge=0, le=MAX_MONEY)
    price: int = Field(0, ge=0, le=MAX_MONEY)
    stock: int = Field(0, ge=0, le=MAX_QTY)
    min_stock: int = Field(0, ge=0, le=MAX_QTY)
    image: str | None = None
    active: bool = True


@router.get("/products")
def products(q: str = "", category_id: int | None = None, low: bool = False, all: bool = False,
             db: Session = Depends(get_db), u: User = Depends(current_user)):
    stmt = select(Product).options(joinedload(Product.category), joinedload(Product.supplier_rel)).order_by(Product.name, Product.id)
    if not (all and u.role == "admin"):
        stmt = stmt.where(Product.active == True)  # noqa
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(func.lower(Product.name).like(like)
                          | func.lower(Product.size).like(like) | Product.barcode.in_(barcode_variants(q)))
    rows = db.scalars(stmt).unique().all()
    if low:
        rows = [p for p in rows if p.stock <= p.min_stock]
    return [product_out(p, u.role == "admin") for p in rows]


def check_product(db: Session, name: str, size: str, raw_barcode: str | None, pid: int | None = None) -> str | None:
    """Valida el código (opcional) y evita duplicar el mismo producto con el mismo gramaje."""
    if not name:
        raise HTTPException(400, "Escribe el nombre del producto")
    try:
        barcode = clean_barcode(raw_barcode)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if barcode:
        other = find_by_code(db, barcode, only_active=False)
        if other and other.id != pid:
            raise HTTPException(400, f"Ese código ya lo tiene «{product_label(other)}»"
                                     + ("" if other.active else " (inactivo)"))
    key = text_key(full_name(name, size))
    for p in db.scalars(select(Product).where(Product.active == True)):  # noqa
        if p.id == pid or text_key(product_label(p)) != key:
            continue
        if not (barcode and p.barcode):  # con códigos distintos sí pueden llamarse igual
            raise HTTPException(400, f"Ya existe «{product_label(p)}». Si es otro tamaño, cambia el gramaje")
    return barcode


@router.post("/products")
def product_create(d: ProductIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    cat = db.get(Category, d.category_id) if d.category_id else uncategorized(db)
    if not cat:
        raise HTTPException(400, "Categoría inválida")
    name, size = d.name.strip(), norm_size(d.size)
    barcode = check_product(db, name, size, d.barcode)
    sup = db.get(Supplier, d.supplier_id) if d.supplier_id else None
    if d.supplier_id and not sup:
        raise HTTPException(400, "Proveedor inválido")
    sup_name = sup.name[:120] if sup else d.supplier.strip()
    p = Product(sku=next_sku(db, cat), barcode=barcode, name=name, size=size, category_id=cat.id,
                origin="fabrica" if barcode else "propio", supplier=sup_name,
                supplier_id=d.supplier_id, cost=d.cost, price=d.price, stock=0, min_stock=d.min_stock,
                image=d.image, active=d.active)
    db.add(p); db.flush()
    if d.stock > 0:
        entry = StockEntry(product_id=p.id, qty=d.stock, unit_cost=d.cost, supplier=sup_name,
                           supplier_id=d.supplier_id, note="Stock inicial", user_id=me.id)
        db.add(entry); db.flush()
        log_stock(db, p, d.stock, "entrada", me, ref_type="entry", ref_id=entry.id, note="Stock inicial")
    log_audit(db, me, "product_create", "product", p.id, product_label(p))
    db.commit()
    return product_out(db.get(Product, p.id), True)


@router.put("/products/{pid}")
def product_update(pid: int, d: ProductIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    p = db.get(Product, pid)
    if not p:
        raise HTTPException(404, "No existe")
    cat = db.get(Category, d.category_id) if d.category_id else uncategorized(db)
    if not cat:
        raise HTTPException(400, "Categoría inválida")
    name, size = d.name.strip(), norm_size(d.size)
    barcode = check_product(db, name, size, d.barcode, pid)
    p.name, p.size = name, size
    p.barcode = barcode
    if d.supplier_id:
        srow = db.get(Supplier, d.supplier_id)
        if not srow:
            raise HTTPException(400, "Proveedor inválido")
        p.supplier_id = srow.id
        p.supplier = srow.name[:120]
    else:
        p.supplier_id = None
        p.supplier = (d.supplier or "").strip()
    p.origin = "fabrica" if barcode else "propio"
    p.cost, p.price, p.min_stock, p.active = d.cost, d.price, d.min_stock, d.active
    p.category_id = cat.id
    if d.image is not None:
        p.image = d.image or None
    log_audit(db, me, "product_update", "product", p.id, product_label(p))
    db.commit()
    p = db.scalars(select(Product).options(joinedload(Product.category), joinedload(Product.supplier_rel)).where(Product.id == pid)).unique().first()
    return product_out(p, True)


class BulkIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    category_id: int | None = None
    supplier_id: int | None = None


@router.post("/products/bulk/category")
def products_set_category(d: BulkIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    """Pone la categoría a uno o varios productos a la vez."""
    cat = db.get(Category, d.category_id) if d.category_id else uncategorized(db)
    if not cat:
        raise HTTPException(400, "Categoría inválida")
    n = db.execute(update(Product).where(Product.id.in_(d.ids)).values(category_id=cat.id)).rowcount
    log_audit(db, me, "products_category", "category", cat.id, f"{n} producto(s) en {cat.name}")
    db.commit()
    return dict(updated=n, category=cat.name)


@router.post("/products/bulk/supplier")
def products_set_supplier(d: BulkIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    """Pone (o quita) el proveedor a uno o varios productos a la vez."""
    sup = db.get(Supplier, d.supplier_id) if d.supplier_id else None
    if d.supplier_id and not sup:
        raise HTTPException(400, "Proveedor inválido")
    n = db.execute(update(Product).where(Product.id.in_(d.ids)).values(
        supplier_id=sup.id if sup else None, supplier=sup.name[:120] if sup else "")).rowcount
    log_audit(db, me, "products_supplier", "supplier", sup.id if sup else None, f"{n} producto(s): {sup.name if sup else 'sin proveedor'}")
    db.commit()
    return dict(updated=n, supplier=sup.name if sup else "Sin proveedor")


@router.post("/products/bulk/delete")
def products_delete(d: BulkIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    """Borra productos. Los que ya tienen ventas solo se desactivan, para no dañar comprobantes ni reportes."""
    rows = db.scalars(select(Product).where(Product.id.in_(d.ids)).with_for_update()).all()
    sold = set(db.scalars(select(SaleItem.product_id).where(SaleItem.product_id.in_(d.ids))))
    gone = [p for p in rows if p.id not in sold]
    kept = [p for p in rows if p.id in sold]
    for p in kept:
        p.active = False
    ids = [p.id for p in gone]
    for M in (InventoryMovement, StockEntry, ProductImage):
        db.execute(delete(M).where(M.product_id.in_(ids)))
    names = ", ".join(product_label(p) for p in gone)
    db.execute(delete(Product).where(Product.id.in_(ids)))
    if gone:
        log_audit(db, me, "products_delete", "product", None, f"{len(gone)} eliminado(s): {names}")
    if kept:
        log_audit(db, me, "product_deactivate", "product", None, ", ".join(product_label(p) for p in kept))
    db.commit()
    return dict(deleted=len(gone), deactivated=len(kept))


class ActiveIn(BaseModel):
    active: bool


@router.post("/products/{pid}/set-active")
def product_set_active(pid: int, d: ActiveIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    p = db.get(Product, pid)
    if not p:
        raise HTTPException(404, "No existe")
    if d.active and not p.active:
        check_product(db, p.name, p.size, p.barcode, pid)
    p.active = d.active
    log_audit(db, me, "product_activate" if d.active else "product_deactivate", "product", p.id, product_label(p))
    db.commit()
    return product_out(p, True)


class BarcodeIn(BaseModel):
    barcode: str


@router.post("/products/{pid}/barcode")
def product_set_barcode(pid: int, d: BarcodeIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    """Pone solo el código de barras a un producto ya registrado; no toca nada más."""
    p = db.get(Product, pid)
    if not p:
        raise HTTPException(404, "No existe")
    code = check_product(db, p.name, p.size, d.barcode, pid)
    if not code:
        raise HTTPException(400, "Escribe o lee el código")
    p.barcode, p.origin = code, "fabrica"
    log_audit(db, me, "product_barcode", "product", p.id, f"{product_label(p)}: {code}")
    db.commit()
    return product_out(p, True)


@router.get("/products/code/{code:path}")
def product_by_code(code: str, db: Session = Depends(get_db), u: User = Depends(current_user)):
    """Lo que usa el lector: código de barras de fábrica ."""
    p = find_by_code(db, code)
    if not p:
        raise HTTPException(404, "Código no encontrado")
    return product_out(p, u.role == "admin")


@router.post("/products/{pid}/image")
def product_image(pid: int, file: UploadFile = File(...), db: Session = Depends(get_db), _: User = Depends(admin_only)):
    from PIL import Image, ImageOps
    p = db.get(Product, pid)
    if not p:
        raise HTTPException(404, "No existe")
    data = file.file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(400, "La foto no puede pesar más de 10 MB")
    try:
        img = Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP"))
        img.draft("RGB", (1200, 1200))  # fotos de celular: no cargar todos los megapíxeles en memoria
        img = ImageOps.exif_transpose(img).convert("RGBA")
        img.thumbnail((600, 600))
        flat = Image.new("RGB", img.size, "white")
        flat.paste(img, mask=img.getchannel("A"))
        buf = io.BytesIO()
        flat.save(buf, "JPEG", quality=82)
    except Exception:
        raise HTTPException(400, "Solo se permiten imágenes JPG, PNG o WEBP")
    for old in db.scalars(select(ProductImage).where(ProductImage.product_id == pid)):
        db.delete(old)
    row = ProductImage(id=uuid.uuid4().hex, product_id=pid, data=buf.getvalue())
    db.add(row)
    p.image = f"/api/images/{row.id}"
    db.commit()
    return dict(image=p.image)


@router.get("/images/{key}")
def image_get(key: str, db: Session = Depends(get_db)):
    row = db.get(ProductImage, key)
    if not row:
        raise HTTPException(404, "No existe")
    return Response(row.data, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=31536000, immutable"})


# ───────────── carga masiva ─────────────
@router.get("/products/import/template.xlsx")
def import_template(db: Session = Depends(get_db), _: User = Depends(admin_only)):
    cats = db.scalars(select(Category).order_by(Category.code)).all()
    return _xlsx_response(template_xlsx(cats), "plantilla_productos.xlsx")


@router.post("/products/import")
def products_import(
    file: UploadFile = File(...),
    category_id: int | None = Form(None),
    min_stock: int = Form(5, ge=0, le=MAX_QTY),
    mode: str = Form("omitir"),
    create_categories: bool = Form(False),
    supplier_id: int | None = Form(None),
    dry_run: bool = Form(False),
    db: Session = Depends(get_db),
    me: User = Depends(admin_only),
):
    """Carga masiva. Con dry_run=true solo revisa y muestra qué pasaría; no guarda nada.
    Las filas con error se saltan y se informan; las demás se guardan todas juntas."""
    uncategorized(db)
    if mode not in MODES:
        raise HTTPException(400, "Opción inválida para productos que ya existen")
    cat = db.get(Category, category_id) if category_id else None
    if category_id and not cat:
        raise HTTPException(400, "Categoría inválida")
    sup = db.get(Supplier, supplier_id) if supplier_id else None
    if supplier_id and not sup:
        raise HTTPException(400, "Proveedor inválido")
    data = file.file.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(400, "El Excel no puede pesar más de 8 MB")
    try:
        items = analyze(db, read_rows(data), cat, min_stock, mode, create_categories)
    except ValueError as e:
        raise HTTPException(400, str(e))

    for i in items:  # filas sin proveedor: usa el elegido al importar, sin pisar el que ya tenga el producto
        if sup and not i["supplier"] and not (i["product"] and i["product"].supplier):
            i["supplier"] = sup.name
    new_categories = sorted({i["category"].name for i in items if _needs_category(i) and i["category"].id is None})
    if not dry_run:
        try:
            _apply_import(db, items, me, file.filename or "Excel")
        except ValueError as e:
            raise HTTPException(400, str(e))

    n = {a: sum(i["action"] == a for i in items) for a in ("crear", "sumar", "actualizar", "omitir", "error")}
    valid = [i for i in items if i["action"] != "error"]
    done = n["crear"] + n["sumar"] + n["actualizar"]
    parts = [f"{n['crear']} nuevos"]
    if n["sumar"] + n["actualizar"]:
        parts.append(f"{n['sumar'] + n['actualizar']} actualizados")
    if n["omitir"]:
        parts.append(f"{n['omitir']} ya existían (omitidos)")
    if n["error"]:
        parts.append(f"{n['error']} con error")
    low = [dict(sku=i["product"].sku, name=product_label(i["product"]), stock=i["product"].stock)
           for i in items if not dry_run and i["action"] in ("crear", "sumar") and i["product"].stock <= i["product"].min_stock]
    return dict(
        dry_run=dry_run, ok=done, counts=n, message=" · ".join(parts),
        with_code=sum(bool(i["barcode"]) for i in valid), without_code=sum(not i["barcode"] for i in valid),
        uncategorized=sum(i["action"] == "crear" and i["category"].code == NO_CATEGORY for i in items),
        no_supplier=sum(i["action"] == "crear" and not i["supplier"] for i in items),
        low_count=len(low), low=low[:50], new_categories=new_categories,
        rows=[dict(row=i["row"], barcode=i["barcode"], name=i["name"], size=i["size"],
                   category=i["category"].name if i["category"] else "", supplier=i["supplier"], price=i["price"], stock=i["stock"],
                   action=i["action"], messages=i["messages"]) for i in items],
    )


def _needs_category(i: dict) -> bool:
    return i["action"] == "crear" or (i["action"] == "actualizar" and i["_cat_given"])


def _apply_import(db: Session, items: list[dict], me: User, filename: str):
    taken = set(db.scalars(select(Product.sku)))
    suppliers: dict[str, Supplier] = {}
    entries = []
    codes = set(db.scalars(select(Category.code)))
    for i in items:
        c = i["category"]
        if _needs_category(i) and c.code is None:
            c.code = next_category_code(codes)
            db.add(c)
    db.flush()
    for i in items:
        if i["action"] in ("error", "omitir"):
            continue
        sup = supplier_for(db, i["supplier"], suppliers)
        p = i["product"]
        if i["action"] == "crear":
            p = i["product"] = Product(
                sku=next_sku(db, i["category"], taken), barcode=i["barcode"], name=i["name"], size=i["size"],
                category_id=i["category"].id, origin="fabrica" if i["barcode"] else "propio",
                cost=i["cost"] or 0, price=i["price"], stock=0, min_stock=i["min_stock"], active=True)
            db.add(p)
        else:
            if i["barcode"] and not p.barcode:
                p.barcode, p.origin = i["barcode"], "fabrica"
            if i["action"] == "actualizar":
                p.name = i["name"]
                if i["_cat_given"]:
                    p.category_id = i["category"].id
            if i["size"] and (i["action"] == "actualizar" or not p.size):
                p.size = i["size"]
            if i["cost"] is not None:
                p.cost = i["cost"]
            if i["price"]:
                p.price = i["price"]
            p.active = True
        if sup:
            p.supplier_id, p.supplier = sup.id, sup.name[:120]
        if i["stock"] > 0 and i["action"] != "actualizar":
            entries.append((p, i))
    db.flush()
    rows = [(p, i, StockEntry(product_id=p.id, qty=i["stock"], unit_cost=p.cost, supplier=p.supplier or "",
                              supplier_id=p.supplier_id, note="Carga masiva Excel", user_id=me.id)) for p, i in entries]
    db.add_all([e for _, _, e in rows])
    db.flush()
    for p, i, e in rows:
        log_stock(db, p, i["stock"], "entrada", me, ref_type="entry", ref_id=e.id, note="Carga masiva Excel")
    done = [i for i in items if i["action"] not in ("error", "omitir")]
    log_audit(db, me, "products_import", "product", None, f"{filename}: {len(done)} productos cargados")
    db.commit()


# ───────────── inventario ─────────────
class EntryIn(BaseModel):
    product_id: int
    qty: int = Field(gt=0, le=MAX_QTY)
    unit_cost: int | None = Field(None, ge=0, le=MAX_MONEY)
    supplier: str = Field("", max_length=120)
    note: str = Field("", max_length=200)


class AdjustIn(BaseModel):
    product_id: int
    new_stock: int = Field(ge=0, le=MAX_QTY)
    note: str = Field("Ajuste de inventario", max_length=200)


@router.post("/inventory/entry")
def inv_entry(d: EntryIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    p = db.get(Product, d.product_id)
    if not p:
        raise HTTPException(404, "Producto no existe")
    if d.unit_cost is not None:
        p.cost = d.unit_cost
    if d.supplier:
        p.supplier = d.supplier
    entry = StockEntry(product_id=p.id, qty=d.qty, unit_cost=p.cost, supplier=p.supplier or d.supplier,
                       note=d.note, user_id=me.id)
    db.add(entry)
    db.flush()
    log_stock(db, p, d.qty, "entrada", me, ref_type="entry", ref_id=entry.id, note=d.note or "Entrada de mercancía")
    log_audit(db, me, "inventory_entry", "product", p.id, f"+{d.qty} {product_label(p)}")
    db.commit()
    return product_out(p, True)


@router.post("/inventory/adjust")
def inv_adjust(d: AdjustIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    p = db.get(Product, d.product_id)
    if not p:
        raise HTTPException(404, "Producto no existe")
    diff = d.new_stock - p.stock
    log_stock(db, p, diff, "ajuste", me, ref_type="adjust", note=d.note or "Ajuste de inventario")
    log_audit(db, me, "inventory_adjust", "product", p.id, f"{product_label(p)}: diff {diff} -> stock {p.stock}. {d.note}")
    db.commit()
    return product_out(p, True)


@router.get("/inventory/entries")
def inv_entries(limit: int = 100, db: Session = Depends(get_db), _: User = Depends(admin_only)):
    rows = db.scalars(select(StockEntry).options(joinedload(StockEntry.product)).order_by(StockEntry.id.desc()).limit(limit)).all()
    return [dict(id=e.id, product=product_label(e.product), sku=e.product.sku, qty=e.qty, unit_cost=e.unit_cost,
                 supplier=e.supplier, note=e.note, created_at=iso(e.created_at)) for e in rows]


@router.get("/inventory/reorder")
def inv_reorder(db: Session = Depends(get_db), _: User = Depends(admin_only)):
    """Lista automática de pedido: todo lo que está en o bajo el stock mínimo, agrupado por proveedor."""
    rows = db.scalars(select(Product).options(joinedload(Product.category))
                      .where(Product.active == True).order_by(Product.supplier, Product.name)).unique().all()  # noqa
    groups: dict[str, list] = {}
    for p in rows:
        if p.stock <= p.min_stock:
            suggested = max(p.min_stock * 2 - p.stock, 1)
            groups.setdefault(p.supplier or "Sin proveedor", []).append(dict(
                id=p.id, sku=p.sku, name=product_label(p), stock=p.stock, min_stock=p.min_stock,
                suggested=suggested, cost=p.cost, est_total=suggested * p.cost))
    return [dict(supplier=k, items=v, est_total=sum(i["est_total"] for i in v)) for k, v in groups.items()]


# ───────────── caja ─────────────
class OpenIn(BaseModel):
    base: int = Field(ge=0)


class MoveIn(BaseModel):
    kind: str
    amount: int = Field(gt=0)
    concept: str = Field("", max_length=200)


class CloseIn(BaseModel):
    counted_cash: int = Field(ge=0)
    notes: str = Field("", max_length=300)


@router.get("/cash/current")
def cash_current(db: Session = Depends(get_db), _: User = Depends(current_user)):
    cs = open_session(db)
    return session_summary(db, cs) if cs else None


@router.post("/cash/open")
def cash_open(d: OpenIn, db: Session = Depends(get_db), me: User = Depends(current_user)):
    if open_session(db):
        raise HTTPException(400, "Ya hay una caja abierta")
    cs = CashSession(base=d.base, opened_by=me.id)
    db.add(cs); db.commit()
    return session_summary(db, cs)


@router.post("/cash/movements")
def cash_move(d: MoveIn, db: Session = Depends(get_db), me: User = Depends(current_user)):
    cs = open_session(db)
    if not cs:
        raise HTTPException(400, "Primero abre la caja")
    if d.kind not in MOVE_KINDS:
        raise HTTPException(400, "Tipo de salida inválido")
    db.add(CashMovement(session_id=cs.id, kind=d.kind, amount=d.amount, concept=d.concept.strip(), user_id=me.id))
    db.commit()
    return session_summary(db, cs)


@router.delete("/cash/movements/{mid}")
def cash_move_delete(mid: int, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    m = db.get(CashMovement, mid)
    if not m:
        raise HTTPException(404, "No existe")
    cs = db.get(CashSession, m.session_id)
    if cs.status != "abierta":
        raise HTTPException(400, "La caja ya está cerrada")
    log_audit(db, me, "cash_move_delete", "cash", m.id, f"{m.kind} {m.amount} {m.concept}")
    db.delete(m); db.commit()
    return session_summary(db, cs)


@router.put("/cash/base")
def cash_base(d: OpenIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    """Corrige la base si al abrir la caja se escribió mal."""
    cs = open_session(db)
    if not cs:
        raise HTTPException(400, "No hay caja abierta")
    log_audit(db, me, "cash_base", "cash", cs.id, f"Base {cs.base} -> {d.base}")
    cs.base = d.base
    db.commit()
    return session_summary(db, cs)


@router.post("/cash/close")
def cash_close(d: CloseIn, db: Session = Depends(get_db), me: User = Depends(current_user)):
    cs = open_session(db)
    if not cs:
        raise HTTPException(400, "No hay caja abierta")
    sm = session_summary(db, cs)
    cs.counted_cash, cs.expected_cash = d.counted_cash, sm["efectivo_esperado"]
    cs.notes, cs.closed_at, cs.status = d.notes.strip(), now(), "cerrada"
    db.commit()
    return session_summary(db, cs)


@router.get("/cash/sessions")
def cash_sessions(limit: int = 30, db: Session = Depends(get_db), _: User = Depends(current_user)):
    rows = db.scalars(select(CashSession).order_by(CashSession.id.desc()).limit(limit)).all()
    out = []
    for cs in rows:
        s = session_summary(db, cs)
        s.pop("movements")
        out.append(s)
    return out


@router.get("/cash/sessions/{sid}")
def cash_session(sid: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    cs = db.get(CashSession, sid)
    if not cs:
        raise HTTPException(404, "No existe")
    return session_summary(db, cs)


# ───────────── ventas / POS ─────────────
class ItemIn(BaseModel):
    product_id: int
    qty: int = Field(gt=0)


class SaleIn(BaseModel):
    items: list[ItemIn] = Field(min_length=1)
    method: str
    discount: int = Field(0, ge=0)
    discount_reason: str = Field("", max_length=150)
    received: int | None = Field(0, ge=0)
    expected_total: int | None = None  # total que vio la vendedora
    customer_name: str = Field("", max_length=100)
    customer_phone: str = Field("", max_length=30)


@router.post("/sales")
def sale_create(d: SaleIn, db: Session = Depends(get_db), me: User = Depends(current_user)):
    if d.method not in METHODS:
        raise HTTPException(400, "Método de pago inválido")
    # Bloquea la caja mientras se guarda: dos ventas a la vez no repiten número ni venden la misma unidad
    cs = db.scalar(select(CashSession).where(CashSession.status == "abierta")
                   .order_by(CashSession.id.desc()).limit(1).with_for_update())
    if not cs:
        raise HTTPException(400, "La caja está cerrada. Pídele al administrador que la abra.")
    settings = get_settings(db)
    allow_neg = settings.get("allow_negative_stock") == "1"
    merged: dict[int, int] = {}
    for it in d.items:
        merged[it.product_id] = merged.get(it.product_id, 0) + it.qty
    sale_items, subtotal = [], 0
    products_used = []
    for pid, qty in merged.items():
        p = db.get(Product, pid, with_for_update=True)
        if not p or not p.active:
            raise HTTPException(400, "Un producto ya no está disponible")
        if qty > p.stock and not (allow_neg and me.role == "admin"):
            raise HTTPException(400, f"Solo quedan {p.stock} de «{product_label(p)}»")
        subtotal += qty * p.price
        sale_items.append(SaleItem(product_id=p.id, sku=p.sku, name=product_label(p)[:150], qty=qty, unit_price=p.price, unit_cost=p.cost))
        products_used.append((p, qty))
    reason = d.discount_reason.strip()
    if reason.startswith(LIST_REASON):
        d.discount = pct(subtotal, float(settings.get("list_discount") or 0))
        reason = LIST_REASON if d.discount else ""
    if d.discount > subtotal:
        raise HTTPException(400, "El descuento no puede ser mayor que la venta")
    if d.discount > 0 and not reason:
        raise HTTPException(400, "Escribe el motivo del descuento")
    net = subtotal - d.discount
    rate = float(settings.get("tax_rate") or 0)
    vat = pct(net, rate)
    finance = pct(net, float(settings.get(SURCHARGE_SETTING.get(d.method, "")) or 0))  # sobre el valor ya con descuento
    tax = vat + finance
    total = net + tax
    if d.expected_total is not None and d.expected_total != total:
        raise HTTPException(409, "Cambió un precio o un porcentaje mientras armabas la venta. Revisa el nuevo total antes de cobrar")
    if d.method == "efectivo" and d.received and d.received < total:
        raise HTTPException(400, "El dinero recibido es menor al total")
    last = db.scalar(select(func.max(Sale.number))) or 0
    sale = Sale(number=last + 1, session_id=cs.id, user_id=me.id, method=d.method, subtotal=subtotal,
                discount=d.discount, discount_reason=reason if d.discount else "", tax=tax, surcharge=finance, total=total,
                received=(d.received if d.received is not None else total) if d.method == "efectivo" else total,
                customer_name=d.customer_name.strip(), customer_phone=d.customer_phone.strip(), items=sale_items)
    db.add(sale); db.flush()
    low_after = []
    for p, qty in products_used:
        log_stock(db, p, -qty, "venta", me, ref_type="sale", ref_id=sale.id, note=f"Venta #{sale.number}")
        if p.stock <= p.min_stock:
            low_after.append(dict(id=p.id, sku=p.sku, name=product_label(p), stock=p.stock, min_stock=p.min_stock))
    db.commit()
    db.refresh(sale)
    out = sale_out(sale, me.role == "admin")
    out["low_stock"] = low_after
    return out


@router.get("/sales")
def sales_list(
    date_from: str | None = None,
    date_to: str | None = None,
    method: str | None = None,
    db: Session = Depends(get_db),
    me: User = Depends(current_user),
):
    today = now().date()
    if me.role != "admin":
        d1 = d2 = today
    else:
        d1 = parse_day(date_from, today)
        d2 = parse_day(date_to, today)
    stmt = (select(Sale).options(joinedload(Sale.items), joinedload(Sale.user))
            .where(Sale.created_at >= datetime.combine(d1, datetime.min.time()),
                   Sale.created_at < datetime.combine(d2 + timedelta(days=1), datetime.min.time()))
            .order_by(Sale.id.desc()))
    if me.role != "admin":
        stmt = stmt.where(Sale.user_id == me.id)
    if method and method in METHODS:
        stmt = stmt.where(Sale.method == method)
    rows = db.scalars(stmt).unique().all()
    out = [sale_out(s, me.role == "admin") for s in rows]
    by_method = {m: 0 for m in METHODS}
    n_ok = total_ok = 0
    for s in rows:
        if s.status != "ok":
            continue
        n_ok += 1
        total_ok += s.total
        by_method[s.method] = by_method.get(s.method, 0) + s.total
    return dict(
        sales=out,
        summary=dict(date_from=d1.isoformat(), date_to=d2.isoformat(), count=n_ok, total=total_ok, by_method=by_method),
    )


@router.get("/sales/{sid}")
def sale_get(sid: int, db: Session = Depends(get_db), me: User = Depends(current_user)):
    s = db.get(Sale, sid)
    if not s or (me.role != "admin" and s.user_id != me.id):
        raise HTTPException(404, "No existe")
    return sale_out(s, me.role == "admin")


@router.post("/sales/{sid}/void")
def sale_void(sid: int, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    s = db.scalars(select(Sale).options(joinedload(Sale.items)).where(Sale.id == sid)).unique().first()
    if not s:
        raise HTTPException(404, "No existe")
    if s.status in ("anulada", "devuelta"):
        raise HTTPException(400, "Ya está anulada o devuelta")
    cs = db.get(CashSession, s.session_id)
    if cs.status != "abierta":
        raise HTTPException(400, "Esa venta es de una caja ya cerrada")
    for i in s.items:
        if i.product_id:
            p = db.get(Product, i.product_id)
            if p:
                log_stock(db, p, i.qty, "anulacion", me, ref_type="sale", ref_id=s.id, note=f"Anulación #{s.number}")
    s.status = "anulada"
    log_audit(db, me, "void_sale", "sale", s.id, f"Anuló comprobante #{s.number} total {s.total}")
    db.commit()
    return sale_out(s, True)


@router.post("/sales/{sid}/return")
def sale_return(sid: int, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    """Devolución completa: reingresa stock y marca la venta como devuelta (caja abierta)."""
    s = db.scalars(select(Sale).options(joinedload(Sale.items)).where(Sale.id == sid)).unique().first()
    if not s:
        raise HTTPException(404, "No existe")
    if s.status != "ok":
        raise HTTPException(400, "Solo se pueden devolver ventas activas")
    cs = db.get(CashSession, s.session_id)
    if not cs or cs.status != "abierta":
        raise HTTPException(400, "La caja de esa venta ya está cerrada")
    for i in s.items:
        if i.product_id:
            p = db.get(Product, i.product_id)
            if p:
                log_stock(db, p, i.qty, "devolucion", me, ref_type="sale", ref_id=s.id, note=f"Devolución #{s.number}")
    s.status = "devuelta"
    log_audit(db, me, "return_sale", "sale", s.id, f"Devolución comprobante #{s.number} total {s.total}")
    db.commit()
    return sale_out(s, True)


@router.post("/sales/{sid}/whatsapp-sent")
def sale_whatsapp_sent(sid: int, body: dict | None = None, db: Session = Depends(get_db), me: User = Depends(current_user)):
    """Marca el comprobante como enviado por WhatsApp Business del local."""
    s = db.get(Sale, sid)
    if not s or (me.role != "admin" and s.user_id != me.id):
        raise HTTPException(404, "No existe")
    phone = ""
    if body and body.get("phone"):
        phone = str(body.get("phone")).strip()[:30]
    phone = phone or s.customer_phone or ""
    s.whatsapp_sent_at = now()
    s.whatsapp_phone = phone
    log_audit(db, me, "whatsapp_send", "sale", s.id, f"#{s.number} -> {phone}")
    db.commit()
    return sale_out(s, me.role == "admin")


# ───────────── reportes ─────────────
@router.get("/dashboard")
@router.get("/reports/dashboard")
def dashboard(db: Session = Depends(get_db), _: User = Depends(admin_only)):
    today = now().date()
    start = today - timedelta(days=6)
    sales = db.scalars(select(Sale).where(Sale.status == "ok",
                                          Sale.created_at >= datetime.combine(start, datetime.min.time()))).all()
    days = {(start + timedelta(days=i)).isoformat(): 0 for i in range(7)}
    for s in sales:
        days[s.created_at.date().isoformat()] += s.total
    today_sales = [s for s in sales if s.created_at.date() == today]
    low = db.scalars(select(Product).options(joinedload(Product.category)).where(Product.active == True)  # noqa
                     .order_by(Product.stock)).unique().all()
    low = [product_out(p, True) for p in low if p.stock <= p.min_stock]
    cs = open_session(db)
    cash_open = cs is not None
    if not cs:
        # Última sesión (hoy o la más reciente) para que el inicio no quede en "—"
        cs = db.scalar(select(CashSession).order_by(CashSession.id.desc()).limit(1))
    cash_info = session_summary(db, cs) if cs else None
    if cash_info is not None:
        cash_info = dict(cash_info)
        cash_info["is_open"] = cash_open
    return dict(
        today_total=sum(s.total for s in today_sales),
        today_count=len(today_sales),
        week=[dict(day=k, total=v) for k, v in days.items()],
        low_count=len(low),
        low=low[:8],
        cash=cash_info,
    )


def _build_report(db: Session, date_from: str | None, date_to: str | None):
    """Construye el resumen de reportes para un rango de fechas (usado por JSON y PDF)."""
    today = now().date()
    d1, d2 = parse_day(date_from, today - timedelta(days=6)), parse_day(date_to, today)
    if d2 < d1 or (d2 - d1).days > 366:
        raise HTTPException(400, "Rango de fechas inválido")
    lo, hi = datetime.combine(d1, datetime.min.time()), datetime.combine(d2 + timedelta(days=1), datetime.min.time())
    sales = db.scalars(select(Sale).options(joinedload(Sale.items).joinedload(SaleItem.product).joinedload(Product.category))
                       .where(Sale.status == "ok", Sale.created_at >= lo, Sale.created_at < hi)).unique().all()
    days = {(d1 + timedelta(days=i)).isoformat(): 0 for i in range((d2 - d1).days + 1)}
    by_method = {m: 0 for m in METHODS}
    top: dict[str, dict] = {}
    by_cat: dict[str, int] = {}
    revenue = cost = discounts = surcharges = taxes = 0
    for s in sales:
        days[s.created_at.date().isoformat()] += s.total
        by_method[s.method] += s.total
        discounts += s.discount
        surcharges += sale_surcharge(s)
        taxes += (s.tax or 0) - sale_surcharge(s)
        for i in s.items:
            line = i.qty * i.unit_price
            revenue += line
            cost += i.qty * i.unit_cost
            t = top.setdefault(i.product_id or i.sku, dict(sku=i.sku, name=i.name, qty=0, sales=0, profit=0, total=0))
            t["qty"] += i.qty
            t["sales"] += line
            t["total"] += line
            t["profit"] += i.qty * (i.unit_price - i.unit_cost)
            cname = i.product.category.name if i.product and i.product.category else "Otros"
            by_cat[cname] = by_cat.get(cname, 0) + line
    profit = revenue - discounts - cost
    net_rev = revenue - discounts
    moves = db.scalars(select(CashMovement).where(CashMovement.created_at >= lo, CashMovement.created_at < hi)).all()
    exp: dict[str, int] = {}
    for m in moves:
        exp[m.kind] = exp.get(m.kind, 0) + m.amount
    total = sum(s.total for s in sales)
    n = len(sales)
    return dict(
        date_from=d1.isoformat(), date_to=d2.isoformat(),
        n_sales=n, count=n, total=total, discounts=discounts, surcharges=surcharges, taxes=taxes, gross=revenue,
        profit=profit, margin=round(profit * 100 / net_rev, 1) if net_rev else 0,
        avg_ticket=round(total / n) if n else 0,
        expenses=sum(exp.values()), expenses_by_kind=exp,
        days=[dict(day=k, total=v) for k, v in days.items()], by_method=by_method,
        top=sorted(top.values(), key=lambda x: -x["qty"])[:15],
        by_category=sorted([dict(name=k, total=v) for k, v in by_cat.items()], key=lambda x: -x["total"]),
    )


@router.get("/reports/summary")
def report_summary(date_from: str | None = None, date_to: str | None = None,
                   db: Session = Depends(get_db), _: User = Depends(admin_only)):
    return _build_report(db, date_from, date_to)


@router.get("/reports/period")
def report_period(
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(admin_only),
):
    """Alias compatible con el frontend (params from/to o date_from/date_to)."""
    return _build_report(db, from_ or date_from, to or date_to)


def _money_pdf(n):
    n = int(round(float(n or 0)))
    sign = "-" if n < 0 else ""
    return f"{sign}${abs(n):,}".replace(",", ".")


def _pdf_styles():
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="TitlePink", parent=styles["Title"], fontSize=16, textColor=colors.HexColor("#9b2d5a")))
    styles.add(ParagraphStyle(name="Sub", parent=styles["Normal"], fontSize=10, textColor=colors.HexColor("#555555")))
    styles.add(ParagraphStyle(name="Small", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#666666")))
    return styles


@router.get("/reports/pdf")
def report_pdf(
    date_from: str | None = None,
    date_to: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(admin_only),
):
    """PDF del reporte del periodo (ventas, márgenes, top productos, gastos)."""
    data = _build_report(db, from_ or date_from, to or date_to)
    settings = get_settings(db)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=15 * mm, bottomMargin=15 * mm)
    styles = _pdf_styles()
    story = []
    story.append(Paragraph(escape(settings.get("business_name") or "Distribuidora de Belleza"), styles["TitlePink"]))
    story.append(Paragraph(
        f"Reporte de ventas · {data['date_from']} a {data['date_to']}", styles["Sub"]))
    story.append(Spacer(1, 6))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#e8a0bf")))
    story.append(Spacer(1, 10))

    summary_data = [
        ["Ventas del periodo", _money_pdf(data["total"]), "Nº comprobantes", str(data["n_sales"])],
        ["Descuentos", _money_pdf(data["discounts"]), "Ticket promedio", _money_pdf(data["avg_ticket"])],
        ["Ganancia estimada", _money_pdf(data["profit"]), "Margen %", f"{data['margin']}%"],
        ["Gastos / salidas", _money_pdf(data["expenses"]), "Recargos cobrados", _money_pdf(data["surcharges"])],
    ]
    t = Table(summary_data, colWidths=[40 * mm, 40 * mm, 40 * mm, 40 * mm])
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#666666")),
        ("TEXTCOLOR", (2, 0), (2, -1), colors.HexColor("#666666")),
        ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
        ("FONTNAME", (3, 0), (3, -1), "Helvetica-Bold"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t)
    story.append(Spacer(1, 12))

    # Métodos de pago
    story.append(Paragraph("Por método de pago", styles["Heading3"]))
    method_rows = [["Método", "Total"]]
    labels = {"efectivo": "Efectivo", "nequi": "Nequi", "daviplata": "Daviplata", "tarjeta": "Tarjeta",
                     "qr": "QR", "addi": "Addi", "sistecredito": "Sistecrédito"}
    for k, v in data["by_method"].items():
        method_rows.append([labels.get(k, k), _money_pdf(v)])
    mt = Table(method_rows, colWidths=[80 * mm, 40 * mm])
    mt.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fce4ec")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#f0c0d0")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(mt)
    story.append(Spacer(1, 12))

    # Top productos
    story.append(Paragraph("Productos más vendidos", styles["Heading3"]))
    top_rows = [["Producto", "Unidades", "Total", "Ganancia"]]
    for p in data["top"][:12]:
        top_rows.append([
            Paragraph(escape(p.get("name", "")), styles["Small"]),
            str(p.get("qty", 0)), _money_pdf(p.get("total") or p.get("sales")),
            _money_pdf(p.get("profit")),
        ])
    if len(top_rows) == 1:
        top_rows.append(["Sin ventas en el periodo", "0", "$0", "$0"])
    tt = Table(top_rows, colWidths=[98 * mm, 22 * mm, 30 * mm, 30 * mm])
    tt.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fce4ec")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#f0c0d0")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
    ]))
    story.append(tt)
    story.append(Spacer(1, 12))

    # Categorías
    if data["by_category"]:
        story.append(Paragraph("Ventas por categoría", styles["Heading3"]))
        cat_rows = [["Categoría", "Total"]]
        for c in data["by_category"]:
            cat_rows.append([c["name"], _money_pdf(c["total"])])
        ct = Table(cat_rows, colWidths=[100 * mm, 40 * mm])
        ct.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fce4ec")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#f0c0d0")),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(ct)
        story.append(Spacer(1, 12))

    # Gastos
    if data["expenses_by_kind"]:
        story.append(Paragraph("Salidas de caja (gastos / cadenas / ahorros)", styles["Heading3"]))
        kind_labels = {"cadena": "Cadena diaria", "ahorro": "Ahorro del jefe", "aseo": "Aseo / tinto",
                       "gasto": "Gasto", "otro": "Otro"}
        exp_rows = [["Tipo", "Monto"]]
        for k, v in data["expenses_by_kind"].items():
            exp_rows.append([kind_labels.get(k, k), _money_pdf(v)])
        et = Table(exp_rows, colWidths=[80 * mm, 40 * mm])
        et.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fce4ec")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#f0c0d0")),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(et)

    story.append(Spacer(1, 16))
    story.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cccccc")))
    story.append(Paragraph(
        f"Generado el {now().strftime('%d/%m/%Y %H:%M')} · Documento interno (sin validez DIAN)",
        styles["Small"]))
    doc.build(story)
    buf.seek(0)
    fname = f"reporte_{data['date_from']}_{data['date_to']}.pdf"
    return StreamingResponse(
        buf, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/sales/{sid}/receipt.pdf")
def sale_receipt_pdf(sid: int, db: Session = Depends(get_db), me: User = Depends(current_user)):
    """Comprobante digital interno en PDF (sin DIAN)."""
    s = db.scalars(
        select(Sale).options(joinedload(Sale.items)).where(Sale.id == sid)
    ).unique().first()
    if not s or (me.role != "admin" and s.user_id != me.id):
        raise HTTPException(404, "No existe")
    settings = get_settings(db)
    items = list(s.items) if s.items else []

    buf = io.BytesIO()
    # Ticket angosto
    page = (80 * mm, 200 * mm)
    doc = SimpleDocTemplate(buf, pagesize=page, leftMargin=6 * mm, rightMargin=6 * mm,
                            topMargin=6 * mm, bottomMargin=6 * mm)
    styles = _pdf_styles()
    styles.add(ParagraphStyle(name="Center", parent=styles["Normal"], alignment=1, fontSize=9))
    styles.add(ParagraphStyle(name="CenterB", parent=styles["Normal"], alignment=1, fontSize=11,
                              fontName="Helvetica-Bold", textColor=colors.HexColor("#9b2d5a")))
    styles.add(ParagraphStyle(name="Cell", parent=styles["Normal"], fontSize=7, leading=8))
    styles.add(ParagraphStyle(name="Tiny", parent=styles["Normal"], fontSize=7, alignment=1,
                              textColor=colors.HexColor("#666666")))
    story = []
    story.append(Paragraph(escape(settings.get("business_name") or "Distribuidora de Belleza"), styles["CenterB"]))
    story.append(Paragraph("Comprobante interno", styles["Tiny"]))
    story.append(Spacer(1, 4))
    story.append(HRFlowable(width="100%", thickness=0.8, color=colors.HexColor("#e8a0bf")))
    story.append(Spacer(1, 4))
    story.append(Paragraph(f"<b>Nº {str(s.number).zfill(5)}</b>", styles["Center"]))
    created = s.created_at.strftime("%d/%m/%Y %H:%M") if s.created_at else ""
    story.append(Paragraph(created, styles["Tiny"]))
    if s.customer_name:
        story.append(Paragraph(f"Cliente: {escape(s.customer_name)}", styles["Tiny"]))
    story.append(Spacer(1, 6))

    rows = [["Producto", "Cant", "Total"]]
    for i in items:
        rows.append([Paragraph(escape(i.name), styles["Cell"]), str(i.qty), _money_pdf(i.qty * i.unit_price)])
    rt = Table(rows, colWidths=[42 * mm, 12 * mm, 20 * mm])
    rt.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("LINEBELOW", (0, 0), (-1, 0), 0.4, colors.HexColor("#e8a0bf")),
    ]))
    story.append(rt)
    story.append(Spacer(1, 6))
    story.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cccccc")))
    story.append(Spacer(1, 3))
    fee = sale_surcharge(s)
    vat = (s.tax or 0) - fee
    if s.discount or fee or vat:
        story.append(Paragraph(f"Subtotal: {_money_pdf(s.subtotal)}", styles["Tiny"]))
    if s.discount:
        why = f" ({escape(s.discount_reason)})" if s.discount_reason else ""
        story.append(Paragraph(f"Descuento{why}: -{_money_pdf(s.discount)}", styles["Tiny"]))
    if vat:
        story.append(Paragraph(f"Impuesto: +{_money_pdf(vat)}", styles["Tiny"]))
    if fee:
        rate = round(fee * 100 / max(1, s.subtotal - s.discount))
        story.append(Paragraph(f"Recargo {s.method.capitalize().replace('credito', 'crédito')} {rate}%: +{_money_pdf(fee)}", styles["Tiny"]))
    story.append(Paragraph(f"<b>TOTAL: {_money_pdf(s.total)}</b>", styles["CenterB"]))
    method_labels = {"efectivo": "Efectivo", "nequi": "Nequi", "daviplata": "Daviplata", "tarjeta": "Tarjeta",
                     "qr": "QR", "addi": "Addi", "sistecredito": "Sistecrédito"}
    story.append(Paragraph(f"Pago: {method_labels.get(s.method, s.method)}", styles["Tiny"]))
    if s.method == "efectivo" and s.received:
        story.append(Paragraph(f"Recibido: {_money_pdf(s.received)} · Cambio: {_money_pdf(max(0, s.received - s.total))}", styles["Tiny"]))
    if s.status == "anulada":
        story.append(Paragraph("<b>*** ANULADO ***</b>", styles["Center"]))
    story.append(Spacer(1, 8))
    footer = settings.get("receipt_footer") or "¡Gracias por tu compra!"
    story.append(Paragraph(escape(footer), styles["Tiny"]))
    doc.build(story)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="comprobante_{str(s.number).zfill(5)}.pdf"'},
    )


# ───────────── proveedores ─────────────
class SupplierIn(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    phone: str = Field("", max_length=40)
    email: str = Field("", max_length=120)
    notes: str = Field("", max_length=300)
    active: bool = True


def supplier_out(s: Supplier):
    return dict(id=s.id, name=s.name, phone=s.phone, email=s.email, notes=s.notes,
                active=s.active, created_at=iso(s.created_at))


@router.get("/suppliers")
def suppliers_list(db: Session = Depends(get_db), _: User = Depends(current_user)):
    rows = db.scalars(select(Supplier).order_by(Supplier.name)).all()
    return [supplier_out(s) for s in rows]


@router.post("/suppliers")
def supplier_create(d: SupplierIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    s = Supplier(name=d.name.strip(), phone=d.phone.strip(), email=d.email.strip(),
                 notes=d.notes.strip(), active=d.active)
    db.add(s); db.commit()
    log_audit(db, me, "supplier_create", "supplier", s.id, s.name)
    db.commit()
    return supplier_out(s)


@router.put("/suppliers/{sid}")
def supplier_update(sid: int, d: SupplierIn, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    s = db.get(Supplier, sid)
    if not s:
        raise HTTPException(404, "No existe")
    s.name, s.phone, s.email, s.notes, s.active = d.name.strip(), d.phone.strip(), d.email.strip(), d.notes.strip(), d.active
    log_audit(db, me, "supplier_update", "supplier", s.id, s.name)
    db.commit()
    return supplier_out(s)


@router.delete("/suppliers/{sid}")
def supplier_delete(sid: int, db: Session = Depends(get_db), me: User = Depends(admin_only)):
    """Borra el proveedor. Sus productos quedan sin proveedor; el historial de entradas conserva el nombre."""
    s = db.get(Supplier, sid)
    if not s:
        raise HTTPException(404, "No existe")
    n = db.execute(update(Product).where(Product.supplier_id == sid).values(supplier_id=None, supplier="")).rowcount
    db.execute(update(StockEntry).where(StockEntry.supplier_id == sid).values(supplier_id=None))
    log_audit(db, me, "supplier_delete", "supplier", sid, s.name)
    db.delete(s)
    db.commit()
    return dict(products=n)


# ───────────── movimientos de inventario ─────────────
@router.get("/inventory/movements")
def inv_movements(product_id: int | None = None, kind: str | None = None,
                  date_from: str | None = None, date_to: str | None = None,
                  limit: int = Query(100, ge=1, le=500),
                  db: Session = Depends(get_db), _: User = Depends(admin_only)):
    today = now().date()
    d1 = parse_day(date_from, today - timedelta(days=30))
    d2 = parse_day(date_to, today)
    lo = datetime.combine(d1, datetime.min.time())
    hi = datetime.combine(d2 + timedelta(days=1), datetime.min.time())
    stmt = (select(InventoryMovement)
            .options(joinedload(InventoryMovement.product), joinedload(InventoryMovement.user))
            .where(InventoryMovement.created_at >= lo, InventoryMovement.created_at < hi)
            .order_by(InventoryMovement.id.desc()).limit(limit))
    if product_id:
        stmt = stmt.where(InventoryMovement.product_id == product_id)
    if kind:
        stmt = stmt.where(InventoryMovement.kind == kind)
    rows = db.scalars(stmt).unique().all()
    return [dict(
        id=m.id, product_id=m.product_id, sku=m.product.sku if m.product else "",
        name=product_label(m.product) if m.product else "", qty=m.qty, kind=m.kind,
        ref_type=m.ref_type, ref_id=m.ref_id, note=m.note, stock_after=m.stock_after,
        user=m.user.full_name if m.user else "", created_at=iso(m.created_at),
    ) for m in rows]


# ───────────── auditoría ─────────────
@router.get("/audit")
def audit_list(limit: int = Query(100, ge=1, le=500),
               db: Session = Depends(get_db), _: User = Depends(admin_only)):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all()
    return [dict(id=a.id, username=a.username, action=a.action, entity=a.entity,
                 entity_id=a.entity_id, detail=a.detail, created_at=iso(a.created_at)) for a in rows]


# ───────────── export Excel ─────────────
def _xlsx_response(wb, filename: str):
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/export/sales.xlsx")
def export_sales_xlsx(date_from: str | None = None, date_to: str | None = None,
                      db: Session = Depends(get_db), _: User = Depends(admin_only)):
    from openpyxl import Workbook
    data = _build_report(db, date_from, date_to)
    today = now().date()
    d1 = parse_day(date_from, today - timedelta(days=30))
    d2 = parse_day(date_to, today)
    lo = datetime.combine(d1, datetime.min.time())
    hi = datetime.combine(d2 + timedelta(days=1), datetime.min.time())
    sales = db.scalars(
        select(Sale).options(joinedload(Sale.items), joinedload(Sale.user))
        .where(Sale.created_at >= lo, Sale.created_at < hi).order_by(Sale.id)
    ).unique().all()
    wb = Workbook()
    ws = wb.active
    ws.title = "Ventas"
    ws.append(["Nº", "Fecha", "Vendedor", "Método", "Subtotal", "Descuento", "Motivo descuento", "Recargo", "Impuesto",
               "Total", "Estado",
               "Cliente", "Teléfono", "WhatsApp enviado"])
    for s in sales:
        ws.append([
            s.number, iso(s.created_at), s.user.full_name if s.user else "", s.method,
            s.subtotal, s.discount, s.discount_reason, sale_surcharge(s), (s.tax or 0) - sale_surcharge(s), s.total, s.status, s.customer_name, s.customer_phone,
            iso(s.whatsapp_sent_at) if s.whatsapp_sent_at else "",
        ])
    ws2 = wb.create_sheet("Resumen")
    ws2.append(["Desde", data["date_from"], "Hasta", data["date_to"]])
    ws2.append(["Ventas", data["total"], "Comprobantes", data["n_sales"]])
    ws2.append(["Ganancia", data["profit"], "Margen %", data["margin"]])
    ws2.append(["Gastos", data["expenses"]])
    return _xlsx_response(wb, f"ventas_{data['date_from']}_{data['date_to']}.xlsx")


@router.get("/export/inventory.xlsx")
def export_inventory_xlsx(db: Session = Depends(get_db), _: User = Depends(admin_only)):
    from openpyxl import Workbook
    rows = db.scalars(
        select(Product).options(joinedload(Product.category), joinedload(Product.supplier_rel))
        .order_by(Product.name, Product.id)
    ).unique().all()
    wb = Workbook()
    ws = wb.active
    ws.title = "Inventario"
    ws.append(["Código de barras", "Producto", "Gramaje", "Categoría", "Proveedor", "Stock", "Mínimo", "Costo",
               "Precio", "Estado", "Activo"])
    for p in rows:
        sup = p.supplier_rel.name if p.supplier_rel else p.supplier
        ws.append([p.barcode or "", p.name, p.size, p.category.name if p.category else "", sup, p.stock, p.min_stock,
                   p.cost, p.price, "Por surtir" if p.stock <= p.min_stock else "OK", "Sí" if p.active else "No"])
    return _xlsx_response(wb, "inventario.xlsx")


@router.get("/export/order.xlsx")
def export_order_xlsx(db: Session = Depends(get_db), _: User = Depends(admin_only)):
    from openpyxl import Workbook
    rows = db.scalars(
        select(Product).options(joinedload(Product.category), joinedload(Product.supplier_rel))
        .where(Product.active == True).order_by(Product.name, Product.id)  # noqa
    ).unique().all()
    wb = Workbook()
    ws = wb.active
    ws.title = "Pedido proveedores"
    ws.append(["Código de barras", "Producto", "Gramaje", "Proveedor", "Stock", "Mínimo", "Pedir sugerido", "Tel. proveedor"])
    for p in rows:
        if p.stock > p.min_stock:
            continue
        suggested = max(p.min_stock * 2 - p.stock, p.min_stock or 1)
        sup = p.supplier_rel.name if p.supplier_rel else p.supplier
        phone = p.supplier_rel.phone if p.supplier_rel else ""
        ws.append([p.barcode or "", p.name, p.size, sup, p.stock, p.min_stock, suggested, phone])
    return _xlsx_response(wb, "pedido_proveedores.xlsx")


# ───────────── backup JSON ─────────────
@router.get("/backup.json")
def backup_json(db: Session = Depends(get_db), me: User = Depends(admin_only)):
    products = db.scalars(select(Product).options(joinedload(Product.category))).unique().all()
    cats = db.scalars(select(Category)).all()
    users = db.scalars(select(User)).all()
    suppliers = db.scalars(select(Supplier)).all()
    settings = get_settings(db)
    payload = {
        "exported_at": iso(now()),
        "by": me.username,
        "settings": settings,
        "categories": [dict(id=c.id, code=c.code, name=c.name) for c in cats],
        "suppliers": [supplier_out(s) for s in suppliers],
        "products": [product_out(p, True) for p in products],
        "users": [dict(id=u.id, username=u.username, full_name=u.full_name, role=u.role, active=u.active) for u in users],
    }
    log_audit(db, me, "backup_export", "system", None, "Export JSON")
    db.commit()
    buf = io.BytesIO(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
    return StreamingResponse(
        buf, media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="backup_belleza_{now().strftime("%Y%m%d_%H%M")}.json"'},
    )


# ───────────── alerta stock bajo (link WhatsApp jefe) ─────────────
@router.get("/alerts/low-stock-whatsapp")
def low_stock_whatsapp(db: Session = Depends(get_db), me: User = Depends(current_user)):
    settings = get_settings(db)
    phone = (settings.get("boss_phone") or settings.get("business_whatsapp") or "").strip()
    lows = [
        p for p in db.scalars(
            select(Product).options(joinedload(Product.supplier_rel)).where(Product.active == True)
        ).unique().all()  # noqa
        if p.stock <= p.min_stock
    ]
    if not lows:
        return dict(phone=phone, message="", url="", count=0)
    lines = [f"*Alerta stock bajo – {settings.get('business_name', 'Local')}*", f"{len(lows)} producto(s):", ""]
    for p in lows[:30]:
        sup = ""
        if getattr(p, "supplier_rel", None) and p.supplier_rel:
            sup = p.supplier_rel.name
        elif p.supplier:
            sup = p.supplier
        line = f"• {product_label(p)}: {p.stock} (mín {p.min_stock})"
        if sup:
            line += f" — {sup}"
        lines.append(line)
    msg = "\n".join(lines)
    pnorm = "".join(c for c in phone if c.isdigit())
    if len(pnorm) == 10:
        pnorm = "57" + pnorm
    url = f"https://wa.me/{pnorm}?text={__import__('urllib.parse').parse.quote(msg)}" if pnorm else ""
    return dict(phone=phone, message=msg, url=url, count=len(lows))

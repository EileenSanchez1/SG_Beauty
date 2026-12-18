"""Reglas del catálogo: códigos de barras, gramaje y carga masiva desde Excel.

Los códigos de barras NO se generan aquí: se registran tal como vienen de fábrica
(a mano, con el lector o desde el Excel). Un producto también puede no tener código.
"""
import difflib
import io
import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Category, Product, Supplier

MAX_MONEY = 100_000_000
MAX_QTY = 1_000_000
MAX_IMPORT_ROWS = 5000

# ───────────── gramaje ─────────────
_UNITS = {
    "g": ["g", "gr", "grs", "gms", "gramo", "gramos"],
    "kg": ["kg", "kgs", "kilo", "kilos", "kilogramo", "kilogramos"],
    "mg": ["mg", "miligramos"],
    "ml": ["ml", "mls", "mililitro", "mililitros", "cc"],
    "L": ["l", "lt", "lts", "litro", "litros"],
    "oz": ["oz", "onz", "onza", "onzas"],
    "und": ["und", "unds", "uds", "unid", "unidad", "unidades"],
}
_UNIT_OF = {alias: unit for unit, aliases in _UNITS.items() for alias in aliases}
_SIZE_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(" + "|".join(sorted(_UNIT_OF, key=len, reverse=True)) + r")\b\.?", re.IGNORECASE)


def _plain(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def norm_size(s) -> str:
    """'500ML' → '500 ml', '250 grs' → '250 g', '1 Litro' → '1 L'."""
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return _SIZE_RE.sub(lambda m: f"{m.group(1)} {_UNIT_OF[m.group(2).lower()]}", s)[:40]


def text_key(s: str) -> str:
    """Clave para comparar nombres sin importar tildes, mayúsculas ni cómo escribieron la unidad."""
    def unit(m):
        n, u = m.group(1).replace(",", "."), _UNIT_OF[m.group(2).lower()]
        if u in ("g", "ml") and re.fullmatch(r"\d\.\d{3}", n):
            n = n.replace(".", "")  # 1.000 ml = 1000 ml
        return f" {n}{u.lower()} "
    s = _SIZE_RE.sub(unit, _plain(s))
    s = re.sub(r"[^a-z0-9.]+", " ", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def full_name(name: str, size: str | None) -> str:
    """Nombre con gramaje. Si el nombre ya lo trae escrito no lo repite."""
    name, size = (name or "").strip(), (size or "").strip()
    if not size or f" {text_key(size)} " in f" {text_key(name)} ":
        return name
    return f"{name} {size}"


def product_label(p: Product) -> str:
    return full_name(p.name, p.size)


# ───────────── código de barras ─────────────
_NO_CODE = {"", "-", "--", "0", "na", "n/a", "no", "s/c", "sc", "sin codigo", "sin", "ninguno", "no tiene", "none"}


def clean_barcode(v) -> str | None:
    """Limpia un código escrito, leído o venido de Excel. None = producto sin código.
    Lanza ValueError con un mensaje claro si el dato no es confiable."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, float):
        if not v.is_integer():
            raise ValueError("El código de barras tiene decimales")
        v = int(v)
    if isinstance(v, int):
        if v >= 10 ** 15:
            raise ValueError("Excel recortó el código (es muy largo). Pon la columna en formato Texto")
        v = str(v)
    s = str(v).strip().strip("'")
    if _plain(s) in _NO_CODE:
        return None
    if re.fullmatch(r"\d+(?:[.,]\d+)?[eE]\+?\d+", s):
        raise ValueError(f"Excel dañó el código ({s}). Pon la columna en formato Texto y escríbelo completo")
    if re.fullmatch(r"\d+\.0+", s):
        s = s.split(".")[0]
    if re.fullmatch(r"[\d\s]+", s):
        s = re.sub(r"\s+", "", s)
    if re.search(r"\s", s) or not s.isprintable():
        raise ValueError(f"El código «{s[:40]}» no puede tener espacios")
    if not 4 <= len(s) <= 40:
        raise ValueError(f"El código «{s[:40]}» debe tener entre 4 y 40 caracteres")
    return s


def barcode_key(code: str) -> str:
    """Excel y algunos lectores quitan o ponen ceros a la izquierda (UPC ↔ EAN-13): se tratan igual."""
    if code.isdigit():
        stripped = code.lstrip("0")
        if len(stripped) >= 6:
            return stripped
    return code


def barcode_variants(code: str) -> list[str]:
    k = barcode_key(code)
    out = {code, k}
    if k.isdigit() and len(k) >= 6:
        out |= {k.zfill(n) for n in (8, 12, 13, 14)}
    return sorted(out)


def bad_check_digit(code: str) -> bool:
    """True si parece un EAN/UPC pero el dígito de control no cuadra (posible error al digitar)."""
    if not code.isdigit() or len(code) not in (8, 12, 13, 14):
        return False
    d = [int(c) for c in code.zfill(14)]
    total = sum(n * (3 if i % 2 == 0 else 1) for i, n in enumerate(d[:-1]))
    return (10 - total % 10) % 10 != d[-1]


def find_by_code(db: Session, code: str, only_active=True) -> Product | None:
    """Busca por código de barras (exacto y luego equivalentes: con o sin ceros a la izquierda)."""
    code = (code or "").strip()
    if not code:
        return None
    rows = db.scalars(select(Product).where(Product.barcode.in_(barcode_variants(code)))).all()
    if only_active:
        rows = [p for p in rows if p.active]
    return next((p for p in rows if p.barcode == code), rows[0] if rows else None)


def next_sku(db: Session, cat: Category, taken: set[str] | None = None) -> str:
    """Referencia interna de la base de datos. No se muestra en pantalla ni se usa para buscar."""
    while True:
        sku = f"{cat.code}-{cat.next_seq:03d}"
        cat.next_seq += 1
        used = sku in taken if taken is not None else db.scalar(select(Product.id).where(Product.sku == sku))
        if not used:
            if taken is not None:
                taken.add(sku)
            return sku


# ───────────── categorías ─────────────
NO_CATEGORY = 0  # número interno de «Sin categoría»: existe siempre y no se puede editar ni borrar


def uncategorized(db: Session) -> Category:
    c = db.scalar(select(Category).where(Category.code == NO_CATEGORY))
    if not c:
        # si alguien ya había creado una con ese nombre, se usa esa misma
        c = next((x for x in db.scalars(select(Category)) if text_key(x.name) == "sin categoria"), None) or Category(next_seq=1)
        c.code, c.name = NO_CATEGORY, "Sin categoría"
        db.add(c)
        db.flush()
    return c


def next_category_code(used: set[int]) -> int:
    """Número interno único de la categoría (no se muestra)."""
    code = next((n for n in [*range(100, 10000, 100), *range(101, 10000)] if n not in used), None)
    if code is None:
        raise ValueError("Hay demasiadas categorías")
    used.add(code)
    return code


def check_new_category(name: str, known: list[str]) -> tuple[str | None, str | None]:
    """(error, aviso) para una categoría que se va a crear desde Excel."""
    if len(name) > 80:
        return "El nombre de la categoría es muy largo (máximo 80 letras)", None
    if not re.search(r"[^\W\d_]", name):
        return f"«{name}» no es un nombre de categoría", None
    by_key = {text_key(k): k for k in known}
    close = difflib.get_close_matches(text_key(name), by_key, n=1, cutoff=0.86)
    return None, f"Se parece a «{by_key[close[0]]}»: revisa que no sea la misma" if close else None


def analyze_categories(db: Session, data: bytes) -> list[dict]:
    """Lee un Excel de categorías (una por fila; el título es opcional)."""
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ValueError("No pude abrir el archivo. Debe ser un Excel .xlsx")
    ws = wb.worksheets[0]
    ws.reset_dimensions()
    known = {text_key(c.name): c.name for c in db.scalars(select(Category))}
    seen: dict[str, int] = {}
    col, out, started = 0, [], False
    for n, row in enumerate(ws.iter_rows(values_only=True), 1):
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        if not started:
            started = True
            keys = [_header_key(c) for c in row]
            head = next((h for h in ("categoria", "categorias", "nombre", "nombre de la categoria", "nombre categoria")
                         if h in keys), None)
            if head:
                col = keys.index(head)
                continue
        value = row[col] if col < len(row) else None
        name = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
        item = dict(row=n, name=name, action="crear", messages=[])
        out.append(item)
        key = text_key(name)
        if not name:
            item.update(action="error", messages=["Falta el nombre"])
        elif key in known:
            item.update(action="omitir", messages=["Ya existe"])
        elif key in seen:
            item.update(action="omitir", messages=[f"Repetida (fila {seen[key]})"])
        else:
            error, note = check_new_category(name, [*known.values(), *(i["name"] for i in out[:-1] if i["action"] == "crear")])
            if error:
                item.update(action="error", messages=[error])
            else:
                seen[key] = n
                item["messages"] = [note] if note else []
        if len(out) > 1000:
            raise ValueError("Máximo 1000 categorías por archivo")
    if not out:
        raise ValueError("El Excel no tiene categorías")
    return out


def categories_template():
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Categorías"
    c = ws.cell(1, 1, "Categoría")
    c.font = Font(bold=True, color="FFFFFF")
    c.fill = PatternFill("solid", fgColor="D42F6D")
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.column_dimensions["A"].width = 40
    ws.freeze_panes = "A2"
    return wb


# ───────────── lectura del Excel ─────────────
COLUMNS = {
    "barcode": ["codigo de barras", "codigo barras", "cod de barras", "cod barras", "codigo de barra", "barcode", "ean",
                "upc", "gtin", "codigo del producto", "codigo producto", "codigo de fabrica", "codigo fabrica",
                "codigo qr", "codigo", "cod"],
    "name": ["nombre del producto", "nombre producto", "nombre", "producto", "articulo", "descripcion", "detalle"],
    "size": ["gramaje", "gramaje contenido", "gramaje o contenido", "contenido", "contenido neto", "tamano",
             "presentacion", "peso", "medida", "gramos", "ml"],
    "category": ["categoria", "codigo categoria", "linea"],
    "supplier": ["proveedor", "distribuidor", "laboratorio"],
    "cost": ["costo", "costo unitario", "precio costo", "precio de costo", "precio proveedor", "precio compra",
             "precio de compra", "valor compra", "costo proveedor"],
    "price": ["precio venta", "precio de venta", "precio publico", "pvp", "valor venta", "venta", "precio",
              "precio unitario", "valor"],
    "stock": ["stock", "cantidad", "cant", "existencias", "existencia", "stock actual", "stock inicial",
              "inventario", "unidades"],
    "min_stock": ["stock minimo", "minimo", "cantidad minima", "min"],
}


def _header_key(v) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _plain(str(v or ""))).strip()


def _find_header(rows):
    for idx, row in enumerate(rows[:15]):
        keys = [_header_key(c) for c in row]
        cols = {}
        for field, aliases in COLUMNS.items():
            for a in aliases:
                if a in keys and keys.index(a) not in cols.values():
                    cols[field] = keys.index(a)
                    break
        if "name" in cols and len(cols) >= 2:
            return idx, cols
    return None


def read_rows(data: bytes) -> list[dict]:
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ValueError("No pude abrir el archivo. Debe ser un Excel .xlsx")
    for ws in wb.worksheets:
        ws.reset_dimensions()
        rows = []
        for r in ws.iter_rows(values_only=True):
            rows.append(r)
            if len(rows) > MAX_IMPORT_ROWS * 2:
                break
        found = _find_header(rows)
        if not found:
            continue
        idx, cols = found
        out = []
        for n, row in enumerate(rows[idx + 1:], start=idx + 2):
            if all(c is None or str(c).strip() == "" for c in row):
                continue
            out.append({"row": n, **{f: (row[i] if i < len(row) else None) for f, i in cols.items()}})
        if len(out) > MAX_IMPORT_ROWS:
            raise ValueError(f"Máximo {MAX_IMPORT_ROWS} productos por archivo. Divídelo en varios")
        if not out:
            raise ValueError("El Excel tiene los títulos pero ningún producto")
        return out
    raise ValueError("No encontré los títulos de las columnas. Debe haber al menos «Nombre» y «Precio venta» "
                     "(descarga la plantilla)")


def _number(v, what: str, limit: int) -> int | None:
    """Entiende 12500, '12.500', '$ 12.500', '12,500.00'. Vacío → None."""
    if v is None or isinstance(v, bool) or str(v).strip() == "":
        return None
    if isinstance(v, (int, float)):
        n = float(v)
    else:
        s = re.sub(r"(?i)cop|\$|\s", "", str(v))
        if not re.fullmatch(r"-?\d[\d.,]*", s):
            raise ValueError(f"{what} no es un número: «{str(v)[:30]}»")
        if re.fullmatch(r"-?\d{1,3}([.,]\d{3})+", s):
            s = re.sub(r"[.,]", "", s)                       # 12.500 / 1,250,000
        elif m := re.fullmatch(r"(-?[\d.,]*\d)[.,](\d{1,2})", s):
            s = re.sub(r"[.,]", "", m.group(1)) + "." + m.group(2)  # 12.500,00
        else:
            s = re.sub(r"[.,]", "", s)
        n = float(s)
    if n != n or n < 0 or n > limit:
        raise ValueError(f"{what} fuera de rango")
    if what.startswith("Stock") and n != int(n):
        raise ValueError(f"{what} debe ser un número entero")
    return int(round(n))


# ───────────── análisis del lote ─────────────
MODES = ("omitir", "sumar", "actualizar")


def analyze(db: Session, rows: list[dict], default_cat: Category | None, default_min: int, mode: str,
            create_categories: bool = False) -> list[dict]:
    """Revisa cada fila y decide qué se hará con ella, sin guardar nada."""
    products = db.scalars(select(Product)).all()
    by_code = {barcode_key(p.barcode): p for p in products if p.barcode}
    by_name: dict[str, list[Product]] = {}
    for p in products:
        by_name.setdefault(text_key(product_label(p)), []).append(p)
    uncategorized(db)
    cats = db.scalars(select(Category)).all()
    cat_index = {str(c.code): c for c in cats} | {text_key(c.name): c for c in cats}
    no_cat = next(c for c in cats if c.code == NO_CATEGORY)
    new_cats: dict[str, tuple[Category | None, str | None, str | None]] = {}  # aún sin guardar
    seen_code: dict[str, int] = {}
    seen_name: dict[str, int] = {}
    seen_product: dict[int, int] = {}
    out = []

    for r in rows:
        name = re.sub(r"\s+", " ", str(r.get("name") or "")).strip()
        raw_size = r.get("size")
        if isinstance(raw_size, float) and raw_size.is_integer():
            raw_size = int(raw_size)
        item = dict(row=r["row"], name=name, size=norm_size(raw_size), barcode=None, category=None, supplier="",
                    cost=None, price=None, stock=0, min_stock=default_min, action="error", messages=[], product=None)
        out.append(item)
        errors, notes = [], []
        if not name:
            errors.append("Falta el nombre")
        elif len(name) > 150:
            errors.append("El nombre es muy largo (máximo 150 letras)")
        if item["size"].replace(".", "").replace(",", "").isdigit():
            notes.append("El gramaje no dice la unidad (g, ml…)")
        try:
            item["barcode"] = clean_barcode(r.get("barcode"))
        except ValueError as e:
            errors.append(str(e))
        for field, what, limit in (("cost", "Costo", MAX_MONEY), ("price", "Precio", MAX_MONEY),
                                   ("stock", "Stock", MAX_QTY), ("min_stock", "Stock mínimo", MAX_QTY)):
            try:
                n = _number(r.get(field), what, limit)
                if n is not None:
                    item[field] = n
            except ValueError as e:
                errors.append(str(e))

        raw_cat = r.get("category")
        if isinstance(raw_cat, float) and raw_cat.is_integer():
            raw_cat = int(raw_cat)
        cat_txt = str(raw_cat or "").strip()
        item["_cat_given"] = bool(cat_txt)
        item["category"] = cat_index.get(cat_txt) or cat_index.get(text_key(cat_txt)) if cat_txt else (default_cat or no_cat)
        if cat_txt and not item["category"]:
            cat_name = re.sub(r"\s+", " ", cat_txt)
            if create_categories:
                ck = text_key(cat_name)
                if ck not in new_cats:
                    bad, warn = check_new_category(cat_name, [c.name for c in cats] + [v[0].name for v in new_cats.values() if v[0]])
                    new_cats[ck] = (None if bad else Category(name=cat_name, next_seq=1), bad, warn)
                item["category"], bad, warn = new_cats[ck]
                if not bad:
                    notes.append("Categoría nueva" + (f". {warn}" if warn else ""))
            if not item["category"]:  # no se pierde la fila: queda por organizar desde la página
                item["category"], item["_cat_given"] = no_cat, False
                _, warn = check_new_category(cat_name, [c.name for c in cats if c.code != NO_CATEGORY])
                notes.append(f"La categoría «{cat_name[:80]}» no existe: queda sin categoría"
                             + (f". {warn.split(':')[0]}" if warn else ""))
        item["supplier"] = re.sub(r"\s+", " ", str(r.get("supplier") or "")).strip()[:120]

        code, key = item["barcode"], text_key(full_name(name, item["size"]))
        if code:
            ck = barcode_key(code)
            if ck in seen_code:
                errors.append(f"Código repetido en el Excel (fila {seen_code[ck]})")
            seen_code.setdefault(ck, r["row"])
            if bad_check_digit(code):
                notes.append("Revisa el código: el último dígito no cuadra")
        elif name:
            if key in seen_name:
                errors.append(f"Producto sin código repetido en el Excel (fila {seen_name[key]}). "
                              "Si son distintos, diferéncialos por nombre o gramaje")
            seen_name.setdefault(key, r["row"])

        # ¿Ya existe? Primero por código; si no, por nombre + gramaje.
        existing = by_code.get(barcode_key(code)) if code else None
        if not existing and name and not errors:
            same = by_name.get(key, [])
            if code:
                same = [p for p in same if not p.barcode]   # mismo producto al que aún no le habían puesto código
            if len(same) == 1:
                existing = same[0]
            elif len(same) > 1:
                errors.append("Hay varios productos guardados con ese nombre y gramaje. Agrega el código de barras")
        if existing and not errors:
            if existing.id in seen_product:
                errors.append(f"Es el mismo producto de la fila {seen_product[existing.id]}")
            seen_product.setdefault(existing.id, r["row"])

        if not errors and not existing:
            if not item["price"]:
                errors.append("Falta el precio de venta")
        if item["price"] and item["cost"] and item["cost"] > item["price"]:
            notes.append("El costo es mayor que el precio de venta")

        if errors:
            item["messages"] = errors + notes
            continue
        item["product"] = existing
        if not existing:
            item["action"] = "crear"
        else:
            item["action"] = mode
            notes.insert(0, f"Ya existe: {product_label(existing)}")
            if code and text_key(product_label(existing)) != key:
                notes.append("Mismo código pero con otro nombre: verifica")
            if code and not existing.barcode:
                notes.append("No tenía código" + (": elige «Actualizar datos» para asignárselo" if mode == "omitir"
                                                  else "; se le asigna este"))
            if not existing.active and mode != "omitir":
                notes.append("Estaba inactivo y se activará")
        item["messages"] = notes
    return out


def supplier_for(db: Session, name: str, cache: dict[str, Supplier]) -> Supplier | None:
    """Vincula el proveedor por nombre; si no existe lo crea."""
    if not name:
        return None
    if not cache:
        for s in db.scalars(select(Supplier)):
            cache.setdefault(text_key(s.name), s)
    k = text_key(name)
    if k not in cache:
        s = Supplier(name=name)
        db.add(s)
        db.flush()
        cache[k] = s
    return cache[k]


def template_xlsx(categories: list[Category]):
    """Plantilla con la columna de código en formato Texto para que Excel no dañe los números."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    ws = wb.active
    ws.title = "Productos"
    heads = [("Código de barras", 20), ("Nombre", 38), ("Gramaje", 14), ("Categoría", 24), ("Proveedor", 24),
             ("Costo", 12), ("Precio venta", 14), ("Stock", 10), ("Stock mínimo", 14)]
    for i, (h, w) in enumerate(heads, 1):
        c = ws.cell(1, i, h)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="D42F6D")
        c.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[c.column_letter].width = w
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"
    for r in range(2, 1002):
        ws.cell(r, 1).number_format = "@"
        ws.cell(r, 3).number_format = "@"
        for col in (6, 7):
            ws.cell(r, col).number_format = "#,##0"

    info = wb.create_sheet("Instrucciones")
    info.column_dimensions["A"].width = 24
    info.column_dimensions["B"].width = 90
    lines = [
        ("Cómo llenar la hoja Productos", ""),
        ("Código de barras", "El número que sale debajo de las barras del empaque. Párate en la celda y pásale el lector. "
                             "Si el producto no tiene código, déjala vacía: se busca por nombre."),
        ("Nombre", "Obligatorio. Ej.: Shampoo Profesional"),
        ("Gramaje", "Ej.: 250 g, 500 ml, 1 L, 12 und. Diferencia el mismo producto en tamaños distintos: "
                    "cada tamaño va en su propia fila."),
        ("Categoría", "Opcional. Elígela de la lista. Si la dejas vacía o no existe, el producto sube sin categoría "
                      "y se la pones después desde la página."),
        ("Proveedor", "Opcional. Si no existe, se crea."),
        ("Costo", "Lo que te cobra el proveedor. Opcional, pero sin él la ganancia sale inflada."),
        ("Precio venta", "Obligatorio para productos nuevos."),
        ("Stock", "Unidades que tienes hoy."),
        ("Stock mínimo", "Opcional. Con esa cantidad o menos, el sistema avisa que hay que surtir."),
        ("", ""),
        ("Categorías disponibles", ""),
    ]
    for a, b in lines + [("", c.name) for c in categories]:
        info.append([a, b])
    for row in info.iter_rows():
        row[0].font = Font(bold=True, color="AD2057")
        row[0].alignment = Alignment(vertical="top", horizontal="left")
        row[1].alignment = Alignment(wrap_text=True, vertical="top")
    if categories:
        first = len(lines) + 1
        dv = DataValidation(type="list", formula1=f"Instrucciones!$B${first}:$B${first + len(categories) - 1}",
                            allow_blank=True, showErrorMessage=False)
        ws.add_data_validation(dv)
        dv.add("D2:D1001")
    return wb

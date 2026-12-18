"""Prueba el flujo completo: carga masiva, lector, venta y stock.   Uso:  pytest   (desde backend/)
Usa una base temporal; con TEST_DATABASE_URL se puede correr contra un PostgreSQL VACÍO."""
import io
import os
import tempfile

os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tempfile.mkdtemp()}/t.db"
os.environ.update(SEED_DEMO="0", ADMIN_PASSWORD="admin123", SELLER_PASSWORD="vende123", SECRET_KEY="x" * 40)

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from PIL import Image

from app.catalog import _number, bad_check_digit, clean_barcode, full_name, norm_size, text_key
from main import app


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as cl:
        t = cl.post("/api/auth/login", json=dict(username="admin", password="admin123")).json()["token"]
        cl.headers["Authorization"] = "Bearer " + t
        yield cl


def xlsx(*rows, head=("Código de barras", "Nombre", "Gramaje", "Categoría", "Proveedor", "Costo", "Precio venta", "Stock", "Stock mínimo")):
    wb = Workbook()
    wb.active.append(head)
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def imp(c, data, **form):
    return c.post("/api/products/import", files={"file": ("p.xlsx", data)}, data=form)


def test_reglas():
    assert norm_size("500ML") == "500 ml" and norm_size("250 grs") == "250 g" and norm_size("1 Litro") == "1 L"
    assert norm_size("12 x 10ml") == "12 x 10 ml"
    assert text_key("Champú 500ML") == text_key("champu 500 ml")
    assert text_key("Gel 250 g") != text_key("Gel 500 g")
    assert full_name("Cera Miel 500g", "500 g") == "Cera Miel 500g"
    assert full_name("Cera 1500 ml", "500 ml") == "Cera 1500 ml 500 ml"
    assert clean_barcode(7702045123456.0) == "7702045123456"
    assert clean_barcode(" 770 2045 ") == "7702045" and clean_barcode("sin código") is None and clean_barcode("") is None
    for bad in ("7.70205E+12", 12.5, "12", "ab cd ef"):
        with pytest.raises(ValueError):
            clean_barcode(bad)
    assert not bad_check_digit("4006381333931") and bad_check_digit("4006381333932")
    for v, n in (("$ 12.500", 12500), ("12,500", 12500), ("12.500,00", 12500), ("1.250.000", 1250000), (12500, 12500), ("", None)):
        assert _number(v, "Precio", 10 ** 8) == n


def test_carga_lector_y_venta(c):
    data = xlsx(
        ("4006381333931", "Shampoo Keratina", "250ml", "Cabello y Capilar", "Capilar Total", 9000, "$ 15.000", 10, 2),
        (7702045123455, "Shampoo Keratina", "500ml", 300, "Capilar Total", 16000, 28000, 5, 2),
        (12345678905, "Crema Americana", "100 g", None, "", 5000, 9000, 4, 1),          # UPC 012345678905 sin el cero
        (None, "Lima de uñas", None, "Esmaltes y Uñas", "", 500, 2000, 20, 5),
        ("", "Algodón", "50 g", None, "", 900, 2500, 8, 3),
        ("", "Algodón", "100 g", None, "", 1500, 4000, 8, 3),
        ("4006381333931", "Repetido", "", None, "", 1, 2, 1, 1),
        ("", "Sin precio", "", None, "", 1, None, 1, 1),
        ("7.70205E+12", "Código dañado", "", None, "", 1, 2, 1, 1),
        ("", "Otra cosa", "", "No existe", "", 1, 2, 1, 1),
    )
    cat = next(x["id"] for x in c.get("/api/categories").json() if x["name"] == "Depilación y Cejas")
    r = imp(c, data, category_id=cat, dry_run="true").json()
    assert r["counts"]["crear"] == 7 and r["counts"]["error"] == 3 and r["uncategorized"] == 1, r
    assert (r["with_code"], r["without_code"]) == (3, 4)
    assert c.get("/api/products").json() == []                       # revisar no guarda
    r = imp(c, data, category_id=cat).json()
    assert r["ok"] == 7
    assert len(c.get("/api/products").json()) == 7
    assert c.get("/api/products?q=Otra cosa").json()[0]["category"] == "Sin categoría"
    r = imp(c, data, category_id=cat).json()                         # subirlo dos veces no duplica
    assert r["ok"] == 0 and r["counts"]["omitir"] == 7
    assert len(c.get("/api/products").json()) == 7

    code = lambda s: c.get("/api/products/code/" + s)
    p250, p500 = code("4006381333931").json(), code("7702045123455").json()
    assert (p250["size"], p250["price"], p250["stock"], p250["category"]) == ("250 ml", 15000, 10, "Cabello y Capilar")
    assert (p500["size"], p500["price"]) == ("500 ml", 28000)
    assert code("012345678905").json()["name"] == "Crema Americana"   # el lector sí manda el cero
    assert code("9999999999999").status_code == 404
    assert len(c.get("/api/products?q=algod").json()) == 2

    assert c.post("/api/sales", json=dict(items=[dict(product_id=p250["id"], qty=1)], method="efectivo")).status_code == 400
    c.post("/api/cash/open", json=dict(base=50000))
    s = c.post("/api/sales", json=dict(items=[dict(product_id=p250["id"], qty=2), dict(product_id=p500["id"], qty=1)],
                                       method="efectivo", received=60000))
    assert s.status_code == 200, s.text
    s = s.json()
    assert s["total"] == 58000 and s["change"] == 2000
    assert [i["name"] for i in s["items"]] == ["Shampoo Keratina 250 ml", "Shampoo Keratina 500 ml"]
    assert code("4006381333931").json()["stock"] == 8 and code("7702045123455").json()["stock"] == 4
    assert c.post("/api/sales", json=dict(items=[dict(product_id=p500["id"], qty=9)], method="nequi")).status_code == 400
    assert c.get(f"/api/sales/{s['id']}/receipt.pdf").content[:4] == b"%PDF"
    assert c.post(f"/api/sales/{s['id']}/void").status_code == 200
    assert code("4006381333931").json()["stock"] == 10

    more = xlsx(("4006381333931", "Shampoo Keratina", "250 ml", None, "", 9500, 16000, 12, None),
                ("7701234567897", "Lima de uñas", None, None, "", None, None, 5, None))
    r = imp(c, more, mode="sumar").json()
    assert r["counts"]["sumar"] == 2, r
    p = code("4006381333931").json()
    assert (p["stock"], p["price"], p["cost"]) == (22, 16000, 9500)
    lima = code("7701234567897").json()                               # le asigna el código que no tenía
    assert lima["name"] == "Lima de uñas" and lima["stock"] == 25 and lima["price"] == 2000


def test_categorias(c):
    r = c.post("/api/categories", json=dict(name="Maquillaje"))
    assert r.status_code == 200 and "next_sku" not in r.json()
    assert c.post("/api/categories", json=dict(name="maquillaje ")).status_code == 400
    assert c.put(f"/api/categories/{r.json()['id']}", json=dict(name="Maquillaje y Rostro")).json()["name"] == "Maquillaje y Rostro"


def test_categorias_masivas(c):
    data = xlsx(("Esmaltes Semi Ojo Gato",), ("Pestañas",), ("esmaltes y uñas",), ("pestanas",),
                ("Esmalte Semi Ojo Gato",), (123,), head=("Categoría",))
    send = lambda d, **f: c.post("/api/categories/import", files={"file": ("c.xlsx", d)}, data=f)
    before = len(c.get("/api/categories").json())
    r = send(data, dry_run="true").json()
    assert [x["action"] for x in r["rows"]] == ["crear", "crear", "omitir", "omitir", "crear", "error"], r
    assert "Se parece" in r["rows"][4]["messages"][0]
    assert len(c.get("/api/categories").json()) == before
    assert send(data).json()["counts"]["crear"] == 3
    assert len(c.get("/api/categories").json()) == before + 3
    assert send(data).json()["counts"]["crear"] == 0
    assert send(xlsx(("Uno a",), head=("Pelucas",))).json()["counts"]["crear"] == 2      # sin títulos
    # al importar productos también se crean las que falten, solo si se pide y solo las de filas buenas
    p = xlsx(("", "Gel X", "15 ml", "Geles UV", "", 1, 2000, 1, 1), ("", "Gel Y", "15 ml", "geles uv", "", 1, 2000, 1, 1),
             ("", "Gel Z", "", "Otra Nueva", "", 1, None, 1, 1))
    r = imp(c, p, dry_run="true").json()
    assert r["counts"]["error"] == 1 and r["uncategorized"] == 2 and r["new_categories"] == []
    r = imp(c, p, create_categories="true", dry_run="true").json()
    assert r["new_categories"] == ["Geles UV"] and r["counts"]["crear"] == 2
    assert "Geles UV" not in [x["name"] for x in c.get("/api/categories").json()]
    assert imp(c, p, create_categories="true").json()["ok"] == 2
    names = [x["name"] for x in c.get("/api/categories").json()]
    assert names.count("Geles UV") == 1 and "Otra Nueva" not in names
    r = imp(c, xlsx(("", "Gel X", "15 ml", "Pestañas", "", 1, 3000, 9, 1)), mode="actualizar", create_categories="true").json()
    g = c.get("/api/products?q=Gel X").json()[0]
    assert (g["category"], g["price"], g["stock"]) == ("Pestañas", 3000, 1)


def test_organizar_y_eliminar(c):
    cats = lambda: {x["name"]: x for x in c.get("/api/categories").json()}
    prods = lambda q: c.get("/api/products?all=1&q=" + q).json()
    rows = [("", f"Orden {i}", "", "Categoria mal escrita", "Prov X", 100, 1000, 5, 1) for i in range(4)]
    assert imp(c, xlsx(*rows)).json()["uncategorized"] == 4
    ids = [p["id"] for p in prods("Orden")]
    c.post("/api/categories", json=dict(name="Temporal"))
    sin, tmp = cats()["Sin categoría"], cats()["Temporal"]
    assert sin["system"] and sin["products"] >= 4
    assert c.post("/api/products/bulk/category", json=dict(ids=ids[:3], category_id=tmp["id"])).json()["updated"] == 3
    assert [p["category"] for p in prods("Orden")].count("Temporal") == 3
    # volver a subir el Excel con la categoría mala no desordena lo ya organizado
    imp(c, xlsx(*rows), mode="actualizar")
    assert [p["category"] for p in prods("Orden")].count("Temporal") == 3
    assert c.delete(f"/api/categories/{tmp['id']}").json()["moved"] == 3
    assert "Temporal" not in cats() and len(prods("Orden")) == 4
    assert c.delete(f"/api/categories/{sin['id']}").status_code == 400
    assert c.put(f"/api/categories/{sin['id']}", json=dict(name="X")).status_code == 400
    # uno con venta no se borra, se desactiva; los demás sí
    abierta = bool(c.get("/api/cash/current").json())
    if not abierta:
        c.post("/api/cash/open", json=dict(base=0))
    v = c.post("/api/sales", json=dict(items=[dict(product_id=ids[0], qty=1)], method="nequi")).json()
    total = c.get("/api/reports/summary").json()["total"]
    assert c.post("/api/products/bulk/delete", json=dict(ids=ids)).json() == dict(deleted=3, deactivated=1)
    assert [(p["id"], p["active"]) for p in prods("Orden")] == [(ids[0], False)]
    assert c.get("/api/reports/summary").json()["total"] == total
    assert c.get(f"/api/sales/{v['id']}").json()["items"][0]["name"] == "Orden 0"
    c.post(f"/api/sales/{v['id']}/void")
    # caja: borrar una salida y corregir la base
    b0 = c.get("/api/cash/current").json()
    m = c.post("/api/cash/movements", json=dict(kind="gasto", amount=7000)).json()["movements"][0]
    assert c.delete(f"/api/cash/movements/{m['id']}").json()["efectivo_esperado"] == b0["efectivo_esperado"]
    assert c.put("/api/cash/base", json=dict(base=b0["base"] + 1000)).json()["efectivo_esperado"] == b0["efectivo_esperado"] + 1000
    c.put("/api/cash/base", json=dict(base=b0["base"]))
    if not abierta:
        c.post("/api/cash/close", json=dict(counted_cash=0))
    s = next(x for x in c.get("/api/suppliers").json() if x["name"] == "Prov X")
    assert c.delete(f"/api/suppliers/{s['id']}").status_code == 200
    u = c.post("/api/users", json=dict(username="error", full_name="E", password="123456")).json()
    assert c.delete(f"/api/users/{u['id']}").json()["deleted"] is True
    yo = c.get("/api/auth/me").json()
    assert c.delete(f"/api/users/{yo['id']}").status_code == 400
    h = {"Authorization": "Bearer " + c.post("/api/auth/login", json=dict(username="vendedor", password="vende123")).json()["token"]}
    for url in (f"/api/categories/{sin['id']}", f"/api/users/{yo['id']}", "/api/suppliers/1", "/api/cash/movements/1"):
        assert c.delete(url, headers=h).status_code == 403
    assert c.post("/api/products/bulk/delete", headers=h, json=dict(ids=[1])).status_code == 403


def test_producto_manual(c):
    cat = c.get("/api/categories").json()[0]["id"]
    new = lambda **k: c.post("/api/products", json=dict(category_id=cat, price=5000, stock=3) | k)
    a = new(name="Esmalte Nude", size="10ML", barcode="7700000000017").json()
    assert a["size"] == "10 ml"
    assert new(name="Esmalte Nude", size="15 ml").status_code == 200              # otro tamaño, sin código
    assert new(name="esmalte nude", size="15ml").status_code == 400               # repetido
    assert new(name="Otro", barcode="7700000000017").status_code == 400           # código repetido
    assert c.post(f"/api/products/{a['id']}/set-active", json=dict(active=False)).json()["active"] is False
    assert c.get("/api/products/code/7700000000017").status_code == 404
    assert c.post(f"/api/products/{a['id']}/set-active", json=dict(active=True)).status_code == 200
    b = io.BytesIO()
    Image.new("RGBA", (2000, 1000), (255, 0, 0, 120)).save(b, "PNG")
    url = c.post(f"/api/products/{a['id']}/image", files={"file": ("a.png", b.getvalue(), "image/png")}).json()["image"]
    assert Image.open(io.BytesIO(c.get(url).content)).size == (600, 300)
    assert c.post(f"/api/products/{a['id']}/image", files={"file": ("a.png", b"x", "image/png")}).status_code == 400
    assert c.post("/api/inventory/entry", json=dict(product_id=a["id"], qty=7)).json()["stock"] == 10
    assert c.post("/api/inventory/adjust", json=dict(product_id=a["id"], new_stock=4)).json()["stock"] == 4


def test_plantilla_sirve_para_importar(c):
    wb = load_workbook(io.BytesIO(c.get("/api/products/import/template.xlsx").content))
    ws = wb["Productos"]
    assert ws["A2"].number_format == "@"
    for i, v in enumerate(("0770000000123", "Tónico", "120 ml", "Cabello y Capilar", "Prov", 1000, 3000, 2, 1), 1):
        ws.cell(2, i, v)
    b = io.BytesIO()
    wb.save(b)
    r = imp(c, b.getvalue()).json()
    assert r["ok"] == 1 and len(r["rows"]) == 1
    assert imp(c, b"no es excel").status_code == 400
    assert imp(c, xlsx((1, 2), head=("a", "b"))).status_code == 400


def test_reportes_y_permisos(c):
    for u in ("/reports/dashboard", "/reports/summary", "/reports/pdf", "/export/sales.xlsx", "/export/inventory.xlsx",
              "/export/order.xlsx", "/backup.json", "/audit", "/inventory/movements", "/inventory/reorder", "/cash/sessions",
              "/alerts/low-stock-whatsapp", "/inventory/entries", "/sales"):
        assert c.get("/api" + u).status_code == 200, u
    t = c.post("/api/auth/login", json=dict(username="vendedor", password="vende123")).json()["token"]
    h = {"Authorization": "Bearer " + t}
    assert "cost" not in c.get("/api/products", headers=h).json()[0]
    assert c.post("/api/products/import", files={"file": ("p.xlsx", b"x")}, headers=h).status_code == 403
    u = c.post("/api/users", json=dict(username="ana", full_name="Ana", role="vendedor", password="secreta1"))
    assert u.status_code == 200
    r = c.put(f"/api/users/{u.json()['id']}", json=dict(username="ana", full_name="Ana", role="vendedor", password="nueva123"))
    assert r.status_code == 200
    assert c.post("/api/auth/login", json=dict(username="ana", password="nueva123")).status_code == 200
    assert c.post("/api/cash/close", json=dict(counted_cash=50000)).json()["diferencia"] == 0
    for _ in range(8):
        c.post("/api/auth/login", json=dict(username="nadie", password="x"))
    assert c.post("/api/auth/login", json=dict(username="nadie", password="x")).status_code == 429

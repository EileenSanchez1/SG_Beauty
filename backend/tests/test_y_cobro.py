"""Reglas de cobro: descuento a toda la venta, cliente lista 5 %, Addi/Sistecrédito +10 %, tarjeta +6 %."""
from tests.test_flujo import c, imp, xlsx  # noqa: F401


def test_descuentos_y_recargos(c):  # noqa: F811
    if not c.get("/api/cash/current").json():
        c.post("/api/cash/open", json=dict(base=0))
    p = c.post("/api/products", json=dict(name="Cobro A", price=100000, cost=60000, stock=100)).json()
    q = c.post("/api/products", json=dict(name="Cobro B", price=50000, cost=20000, stock=100)).json()
    items = [dict(product_id=p["id"], qty=1), dict(product_id=q["id"], qty=2)]     # 200.000
    caja0, r0 = c.get("/api/cash/current").json(), c.get("/api/reports/summary").json()

    def vender(method, total, discount=0, reason="", **kw):
        r = c.post("/api/sales", json=dict(items=items, method=method, discount=discount, discount_reason=reason, expected_total=total, **kw))
        assert r.status_code == 200, r.text
        s = r.json()
        assert s["total"] == total == s["subtotal"] - s["discount"] + s["finance_fee"]
        return s

    assert vender("efectivo", 185000, 15000, "Promoción")["discount"] == 15000        # una sola vez, no por producto
    assert vender("nequi", 190000, 10000, "Cliente lista")["discount"] == 10000       # 5 %
    s = vender("addi", 220000)
    assert (s["finance_fee"], s["finance_rate"]) == (20000, 10)
    vender("sistecredito", 209000, 10000, "Cliente lista")                            # 190.000 + 10 %
    vender("tarjeta", 212000)
    s = vender("tarjeta", 196100, 15000, "Ajuste")                                    # 185.000 + 6 %
    assert (s["finance_fee"], s["finance_rate"]) == (11100, 6)
    for m in ("efectivo", "nequi", "daviplata", "qr"):
        vender(m, 200000)
    # el servidor calcula el 5 % aunque le manden otro valor
    bad = dict(items=items, method="nequi", discount=99999, discount_reason="Cliente lista")
    assert c.post("/api/sales", json=bad | dict(expected_total=100001)).status_code == 409
    assert c.post("/api/sales", json=bad).json()["total"] == 190000
    assert c.post("/api/sales", json=dict(items=items, method="nequi", discount=5000)).status_code == 400      # sin motivo

    caja, r = c.get("/api/cash/current").json(), c.get("/api/reports/summary").json()
    assert caja["efectivo_esperado"] - caja0["efectivo_esperado"] == 185000 + 200000
    assert caja["by_method"]["tarjeta"] - caja0["by_method"]["tarjeta"] == 212000 + 196100
    dif = lambda k: r[k] - r0[k]
    assert dif("surcharges") == 20000 + 19000 + 12000 + 11100
    assert dif("total") == dif("gross") - dif("discounts") + dif("surcharges") + dif("taxes")
    assert dif("profit") == 11 * 100000 - dif("discounts")                            # el recargo no se cuenta como ganancia
    assert c.get(f"/api/sales/{s['id']}/receipt.pdf").content[:4] == b"%PDF"
    assert c.get("/api/reports/pdf").status_code == 200 == c.get("/api/export/sales.xlsx").status_code

    # cambiar el porcentaje no altera las ventas ya hechas
    assert c.put("/api/settings", json=dict(card_surcharge="abc")).status_code == 400
    c.put("/api/settings", json=dict(card_surcharge="0", list_discount="7,5"))
    vender("tarjeta", 200000)
    vender("nequi", 185000, 15000, "Cliente lista")
    assert c.get(f"/api/sales/{s['id']}").json()["finance_fee"] == 11100
    c.put("/api/settings", json=dict(card_surcharge="6", list_discount="5"))


def test_poner_codigo_despues(c):  # noqa: F811
    imp(c, xlsx(("", "Luego A", "10 ml", "", "Pv", 700, 1500, 4, 1), ("", "Luego B", "10 ml", "", "Pv", 700, 1500, 4, 1)))
    a, b = (next(p for p in c.get("/api/products").json() if p["name"] == n) for n in ("Luego A", "Luego B"))
    r = c.post(f"/api/products/{a['id']}/barcode", json=dict(barcode="7701111111110")).json()
    assert r == a | dict(barcode="7701111111110", origin="fabrica")                    # no cambia nada más
    assert c.get("/api/products/code/7701111111110").json()["id"] == a["id"]
    assert c.post(f"/api/products/{b['id']}/barcode", json=dict(barcode="7701111111110")).status_code == 400   # ya es de otro
    assert c.post(f"/api/products/{b['id']}/barcode", json=dict(barcode="")).status_code == 400


def test_proveedor_desde_excel(c):  # noqa: F811
    rows = xlsx(("", "Prov uno", "", "", "Miracle Nails", 1, 1000, 1, 0), ("", "Prov dos", "", "", "miracle nails", 1, 1000, 1, 0),
                ("", "Prov tres", "", "", "", 1, 1000, 1, 0))
    get = lambda: {p["name"]: p for p in c.get("/api/products?q=Prov ").json()}
    assert imp(c, rows, dry_run="true").json()["no_supplier"] == 1
    r = imp(c, rows).json()
    assert [x["supplier"] for x in r["rows"]] == ["Miracle Nails", "miracle nails", ""]
    g = get()
    assert g["Prov uno"]["supplier"] == g["Prov dos"]["supplier"] == "Miracle Nails" and g["Prov tres"]["supplier"] == ""
    sid = g["Prov uno"]["supplier_id"]
    assert sid and [s["name"].lower() for s in c.get("/api/suppliers").json()].count("miracle nails") == 1
    assert c.post("/api/products/bulk/supplier", json=dict(ids=[g["Prov tres"]["id"]], supplier_id=sid)).json()["updated"] == 1
    assert get()["Prov tres"]["supplier"] == "Miracle Nails"
    otro = c.post("/api/suppliers", json=dict(name="Trendy X")).json()["id"]
    imp(c, xlsx(("", "Prov cuatro", "", "", "", 1, 1000, 1, 0), ("", "Prov cinco", "", "", "Miracle Nails", 1, 1000, 1, 0)), supplier_id=otro)
    assert get()["Prov cuatro"]["supplier"] == "Trendy X" and get()["Prov cinco"]["supplier"] == "Miracle Nails"

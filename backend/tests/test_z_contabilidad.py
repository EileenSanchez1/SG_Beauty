"""Auditoría: cientos de operaciones al azar contra un cuaderno independiente. Todo debe cuadrar peso a peso."""
import random
from collections import defaultdict

from tests.test_flujo import c  # noqa: F401  (cliente con base temporal)


def redondeo(x100):  # centavos → pesos, la mitad hacia arriba
    return (x100 + 50) // 100


def test_todo_cuadra(c):  # noqa: F811
    for seed in range(4):
        rnd = random.Random(seed)
        tax = rnd.choice([0, 19])
        c.put("/api/settings", json=dict(tax_rate=str(tax)))
        cat = c.get("/api/categories").json()[0]
        if c.get("/api/cash/current").json():
            c.post("/api/cash/close", json=dict(counted_cash=0))
        stock, price, cost, moves = {}, {}, {}, defaultdict(list)
        r0 = c.get("/api/reports/summary").json()
        for i in range(6):
            s0, pr = rnd.randint(20, 60), rnd.randint(50, 900) * 50
            co = rnd.randint(1, pr // 100) * 50
            p = c.post("/api/products", json=dict(name=f"Audit {seed}-{i}", category_id=cat["id"], price=pr, cost=co, stock=s0)).json()
            stock[p["id"]], price[p["id"]], cost[p["id"]] = s0, pr, co
            moves[p["id"]].append(s0)
        tot = defaultdict(int)          # acumulado de todas las cajas, para el reporte
        for _ in range(2):              # dos cajas (dos turnos)
            base = rnd.randint(0, 200) * 1000
            assert c.post("/api/cash/open", json=dict(base=base)).status_code == 200
            by, gastos, vivas, n_ok = defaultdict(int), 0, [], 0
            for _ in range(90):
                op = rnd.random()
                if op < .6:
                    items = {pid: rnd.randint(1, 4) for pid in rnd.sample(list(stock), rnd.randint(1, 3))}
                    sub = sum(q * price[k] for k, q in items.items())
                    disc = rnd.choice([0, 0, sub // 20])
                    m = rnd.choice(["efectivo", "nequi", "daviplata", "tarjeta", "qr", "addi", "sistecredito"])
                    net = sub - disc
                    total = net + redondeo(net * tax) + redondeo(net * {"addi": 10, "sistecredito": 10, "tarjeta": 6}.get(m, 0))
                    if all(q <= stock[k] for k, q in items.items()):  # el total de la pantalla debe ser el mismo
                        assert c.post("/api/sales", json=dict(items=[dict(product_id=k, qty=q) for k, q in items.items()], method=m,
                                                              discount=disc, discount_reason="x", expected_total=total + 1)).status_code == 409
                    r = c.post("/api/sales", json=dict(expected_total=total, items=[dict(product_id=k, qty=q) for k, q in items.items()], method=m,
                                                       discount=disc, discount_reason="x", received=total + 5000))
                    if any(q > stock[k] for k, q in items.items()):
                        assert r.status_code == 400
                        continue
                    s = r.json()
                    assert s["total"] == total, (s, net, tax, m)
                    assert s["change"] == (5000 if m == "efectivo" else 0)
                    for k, q in items.items():
                        stock[k] -= q
                        moves[k].append(-q)
                    by[m] += total
                    n_ok += 1
                    vivas.append((s["id"], items, m, total, disc, {k: (price[k], cost[k]) for k in items}))
                elif op < .7 and vivas:
                    sid, items, m, total, _, _ = vivas.pop(rnd.randrange(len(vivas)))
                    assert c.post(f"/api/sales/{sid}/{rnd.choice(['void', 'return'])}").status_code == 200
                    assert c.post(f"/api/sales/{sid}/void").status_code == 400      # no se devuelve dos veces
                    for k, q in items.items():
                        stock[k] += q
                        moves[k].append(q)
                    by[m] -= total
                    n_ok -= 1
                elif op < .8:
                    a = rnd.randint(1, 30) * 1000
                    r = c.post("/api/cash/movements", json=dict(kind=rnd.choice(["cadena", "gasto", "propina"]), amount=a)).json()
                    if rnd.random() < .3:
                        c.delete(f"/api/cash/movements/{r['movements'][0]['id']}" if r["movements"][0]["amount"] == a else "/api/cash/movements/0")
                        if r["movements"][0]["amount"] == a:
                            continue
                    gastos += a
                elif op < .9:
                    k, q = rnd.choice(list(stock)), rnd.randint(1, 20)
                    cost[k] = rnd.randint(1, 100) * 50
                    c.post("/api/inventory/entry", json=dict(product_id=k, qty=q, unit_cost=cost[k]))
                    stock[k] += q
                    moves[k].append(q)
                else:
                    k, q = rnd.choice(list(stock)), rnd.randint(5, 50)
                    c.post("/api/inventory/adjust", json=dict(product_id=k, new_stock=q))
                    moves[k].append(q - stock[k])
                    stock[k] = q
            cur = c.get("/api/cash/current").json()
            esperado = base + by["efectivo"] - gastos
            assert cur["ventas_total"] == sum(by.values()) and cur["n_sales"] == n_ok and cur["gastos"] == gastos
            assert {k: v for k, v in cur["by_method"].items() if v} == {k: v for k, v in by.items() if v}
            assert cur["efectivo_esperado"] == esperado and cur["digital"] == sum(by.values()) - by["efectivo"]
            assert c.get("/api/reports/dashboard").json()["cash"]["efectivo_esperado"] == esperado
            contado = max(0, esperado + rnd.choice([0, 0, -3000, 2000]))
            z = c.post("/api/cash/close", json=dict(counted_cash=contado)).json()
            assert z["diferencia"] == contado - esperado
            if vivas:
                assert c.post(f"/api/sales/{vivas[0][0]}/void").status_code == 400   # caja cerrada no se altera
            tot["total"] += sum(by.values())
            tot["n_sales"] += n_ok
            tot["expenses"] += gastos
            for _, items, _, _, disc, pc in vivas:
                tot["discounts"] += disc
                tot["profit"] += sum(q * (pc[k][0] - pc[k][1]) for k, q in items.items()) - disc
        prods = {p["id"]: p for p in c.get("/api/products").json()}
        for k in stock:
            assert prods[k]["stock"] == stock[k] == sum(moves[k]) and prods[k]["cost"] == cost[k]
            hist = c.get(f"/api/inventory/movements?product_id={k}&limit=500").json()
            assert sum(m["qty"] for m in hist) == stock[k] and hist[0]["stock_after"] == stock[k]
        r1 = c.get("/api/reports/summary").json()
        assert {k: r1[k] - r0[k] for k in tot} == dict(tot)
        assert sum(d["total"] for d in r1["days"]) == r1["total"] == sum(r1["by_method"].values())
        lista = c.get("/api/sales").json()["summary"]
        assert lista["total"] == r1["total"] == c.get("/api/reports/dashboard").json()["today_total"]
    c.put("/api/settings", json=dict(tax_rate="0"))

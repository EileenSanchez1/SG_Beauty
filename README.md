# SG Beauty — Punto de venta, inventario y caja

React + Vite (frontend) y FastAPI + SQLAlchemy (backend). Base de datos: PostgreSQL en producción, SQLite en local.

## Correr en tu computador

```bash
# Terminal 1 — backend
cd backend
python -m venv venv
venv\Scripts\activate          # Windows   (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
uvicorn main:app --reload --port 8000

# Terminal 2 — frontend
cd frontend
npm install
npm run dev                    # http://localhost:5173
```

En local, una base vacía se crea con datos de ejemplo y los usuarios `admin / admin123` y `vendedor / vendedor123`.
Para empezar sin ejemplos usa `SEED_DEMO=0` (ver `backend/.env.example`) o ejecuta `python clean_demo.py`,
que borra **todos** los productos, ventas y cajas.

Pruebas: `pip install pytest httpx` y, dentro de `backend`, `pytest`.

## Desplegar (Neon + Render)

1. **Base de datos**: crea un proyecto en [neon.com](https://neon.com) y copia la cadena de conexión (`postgresql://…`).
2. **Código**: sube este repositorio a GitHub.
3. **Aplicación**: en [render.com](https://render.com) → *New* → *Blueprint* → elige el repositorio. Lee `render.yaml` y pide:
   - `DATABASE_URL`: la cadena de Neon.
   - `ADMIN_PASSWORD`: la contraseña con la que entrará `admin`.
4. Abre la dirección que entrega Render, entra como `admin` y crea a las vendedoras en **Usuarios y roles**.

En producción no se crean productos de ejemplo ni usuarios con contraseñas conocidas. Las tablas se crean y actualizan solas.
No uses SQLite en el hosting: el disco se borra en cada despliegue. Las fotos se guardan en la base de datos por esa razón.

## Códigos de barras y gramaje

- El sistema no genera ni imprime códigos: guarda el que trae el empaque.
- Un producto puede ir **con código** (se vende con el lector) o **sin código** (se busca por nombre).
- El **gramaje** (250 g, 500 ml…) diferencia tamaños. Cada tamaño es un producto con su código, precio y stock.

## Carga masiva

**Productos → Descargar plantilla → Importar Excel → Revisar archivo → Guardar.** La revisión no guarda nada.

| Columna | ¿Obligatoria? |
|---|---|
| Código de barras | No. Vacía = producto sin código |
| Nombre | Sí |
| Gramaje | No, pero necesaria si hay varios tamaños |
| Categoría (nombre) | No. Vacía o mal escrita = sube «Sin categoría» y se organiza desde Productos |
| Precio venta | Sí en productos nuevos |
| Proveedor, Costo, Stock, Stock mínimo | No |

Las categorías también se pueden cargar aparte: **Categorías → Importar Excel**.

La columna de código debe estar en formato **Texto** (la plantilla ya viene así); si no, Excel puede dañar los números largos.

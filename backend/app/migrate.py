"""Migraciones ligeras para columnas nuevas en SQLite/Postgres (sin Alembic)."""
from sqlalchemy import text, inspect
from .db import engine


def run_migrations():
    """Agrega las columnas que falten en bases de datos ya creadas. No borra ni cambia datos."""
    ts = "DATETIME" if engine.dialect.name == "sqlite" else "TIMESTAMP"
    wanted = {
        "sales": {"whatsapp_sent_at": ts, "whatsapp_phone": "VARCHAR(30) DEFAULT ''", "surcharge": "INTEGER"},
        "products": {"supplier_id": "INTEGER", "size": "VARCHAR(40) DEFAULT '' NOT NULL"},
        "stock_entries": {"supplier_id": "INTEGER"},
    }
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    with engine.begin() as conn:
        for table, cols in wanted.items():
            if table not in tables:
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for col, ddl in cols.items():
                if col not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))

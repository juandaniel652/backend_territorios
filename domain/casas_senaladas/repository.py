from sqlalchemy import text
from sqlalchemy.orm import Session


class CasasSenaladasRepository:
    def __init__(self, db: Session):
        self.db = db

    def manzana_existe(self, manzana_id: int) -> bool:
        q = text("SELECT 1 FROM public.manzanas WHERE id = :id LIMIT 1")
        res = self.db.execute(q, {"id": manzana_id})
        return res.first() is not None

    def listar(self, solo_activas: bool | None = None) -> list[dict]:
        sql = """
            SELECT id, manzana_id, direccion, comentarios, fecha, enlace, estado
            FROM public.casas_senaladas
        """
        params: dict = {}
        if solo_activas is not None:
            sql += " WHERE estado = :estado"
            params["estado"] = solo_activas
        sql += " ORDER BY fecha DESC, id DESC"
        res = self.db.execute(text(sql), params)
        return [dict(r) for r in res.mappings().all()]

    def obtener_por_id(self, casa_id: int) -> dict | None:
        q = text("""
            SELECT id, manzana_id, direccion, comentarios, fecha, enlace, estado
            FROM public.casas_senaladas
            WHERE id = :id
        """)
        res = self.db.execute(q, {"id": casa_id})
        row = res.mappings().first()
        return dict(row) if row else None

    def crear(self, data: dict) -> dict:
        q = text("""
            INSERT INTO public.casas_senaladas
                (manzana_id, direccion, comentarios, fecha, enlace, estado)
            VALUES
                (:manzana_id, :direccion, :comentarios, :fecha, :enlace, :estado)
            RETURNING id, manzana_id, direccion, comentarios, fecha, enlace, estado
        """)
        res = self.db.execute(q, data)
        self.db.commit()
        return dict(res.mappings().one())

    def actualizar(self, casa_id: int, data: dict) -> dict | None:
        if not data:
            return self.obtener_por_id(casa_id)

        set_clause = ", ".join(f"{k} = :{k}" for k in data.keys())
        params = {**data, "id": casa_id}
        q = text(f"""
            UPDATE public.casas_senaladas
            SET {set_clause}
            WHERE id = :id
            RETURNING id, manzana_id, direccion, comentarios, fecha, enlace, estado
        """)
        res = self.db.execute(q, params)
        self.db.commit()
        row = res.mappings().first()
        return dict(row) if row else None

    def eliminar(self, casa_id: int) -> bool:
        q = text("DELETE FROM public.casas_senaladas WHERE id = :id RETURNING id")
        res = self.db.execute(q, {"id": casa_id})
        self.db.commit()
        return res.first() is not None

    def filas_por_zona(self, zona: int, solo_activas: bool) -> list[dict]:
        q = text("""
            SELECT
                t.id AS territorio_id,
                t.numero AS territorio_numero,
                m.id AS manzana_id,
                m.letra AS manzana_letra,
                c.id,
                c.manzana_id,
                c.direccion,
                c.comentarios,
                c.fecha,
                c.enlace,
                c.estado
            FROM public.territorios t
            INNER JOIN public.manzanas m ON m.territorio_id = t.id
            INNER JOIN public.casas_senaladas c ON c.manzana_id = m.id
            WHERE t.zona = :zona
              AND (:solo_activas IS FALSE OR c.estado IS TRUE)
            ORDER BY t.numero ASC, m.letra ASC, c.fecha DESC, c.id DESC
        """)
        res = self.db.execute(q, {"zona": zona, "solo_activas": solo_activas})
        return [dict(r) for r in res.mappings().all()]
    
    def resolver_manzana_id_por_territorio_y_letra(
        self, numero_territorio: int, letra: str
    ) -> int | None:
        q = text("""
            SELECT m.id
            FROM public.manzanas m
            INNER JOIN public.territorios t ON t.id = m.territorio_id
            WHERE t.numero = :numero
              AND UPPER(TRIM(m.letra)) = UPPER(TRIM(:letra))
            LIMIT 1
        """)
        row = self.db.execute(q, {"numero": numero_territorio, "letra": letra}).first()
        return int(row[0]) if row else None
    
    def obtener_clave_acceso_activa(self) -> dict | None:
        q = text("""
            SELECT id, clave_hash, activa
            FROM public.acceso_casas_senaladas
            WHERE activa IS TRUE
            ORDER BY id DESC
            LIMIT 1
        """)
        row = self.db.execute(q).mappings().first()
        return dict(row) if row else None
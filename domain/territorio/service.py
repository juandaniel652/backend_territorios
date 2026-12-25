"""
domain/territorio/service.py

Capa de servicio del dominio Territorio.

Responsabilidades:
    - Orquestar llamadas al repositorio
    - Aplicar reglas de negocio (severidad, rangos válidos, cache)
    - Lanzar excepciones de dominio (HTTPException vive en el router, no aquí*)
    - Devolver schemas listos para serializar

*Excepción práctica: usamos HTTPException de FastAPI para mantener
    consistencia con el resto del stack sin agregar excepciones custom
    por ahora. En un sistema más grande convendría excepciones de dominio
    propias y un handler en el router.

Reemplaza:
    - Lógica de severidad inline de sugerir_territorios.py
    - Lógica de ordenamiento inline de app.py
    - Cache en-memoria de sugerir_territorios.py (ahora encapsulado aquí)
"""

from datetime import date, timedelta
import re
from time import time
from fastapi import HTTPException, status
from typing import List

from domain.territorio.repository import TerritorioRepositoryProtocol
from domain.territorio.schema import (
    SemanaDisponible,
    ReporteTerritorioSemanal,
    SemanaConReporteOut,
    TerritorioConAsignacionesOut,
    SugerenciaTerritorio,
    SugerenciasOut,
    TerritorioPlanillaInfo,
    HistorialPosicionadoOut,
    AsignacionPosicionada,
    ManzanaHistorialOut,
    ManzanasResumenOut,
    ComparacionTerritorioGanadorOut
)
from core.utils import extraer_info_planilla, obtener_anio_servicio
from domain.planilla.repository import PlanillaRepository
from domain.territorio.schema import ManzanasResumenOut

# ─────────────────────────────────────────────
# Configuración de rangos válidos y cache
# ─────────────────────────────────────────────

RANGOS_VALIDOS: dict[str, tuple[int, int]] = {
    "1-20":  (1,  20),
    "21-40": (21, 40),
    "41-60": (41, 60),
}

_CACHE: dict[str, tuple[SugerenciasOut, float]] = {}
CACHE_TTL = 300  # segundos

# Diccionario para nombres de meses cortos en español
MESES_ES = {
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
    7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"
}

# ─────────────────────────────────────────────
# Reglas de negocio puras
# ─────────────────────────────────────────────

def _calcular_severidad(dias: int | None) -> str:
    """
    Regla de negocio: clasifica un territorio según días sin asignación.
    Función pura — sin efectos secundarios, fácil de testear unitariamente.
    """
    if dias is None:
        return "nunca"
    if dias >= 30:
        return "critico"
    if dias >= 15:
        return "alto"
    return "normal"


def _enriquecer_sugerencia(
    sugerencia: SugerenciaTerritorio, hoy: date
) -> SugerenciaTerritorio:
    """Agrega dias_atraso y severidad a una sugerencia cruda del repositorio."""
    dias = (hoy - sugerencia.ultima_fecha).days if sugerencia.ultima_fecha else None
    return sugerencia.model_copy(update={
        "dias_atraso": dias,
        "severidad": _calcular_severidad(dias),
    })

def _parsear_cantidad_abarcado(texto: str | None, letras_validas: set[str]) -> set[str]:
        if not texto:
            return set()
        t = texto.strip().lower()
        if "completo" in t or "todo" in t:
            return set(letras_validas)

        resultado = set()
        for parte in re.split(r"[,;\s]+", t):
            if not parte:
                continue
            rango = re.match(r"^([a-z])-([a-z])$", parte)
            if rango:
                ini, fin = ord(rango.group(1)), ord(rango.group(2))
                for code in range(min(ini, fin), max(ini, fin) + 1):
                    letra = chr(code)
                    if letra in letras_validas:
                        resultado.add(letra)
            elif len(parte) == 1 and parte in letras_validas:
                resultado.add(parte)
        return resultado

# ─────────────────────────────────────────────
# Servicio
# ─────────────────────────────────────────────

class TerritorioService:
    """
    Orquesta el dominio Territorio.
    Depende del protocolo → no del repositorio concreto (DI).
    """

    def __init__(self, repo: TerritorioRepositoryProtocol, planilla_repo: PlanillaRepository = None) -> None:
        self.repo = repo
        self.planilla_repo = planilla_repo

    # ── Historial ────────────────────────────

    def obtener_historial(self, numero: int) -> TerritorioConAsignacionesOut:
        """
        Devuelve el historial completo de asignaciones para un territorio.
        Si no existe el territorio o no tiene asignaciones devuelve lista vacía
        con un mensaje informativo (no lanza 404 — el territorio puede existir
        sin asignaciones todavía).
        """
        asignaciones = self.repo.obtener_asignaciones_historial(numero)

        if not asignaciones:
            return TerritorioConAsignacionesOut(
                territorio=numero,
                asignaciones=[],
                mensaje="No hay asignaciones para este territorio",
            )

        asignaciones.reverse()

        return TerritorioConAsignacionesOut(
            territorio=numero,
            asignaciones=asignaciones,
        )

    # ── Sugerencias ──────────────────────────

    def obtener_sugerencias(self, rango: str, limit: int) -> SugerenciasOut:
        """
        Devuelve territorios más atrasados usando la lógica de semáforo de DB.
        """
        if rango not in RANGOS_VALIDOS:
            raise HTTPException(
                status_code=400,
                detail=f"Rango inválido. Opciones: {list(RANGOS_VALIDOS.keys())}",
            )

        # ── Cache hit ──
        cache_key = f"{rango}:{limit}"
        now = time()
        if cache_key in _CACHE:
            data, timestamp = _CACHE[cache_key]
            if now - timestamp < CACHE_TTL:
                return data.model_copy(update={"cache": True})

        # ── Cache miss: llamar al REPO con el método de antigüedad ──
        desde, hasta = RANGOS_VALIDOS[rango]
        
        # IMPORTANTE: Llamamos al método que tiene la query de Supabase
        sugerencias_db = self.repo.obtener_sugerencias_antiguedad(desde=desde, hasta=hasta, limit=limit)

        # Convertimos los dicts de la DB al Schema Pydantic SugerenciaTerritorio
        sugerencias = [
            SugerenciaTerritorio(
                numero=s["numero"],
                # Cambiamos esto para que sea más robusto
                ultima_fecha=date.fromisoformat(s["ultima_visita"]) if (s["ultima_visita"] and s["ultima_visita"] != "Nunca") else None,
                dias_atraso=s["dias_atraso"],
                severidad=s["severidad"]
            ) for s in sugerencias_db
        ]

        resultado = SugerenciasOut(
            rango=rango,
            total=len(sugerencias),
            sugerencias=sugerencias,
            cache=False,
        )

        _CACHE[cache_key] = (resultado, now)
        return resultado
    
    def _get_offset(self, dia_nombre: str) -> int:
        dias = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado"]
        return dias.index(dia_nombre)

    def _valida_restricciones(self, t, dia_nombre: str, turno: str) -> bool:
        # Sábado es "libre" según tu doc
        if dia_nombre == "sabado":
            return True
        
        # Filtro de turno
        if turno == "AM" and not t.permite_am:
            return False
        if turno == "PM" and not t.permite_pm:
            return False
        
        # Filtro de Zona 3 (Solo sábados)
        if t.zona == 3:
            return False
            
        return True

    @staticmethod
    def calcular_score(territorio, fecha_planificada: date) -> float:
        # 'territorio.ultima_fecha_completado' ahora dispara la @hybrid_property y busca en el historial
        if territorio.ultima_fecha_completado:
            dias_desde = (fecha_planificada - territorio.ultima_fecha_completado).days
        else:
            dias_desde = 999
        
        bono_zona = 15 if territorio.zona == 1 else 0
        return (dias_desde * 1.2) + bono_zona
    
    def generar_propuesta_dia(self, fecha_objetivo: date):
        # 1. Determinar si es sábado (5 es sábado en Python)
        es_sabado = fecha_objetivo.weekday() == 5
        
        # 2. Pedir al repo los territorios según la regla de negocio
        raw_sugerencias = self.repo.obtener_sugerencias_por_dia(es_sabado=es_sabado)
        
        propuesta = []
        for s in raw_sugerencias:
            num = s["numero"]
            
            # Clasificación visual para el frontend
            if 42 <= num <= 60: 
                zona_tag = "Zona 3 (Sábado)"
            elif num in [28, 29, 30, 31, 39, 40, 41]: 
                zona_tag = "Zona 2 (Crítica)"
            else: 
                zona_tag = "Zona Estándar"

            # El retorno debe matchear con PropuestaDiaOut
            propuesta.append({
                "territorio_id": s["id"],
                "numero": num,
                "ultima_fecha": s["ultima_fecha"],
                "zona_descripcion": zona_tag,
                "turno_recomendado": "SÁBADO AM" if es_sabado else "SEMANA / TARDE"
            })
            
        return propuesta
    
    # ── Planillas ──────────────────────────

    def obtener_estado_planilla(self, numero: int, fecha_ref: date = None) -> TerritorioPlanillaInfo:
        info_db = self.repo.obtener_estado_detallado(numero)
        fecha_ref = fecha_ref or date.today()
        anio_actual = obtener_anio_servicio(fecha_ref)

        if not info_db or info_db.get("total_salidas", 0) == 0:
            if info_db:
                zona = info_db.get("zona", 1)
            else:
                zona = self.repo.obtener_zona_de_territorio(numero) or 1
            
            nombre_ini = self.obtener_nombre_dinamico(zona, 1, fecha_ref)
            
            return TerritorioPlanillaInfo(
                numero=numero, total_salidas=0,
                ciclo_actual=1, fila_actual=0, 
                proximo_ciclo=1, proxima_fila=1,
                nombre_planilla=nombre_ini,
                anio=anio_actual, mensaje_estado="Sin salidas"
            )

        total = info_db["total_salidas"]
        actual_ciclo = ((total - 1) // 5) + 1
        actual_fila = ((total - 1) % 5) + 1
        zona = info_db.get("zona") or 1

        # Si la fila actual es 5, la PRÓXIMA asignación pertenece al ciclo siguiente
        if actual_fila == 5:
            sig_ciclo = actual_ciclo + 1
            sig_fila = 1
        else:
            sig_ciclo = actual_ciclo
            sig_fila = actual_fila + 1

        # Evaluamos dinámicamente usando `sig_ciclo` y la fecha de referencia
        nombre_planilla = self.obtener_nombre_dinamico(zona, sig_ciclo, fecha_ref)

        return TerritorioPlanillaInfo(
            numero=numero,
            total_salidas=total,
            ciclo_actual=actual_ciclo,
            fila_actual=actual_fila,
            proximo_ciclo=sig_ciclo,
            proxima_fila=sig_fila,
            nombre_planilla=nombre_planilla,
            anio=info_db.get("anio") or anio_actual,
            mensaje_estado=f"Ciclo {actual_ciclo} - Fila {actual_fila}/5"
        )
        
    def obtener_nombre_dinamico(self, zona: int, ciclo: int, fecha_ref: date = None) -> str:
        # 1. Diccionario de planillas históricas existentes
        nombres_fijos = {
            1: {
                1: '1° Planilla, Casas 1-20; (2025)',
                2: '2° Planilla, Casas 1-20; (2025)',
                3: '3° Planilla, Casas 1-20; (2025)',
                4: '1° Planilla, Casas 1-20; (2026)',
                5: '2° Planilla, Casas 1-20; (2026)',
            },
            2: {
                1: '2° Planilla, Casas 21-40; (2024)',
                2: '3° Planilla, Casas 21-40; (2024)',
                3: '4° Planilla, Casas 21-40; (2024)',
                4: '1° Planilla, Casas 21-40; (2025)',
                5: '1° Planilla, Casas 21-40; (2026)',
                6: '2° Planilla, Casas 21-40; (2026)',
                7: '3° Planilla, Casas 21-40; (2026)'
            },
            3: {
                1: '1° Planilla, Casas 41-60; (2024)',
                2: '2° Planilla, Casas 41-60; (2024)',
                3: '1⁰ Planilla, Casas 41-60; (2025)',
                4: '1⁰ Planilla, Casas 41-60; (2026)'
            }
        }

        # Si el ciclo solicitado ya tiene un nombre fijo asignado, devolverlo
        nombre_mapeado = nombres_fijos.get(zona, {}).get(ciclo)
        if nombre_mapeado:
            return nombre_mapeado

        # 2. Determinar Año de Servicio según la fecha
        anio_servicio = obtener_anio_servicio(fecha_ref)
        
        # 3. Mapeo inteligente para encontrar la planilla previa:
        # A) Primero intentar obtener la planilla del ciclo anterior (ciclo - 1) desde el diccionario de fijos
        nombre_anterior = nombres_fijos.get(zona, {}).get(ciclo - 1)
        
        # B) Si el ciclo anterior no estaba en los fijos, ir a buscar a la DB
        if not nombre_anterior and self.planilla_repo:
            try:
                res_db = self.planilla_repo.obtener_ultima_planilla_creada(zona, ciclo)
                if res_db:
                    # Contempla tanto objetos ORM como tuplas de SQLAlchemy (fetchone)
                    if hasattr(res_db, 'nombre_planilla'):
                        nombre_anterior = res_db.nombre_planilla
                    elif isinstance(res_db, (tuple, list)):
                        nombre_anterior = res_db[0]
                    elif isinstance(res_db, dict):
                        nombre_anterior = res_db.get('nombre_planilla')
            except Exception:
                nombre_anterior = None

        # 4. Calcular el próximo ordinal basándonos en el nombre anterior encontrado
        proximo_numero = 1
        if nombre_anterior:
            numero_anterior, anio_anterior = extraer_info_planilla(nombre_anterior)
            
            if numero_anterior is not None and anio_anterior is not None:
                if anio_anterior == anio_servicio:
                    proximo_numero = numero_anterior + 1
                else:
                    proximo_numero = 1

        rangos = {1: "1-20", 2: "21-40", 3: "41-60"}
        rango_txt = rangos.get(zona, f"Zona {zona}")

        return f"{proximo_numero}° Planilla, Casas {rango_txt}; ({anio_servicio})"
    
    def obtener_historial_posicionado(self, numero: int) -> HistorialPosicionadoOut:
        """
        Cruza el historial con la posición matemática que tuvo cada salida en las planillas,
        ordenado estrictamente de manera cronológica (desempatando por ID).
        """
        # 1. Obtener la zona para el cálculo del nombre dinámico de planilla
        zona = self.repo.obtener_zona_de_territorio(numero) or 1

        # 2. Traer asignaciones existentes
        asignaciones_crudas = self.repo.obtener_asignaciones_historial(numero)

        if not asignaciones_crudas:
            return HistorialPosicionadoOut(
                territorio=numero,
                historial_posicionado=[],
                mensaje="No hay asignaciones para este territorio",
            )

        # 3. Ordenar cronológicamente (Fecha, ID) para resolver empates sin sobreingeniería
        asignaciones_ordenadas = sorted(
            asignaciones_crudas,
            key=lambda x: (x.fecha_asignado if x.fecha_asignado else date.min, x.id)
        )

        historial_posicionado = []

        # 4. Mapeo incremental base 1
        for i, asig in enumerate(asignaciones_ordenadas, start=1):
            ciclo_asig = ((i - 1) // 5) + 1
            fila_asig = ((i - 1) % 5) + 1

            # Reutiliza tu lógica dinámica actual que lee el diccionario fijos o base de datos
            nombre_planilla = self.obtener_nombre_dinamico(
                zona, ciclo_asig, fecha_ref=asig.fecha_asignado
            )

            historial_posicionado.append(
                AsignacionPosicionada(
                    id=asig.id,
                    conductor=asig.conductor,
                    fecha_asignado=asig.fecha_asignado,
                    fecha_completado=asig.fecha_completado,
                    cantidad_abarcado=asig.cantidad_abarcado,
                    ciclo=ciclo_asig,
                    fila=fila_asig,
                    nombre_planilla=nombre_planilla
                )
            )

        return HistorialPosicionadoOut(
            territorio=numero,
            historial_posicionado=historial_posicionado
        )

    def obtener_semanas_disponibles(self) -> List[SemanaDisponible]:
        """
        Agrupa las fechas con asignaciones de la DB en semanas naturales (Lunes a Domingo)
        y devuelve la lista formateada para alimentar el dropdown del frontend.
        """
        fechas = self.repo.obtener_todas_las_fechas_asignadas()
        if not fechas:
            return []

        semanas_registradas = set()
        resultado: List[SemanaDisponible] = []

        for f in fechas:
            # weekday() -> Lunes es 0, Domingo es 6
            lunes = f - timedelta(days=f.weekday())
            domingo = lunes + timedelta(days=6)

            rango = (lunes, domingo)
            if rango not in semanas_registradas:
                semanas_registradas.add(rango)

                # Formateamos un label amigable en español
                mes_lunes = MESES_ES[lunes.month]
                mes_domingo = MESES_ES[domingo.month]

                if lunes.month == domingo.month:
                    label = f"Del {lunes.day} al {domingo.day} de {mes_lunes} {lunes.year}"
                else:
                    label = f"Del {lunes.day} de {mes_lunes} al {domingo.day} de {mes_domingo} {lunes.year}"

                resultado.append(SemanaDisponible(
                    label=label,
                    fecha_inicio=lunes,
                    fecha_fin=domingo
                ))

        # Las ordenamos cronológicamente descendentes (la semana más nueva primero)
        resultado.sort(key=lambda x: x.fecha_inicio, reverse=True)
        return resultado

    def obtener_reporte_semanal(self, fecha_inicio: date, fecha_fin: date) -> List[ReporteTerritorioSemanal]:
        """Obtiene y mapea los territorios trabajados en la semana dada."""
        datos = self.repo.obtener_reporte_por_rango(fecha_inicio, fecha_fin)
        return [ReporteTerritorioSemanal(**item) for item in datos]
    
    
    def obtener_veces_manzana_realizada(
    self,
    numero_territorio: int,
    letra: str, 
    solo_completadas: bool = False,
    ) -> ManzanaHistorialOut:
        letra_limpia = (letra or "").strip().lower()
        if not letra_limpia:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Debes indicar una letra de manzana válida.",
            )
    
        territorio = self.repo.obtener_por_numero(numero_territorio)
        if not territorio:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"El territorio número {numero_territorio} no existe.",
            )
    
        datos = self.repo.contar_veces_manzana(
            territorio_id=territorio.id,
            letra=letra_limpia,
            solo_completadas=solo_completadas,
        )
        if not datos:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"La manzana '{letra_limpia}' no pertenece al territorio {numero_territorio}.",
            )
    
        return ManzanaHistorialOut(
            numero_territorio=territorio.numero,
            territorio_id=territorio.id,
            manzana_id=datos["manzana_id"],
            letra=datos["letra"],
            veces_realizada=datos["veces_realizada"],
            ultima_fecha_completado=datos["ultima_fecha_completado"],
        )
        
    def obtener_resumen_manzanas(self, numero: int) -> ManzanasResumenOut:
        resumen = self.repo.obtener_resumen_manzanas_por_numero(numero)
        if not resumen:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Territorio {numero} no encontrado",
            )
        return ManzanasResumenOut(**resumen)

    def obtener_estado_mapa(self, zona: int | None = None, dias_completado: int = 30) -> dict:
        rows = self.repo.obtener_estado_mapa(zona=zona)
        hoy = date.today()
        territorios: dict[int, dict] = {}

        for r in rows:
            num = r["numero"]
            if num not in territorios:
                asig_id = r["asignacion_id"]
                f_comp = r["fecha_completado"]

                if asig_id and f_comp is None:
                    estado = "asignado"
                elif asig_id and f_comp is not None and (hoy - f_comp).days <= dias_completado:
                    estado = "completado"
                else:
                    estado = "disponible"

                # Si pasó a disponible, no arrastramos datos de una asignación vieja como activa
                es_activa_o_reciente = estado in ("asignado", "completado")

                territorios[num] = {
                    "territorio_id": r["territorio_id"],
                    "numero": num,
                    "zona": r["zona"],
                    "estado": estado,
                    "asignacion_id": asig_id if es_activa_o_reciente else None,
                    "conductor": (r["conductor"] or "") if es_activa_o_reciente else "",
                    "fecha_asignado": r["fecha_asignado"] if es_activa_o_reciente else None,
                    "fecha_completado": f_comp if es_activa_o_reciente else None,
                    "cantidad_abarcado": r["cantidad_abarcado"] if es_activa_o_reciente else None,
                    "manzanas": {},
                }

            if r["manzana_id"]:
                block_id = f"t{num}-{r['letra']}"
                territorios[num]["manzanas"][block_id] = {
                    "manzana_id": r["manzana_id"],
                    "letra": r["letra"],
                    "completada": bool(r["completada"]) if territorios[num]["estado"] != "disponible" else False,
                    "veces_hecha": r["veces_hecha"],
                    "ultima_vez_hecha": r["ultima_vez_hecha"],
                    "casas_senaladas": r["casas_senaladas"],
                }
        for t in territorios.values():
            if t["estado"] == "disponible":
                continue
            manzanas = t["manzanas"]
            ya_tiene_detalle = any(m["completada"] for m in manzanas.values())
            if not ya_tiene_detalle and t["cantidad_abarcado"]:
                letras_validas = {m["letra"] for m in manzanas.values()}
                completadas_texto = _parsear_cantidad_abarcado(
                    t["cantidad_abarcado"], letras_validas
                )
                for m in manzanas.values():
                    if m["letra"] in completadas_texto:
                        m["completada"] = True

        return {"territorios": territorios}
    
    def obtener_semanas_con_reportes(self) -> List[SemanaConReporteOut]:
        """
        Consolida las semanas disponibles con los reportes semanales de cada rango.
        """
        semanas = self.obtener_semanas_disponibles()
        if not semanas:
            return []

        resultado: List[SemanaConReporteOut] = []
        for sem in semanas:
            reportes = self.obtener_reporte_semanal(sem.fecha_inicio, sem.fecha_fin)
            resultado.append(
                SemanaConReporteOut(
                    label=sem.label,
                    fecha_inicio=sem.fecha_inicio,
                    fecha_fin=sem.fecha_fin,
                    reportes=reportes,
                )
            )
        return resultado
    
    def comparar_territorios(
        self, territorio_a: int, territorio_b: int
    ) -> ComparacionTerritorioGanadorOut:
        if territorio_a == territorio_b:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Los territorios deben ser distintos",
            )
    
        rows = self.repo.obtener_ultimas_fechas_territorios([territorio_a, territorio_b])
        por_num = {r["numero"]: r["ultima_fecha"] for r in rows}
    
        if territorio_a not in por_num or territorio_b not in por_num:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Territorio no encontrado",
            )
    
        fecha_a = por_num[territorio_a]
        fecha_b = por_num[territorio_b]
    
        # Si ambos nunca tuvieron asignación, empate sin ganador
        if fecha_a is None and fecha_b is None:
            return ComparacionTerritorioGanadorOut(ganador_numero=None, ultima_fecha=None)
    
        # Quien nunca se asignó (o tiene fecha más vieja) gana por antigüedad
        if fecha_a is None:
            return ComparacionTerritorioGanadorOut(ganador_numero=territorio_a, ultima_fecha=None)
        if fecha_b is None:
            return ComparacionTerritorioGanadorOut(ganador_numero=territorio_b, ultima_fecha=None)
    
        if fecha_a <= fecha_b:
            return ComparacionTerritorioGanadorOut(ganador_numero=territorio_a, ultima_fecha=fecha_a)
        return ComparacionTerritorioGanadorOut(ganador_numero=territorio_b, ultima_fecha=fecha_b)

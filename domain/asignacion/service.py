from datetime import date
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_, text

from domain.asignacion.repository import AsignacionRepositoryProtocol
from domain.asignacion.schema import (
    AsignacionCreate,
    AsignacionUpdate,
    AsignacionUpdatedOut,
    AsignacionDeletedOut,
    AgendaConfirmar,
)
from domain.conductor.repository import ConductorRepositoryProtocol
from domain.territorio.repository import TerritorioRepositoryProtocol
from domain.asignacion.model import Asignacion
from domain.salida.repository import SalidaRepository
from domain.salida.model import Salida
from domain.planilla.repository import PlanillaRepository
from domain.planilla.service import PlanillaService
from domain.territorio.service import TerritorioService
from domain.asignacion.response_builder import AgendaResponseBuilder
from domain.planilla.model import NombrePlanilla
from core.utils import obtener_anio_servicio


class AsignacionService:

    def __init__(
        self,
        db: Session,
        planilla_repo: PlanillaRepository,
        territorio_service: TerritorioService,
        asignacion_repo: AsignacionRepositoryProtocol,
        territorio_repo: TerritorioRepositoryProtocol,
        conductor_repo: ConductorRepositoryProtocol,
        salida_repo: SalidaRepository,
        planilla_service: PlanillaService = None,
    ) -> None:
        self.db = db
        self.planilla_repo = planilla_repo
        self.territorio_service = territorio_service
        self.asignacion_repo = asignacion_repo
        self.territorio_repo = territorio_repo
        self.conductor_repo = conductor_repo
        self.salida_repo = salida_repo
        self.planilla_service = planilla_service

    def _resolver_o_crear_planilla(self, zona: int, ciclo: int) -> tuple[int, str]:
        """
        Obtiene la planilla consultando por el código entero dinámico.
        Soporta ciclos de 1 o más dígitos (ej: Zona 1, Ciclo 2 -> 12 | Zona 1, Ciclo 10 -> 110).
        Devuelve (id_db, spreadsheet_id).
        """
        codigo_calculado = int(f"{zona}{ciclo}")
        fecha_ref = None
        planilla_existente = (
            self.db.query(NombrePlanilla)
            .filter(NombrePlanilla.codigo == codigo_calculado)
            .first()
        )

        if planilla_existente:
            return planilla_existente.id, planilla_existente.nombre_planilla

        nombre_autogenerado = self.territorio_service.obtener_nombre_dinamico(
            zona=zona,
            ciclo=ciclo,
        )
        anio_servicio = obtener_anio_servicio(fecha_ref)

        nueva_planilla = NombrePlanilla(
            zona=zona,
            ciclo=ciclo,
            nombre_planilla=nombre_autogenerado,
            anio=anio_servicio,
        )
        self.db.add(nueva_planilla)
        self.db.flush()
        return nueva_planilla.id, nombre_autogenerado

    def _resolver_manzanas_territorio(
        self,
        territorio_id: int,
        letras_solicitadas: list[str] | None = None,
        manzana_ids_solicitados: list[int] | None = None,
    ) -> dict:
        """
        Resuelve letras ('a', 'b', ...) o manzana_ids contra public.manzanas
        del territorio_id, valida pertenencia y devuelve ids, letras y cantidad_abarcado.
        """
        filas_terr = self.db.execute(
            text(
                """
                SELECT id, LOWER(TRIM(letra)) AS letra
                FROM public.manzanas
                WHERE territorio_id = :territorio_id
                ORDER BY id ASC
                """
            ),
            {"territorio_id": territorio_id},
        ).fetchall()

        if not filas_terr:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"El territorio ID {territorio_id} no tiene manzanas cargadas.",
            )

        manzanas_ordenadas = [
            (int(r.id), r.letra) for r in filas_terr if r.letra
        ]
        mapa_id_a_letra = {mid: letra for mid, letra in manzanas_ordenadas}
        mapa_letra_a_id = {letra: mid for mid, letra in manzanas_ordenadas}

        if letras_solicitadas:
            pedidas_letras = [l.strip().lower() for l in letras_solicitadas if l and l.strip()]
            invalidas = sorted(set(pedidas_letras) - set(mapa_letra_a_id.keys()))
            if invalidas:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Las manzanas {invalidas} no pertenecen a este territorio.",
                )
            set_ids = {mapa_letra_a_id[l] for l in pedidas_letras}
        elif manzana_ids_solicitados:
            pedidas_ids = {int(mid) for mid in manzana_ids_solicitados}
            invalidos = sorted(pedidas_ids - set(mapa_id_a_letra.keys()))
            if invalidos:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Las manzanas {invalidos} no pertenecen a este territorio.",
                )
            set_ids = pedidas_ids
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Debes seleccionar al menos una manzana.",
            )

        ids_ordenados = [mid for mid, _ in manzanas_ordenadas if mid in set_ids]
        letras_ordenadas = [mapa_id_a_letra[mid] for mid in ids_ordenados]
        es_completo = len(ids_ordenados) == len(manzanas_ordenadas)
        cantidad_abarcado = "Completo" if es_completo else ", ".join(letras_ordenadas)

        return {
            "manzana_ids": ids_ordenados,
            "letras": letras_ordenadas,
            "cantidad_abarcado": cantidad_abarcado,
        }

    def _sincronizar_manzanas_completadas(
        self,
        asignacion_id: int,
        manzana_ids: list[int],
        fecha_registro: date,
    ) -> None:
        """Reemplaza los vínculos en public.manzanas_completadas para una asignación."""
        self.db.execute(
            text("DELETE FROM public.manzanas_completadas WHERE asignacion_id = :asig_id"),
            {"asig_id": asignacion_id},
        )
        for mid in manzana_ids:
            self.db.execute(
                text(
                    """
                    INSERT INTO public.manzanas_completadas (
                        manzana_id, asignacion_id, fecha_completado
                    )
                    VALUES (:manzana_id, :asignacion_id, :fecha_completado)
                    ON CONFLICT (asignacion_id, manzana_id)
                    DO UPDATE SET fecha_completado = EXCLUDED.fecha_completado
                    """
                ),
                {
                    "manzana_id": mid,
                    "asignacion_id": asignacion_id,
                    "fecha_completado": fecha_registro,
                },
            )

    def crear_asignacion(self, data: AsignacionCreate):
        territorio = self.territorio_repo.obtener_por_numero(data.numero_territorio)
        if not territorio:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"El territorio número {data.numero_territorio} no existe.",
            )

        seleccion = self._resolver_manzanas_territorio(
            territorio_id=territorio.id,
            letras_solicitadas=data.letras,
            manzana_ids_solicitados=data.manzana_ids,
        )
        cantidad_abarcado_final = seleccion["cantidad_abarcado"]

        conductor_nombre_clean = data.conductor.strip()
        conductor, conductor_creado = self.conductor_repo.obtener_o_crear(conductor_nombre_clean)

        estado_vista = self.territorio_repo.obtener_estado_detallado(territorio.numero)

        if estado_vista:
            if "proximo_ciclo" in estado_vista:
                ciclo_calculado = estado_vista["proximo_ciclo"]
            else:
                actual_c = estado_vista["ciclo_actual"]
                fila_calc = estado_vista["proxima_fila"]
                ciclo_calculado = (
                    actual_c + 1
                    if fila_calc == 1 and estado_vista.get("total_salidas", 0) > 0
                    else actual_c
                )

            fila_calculada = estado_vista["proxima_fila"]
            zona_territorio = estado_vista["zona"]
        else:
            ciclo_calculado = 1
            fila_calculada = 1
            zona_territorio = territorio.zona

        planilla_id_final, nombre_planilla_final = self._resolver_o_crear_planilla(
            zona=zona_territorio,
            ciclo=ciclo_calculado,
            fecha_ref=data.fecha_asignado,
        )

        nueva_asignacion = Asignacion(
            territorio_id=territorio.id,
            conductor_id=conductor.id,
            planilla_id=planilla_id_final,
            planilla_ciclo=ciclo_calculado,
            fila=fila_calculada,
            fecha_asignado=data.fecha_asignado,
            fecha_completado=data.fecha_completado,
            cantidad_abarcado=cantidad_abarcado_final,
        )

        try:
            self.db.add(nueva_asignacion)
            self.db.flush()

            fecha_registro = data.fecha_completado or data.fecha_asignado
            self._sincronizar_manzanas_completadas(
                asignacion_id=nueva_asignacion.id,
                manzana_ids=seleccion["manzana_ids"],
                fecha_registro=fecha_registro,
            )

            self.db.commit()
        except Exception as e:
            self.db.rollback()
            raise HTTPException(
                status_code=500,
                detail=f"Error al guardar la asignación y sus manzanas: {str(e)}",
            ) from e

        sheets_payload = {
            "numero_territorio": territorio.numero,
            "conductor": conductor_nombre_clean,
            "fecha_asignado": data.fecha_asignado,
            "fecha_completado": data.fecha_completado,
            "cantidad_abarcado": cantidad_abarcado_final,
            "fila": fila_calculada,
            "nombre_planilla": nombre_planilla_final,
        }

        if self.planilla_service:
            try:
                self.planilla_service.sincronizar_registro_bisturi(sheets_payload)
            except Exception as e:
                print(f"[WARN] No se pudo sincronizar en Google Sheets: {e}")

        return {
            "message": "Asignación registrada exitosamente con control dinámico de planillas",
            "asignacion_id": nueva_asignacion.id,
            "conductor_creado": conductor_creado,
            "cantidad_abarcado": cantidad_abarcado_final,
            "manzana_ids": seleccion["manzana_ids"],
            "letras": seleccion["letras"],
            "sheets_payload": sheets_payload,
        }
        
    def resolver_agenda(self, items):
        creables = []
        rechazadas = []

        claves = [(i.territorio_id, i.fecha_asignado, i.turno) for i in items]
        if len(claves) != len(set(claves)):
            raise HTTPException(
                status_code=400,
                detail="Hay duplicados dentro del mismo envío",
            )

        filtros = [
            and_(
                Salida.territorio_id == i.territorio_id,
                Salida.fecha == i.fecha_asignado,
                Salida.turno == i.turno,
            )
            for i in items
        ]

        existentes = self.db.query(Salida).filter(or_(*filtros)).all()
        conflictos_set = {(e.territorio_id, e.fecha, e.turno) for e in existentes}

        for item in items:
            key = (item.territorio_id, item.fecha_asignado, item.turno)

            if key in conflictos_set:
                rechazadas.append({
                    "territorio_id": item.territorio_id,
                    "fecha": item.fecha_asignado.isoformat(),
                    "turno": item.turno,
                    "motivo": "ocupado_en_db",
                })
                continue

            territorio = self.territorio_repo.obtener_por_id(item.territorio_id)
            if not territorio:
                rechazadas.append({
                    "territorio_id": item.territorio_id,
                    "motivo": "territorio_invalido",
                })
                continue

            conductor, _ = self.conductor_repo.obtener_o_crear(item.conductor)

            estado_vista = self.territorio_repo.obtener_estado_detallado(territorio.numero)
            if estado_vista:
                ciclo_calculado = estado_vista.get("proximo_ciclo", estado_vista.get("ciclo_actual", 1))
                fila_calculada = estado_vista.get("proxima_fila", 1)
                zona_territorio = estado_vista.get("zona", territorio.zona)
            else:
                ciclo_calculado = 1
                fila_calculada = 1
                zona_territorio = territorio.zona

            planilla_id, spreadsheet_id = self._resolver_o_crear_planilla(
                zona=zona_territorio,
                ciclo=ciclo_calculado,
                fecha_ref=item.fecha_asignado,
            )

            asignacion = Asignacion(
                territorio_id=territorio.id,
                conductor_id=conductor.id,
                planilla_id=planilla_id,
                planilla_ciclo=ciclo_calculado,
                fila=fila_calculada,
                fecha_asignado=item.fecha_asignado,
                cantidad_abarcado=f"Turno: {item.turno} | Punto: {item.encuentro}",
            )

            salida = Salida(
                territorio_id=territorio.id,
                conductor_id=conductor.id,
                fecha=item.fecha_asignado,
                turno=item.turno,
            )

            creables.append({"asignacion": asignacion, "salida": salida})

        return {
            "ok": creables,
            "fail": rechazadas,
            "meta": {
                "total": len(items),
                "ok": len(creables),
                "fail": len(rechazadas),
            },
        }

    def actualizar_asignacion(self, asignacion_id: int, data: AsignacionUpdate) -> AsignacionUpdatedOut:
        try:
            asignacion = self.asignacion_repo.obtener_por_id(asignacion_id)
            if not asignacion:
                raise HTTPException(status_code=404, detail=f"Asignación {asignacion_id} no encontrada")

            fecha_asig_final = data.fecha_asignado if data.fecha_asignado is not None else asignacion.fecha_asignado
            fecha_comp_final = data.fecha_completado if data.fecha_completado is not None else asignacion.fecha_completado

            if fecha_comp_final and fecha_asig_final and fecha_comp_final < fecha_asig_final:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="fecha_completado no puede ser anterior a fecha_asignado",
                )

            nuevo_conductor_id = None
            conductor_nombre = None
            if data.conductor is not None:
                conductor, _ = self.conductor_repo.obtener_o_crear(data.conductor)
                nuevo_conductor_id = conductor.id
                conductor_nombre = conductor.nombre_completo
            else:
                conductor_nombre = asignacion.conductor.nombre_completo if asignacion.conductor else "Sin Asignar"

            seleccion = None
            cantidad_abarcado_final = None

            if data.manzana_ids is not None:
                seleccion = self._resolver_manzanas_territorio(
                    territorio_id=asignacion.territorio_id,
                    manzana_ids_solicitados=data.manzana_ids,
                )
                cantidad_abarcado_final = seleccion["cantidad_abarcado"]

            ya_estaba_completada = asignacion.fecha_completado is not None

            updated_asignacion = self.asignacion_repo.actualizar(
                asignacion=asignacion,
                conductor_id=nuevo_conductor_id,
                fecha_asignado=data.fecha_asignado,
                fecha_completado=data.fecha_completado,
                cantidad_abarcado=cantidad_abarcado_final,
            )

            fecha_registro = fecha_comp_final or fecha_asig_final or date.today()
            if seleccion is not None:
                self._sincronizar_manzanas_completadas(
                    asignacion_id=asignacion_id,
                    manzana_ids=seleccion["manzana_ids"],
                    fecha_registro=fecha_registro,
                )
            elif data.fecha_completado is not None or data.fecha_asignado is not None:
                self.db.execute(
                    text(
                        """
                        UPDATE public.manzanas_completadas
                        SET fecha_completado = :fecha_registro
                        WHERE asignacion_id = :asig_id
                        """
                    ),
                    {"fecha_registro": fecha_registro, "asig_id": asignacion_id},
                )

            if not ya_estaba_completada and data.fecha_completado:
                self.db.commit()
                self._verificar_y_crear_proxima_planilla(updated_asignacion.territorio_id)
            else:
                self.db.commit()

            # Preparamos el payload de Google Sheets asegurando la planilla mediante código
            territorio = self.territorio_repo.obtener_por_id(updated_asignacion.territorio_id)
            spreadsheet_id = updated_asignacion.planilla.spreadsheet_id if updated_asignacion.planilla else None

            # Si por alguna razón no tuviera spreadsheet_id, usamos el buscador/autocreador por código dinámico
            if not spreadsheet_id and updated_asignacion.planilla_ciclo and territorio:
                if self.planilla_service:
                    spreadsheet_id = self.planilla_service.asegurar_planilla_dinamica(self.db, territorio.zona, updated_asignacion.planilla_ciclo)

            sheets_payload = {}
            if territorio:
                sheets_payload = {
                    "numero_territorio": territorio.numero,
                    "conductor": conductor_nombre,
                    "fecha_asignado": updated_asignacion.fecha_asignado,
                    "fecha_completado": updated_asignacion.fecha_completado,
                    "cantidad_abarcado": updated_asignacion.cantidad_abarcado,
                    "fila": updated_asignacion.fila,
                    "zona": territorio.zona,
                    "spreadsheet_id": spreadsheet_id,
                    "planilla_ciclo": updated_asignacion.planilla_ciclo
                }

        except HTTPException:
            self.db.rollback()
            raise
        except Exception as e:
            self.db.rollback()
            raise HTTPException(status_code=500, detail=f"Error al actualizar: {str(e)}") from e

        return AsignacionUpdatedOut(
            message="Asignación actualizada correctamente",
            asignacion_id=asignacion_id,
            manzana_ids=seleccion["manzana_ids"] if seleccion else [],
            letras=seleccion["letras"] if seleccion else [],
        )

    def _verificar_y_crear_proxima_planilla(self, territorio_id: int):
        estado = self.territorio_service.obtener_estado_planilla(territorio_id)

        if estado.total_salidas % 5 == 0:
            zona = self.territorio_repo.obtener_zona(territorio_id)
            proximo_ciclo = estado.proximo_ciclo
            nuevo_nombre = self.territorio_service.obtener_nombre_dinamico(zona, proximo_ciclo)

            self.planilla_repo.crear_planilla(
                zona=zona,
                ciclo=proximo_ciclo,
                nombre_planilla=nuevo_nombre,
                anio=obtener_anio_servicio(),
            )

    def confirmar_agenda_masiva(self, data: AgendaConfirmar) -> dict:
        resultado = self.resolver_agenda(data.items)
        ok = resultado["ok"]

        self.db.add_all([c["asignacion"] for c in ok])
        self.db.add_all([c["salida"] for c in ok])
        self.db.commit()

        return AgendaResponseBuilder.build(
            status="partial_success",
            ok=[
                {
                    "territorio_id": c["asignacion"].territorio_id,
                    "fecha": c["asignacion"].fecha_asignado.isoformat(),
                    "turno": c["salida"].turno,
                }
                for c in ok
            ],
            fail=resultado["fail"],
            meta=resultado["meta"],
        )

    def buscar_alternativa(self, item, territorios_usados, fecha_min, fecha_max):
        candidatos = self.db.query(self.territorio_repo.model).filter(
            self.territorio_repo.model.zona == item.zona,
            ~self.territorio_repo.model.id.in_(territorios_usados),
        ).all()

        candidatos_ordenados = sorted(
            candidatos,
            key=lambda t: t.ultima_fecha_completado or date.min,
        )

        for t in candidatos_ordenados:
            conflicto = self.db.query(Salida).filter(
                Salida.territorio_id == t.id,
                Salida.fecha >= fecha_min,
                Salida.fecha <= fecha_max,
            ).first()

            if not conflicto:
                return t

        return None

    def confirmar_agenda_inteligente(self, data: AgendaConfirmar) -> dict:
        try:
            nuevas_salidas = []
            reemplazos = []
            territorios_usados = set()

            fechas = [i.fecha_asignado for i in data.items]
            fecha_min = min(fechas)
            fecha_max = max(fechas)

            for item in data.items:
                conflicto = self.db.query(Salida).filter(
                    Salida.territorio_id == item.territorio_id,
                    Salida.fecha == item.fecha_asignado,
                    Salida.turno == item.turno,
                ).first()

                territorio_final = item.territorio_id

                if conflicto:
                    alternativa = self.buscar_alternativa(
                        item,
                        territorios_usados,
                        fecha_min,
                        fecha_max,
                    )

                    if alternativa:
                        reemplazos.append({
                            "territorio_original": item.territorio_id,
                            "territorio_nuevo": alternativa.id,
                            "fecha": item.fecha_asignado.isoformat(),
                            "turno": item.turno,
                        })
                        territorio_final = alternativa.id
                    else:
                        continue

                territorios_usados.add(territorio_final)
                conductor, _ = self.conductor_repo.obtener_o_crear(item.conductor)

                salida = Salida(
                    territorio_id=territorio_final,
                    conductor_id=conductor.id,
                    fecha=item.fecha_asignado,
                    turno=item.turno,
                    punto_encuentro=item.encuentro,
                )
                nuevas_salidas.append(salida)

            self.db.add_all(nuevas_salidas)
            self.db.commit()

            return {
                "status": "success",
                "total_programado": len(nuevas_salidas),
                "reemplazos": reemplazos,
                "mensaje": "Cronograma quincenal guardado con éxito",
            }

        except Exception as e:
            self.db.rollback()
            raise HTTPException(500, f"Error al procesar la agenda: {str(e)}")

    def preview_agenda(self, data: AgendaConfirmar) -> dict:
        resultado = self.resolver_agenda(data.items)

        ok = [
            {
                "territorio_id": c["asignacion"].territorio_id,
                "fecha": c["asignacion"].fecha_asignado.isoformat(),
                "turno": c["salida"].turno,
            }
            for c in resultado["ok"]
        ]

        return AgendaResponseBuilder.build(
            status="preview",
            ok=ok,
            fail=resultado["fail"],
            meta=resultado["meta"],
        )

    def eliminar_asignacion(self, asignacion_id: int) -> AsignacionDeletedOut:
        try:
            asignacion = self.asignacion_repo.obtener_por_id(asignacion_id)
            if not asignacion:
                raise HTTPException(
                    status_code=404,
                    detail=f"Asignación {asignacion_id} no encontrada",
                )

            self.db.execute(
                text("DELETE FROM public.manzanas_completadas WHERE asignacion_id = :asig_id"),
                {"asig_id": asignacion_id},
            )

            self.asignacion_repo.eliminar(asignacion)
            self.db.commit()

        except HTTPException:
            self.db.rollback()
            raise
        except Exception as e:
            self.db.rollback()
            raise HTTPException(status_code=500, detail=f"Error al eliminar: {str(e)}") from e

        return AsignacionDeletedOut(
            message="Asignación eliminada correctamente",
            asignacion_id=asignacion_id,
        )

    def obtener_sugerencias(self, rango: int = 3):
        try:
            territorios = self.territorio_repo.obtener_sugerencias_antiguedad(rango=rango)

            return [
                {
                    "id": t.id,
                    "numero": t.numero,
                    "zona": t.zona,
                    "ultima_visita": t.ultima_fecha_completado.isoformat() if t.ultima_fecha_completado else "Nunca",
                    "estado": "disponible",
                }
                for t in territorios
            ]
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Error al obtener sugerencias: {str(e)}")

    def completar_asignacion(self, asignacion_id: int):
        asignacion = self.asignacion_repo.completar(asignacion_id)
        estado = self.territorio_service.obtener_estado_planilla(asignacion.territorio_id)

        if estado.total_salidas % 5 == 0:
            self.automatizar_nueva_planilla(estado)

    def automatizar_nueva_planilla(self, estado):
        proximo_ciclo = estado.proximo_ciclo
        zona = self.territorio_repo.obtener_zona(estado.numero)

        service_planilla = self.territorio_service
        nuevo_nombre = service_planilla.obtener_nombre_dinamico(zona, proximo_ciclo)

        self.planilla_repo.crear_planilla(
            zona=zona,
            ciclo=proximo_ciclo,
            nombre_planilla=nuevo_nombre,
            anio=obtener_anio_servicio(),
        )
"""
domain/asignacion/schema.py
"""

from datetime import date
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from domain.planilla.schema import PlanillaOut


class AsignacionCreate(BaseModel):
    numero_territorio: int
    conductor: str
    fecha_asignado: date
    fecha_completado: Optional[date] = None
    letras: list[str] = Field(
        ...,
        min_length=1,
        description="Letras de manzanas elegidas por el usuario, ej. ['a', 'b']",
    )
    manzana_ids: Optional[list[int]] = Field(
        default=None,
        description="Alternativa técnica por ID de manzana (mínimo 1)",
    )

    @field_validator("conductor")
    @classmethod
    def conductor_no_vacio(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("El nombre del conductor no puede estar vacío")
        return v

    @model_validator(mode="after")
    def validar_seleccion_minima(self):
        letras_limpias = [
            l.strip().lower() for l in (self.letras or []) if l and l.strip()
        ]
        ids_limpios = [
            int(mid) for mid in (self.manzana_ids or []) if int(mid) > 0
        ]
        if not letras_limpias and not ids_limpios:
            raise ValueError(
                "Debes seleccionar al menos una manzana (letra o manzana_id)"
            )
        self.letras = list(dict.fromkeys(letras_limpias)) if letras_limpias else None
        self.manzana_ids = list(dict.fromkeys(ids_limpios)) if ids_limpios else None
        return self


class AsignacionUpdate(BaseModel):
    """
    Input para PUT /asignaciones/{id}.
    Todos los campos son opcionales — solo se actualizan los que llegan.
    Si llega manzana_ids, debe tener al menos 1 elemento y recalcula cantidad_abarcado.
    """
    conductor: Optional[str] = None
    fecha_asignado: Optional[date] = None
    fecha_completado: Optional[date] = None
    manzana_ids: Optional[list[int]] = None

    @field_validator("conductor")
    @classmethod
    def conductor_no_vacio(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            v = v.strip()
            if not v:
                raise ValueError("El nombre del conductor no puede estar vacío")
        return v

    @field_validator("manzana_ids")
    @classmethod
    def manzana_ids_minimo_uno(cls, v: Optional[list[int]]) -> Optional[list[int]]:
        if v is not None:
            limpios = list(dict.fromkeys(int(mid) for mid in v if int(mid) > 0))
            if not limpios:
                raise ValueError("Debe quedar al menos una manzana seleccionada")
            return limpios
        return v

    @model_validator(mode="after")
    def validar_fechas(self):
        if self.fecha_completado and self.fecha_asignado:
            if self.fecha_completado < self.fecha_asignado:
                raise ValueError(
                    "fecha_completado no puede ser anterior a fecha_asignado"
                )
        return self


class AsignacionOut(BaseModel):
    """Representación enriquecida con datos de planilla y conductor."""
    id: int
    territorio_id: int
    conductor_id: int
    conductor_nombre: Optional[str] = None

    # Campos técnicos del Trigger
    fila: Optional[int] = None
    planilla_ciclo: Optional[int] = None

    fecha_asignado: Optional[date] = None
    fecha_completado: Optional[date] = None

    manzana_ids: list[int] = Field(default_factory=list)
    letras: list[str] = Field(default_factory=list)

    # Incluye el objeto planilla completo si existe
    planilla: Optional[PlanillaOut] = None

    model_config = ConfigDict(from_attributes=True)


class AsignacionCreatedOut(BaseModel):
    """Respuesta de confirmación tras POST /asignaciones."""
    message: str
    asignacion_id: int
    conductor_creado: bool
    manzana_ids: list[int] = Field(default_factory=list)
    letras: list[str] = Field(default_factory=list)


class AsignacionUpdatedOut(BaseModel):
    """Respuesta de confirmación tras PUT /asignaciones/{id}."""
    message: str
    asignacion_id: int
    manzana_ids: list[int] = Field(default_factory=list)
    letras: list[str] = Field(default_factory=list)


class AsignacionDeletedOut(BaseModel):
    """Respuesta de confirmación tras DELETE /asignaciones/{id}."""
    message: str
    asignacion_id: int


class ItemAgendaConfirmar(BaseModel):
    territorio_id: int
    fecha_asignado: date
    turno: str  # "AM" o "PM"
    conductor: str
    encuentro: str


class AgendaConfirmar(BaseModel):
    items: list[ItemAgendaConfirmar]
    conductor_default: str = "Sin Asignar"
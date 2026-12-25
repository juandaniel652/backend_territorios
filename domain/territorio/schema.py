"""
domain/territorio/schema.py

Contratos de datos para el dominio Territorio.

Separamos Input / Output explícitamente:
  - TerritorioOut: lo que la API devuelve (nunca expone el id interno directo en listas)
  - AsignacionDeTerritorioOut: shape de cada asignación dentro de GET /territorios/{numero}
  - TerritorioConAsignacionesOut: respuesta completa del endpoint de historial

Esto reemplaza el dict crudo que se armaba directamente en app.py y querys_territorios.py.
"""

from pydantic import BaseModel, ConfigDict
from datetime import date
from typing import Optional, List


class TerritorioOut(BaseModel):
    """Representación pública de un territorio."""
    id: int
    numero: int

    model_config = ConfigDict(from_attributes=True)

class AsignacionDeTerritorioOut(BaseModel):
    """
    Shape de cada fila del historial de asignaciones de un territorio.
    Equivale a lo que antes se construía como dict crudo en app.py.
    """
    id: int
    conductor: str
    fecha_asignado: Optional[date] = None
    fecha_completado: Optional[date] = None
    cantidad_abarcado: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

class TerritorioConAsignacionesOut(BaseModel):
    """Respuesta completa para GET /territorios/{numero}."""
    territorio: int
    asignaciones: list[AsignacionDeTerritorioOut]
    mensaje: Optional[str] = None

class SugerenciaTerritorio(BaseModel):
    """
    Shape de cada ítem en la respuesta de sugerencias.
    Reemplaza el dict crudo en sugerir_territorios.py.
    """
    numero: int
    ultima_fecha: Optional[date] = None
    dias_atraso: Optional[int] = None
    severidad: str   # "nunca" | "critico" | "alto" | "normal"

class SugerenciasOut(BaseModel):
    """Respuesta completa para GET /territorios/sugerencias."""
    rango: str
    total: int
    sugerencias: list[SugerenciaTerritorio]
    cache: bool = False
    
class AgendaItemIn(BaseModel):
    numero_territorio: int
    fecha_asignado: date
    turno: str
    conductor: str
    encuentro: str

class PropuestaDiaOut(BaseModel):
    """Representa un territorio sugerido para una fecha específica."""
    territorio_id: int
    numero: int
    ultima_fecha: Optional[date] = None
    zona_descripcion: str
    turno_recomendado: str

    model_config = ConfigDict(from_attributes=True)

class PlanQuincenalOut(BaseModel):
    """
    Si decidís mantener la vista quincenal en el futuro, 
    este es el formato que evita errores.
    """
    fecha: date
    turno: str
    territorio_id: int
    numero: int
    zona: int

class TerritorioPlanillaInfo(BaseModel):
    numero: int
    total_salidas: int
    ciclo_actual: int
    fila_actual: int
    proximo_ciclo: int = 1  # Valor por defecto por seguridad
    proxima_fila: int = 1   # Valor por defecto por seguridad
    nombre_planilla: str
    anio: int
    mensaje_estado: str
    
    @classmethod
    def desde_db(cls, datos_db):
        # Aquí 'datos_db' sería lo que devuelva tu nueva query
        return cls(**datos_db)

class AsignacionPosicionada(BaseModel):
    """Shape de una asignación enriquecida con su ubicación exacta en planillas."""
    id: int
    conductor: str
    fecha_asignado: Optional[date] = None
    fecha_completado: Optional[date] = None
    cantidad_abarcado: Optional[str] = None
    ciclo: int
    fila: int
    nombre_planilla: str

    model_config = ConfigDict(from_attributes=True)

class HistorialPosicionadoOut(BaseModel):
    """Respuesta completa para GET /territorios/{numero}/historial-posicionado."""
    territorio: int
    historial_posicionado: list[AsignacionPosicionada]
    mensaje: Optional[str] = None
    

# --- NUEVOS ESQUEMAS PARA REPORTES SEMANALES ---

class SemanaDisponible(BaseModel):
    """Representa una semana calendario con datos de asignaciones para el selector."""
    label: str  # Ejemplo: "Del 12 al 18 de Oct 2026"
    fecha_inicio: date
    fecha_fin: date

    model_config = ConfigDict(from_attributes=True)


class ReporteTerritorioSemanal(BaseModel):
    """Fila de reporte de territorio hecho en una semana específica."""
    territorio_numero: int
    zona: int
    conductor_nombre: Optional[str] = None
    fecha_asignado: Optional[date] = None
    fecha_completado: Optional[date] = None
    cantidad_abarcado: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

class SemanaConReporteOut(BaseModel):
    """Estructura consolidada: Semana con su lista de reportes anidados."""
    label: str
    fecha_inicio: date
    fecha_fin: date
    reportes: List[ReporteTerritorioSemanal]

    model_config = ConfigDict(from_attributes=True)
    
class ManzanaHistorialOut(BaseModel):
    numero_territorio: int
    territorio_id: int
    manzana_id: int
    letra: str
    veces_realizada: int
    ultima_fecha_completado: Optional[date] = None
    
class ManzanasResumenOut(BaseModel):
    numero_territorio: int
    zona: int
    total_manzanas: int
    letras_manzanas: list[str]
    
class ManzanaMapaOut(BaseModel):
    manzana_id: int
    letra: str
    completada: bool
    veces_hecha: int
    ultima_vez_hecha: Optional[date] = None
    casas_senaladas: int = 0

class TerritorioMapaItemOut(BaseModel):
    territorio_id: int
    numero: int
    zona: int
    estado: str  # "disponible" | "asignado" | "completado"
    asignacion_id: Optional[int] = None
    conductor: str = ""
    fecha_asignado: Optional[date] = None
    fecha_completado: Optional[date] = None
    cantidad_abarcado: Optional[str] = None
    manzanas: dict[str, ManzanaMapaOut]  # clave: "t14-b"

class MapaEstadoOut(BaseModel):
    territorios: dict[int, TerritorioMapaItemOut]

class ComparacionTerritorioGanadorOut(BaseModel):
    ganador_numero: int | None
    ultima_fecha: date | None
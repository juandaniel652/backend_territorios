from datetime import date
from pydantic import BaseModel, Field


class CasaSenaladaBase(BaseModel):
    manzana_id: int = Field(..., gt=0)
    direccion: str = Field(..., min_length=1, max_length=255)
    comentarios: str | None = None
    fecha: date
    enlace: str | None = None
    estado: bool = True


class CasaSenaladaCreate(CasaSenaladaBase):
    pass


class CasaSenaladaUpdate(BaseModel):
    manzana_id: int | None = Field(default=None, gt=0)
    direccion: str | None = Field(default=None, min_length=1, max_length=255)
    comentarios: str | None = None
    fecha: date | None = None
    enlace: str | None = None
    estado: bool | None = None


class CasaSenaladaOut(CasaSenaladaBase):
    id: int

    class Config:
        from_attributes = True


class ManzanaConCasasOut(BaseModel):
    manzana_id: int
    letra: str
    casas: list[CasaSenaladaOut]


class TerritorioConCasasOut(BaseModel):
    territorio_id: int
    numero: int
    total_casas: int
    manzanas: list[ManzanaConCasasOut]


class CasasPorZonaOut(BaseModel):
    zona: int
    total_territorios: int
    total_manzanas: int
    total_casas: int
    territorios: list[TerritorioConCasasOut]
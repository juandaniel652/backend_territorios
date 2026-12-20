from datetime import date
from pydantic import BaseModel, Field, model_validator


class CasaSenaladaBase(BaseModel):
    manzana_id: int = Field(..., gt=0)
    direccion: str = Field(..., min_length=1, max_length=255)
    comentarios: str | None = None
    fecha: date
    enlace: str | None = None
    estado: bool = True


class CasaSenaladaCreate(BaseModel):
    manzana_id: int | None = Field(default=None, gt=0)
    numero_territorio: int | None = Field(default=None, gt=0)
    manzana_letra: str | None = Field(default=None, min_length=1, max_length=10)

    direccion: str = Field(..., min_length=1)
    fecha: date
    comentarios: str | None = None
    enlace: str | None = None
    estado: bool = True

    @model_validator(mode="after")
    def validar_manzana_o_ubicacion(self):
        tiene_id = self.manzana_id is not None
        tiene_ubicacion = (
            self.numero_territorio is not None
            and bool(self.manzana_letra and self.manzana_letra.strip())
        )
        if not tiene_id and not tiene_ubicacion:
            raise ValueError(
                "Debe enviarse manzana_id o bien numero_territorio y manzana_letra."
            )
        return self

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
    
class ClaveAccesoCasasIn(BaseModel):
    clave: str = Field(..., min_length=1, max_length=255)


class TokenCasasOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
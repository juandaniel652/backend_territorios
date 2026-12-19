from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from api.deps import get_db
from domain.casas_senaladas.repository import CasasSenaladasRepository
from domain.casas_senaladas.schema import (
    CasaSenaladaCreate,
    CasaSenaladaOut,
    CasaSenaladaUpdate,
    CasasPorZonaOut,
)
from domain.casas_senaladas.service import CasasSenaladasService

router = APIRouter(prefix="/casas-senaladas", tags=["Casas Señaladas"])


def get_service(db: Session = Depends(get_db)) -> CasasSenaladasService:
    return CasasSenaladasService(CasasSenaladasRepository(db))


@router.get("", response_model=list[CasaSenaladaOut])
def listar_casas(
    solo_activas: bool | None = Query(default=None),
    service: CasasSenaladasService = Depends(get_service),
):
    return service.listar(solo_activas=solo_activas)


@router.get("/por-zona", response_model=CasasPorZonaOut)
def casas_por_zona(
    zona: int = Query(..., ge=1),
    solo_activas: bool = Query(True),
    service: CasasSenaladasService = Depends(get_service),
):
    return service.por_zona(zona=zona, solo_activas=solo_activas)


@router.get("/{casa_id}", response_model=CasaSenaladaOut)
def obtener_casa(
    casa_id: int,
    service: CasasSenaladasService = Depends(get_service),
):
    return service.obtener(casa_id)


@router.post("", response_model=CasaSenaladaOut, status_code=status.HTTP_201_CREATED)
def crear_casa(
    payload: CasaSenaladaCreate,
    service: CasasSenaladasService = Depends(get_service),
):
    return service.crear(payload)


@router.patch("/{casa_id}", response_model=CasaSenaladaOut)
def editar_casa(
    casa_id: int,
    payload: CasaSenaladaUpdate,
    service: CasasSenaladasService = Depends(get_service),
):
    return service.editar(casa_id, payload)


@router.delete("/{casa_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_casa(
    casa_id: int,
    service: CasasSenaladasService = Depends(get_service),
):
    service.eliminar(casa_id)
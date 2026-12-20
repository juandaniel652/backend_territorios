from fastapi import HTTPException, status
from domain.casas_senaladas.repository import CasasSenaladasRepository
from domain.casas_senaladas.schema import (
    CasaSenaladaCreate,
    CasaSenaladaOut,
    CasaSenaladaUpdate,
    CasasPorZonaOut,
    ManzanaConCasasOut,
    TerritorioConCasasOut,
    ClaveAccesoCasasIn, 
    TokenCasasOut
)
from core.security import create_casas_access_token, verify_password



class CasasSenaladasService:
    def __init__(self, repo: CasasSenaladasRepository):
        self.repo = repo

    def listar(self, solo_activas: bool | None = None) -> list[CasaSenaladaOut]:
        rows = self.repo.listar(solo_activas=solo_activas)
        return [CasaSenaladaOut(**r) for r in rows]

    def obtener(self, casa_id: int) -> CasaSenaladaOut:
        row = self.repo.obtener_por_id(casa_id)
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Casa señalada no encontrada",
            )
        return CasaSenaladaOut(**row)

    def crear(self, payload: CasaSenaladaCreate) -> CasaSenaladaOut:
        manzana_id = payload.manzana_id

        if manzana_id is not None:
            if not self.repo.manzana_existe(manzana_id):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="La manzana_id no existe",
                )
        else:
            letra = (payload.manzana_letra or "").strip().upper()
            manzana_id = self.repo.resolver_manzana_id_por_territorio_y_letra(
                numero_territorio=payload.numero_territorio,
                letra=letra,
            )
            if manzana_id is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"No existe la manzana '{letra}' para el territorio {payload.numero_territorio}",
                )

        data = {
            "manzana_id": manzana_id,
            "direccion": payload.direccion.strip(),
            "comentarios": payload.comentarios,
            "fecha": payload.fecha,
            "enlace": payload.enlace,
            "estado": payload.estado,
        }
        row = self.repo.crear(data)
        return CasaSenaladaOut(**row)

    def editar(self, casa_id: int, payload: CasaSenaladaUpdate) -> CasaSenaladaOut:
        data = payload.model_dump(exclude_unset=True)
        if "manzana_id" in data and not self.repo.manzana_existe(data["manzana_id"]):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="La manzana_id no existe",
            )
        if "direccion" in data and data["direccion"] is not None:
            data["direccion"] = data["direccion"].strip()

        row = self.repo.actualizar(casa_id, data)
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Casa señalada no encontrada",
            )
        return CasaSenaladaOut(**row)

    def eliminar(self, casa_id: int) -> None:
        eliminada = self.repo.eliminar(casa_id)
        if not eliminada:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Casa señalada no encontrada",
            )

    def por_zona(self, zona: int, solo_activas: bool = True) -> CasasPorZonaOut:
        rows = self.repo.filas_por_zona(zona=zona, solo_activas=solo_activas)
        estructura: dict[int, dict] = {}
        manzanas_vistas: set[int] = set()

        for r in rows:
            tid = r["territorio_id"]
            mid = r["manzana_id"]
            manzanas_vistas.add(mid)

            terr = estructura.setdefault(
                tid,
                {"territorio_id": tid, "numero": r["territorio_numero"], "manzanas": {}},
            )
            mz = terr["manzanas"].setdefault(
                mid,
                {"manzana_id": mid, "letra": r["manzana_letra"], "casas": []},
            )
            mz["casas"].append(
                CasaSenaladaOut(
                    id=r["id"],
                    manzana_id=r["manzana_id"],
                    direccion=r["direccion"],
                    comentarios=r["comentarios"],
                    fecha=r["fecha"],
                    enlace=r["enlace"],
                    estado=bool(r["estado"]),
                )
            )

        territorios_out: list[TerritorioConCasasOut] = []
        total_casas = 0
        for item in estructura.values():
            manzanas_list = [ManzanaConCasasOut(**m) for m in item["manzanas"].values()]
            t_casas = sum(len(m.casas) for m in manzanas_list)
            total_casas += t_casas
            territorios_out.append(
                TerritorioConCasasOut(
                    territorio_id=item["territorio_id"],
                    numero=item["numero"],
                    total_casas=t_casas,
                    manzanas=manzanas_list,
                )
            )

        return CasasPorZonaOut(
            zona=zona,
            total_territorios=len(territorios_out),
            total_manzanas=len(manzanas_vistas),
            total_casas=total_casas,
            territorios=territorios_out,
        )
        
    def autenticar_acceso(self, payload: ClaveAccesoCasasIn) -> TokenCasasOut:
        registro = self.repo.obtener_clave_acceso_activa()
        if not registro or not verify_password(payload.clave, registro["clave_hash"]):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Clave incorrecta",
            )
        token = create_casas_access_token()
        return TokenCasasOut(access_token=token, token_type="bearer")
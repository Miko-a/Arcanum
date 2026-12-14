"""Admin access to the GenshinDB reference catalog stored in PostgreSQL."""

from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from kb import db

Element = Literal["Anemo", "Cryo", "Dendro", "Electro", "Geo", "Hydro", "None", "Pyro"]
WeaponType = Literal["Bow", "Catalyst", "Claymore", "Polearm", "Sword"]
CatalogId = Annotated[int, Path(ge=1, le=2**63 - 1)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
WEAPON_CODES = {
    "Bow": "WEAPON_BOW",
    "Catalyst": "WEAPON_CATALYST",
    "Claymore": "WEAPON_CLAYMORE",
    "Polearm": "WEAPON_POLE",
    "Sword": "WEAPON_SWORD_ONE_HAND",
}


class CatalogInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name

    def fields(self) -> dict:
        return {key: None if value == "" else value for key, value in self.model_dump().items()}


class CharacterInput(CatalogInput):
    element: Element
    weapon_type: WeaponType
    rarity: Annotated[int, Field(strict=True, ge=4, le=5)]
    description: LongText | None = None

    def fields(self) -> dict:
        return {
            **super().fields(), "element_code": f"ELEMENT_{self.element.upper()}",
            "weapon_type_code": WEAPON_CODES[self.weapon_type],
        }


class WeaponInput(CatalogInput):
    weapon_type: WeaponType
    rarity: Annotated[int, Field(strict=True, ge=1, le=5)]
    dupe_alias: ShortText | None = None
    description: LongText | None = None
    effect: LongText | None = None

    def fields(self) -> dict:
        return {**super().fields(), "weapon_type_code": WEAPON_CODES[self.weapon_type]}


class ArtifactInput(CatalogInput):
    effect_1pc: LongText | None = None
    effect_2pc: LongText | None = None
    effect_4pc: LongText | None = None


def record(row: dict | None, key: str, model: type[CatalogInput]) -> dict:
    if row is None:
        raise HTTPException(404, "Data katalog tidak ditemukan.")
    return {"id": row[key], **{field: row[field] for field in model.model_fields}}


def deleted(found: bool) -> Response:
    if not found:
        raise HTTPException(404, "Data katalog tidak ditemukan.")
    return Response(status_code=204)


async def catalog_errors():
    try:
        yield
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "Nama atau varian katalog sudah digunakan.") from None
    except (psycopg.errors.ForeignKeyViolation, psycopg.errors.RestrictViolation):
        raise HTTPException(409, "Data masih dirujuk oleh panduan atau hasil parser.") from None
    except psycopg.errors.CheckViolation:
        raise HTTPException(422, "Isian tidak memenuhi aturan katalog.") from None
    except (psycopg.Error, db.DatabaseConfigurationError):
        raise HTTPException(503, "Database katalog tidak dapat diakses.") from None


def catalog_router(current_admin) -> APIRouter:
    router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(current_admin), Depends(catalog_errors)])

    @router.get("/characters")
    def list_characters() -> list[dict]:
        return [record(row, "character_id", CharacterInput) for row in db.list_characters(limit=None)]

    @router.post("/characters", status_code=201)
    def create_character(body: CharacterInput) -> dict:
        return record(db.create_character(**body.fields()), "character_id", CharacterInput)

    @router.put("/characters/{row_id}")
    def update_character(row_id: CatalogId, body: CharacterInput) -> dict:
        return record(db.update_character(row_id, **body.fields()), "character_id", CharacterInput)

    @router.delete("/characters/{row_id}", status_code=204)
    def delete_character(row_id: CatalogId) -> Response:
        return deleted(db.delete_character(row_id))

    @router.get("/weapons")
    def list_weapons() -> list[dict]:
        return [record(row, "weapon_id", WeaponInput) for row in db.list_weapons(limit=None)]

    @router.post("/weapons", status_code=201)
    def create_weapon(body: WeaponInput) -> dict:
        return record(db.create_weapon(**body.fields()), "weapon_id", WeaponInput)

    @router.put("/weapons/{row_id}")
    def update_weapon(row_id: CatalogId, body: WeaponInput) -> dict:
        return record(db.update_weapon(row_id, **body.fields()), "weapon_id", WeaponInput)

    @router.delete("/weapons/{row_id}", status_code=204)
    def delete_weapon(row_id: CatalogId) -> Response:
        return deleted(db.delete_weapon(row_id))

    @router.get("/artifacts")
    def list_artifacts() -> list[dict]:
        return [record(row, "artifact_id", ArtifactInput) for row in db.list_artifacts(limit=None)]

    @router.post("/artifacts", status_code=201)
    def create_artifact(body: ArtifactInput) -> dict:
        return record(db.create_artifact(rarities=(), **body.fields()), "artifact_id", ArtifactInput)

    @router.put("/artifacts/{row_id}")
    def update_artifact(row_id: CatalogId, body: ArtifactInput) -> dict:
        return record(db.update_artifact(row_id, **body.fields()), "artifact_id", ArtifactInput)

    @router.delete("/artifacts/{row_id}", status_code=204)
    def delete_artifact(row_id: CatalogId) -> Response:
        return deleted(db.delete_artifact(row_id))

    return router

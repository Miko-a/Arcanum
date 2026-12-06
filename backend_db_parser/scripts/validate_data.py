from __future__ import annotations
import argparse, os, sys
from pathlib import Path
from typing import Any
import psycopg
try:
    from .catalog_io import CatalogInputError, load_category, optional_text, parse_rarity, parse_rarities, piece_name, required_text, source_id, validate_unique_names, value
    from .load_json import ARTIFACT_SLOTS, validate_records
except ImportError:
    from catalog_io import CatalogInputError, load_category, optional_text, parse_rarity, parse_rarities, piece_name, required_text, source_id, validate_unique_names, value
    from load_json import ARTIFACT_SLOTS, validate_records
ROOT=Path(__file__).resolve().parents[1]

def load_inputs(args):
    chars,_=load_category(args.characters,collection_keys=("characters","Character","character"))
    arts,_=load_category(args.artifacts,collection_keys=("artifacts","Artifacts","artifact","Artifact"))
    weapons,_=load_category(args.weapons,collection_keys=("weapons","Weapons","weapon","Weapon"))
    ds={"characters":chars,"artifacts":arts,"weapons":weapons}
    validate_unique_names(ds); validate_records(ds)
    return ds

def validate_characters(conn,records):
    matched=0; errors=[]
    for r in records:
        sid=source_id(r,"character")
        db=conn.execute("SELECT name, fullname, title, description, rarity, element, element_code, weapon_type, weapon_type_code FROM characters WHERE source_id=%s",(sid,)).fetchone()
        expected=(required_text(r,"name","name"),optional_text(value(r,"fullname","fullName")),optional_text(r.get("title")),optional_text(value(r,"description")),parse_rarity(r.get("rarity"),label=f"{sid}.rarity",allowed={4,5}),required_text(r,"element","elementText","element"),optional_text(r.get("elementType")),required_text(r,"weapon type","weaponText","weaponType"),optional_text(r.get("weaponType")))
        if db is None: errors.append(f"Character source id {sid} missing from DB")
        elif tuple(db)!=expected: errors.append(f"Character mismatch {r.get('name')} (source_id={sid}): DB={tuple(db)!r}; expected={expected!r}")
        else: matched+=1
    return matched,errors

def validate_artifacts(conn,records):
    matched=0; errors=[]
    for r in records:
        sid=source_id(r,"artifact"); name=required_text(r,"name","name")
        db=conn.execute("SELECT artifact_id,name,effect_1pc,effect_2pc,effect_4pc FROM artifacts WHERE source_id=%s",(sid,)).fetchone()
        expected=(name,optional_text(value(r,"effect1Pc","1pc","effect_1pc")),optional_text(value(r,"effect2Pc","2pc","effect_2pc")),optional_text(value(r,"effect4Pc","4pc","effect_4pc")))
        if db is None: errors.append(f"Artifact source id {sid} missing from DB"); continue
        aid=db[0]
        if tuple(db[1:])!=expected: errors.append(f"Artifact effects mismatch {name} (source_id={sid})"); continue
        rarities={x[0] for x in conn.execute("SELECT rarity FROM artifact_rarities WHERE artifact_id=%s",(aid,)).fetchall()}
        expected_rarities=set(parse_rarities(value(r,"rarityList","rarity"),label=f"{name}.rarity",allowed={1,2,3,4,5}))
        if rarities!=expected_rarities: errors.append(f"Artifact rarity mismatch {name}: DB={sorted(rarities)}, JSON={sorted(expected_rarities)}"); continue
        dbpieces={x[0]:x[1] for x in conn.execute("SELECT slot,piece_name FROM artifact_pieces WHERE artifact_id=%s",(aid,)).fetchall()}
        expieces={}
        for slot in ARTIFACT_SLOTS:
            v=piece_name(r.get(slot),slot=slot,record_name=name)
            if v: expieces[slot]=v
        if dbpieces!=expieces: errors.append(f"Artifact pieces mismatch {name}: DB={dbpieces!r}, JSON={expieces!r}"); continue
        matched+=1
    return matched,errors

def validate_weapons(conn,records):
    matched=0; errors=[]
    for r in records:
        sid=source_id(r,"weapon"); name=required_text(r,"name","name")
        refinements={k:r[k] for k in ("r1","r2","r3","r4","r5") if isinstance(r.get(k),dict)}
        stats={k:r[k] for k in ("baseAtkValue","mainStatType","mainStatText","baseStatText") if k in r}
        r1=r.get("r1") if isinstance(r.get("r1"),dict) else {}
        expected=(name,optional_text(r.get("dupealias")),required_text(r,"weapon type","weaponText","weaponType"),optional_text(r.get("weaponType")),parse_rarity(r.get("rarity"),label=f"{name}.rarity",allowed={1,2,3,4,5}),optional_text(r.get("baseStatText")),optional_text(r.get("effectName")),optional_text(value(r1,"description")),optional_text(r.get("effectTemplateRaw")),optional_text(r.get("description")),optional_text(r.get("descriptionRaw")),float(r["baseAtkValue"]) if r.get("baseAtkValue") is not None else None,optional_text(r.get("mainStatType")),optional_text(r.get("baseStatText")),stats,refinements)
        db=conn.execute("""SELECT name,dupe_alias,weapon_type,weapon_type_code,rarity,subvalue,effect_name,effect,effect_template_raw,description,description_raw,base_attack_value,main_stat_type,base_stat_text,stats,refinements FROM weapons WHERE source_id=%s""",(sid,)).fetchone()
        if db is None: errors.append(f"Weapon source id {sid} missing from DB")
        elif tuple(db)!=expected: errors.append(f"Weapon mismatch {name} (source_id={sid})")
        else: matched+=1
    return matched,errors

def parse_args():
    p=argparse.ArgumentParser(description="Compare imported PostgreSQL catalog against actual GenshinDB JSON folders.")
    p.add_argument("--characters",type=Path,default=ROOT/"data/genshindb/characters")
    p.add_argument("--artifacts",type=Path,default=ROOT/"data/genshindb/artifacts")
    p.add_argument("--weapons",type=Path,default=ROOT/"data/genshindb/weapons")
    p.add_argument("--database-url",default=os.getenv("PG_APP_URL"))
    return p.parse_args()

def main():
    a=parse_args()
    try:
        ds=load_inputs(a)
        if not a.database_url: raise RuntimeError("Set PG_APP_URL to the genshin_build_advisor database.")
        with psycopg.connect(a.database_url) as conn:
            results={"Characters":validate_characters(conn,ds["characters"]),"Artifacts":validate_artifacts(conn,ds["artifacts"]),"Weapons":validate_weapons(conn,ds["weapons"])}
        total=0; errors=[]
        print("GenshinDB JSON folders ↔ PostgreSQL validation")
        for label,(matched,errs) in results.items():
            total+=matched; errors.extend(errs); print(f"{label:12}: {matched} matched / {matched+len(errs)} checked")
        if errors:
            print(f"\nMISMATCHES ({len(errors)}):")
            for e in errors[:100]: print("-",e)
            if len(errors)>100: print(f"... and {len(errors)-100} more")
            return 1
        print(f"\nAll {total} source records match PostgreSQL.")
        return 0
    except Exception as exc:
        print(f"VALIDATION FAILED: {type(exc).__name__}: {exc}",file=sys.stderr); return 1
if __name__=="__main__": raise SystemExit(main())

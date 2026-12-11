"""On-demand Prydwen parser retriever bridging Anggota 2's backend_db_parser with Anggota 1's RAG."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Optional

from .retriever_fixture import BaseRetriever, FixtureRetriever, _norm_profile
from .schemas import ChunkMetadata, RecommendationItem, RetrievedChunk, StructuredRetrievalQuery

F2P_HINT_WEAPONS = {
    "the catch",
    '"the catch"',
    "favonius lance",
    "favonius sword",
    "favonius codex",
    "white tassel",
    "prototype amber",
    "tidal shadow",
    "ring of yaxche",
    "magic guide",
    "rainslasher",
    "blackcliff agate",
    "missive windspear",
    "sacrificial fragments",
    "fleuve cendre ferryman",
    "amenoma kageuchi",
    "harbinger of dawn",
}


def _profile_label(profile_key: str) -> str:
    mapping = {
        "main_dps": "Main DPS",
        "reaction_dps": "Reaction DPS",
        "support": "Support",
        "general": "General",
    }
    return mapping.get(profile_key.lower(), profile_key)


def _is_f2p_weapon(name: str, refinement: Optional[int], notes: Optional[str]) -> bool:
    norm = name.strip().strip('"').lower()
    if norm in F2P_HINT_WEAPONS:
        return True
    if "f2p" in (notes or "").lower():
        return True
    if refinement == 5 and norm not in {"deathmatch", "serpent spine", "sacrificial jade", "ballad of the fjords"}:
        return True
    return False


def parser_output_to_chunks(parsed: dict[str, Any]) -> list[RetrievedChunk]:
    """Convert backend_db_parser JSON output into RetrievedChunk list (Baseline Section 5J)."""
    character_name = str(parsed.get("character") or "").strip()
    if not character_name:
        return []

    source = parsed.get("source") or {}
    source_url = str(source.get("url") or "https://www.prydwen.gg/genshin-impact/")
    build = parsed.get("build") or {}

    char_id = int(hashlib.sha256(character_name.lower().encode("utf-8")).hexdigest()[:8], 16)
    chunks: list[RetrievedChunk] = []
    chunk_idx = 0

    # 1. Artifact profiles -> artifact_recommendation chunks
    artifact_profiles: dict[str, Any] = build.get("artifact_profiles") or {}
    for prof_key, prof_data in artifact_profiles.items():
        items = (prof_data or {}).get("items") or []
        if not items:
            continue
        prof_label = _profile_label(prof_key)
        recs: list[RecommendationItem] = []
        content_parts: list[str] = [f"{character_name} {prof_label} artifacts:"]
        for rank_i, item in enumerate(items, start=1):
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            reason = item.get("reason")
            conds = item.get("conditions") or []
            condition = "; ".join(str(c) for c in conds if c) or None
            classification = item.get("source_classification") or "alternative"
            recs.append(
                RecommendationItem(
                    entity_type="artifact",
                    canonical_name=name,
                    rank=rank_i,
                    classification=classification,
                    reason=reason,
                    condition=condition,
                )
            )
            desc = f"Rank {rank_i} {name}"
            if reason:
                desc += f" ({reason})"
            content_parts.append(desc + ".")

        if recs:
            chunks.append(
                RetrievedChunk(
                    chunk_id=char_id * 100 + chunk_idx,
                    parser_run_id=1,
                    character_id=char_id,
                    character_name=character_name,
                    chunk_index=chunk_idx,
                    chunk_type="artifact_recommendation",
                    section_title=f"Build > Artifacts ({prof_label})",
                    build_profile=prof_label,
                    content=" ".join(content_parts),
                    similarity_score=0.92,
                    metadata=ChunkMetadata(
                        schema_version="1.0",
                        category="artifact",
                        recommendations=recs,
                        source_section=f"Build > Artifacts ({prof_label})",
                        source_url=source_url,
                    ),
                )
            )
            chunk_idx += 1

    # 2. Weapon recommendations -> weapon_recommendation chunks (+ dedicated F2P chunk if any)
    weapon_groups = (build.get("weapon_recommendations") or {}).get("groups") or []
    for group in weapon_groups:
        rows = (group or {}).get("rows") or []
        if not rows:
            continue
        team_view = group.get("team_view")
        section = f"Build > Weapons ({team_view})" if team_view else "Build > Weapons"
        recs_all: list[RecommendationItem] = []
        recs_f2p: list[RecommendationItem] = []
        content_all = [f"{character_name} weapons ({team_view or 'General'}):"]
        content_f2p = [f"{character_name} F2P weapons ({team_view or 'General'}):"]

        for rank_i, row in enumerate(rows, start=1):
            wname = str(row.get("weapon") or "").strip().strip('"')
            if not wname:
                continue
            ref = row.get("refinement")
            notes = row.get("notes")
            f2p = _is_f2p_weapon(wname, ref, notes)
            rec = RecommendationItem(
                entity_type="weapon",
                canonical_name=wname,
                rank=rank_i,
                classification="f2p" if f2p else ("primary" if rank_i == 1 else "alternative"),
                reason=notes,
                condition="F2P / budget option." if f2p else None,
            )
            recs_all.append(rec)
            content_all.append(f"Rank {rank_i} {wname}" + (f" ({notes})" if notes else "") + ".")
            if f2p:
                recs_f2p.append(rec)
                content_f2p.append(f"Rank {rank_i} {wname}" + (f" ({notes})" if notes else "") + ".")

        if recs_all:
            chunks.append(
                RetrievedChunk(
                    chunk_id=char_id * 100 + chunk_idx,
                    parser_run_id=1,
                    character_id=char_id,
                    character_name=character_name,
                    chunk_index=chunk_idx,
                    chunk_type="weapon_recommendation",
                    section_title=section,
                    build_profile=None,
                    build_context_type="budget",
                    build_context_value="any",
                    content=" ".join(content_all),
                    similarity_score=0.90,
                    metadata=ChunkMetadata(
                        schema_version="1.0",
                        category="weapon",
                        recommendations=recs_all,
                        source_section=section,
                        source_url=source_url,
                    ),
                )
            )
            chunk_idx += 1

        if recs_f2p:
            chunks.append(
                RetrievedChunk(
                    chunk_id=char_id * 100 + chunk_idx,
                    parser_run_id=1,
                    character_id=char_id,
                    character_name=character_name,
                    chunk_index=chunk_idx,
                    chunk_type="weapon_recommendation",
                    section_title=f"{section} (F2P)",
                    build_profile=None,
                    build_context_type="budget",
                    build_context_value="F2P",
                    content=" ".join(content_f2p),
                    similarity_score=0.95,
                    metadata=ChunkMetadata(
                        schema_version="1.0",
                        category="weapon",
                        recommendations=recs_f2p,
                        source_section=section,
                        source_url=source_url,
                    ),
                )
            )
            chunk_idx += 1

    return chunks


class OnDemandParserRetriever(BaseRetriever):
    """Checks local fixture/cache first; if missing, invokes backend_db_parser on demand."""

    def __init__(
        self,
        fixture_path: Optional[Path] = None,
        parser_dir: Optional[Path] = None,
        verbose: bool = True,
    ) -> None:
        self.fixture_retriever = FixtureRetriever(fixture_path) if fixture_path and fixture_path.is_file() else None
        self.parser_dir = parser_dir or (Path(__file__).resolve().parents[2] / "backend_db_parser")
        self.verbose = verbose
        self._session_cache: dict[str, list[RetrievedChunk]] = {}
        self._catalog: Optional[dict[str, Any]] = None

    def _filter_chunks(
        self, chunks: list[RetrievedChunk], query: StructuredRetrievalQuery, top_k: int
    ) -> list[RetrievedChunk]:
        candidates = list(chunks)
        if query.build_profile:
            target_prof = _norm_profile(query.build_profile)
            if target_prof and target_prof != "general":
                prof_matches = [
                    c
                    for c in candidates
                    if c.build_profile is None or _norm_profile(c.build_profile) == target_prof
                ]
                exact_prof = [
                    c for c in candidates if _norm_profile(c.build_profile) == target_prof
                ]
                if exact_prof:
                    candidates = [
                        c for c in candidates if c.build_profile is None or c in exact_prof
                    ]
                elif prof_matches:
                    candidates = prof_matches

        if query.category in ("artifact", "weapon"):
            candidates = [c for c in candidates if c.metadata.category == query.category]

        if query.budget == "F2P":
            dedicated_f2p = [
                c for c in candidates if (c.build_context_value or "").lower() == "f2p"
            ]
            if dedicated_f2p:
                candidates = dedicated_f2p

        candidates.sort(key=lambda c: c.similarity_score, reverse=True)
        return candidates[:top_k]

    def _acquire_from_parser(self, character: str) -> list[RetrievedChunk]:
        if not self.parser_dir.is_dir():
            return []

        parser_str = str(self.parser_dir)
        if parser_str not in sys.path:
            sys.path.insert(0, parser_str)

        try:
            import acquire_character as acq  # type: ignore[import-not-found]
        except Exception as exc:
            if self.verbose:
                print(f"[Parser] Gagal memuat backend_db_parser: {exc}")
            return []

        try:
            if self._catalog is None:
                # Try PostgreSQL first; fall back to local JSON catalog if psycopg/DB is unavailable
                try:
                    self._catalog, _ = acq.load_catalog(source="database")
                except Exception:
                    audit_catalog = Path(__file__).resolve().parents[3] / "audit-10-characters-v0.2.5" / "item_catalog.json"
                    if acq.CATALOG_PATH.is_file():
                        self._catalog, _ = acq.load_catalog(source="file")
                    elif audit_catalog.is_file():
                        self._catalog = json.loads(audit_catalog.read_text(encoding="utf-8"))
                    else:
                        self._catalog, _ = acq.load_catalog(use_sample=True)

            # Auto-sync Prydwen directory index once if not cached yet
            if not acq.PRYDWEN_INDEX_PATH.is_file():
                if self.verbose:
                    print("[Parser] Sinkronisasi index karakter Prydwen (1x)...")
                html, _ = acq.request_prydwen(acq.INDEX_URL)
                acq.sync_prydwen_index(html)

            if self.verbose:
                print(f"[Parser] Mengambil data '{character}' dari Prydwen...")
            try:
                canonical, parsed_data, mode = acq.acquire_character(character, self._catalog)
                if self.verbose:
                    print(f"[Parser] Berhasil memuat '{canonical}' (mode: {mode}).")
                return parser_output_to_chunks(parsed_data)
            except Exception as acq_exc:
                # Fallback: character may exist on Prydwen before GenshinDB API updates (e.g. Mitya)
                index_data = acq.load_json(acq.PRYDWEN_INDEX_PATH) or {}
                page_record = acq.resolve_prydwen_page(character, index_data)
                if not page_record:
                    raise acq_exc
                if self.verbose:
                    print(
                        f"[Parser] '{character}' belum di GenshinDB, tetapi ditemukan di Prydwen "
                        f"({page_record['url']}). Mem-parse langsung..."
                    )
                clean_name = re.sub(r"\s+new$", "", str(page_record["name"]), flags=re.IGNORECASE).strip()
                html, _ = acq.request_prydwen(page_record["url"])
                parsed_data = acq.extract_build(
                    html, clean_name, page_record["url"], self._catalog, False
                )
                if self.verbose:
                    print(f"[Parser] Berhasil memuat '{clean_name}' (mode: prydwen_direct).")
                return parser_output_to_chunks(parsed_data)
        except Exception as exc:
            if self.verbose:
                print(f"[Parser] Data '{character}' tidak ditemukan / gagal diparse: {exc}")
            return []

    def retrieve(self, query: StructuredRetrievalQuery, top_k: int = 3) -> list[RetrievedChunk]:
        if not query.character:
            return []

        key = query.character.strip().lower()

        # 1. Check session cache
        if key in self._session_cache:
            return self._filter_chunks(self._session_cache[key], query, top_k)

        # 2. Check local fixture first
        if self.fixture_retriever is not None:
            fixture_hits = self.fixture_retriever.retrieve(query, top_k=top_k)
            if fixture_hits:
                return fixture_hits

        # 3. On-demand request to backend_db_parser
        parsed_chunks = self._acquire_from_parser(query.character)
        self._session_cache[key] = parsed_chunks
        if not parsed_chunks:
            return []
        return self._filter_chunks(parsed_chunks, query, top_k)

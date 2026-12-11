"""Parse Prydwen's Genshin Impact tier list into character roles.

The tier list page (https://www.prydwen.gg/genshin-impact/tier-list) is
server-rendered. Each tier row has three columns, one per role:

    div.custom-tier-burst.dps       On-Field DPS
    div.custom-tier-burst.sub-dps   Damage Support
    div.custom-tier-burst.support   Pure Support / Sustain

A character can appear in several columns (e.g. Raiden Shogun is On-Field DPS
and Damage Support). The parser reads only what the page shows; it does not
derive roles from the build guides.
"""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup, Tag

from kb.utils import norm

TIER_LIST_URL = "https://www.prydwen.gg/genshin-impact/tier-list"
TIER_LIST_PARSER_VERSION = "1.0"

# Column class on the page -> role key used in the database and retrieval.
ROLE_BY_CLASS = {
    "dps": "on_field_dps",
    "sub-dps": "damage_support",
    "support": "pure_support",
}
ROLE_LABELS = {
    "on_field_dps": "On-Field DPS",
    "damage_support": "Damage Support",
    "pure_support": "Pure Support / Sustain",
}
ROLES = tuple(ROLE_LABELS)


class TierListError(RuntimeError):
    pass


def _column_role(column: Tag) -> str | None:
    for css_class in column.get("class", []):
        if css_class in ROLE_BY_CLASS:
            return ROLE_BY_CLASS[css_class]
    return None


def _card_tags(card: Tag) -> list[str]:
    # Tags are shown as "flexible," "CC": strip the separators.
    tags = [norm(tag.get_text(" ", strip=True)).strip(", ") for tag in card.select("span.single-tag")]
    return [tag for tag in dict.fromkeys(tags) if tag]


def parse_tier_list(html: str) -> list[dict[str, Any]]:
    """Return one entry per (character, role): name, slug, role, tier, tags.

    Entries keep page order (best tier first). If a character were listed twice
    in the same role, the first (higher) tier is kept.
    """
    soup = BeautifulSoup(html, "lxml")
    root = soup.select_one("div.custom-tier-list-genshin")
    if root is None:
        raise TierListError(
            "Tier list tidak ditemukan (div.custom-tier-list-genshin). "
            "Struktur halaman Prydwen mungkin berubah; data lama tidak ditimpa."
        )

    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for tier_row in root.select("div.custom-tier"):
        rating = tier_row.select_one("div.tier-rating")
        tier = norm(rating.get_text(" ", strip=True)) if rating else ""
        if not tier:
            continue
        for column in tier_row.select("div.custom-tier-burst"):
            role = _column_role(column)
            if role is None:
                continue
            for card in column.select("div.pw-card"):
                name_node = card.select_one("span.emp-name")
                link = card.select_one('a[href*="/genshin-impact/characters/"]')
                name = norm(name_node.get_text(" ", strip=True)) if name_node else ""
                if not name:
                    continue
                slug = re.sub(r"^.*/genshin-impact/characters/", "", link["href"]).strip("/") if link else None
                if (name, role) in seen:
                    continue
                seen.add((name, role))
                entries.append({
                    "name": name,
                    "slug": slug,
                    "role": role,
                    "tier": tier,
                    "tags": _card_tags(card),
                })

    if not entries:
        raise TierListError("Tier list ditemukan tetapi tidak berisi karakter; data lama tidak ditimpa.")
    return entries

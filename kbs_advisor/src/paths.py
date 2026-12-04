"""Central filesystem paths for the Arcanum project."""

from pathlib import Path


KBS_ROOT = Path(__file__).resolve().parents[1]
ARCANUM_ROOT = KBS_ROOT.parent
REPOSITORY_ROOT = ARCANUM_ROOT.parent

AUDIT_DIR = REPOSITORY_ROOT / "audit-10-characters-v0.2.5"
DATA_DIR = KBS_ROOT / "data"
DATABASE_PATH = DATA_DIR / "kbs.db"
KNOWLEDGE_GRAPH_PATH = DATA_DIR / "knowledge_graph.json"

"""Development status for the in-app roadmap page and /core/roadmap.json.

The computation lives in scripts/roadmap_dashboard.py (standard library only, so CI can run it without Django) and
is loaded from there, so docs/dev-status.svg, docs/dev-status.json, the roadmap page and the JSON feed all count the
same way.
"""
import importlib.util
import logging
from functools import lru_cache
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)


def _root() -> Path:
    return Path(getattr(settings, 'BASE_DIR', Path(__file__).resolve().parent.parent))


@lru_cache(maxsize=1)
def dashboard_module():
    path = _root() / 'scripts' / 'roadmap_dashboard.py'
    spec = importlib.util.spec_from_file_location('clientst0r_roadmap_dashboard', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def dev_status(text: str):
    """The status summary for the given ROADMAP.md text, with the feature indicators from docs/ROADMAP_HISTORY.md
    and docs/feature-inventory.json when those can be read, or None if it cannot be computed (the page still
    renders). Evidence files are checked in CI (scripts/roadmap_dashboard.py --check), not on page render."""
    try:
        import json
        from config.version import VERSION
        docs = _root() / 'docs'
        history_path, inv_path = docs / 'ROADMAP_HISTORY.md', docs / 'feature-inventory.json'
        history = history_path.read_text(encoding='utf-8') if history_path.exists() else ''
        inventory = json.loads(inv_path.read_text(encoding='utf-8')) if inv_path.exists() else None
        return dashboard_module().dev_status(text, VERSION, history, inventory)
    except Exception:  # never break the roadmap page over the summary
        logger.exception('roadmap development status could not be computed')
        return None

#!/usr/bin/env python3
"""Check catalog freshness or explicitly request a read-only live provider audit."""
import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.error import URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plugins.catalog_audit import audit_catalog, fetch_catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--live", action="store_true", help="Fetch public OpenRouter model metadata; no inference")
    source.add_argument("--catalog-file", type=Path, help="Audit a previously downloaded JSON catalog")
    parser.add_argument("--routes", type=Path, default=ROOT / "routes.json")
    args = parser.parse_args()
    try:
        cfg = json.loads(args.routes.read_text(encoding="utf-8"))
        if args.live or args.catalog_file:
            catalog = fetch_catalog() if args.live else json.loads(args.catalog_file.read_text(encoding="utf-8"))
            report = audit_catalog(cfg, catalog)
            print(json.dumps(report, indent=2))
            return 2 if report["configured_not_verified"] else 0
        checked = datetime.strptime(cfg["meta"]["catalog_checked_at"], "%Y-%m-%d").date()
        age = (date.today() - checked).days
        if age > 30:
            Path("ISSUE_catalog_refresh.md").write_text(f"# Catalog Refresh fällig ({age} Tage)\nBitte python scripts/catalog_refresh.py --live ausführen.\n", encoding="utf-8")
            print(f"ISSUE erzeugt: {age} Tage alt")
            return 2
        print(f"Catalog aktuell {age} Tage (nur Datum, keine Live-Prüfung)")
        return 0
    except (OSError, URLError, ValueError, KeyError, TypeError) as exc:
        print(f"Katalogprüfung fehlgeschlagen: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

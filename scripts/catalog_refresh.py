#!/usr/bin/env python3
"""Prüft catalog_checked_at Alter und erzeugt bei >30d ein Issue-Stub + dependabot wird separat gepflegt."""
import json, sys
from datetime import date, datetime
from pathlib import Path
cfg=json.loads(Path("routes.json").read_text())
checked=datetime.strptime(cfg["meta"]["catalog_checked_at"],"%Y-%m-%d").date()
age=(date.today()-checked).days
if age>30:
    Path("ISSUE_catalog_refresh.md").write_text(f"# Catalog Refresh fällig ({age} Tage)\nBitte https://openrouter.ai/api/v1/models?endpoints=%2Fapi%2Fv1%2Fchat%2Fcompletions&max_price=0 prüfen\n")
    print(f"ISSUE erzeugt: {age} Tage alt")
    sys.exit(2)
print(f"Catalog aktuell {age} Tage")

#!/usr/bin/env python3
"""Generate assets/data/site-stats.json from real project data.

The showcase reads these numbers instead of hard-coding them. Run this script
after changing the demo seed specification, doctor rules, or package metadata.
"""

from __future__ import annotations

import argparse
import json
import tomllib
from collections import Counter
from pathlib import Path

from mcpforge.doctor import run_static
from mcpforge.protocol import SUPPORTED_VERSIONS
from mcpforge.spec import load_spec, normalize_spec
from mcpforge.tools import build_catalog

ROOT = Path(__file__).resolve().parent.parent
DEMO_PAGES = ("studio", "catalog", "doctor", "console", "audit")


def build_stats(root: Path) -> dict:
    spec_path = root / "tests" / "fixtures" / "seed_api.json"
    spec = load_spec(str(spec_path))
    normalized, base_url = normalize_spec(spec)
    catalog = build_catalog(normalized, base_url=base_url)
    findings = run_static(catalog)
    levels = Counter(finding.level for finding in findings)
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = pyproject["project"].get("dependencies", [])
    pages = [name for name in DEMO_PAGES if (root / "demo" / f"{name}.html").is_file()]
    doctor_summary = f"{levels.get('PASS', 0)} PASS / {levels.get('WARN', 0)} WARN / {levels.get('INFO', 0)} INFO"
    operation_count = len(catalog.tools)
    stats = [
        {
            "key": "seed_tools",
            "value": str(len(catalog.tools)),
            "label": {
                "en": f"tools forged from the {operation_count}-operation Seed Supply API",
                "ar": f"أداة مولّدة من واجهة Seed Supply ذات {operation_count} عملية",
            },
        },
        {
            "key": "doctor",
            "value": doctor_summary,
            "label": {
                "en": "static doctor result on the shared demo catalog",
                "ar": "نتيجة فحص doctor الساكن على كتالوج العرض المشترك",
            },
        },
        {
            "key": "protocols",
            "value": str(len(SUPPORTED_VERSIONS)),
            "label": {
                "en": "MCP protocol versions supported, newest first",
                "ar": "إصدارات بروتوكول MCP المدعومة، الأحدث أولاً",
            },
        },
        {
            "key": "deps",
            "value": str(len(dependencies)),
            "label": {
                "en": "required third-party runtime dependencies",
                "ar": "اعتماديات تشغيل خارجية مطلوبة",
            },
        },
        {
            "key": "screens",
            "value": str(len(pages)),
            "label": {
                "en": "connected live product screens on one real engine",
                "ar": "شاشات منتج حية مترابطة على محرّك حقيقي واحد",
            },
        },
    ]
    return {
        "source": "scripts/build_site_stats.py",
        "seed_spec": "tests/fixtures/seed_api.json",
        "stats": stats,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--check", action="store_true", help="fail if the generated file is out of date")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    target = root / "assets" / "data" / "site-stats.json"
    payload = build_stats(root)
    rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if not target.is_file() or target.read_text(encoding="utf-8") != rendered:
            print(f"{target.relative_to(root)} is out of date; run python scripts/build_site_stats.py")
            return 1
        print("site stats are up to date")
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered, encoding="utf-8")
    print(f"wrote {target.relative_to(root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Static verification for the mcpforge showcase and GitHub Pages files."""

from __future__ import annotations

import argparse
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES = [
    "index.html",
    "preview.html",
    "404.html",
    ".nojekyll",
    "README.md",
    "LICENSE",
    "LICENSE-DATA.md",
    "CITATION.cff",
    "CODE_OF_CONDUCT.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "assets/css/preview.css",
    "assets/css/showcase-extra.css",
    "assets/favicon.svg",
    "assets/logo.svg",
    "assets/js/preview.js",
    "assets/js/three-scenes.js",
    "assets/js/quiz-data.js",
    "assets/js/game-data.js",
    "assets/js/i18n.js",
    "assets/i18n/ar-showcase.js",
    "assets/i18n/ar-demo.js",
    "assets/vendor/three/three.module.js",
    "assets/vendor/three/three.core.js",
    "assets/vendor/three/LICENSE",
    "assets/media/social-card.png",
    "assets/og.jpg",
    "assets/social-preview.jpg",
    "assets/demo.gif",
    "assets/demo.mp4",
    "assets/demo/video-poster.jpg",
    "assets/data/site-stats.json",
    "demo/engine.js",
    "demo/bridge.py",
    "demo/demo.css",
    "demo/ui.js",
    "demo/pages.js",
    "demo/index.html",
    "demo/studio.html",
    "demo/catalog.html",
    "demo/doctor.html",
    "demo/console.html",
    "demo/audit.html",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/commercial_request.yml",
    ".github/ISSUE_TEMPLATE/feature_request.yml",
]
REQUIRED_FILES += [f"assets/demo/posters/{name}.png" for name in (
    "studio", "catalog", "doctor", "console", "audit",
)]
REQUIRED_FILES += [f"assets/screenshots/demo-{name}-{lang}.png" for name in (
    "studio", "catalog", "doctor", "console", "audit",
) for lang in ("en", "ar")]
REQUIRED_FILES += [f"assets/screenshots/showcase-{shot}-{lang}.png" for shot in (
    "home", "live-tour", "how-it-works", "mission-game", "quiz", "beginner-guide",
) for lang in ("en", "ar")]

REQUIRED_PREVIEW_IDS = {
    "tourShell",
    "tour-tab-studio",
    "tour-tab-catalog",
    "tour-tab-doctor",
    "tour-tab-console",
    "tour-tab-audit",
    "tour-panel",
    "tourLaunch",
    "tourFallback",
    "tourRetry",
    "tourFrames",
    "pipelineVisual",
    "pipelineCanvas",
    "pipelineFallback",
    "pipelinePlay",
    "gameShell",
    "gameCanvas",
    "gameStart",
    "gameAnswers",
    "gameNext",
    "gameComplete",
    "gameReplay",
    "gameFallback",
    "gameCaption",
    "gameTranscript",
    "quizCard",
    "quizOptions",
    "quizNext",
    "quizRetake",
    "tour",
    "pipeline",
    "game",
    "quiz",
    "guide-what-is-mcp",
    "guide-install",
    "guide-doctor",
    "guide-serve",
    "guide-audit",
    "guide-glossary",
    "-beginner-guide--read-this-and-you-are-a-professional",
}

REQUIRED_DEMO_IDS = {"engineStatus", "main"}

SKIP_PREFIXES = ("http://", "https://", "//", "mailto:", "tel:", "data:", "javascript:")


class PageParser(HTMLParser):
    """Collect ids, references, images, and meta refresh values from HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: list[str] = []
        self.refs: list[tuple[str, str]] = []
        self.images_without_alt: list[str] = []
        self.meta_refresh: list[str] = []
        self._html_lang = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value for key, value in attrs}
        if tag == "html" and not self._html_lang:
            self._html_lang = (values.get("lang") or "").strip()
        element_id = values.get("id")
        if element_id:
            self.ids.append(element_id)
        for attr in ("href", "src"):
            value = values.get(attr)
            if value:
                self.refs.append((f"<{tag} {attr}>", value.strip()))
        if tag == "img" and "alt" not in values:
            self.images_without_alt.append(values.get("src") or "(no src)")
        if tag == "meta" and (values.get("http-equiv") or "").lower() == "refresh":
            self.meta_refresh.append(values.get("content") or "")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)


def _is_external(ref: str) -> bool:
    return ref.lower().startswith(SKIP_PREFIXES)


def _local_target(root: Path, source: Path, ref: str) -> tuple[Path | None, str]:
    parts = urlsplit(ref)
    if parts.scheme or parts.netloc:
        return None, ""
    path = unquote(parts.path)
    if not path:
        return None, unquote(parts.fragment)
    if path.startswith("/"):
        return root / path.lstrip("/"), unquote(parts.fragment)
    return (source.parent / path).resolve(), unquote(parts.fragment)


def parse_page(path: Path) -> PageParser:
    parser = PageParser()
    parser.feed(path.read_text(encoding="utf-8"))
    parser.close()
    return parser


def check_references(root: Path, source: Path, parser: PageParser) -> list[str]:
    issues: list[str] = []
    rel_source = source.relative_to(root)
    for origin, ref in parser.refs:
        if not ref or ref.startswith("#") or _is_external(ref):
            continue
        target, fragment = _local_target(root, source, ref)
        if target is None:
            continue
        try:
            target.relative_to(root)
        except ValueError:
            issues.append(f"{rel_source}: {origin} escapes the site root: {ref}")
            continue
        if not target.exists():
            issues.append(f"{rel_source}: {origin} points to a missing file: {ref}")
            continue
        if target.is_dir():
            if not (target / "index.html").exists():
                issues.append(f"{rel_source}: {origin} points to a directory without index.html: {ref}")
            continue
        if fragment and target.suffix.lower() == ".html":
            target_ids = set(parse_page(target).ids)
            if fragment not in target_ids:
                issues.append(f"{rel_source}: {origin} has an unknown fragment: {ref}")
    for fragment in [urlsplit(ref).fragment for origin, ref in parser.refs if ref.startswith("#")]:
        if fragment and fragment not in set(parser.ids):
            issues.append(f"{rel_source}: local link has an unknown fragment: #{fragment}")
    if not parser._html_lang:
        issues.append(f"{rel_source}: <html> is missing a lang attribute")
    for src in parser.images_without_alt:
        issues.append(f"{rel_source}: <img> is missing alt text: {src}")
    for content in parser.meta_refresh:
        match = re.search(r"url\s*=\s*['\"]?([^'\"\s;]+)", content, flags=re.IGNORECASE)
        if match:
            target, _ = _local_target(root, source, match.group(1))
            if target is not None and (not target.exists() or target.is_dir()):
                issues.append(f"{rel_source}: meta refresh points to a missing file: {match.group(1)}")
    duplicates = sorted({item for item in parser.ids if parser.ids.count(item) > 1})
    for item in duplicates:
        issues.append(f"{rel_source}: duplicate id: {item}")
    return issues


def check_css(root: Path, path: Path) -> list[str]:
    issues: list[str] = []
    text = path.read_text(encoding="utf-8")
    rel_path = path.relative_to(root)
    if text.count("{") != text.count("}"):
        issues.append(f"{rel_path}: unbalanced braces")
    for ref in re.findall(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", text):
        ref = ref.strip()
        if not ref or ref.startswith("#") or _is_external(ref):
            continue
        target, _ = _local_target(root, path, ref)
        if target is not None and not target.exists():
            issues.append(f"{rel_path}: url() points to a missing file: {ref}")
    return issues


def check_js_imports(root: Path, path: Path) -> list[str]:
    issues: list[str] = []
    text = path.read_text(encoding="utf-8")
    rel_path = path.relative_to(root)
    pattern = re.compile(r"""(?:from\s+|import\s*\(?\s*)["'](\.{1,2}/[^"']+)["']""")
    for ref in pattern.findall(text):
        target, _ = _local_target(root, path, ref)
        if target is not None and not target.exists():
            issues.append(f"{rel_path}: relative import points to a missing file: {ref}")
    return issues


def verify_site(root: Path = ROOT) -> list[str]:
    issues: list[str] = []
    for rel in REQUIRED_FILES:
        if not (root / rel).is_file():
            issues.append(f"missing required file: {rel}")

    html_files = sorted(
        p for p in root.rglob("*.html")
        if not any(part.startswith(".") for part in p.relative_to(root).parts)
    )
    pages = {path: parse_page(path) for path in html_files}
    for path, parser in pages.items():
        issues.extend(check_references(root, path, parser))

    preview = pages.get(root / "preview.html")
    if preview is not None:
        missing_ids = sorted(REQUIRED_PREVIEW_IDS - set(preview.ids))
        for item in missing_ids:
            issues.append(f"preview.html: missing required id: {item}")
    for name in ("studio", "catalog", "doctor", "console", "audit"):
        demo_page = pages.get(root / "demo" / f"{name}.html")
        if demo_page is not None:
            missing_ids = sorted(REQUIRED_DEMO_IDS - set(demo_page.ids))
            for item in missing_ids:
                issues.append(f"demo/{name}.html: missing required id: {item}")

    preview_html = (root / "preview.html").read_text(encoding="utf-8") if (root / "preview.html").is_file() else ""
    for expected in (
        'rel="canonical" href="https://m0-ar.github.io/mcpforge/"',
        'property="og:image" content="https://m0-ar.github.io/mcpforge/assets/og.jpg"',
        'name="twitter:card"',
        '"@type": "SoftwareApplication"',
        'href="#beginner-guide--read-this-and-you-are-a-professional"',
        "Live demo",
        "Mission game",
        "Quiz",
    ):
        if preview_html and expected not in preview_html:
            issues.append(f"preview.html: missing required showcase marker: {expected}")
    for media in ("assets/og.jpg", "assets/social-preview.jpg", "assets/demo.gif", "assets/demo.mp4"):
        if (root / media).is_file() and (root / media).stat().st_size == 0:
            issues.append(f"{media}: file is empty")
    if (root / "assets/demo.gif").is_file() and (root / "assets/demo.gif").stat().st_size >= 5 * 1024 * 1024:
        issues.append("assets/demo.gif: exceeds 5 MB")
    if (root / "assets/screenshots/demo-studio-ar.png").is_file():
        header = (root / "assets/screenshots/demo-studio-ar.png").read_bytes()[:24]
        if header[:8] != b"\x89PNG\r\n\x1a\n":
            issues.append("assets/screenshots/demo-studio-ar.png: not a PNG")

    index_page = pages.get(root / "index.html")
    if index_page is not None:
        refs = {ref for _, ref in index_page.refs}
        if "preview.html" not in refs:
            issues.append("index.html: does not link to preview.html")
        if not any("preview.html" in content for content in index_page.meta_refresh):
            issues.append("index.html: missing meta refresh to preview.html")

    for css in sorted(root.glob("assets/css/*.css")) + sorted(root.glob("demo/*.css")):
        issues.extend(check_css(root, css))
    for script in sorted((root / "assets/js").glob("*.js")) + sorted((root / "demo").glob("*.js")):
        issues.extend(check_js_imports(root, script))

    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="site root (default: repository root)")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    issues = verify_site(root)
    if issues:
        print(f"Site verification failed with {len(issues)} issue(s):")
        for issue in issues:
            print(f"  - {issue}")
        return 1
    html_count = len(list(root.rglob("*.html")))
    print(f"Site verification passed: {html_count} HTML pages, local links, anchors, images and assets are consistent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

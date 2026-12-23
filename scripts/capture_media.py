#!/usr/bin/env python3
"""Refresh demo posters, screenshots and showcase captures from the real pages.

Requires the optional site tooling and a Chromium build:

    python -m pip install -e ".[site]"
    python -m playwright install chromium
    python scripts/capture_media.py
"""

from __future__ import annotations

import argparse
import functools
import shutil
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ("studio", "catalog", "doctor", "console", "audit")
LANGUAGES = ("en", "ar")
SHOWCASE_SHOTS = {
    "home": "#top",
    "live-tour": "#tour",
    "how-it-works": "#pipeline",
    "mission-game": "#game",
    "quiz": "#quiz",
    "beginner-guide": "#beginner-guide--read-this-and-you-are-a-professional",
}
VIEWPORT = {"width": 1440, "height": 900}
BROWSER_ARGS = [
    "--use-gl=angle",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
]


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


@contextmanager
def _local_server(root: Path) -> Iterator[str]:
    handler = functools.partial(_QuietHandler, directory=str(root))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _load_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise SystemExit('Playwright is not installed. Run: python -m pip install -e ".[site]"') from exc
    return sync_playwright


def _open_demo(page, base_url: str, name: str, lang: str) -> None:
    page.goto(f"{base_url}/demo/{name}.html?lang={lang}", wait_until="domcontentloaded")
    page.wait_for_selector("#engineStatus.is-ready", timeout=90_000)
    page.wait_for_timeout(800)


def capture_demos(root: Path, base_url: str, pages: list[str]) -> list[Path]:
    sync_playwright = _load_playwright()
    poster_dir = root / "assets" / "demo" / "posters"
    screenshot_dir = root / "assets" / "screenshots"
    poster_dir.mkdir(parents=True, exist_ok=True)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=BROWSER_ARGS)
        try:
            for name in pages:
                page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1)
                try:
                    _open_demo(page, base_url, name, "en")
                    poster = poster_dir / f"{name}.png"
                    page.screenshot(path=str(poster), full_page=False)
                    written.append(poster)
                    english = screenshot_dir / f"demo-{name}-en.png"
                    shutil.copyfile(poster, english)
                    written.append(english)
                    page.click(".demo-lang-toggle")
                    page.wait_for_function("document.documentElement.lang === 'ar'")
                    page.wait_for_timeout(700)
                    arabic = screenshot_dir / f"demo-{name}-ar.png"
                    page.screenshot(path=str(arabic), full_page=False)
                    written.append(arabic)
                    for path in (poster, english, arabic):
                        print(f"captured {path.relative_to(root)}")
                finally:
                    page.close()
        finally:
            browser.close()
    return written


def capture_showcase(root: Path, base_url: str) -> list[Path]:
    sync_playwright = _load_playwright()
    screenshot_dir = root / "assets" / "screenshots"
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=BROWSER_ARGS)
        try:
            for lang in LANGUAGES:
                page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1)
                try:
                    page.goto(f"{base_url}/preview.html?lang={lang}", wait_until="domcontentloaded")
                    page.wait_for_selector("#statsGrid .stat-card", timeout=30_000)
                    page.wait_for_timeout(1200)
                    for shot, selector in SHOWCASE_SHOTS.items():
                        page.evaluate(
                            """(selector) => {
                              const target = document.querySelector(selector);
                              if (!target) return;
                              const top = selector === "#top" ? 0 : target.getBoundingClientRect().top + window.scrollY;
                              window.scrollTo({ top, behavior: "instant" });
                            }""",
                            selector,
                        )
                        page.wait_for_timeout(500)
                        target = screenshot_dir / f"showcase-{shot}-{lang}.png"
                        page.screenshot(path=str(target), full_page=False)
                        written.append(target)
                        print(f"captured {target.relative_to(root)}")
                finally:
                    page.close()
        finally:
            browser.close()
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root (default: repository root)")
    parser.add_argument("--only", nargs="+", choices=PAGES, help="capture only these demo pages")
    parser.add_argument("--skip-demos", action="store_true", help="skip demo posters and screenshots")
    parser.add_argument("--skip-showcase", action="store_true", help="skip showcase screenshots")
    parser.add_argument("--base-url", help="use an already-running server instead of starting a temporary one")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    pages = list(args.only) if args.only else list(PAGES)

    def run(base_url: str) -> None:
        if not args.skip_demos:
            capture_demos(root, base_url.rstrip("/"), pages)
        if not args.skip_showcase:
            capture_showcase(root, base_url.rstrip("/"))

    if args.base_url:
        run(args.base_url)
    else:
        with _local_server(root) as base_url:
            run(base_url)
    return 0


if __name__ == "__main__":
    sys.exit(main())

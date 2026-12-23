import struct
from pathlib import Path

from scripts.verify_site import check_references, parse_page, verify_site

ROOT = Path(__file__).resolve().parent.parent


def test_site_files_links_and_assets_are_consistent():
    assert verify_site(ROOT) == []


def test_check_references_reports_broken_link_anchor_and_image_alt(tmp_path):
    page = tmp_path / "page.html"
    page.write_text(
        '<!doctype html><html lang="en"><body>'
        '<h2 id="dup">One</h2><p id="dup">Two</p>'
        '<a href="missing.html">Missing</a>'
        '<a href="#nope">Bad anchor</a>'
        '<img src="photo.png">'
        "</body></html>",
        encoding="utf-8",
    )
    issues = "\n".join(check_references(tmp_path, page, parse_page(page)))
    assert "points to a missing file: missing.html" in issues
    assert "unknown fragment: #nope" in issues
    assert "duplicate id: dup" in issues
    assert "<img> is missing alt text: photo.png" in issues


def test_check_references_accepts_existing_targets_and_fragments(tmp_path):
    (tmp_path / "other.html").write_text(
        '<!doctype html><html lang="en"><body><h2 id="target">Ok</h2></body></html>',
        encoding="utf-8",
    )
    page = tmp_path / "page.html"
    page.write_text(
        '<!doctype html><html lang="en"><body>'
        '<a href="other.html#target">Good</a>'
        '<a href="#local">Local</a><h2 id="local">Local</h2>'
        '<img src="https://example.com/a.png" alt="Remote">'
        "</body></html>",
        encoding="utf-8",
    )
    assert check_references(tmp_path, page, parse_page(page)) == []


def test_pages_entrypoints_and_preview_contract():
    index = (ROOT / "index.html").read_text(encoding="utf-8")
    assert 'url=preview.html' in index
    assert (ROOT / ".nojekyll").is_file()

    preview = (ROOT / "preview.html").read_text(encoding="utf-8")
    assert 'id="-beginner-guide--read-this-and-you-are-a-professional"' in preview
    assert "Read 🌱 Beginner guide" in preview
    assert "You will know more than most interview candidates." in preview


def test_readme_documents_showcase_requirements():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for expected in (
        "Read 🌱 Beginner guide",
        "You will know more than most interview candidates.",
        "#-beginner-guide--read-this-and-you-are-a-professional",
        "preview.html",
        "Pyodide",
        "Python 3.10",
        "License",
    ):
        assert expected in readme


def test_preview_uses_shared_engine_and_local_three_vendor():
    preview = (ROOT / "preview.html").read_text(encoding="utf-8")
    script = (ROOT / "assets/js/preview.js").read_text(encoding="utf-8")
    assert "./assets/vendor/three/three.module.js" in preview
    assert 'from "../../demo/engine.js"' in script
    assert (ROOT / "demo/bridge.py").is_file()
    assert (ROOT / "demo/engine.js").is_file()


def test_release_workflow_is_tag_driven_and_gated():
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert 'tags:' in workflow and '"v*"' in workflow
    assert "twine check --strict" in workflow
    assert "vars.PUBLISH_TO_PYPI == 'true'" in workflow
    assert "pypa/gh-action-pypi-publish" in workflow
    assert "docker/build-push-action" in workflow
    assert "attest-build-provenance" in workflow


def _png_size(path: Path) -> tuple[int, int]:
    header = path.read_bytes()[:24]
    assert header[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", header[16:24])


def _jpeg_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    i = 2
    while i < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3):
            height, width = struct.unpack(">HH", data[i + 5:i + 9])
            return width, height
        i += 2 + length
    raise AssertionError("no SOF marker")


def test_social_and_demo_media_meet_publication_contracts():
    assert _jpeg_size(ROOT / "assets/og.jpg") == (1200, 630)
    assert _jpeg_size(ROOT / "assets/social-preview.jpg") == (1280, 640)
    assert (ROOT / "assets/og.jpg").stat().st_size < 300_000
    assert (ROOT / "assets/social-preview.jpg").stat().st_size < 300_000

    gif = ROOT / "assets/demo.gif"
    header = gif.read_bytes()[:10]
    assert header[:6] == b"GIF89a"
    assert struct.unpack("<HH", header[6:10]) == (800, 450)
    assert gif.stat().st_size < 5 * 1024 * 1024

    mp4 = ROOT / "assets/demo.mp4"
    assert mp4.stat().st_size < 10 * 1024 * 1024
    assert b"ftyp" in mp4.read_bytes()[:64]
    assert (ROOT / "assets/demo/video-poster.jpg").stat().st_size > 0


def test_demo_screenshots_exist_in_english_and_arabic():
    for name in ("studio", "catalog", "doctor", "console", "audit"):
        for lang in ("en", "ar"):
            shot = ROOT / f"assets/screenshots/demo-{name}-{lang}.png"
            assert shot.is_file()
            assert _png_size(shot) == (1440, 900)
            assert shot.stat().st_size > 20_000


def test_showcase_screenshots_exist_in_both_languages():
    for shot in ("home", "live-tour", "how-it-works", "mission-game", "quiz", "beginner-guide"):
        for lang in ("en", "ar"):
            path = ROOT / f"assets/screenshots/showcase-{shot}-{lang}.png"
            assert path.is_file()
            assert path.stat().st_size > 20_000


def test_showcase_sections_follow_required_order():
    html = (ROOT / "preview.html").read_text(encoding="utf-8")
    order = ["top", "stats", "about", "tour", "video", "pipeline", "features", "stories", "game", "quiz", "all-pages", "licensing", "faq"]
    positions = [html.index(f'id="{item}"') for item in order]
    assert positions == sorted(positions)


def test_showcase_has_localization_assets():
    for rel in ("assets/i18n/ar-showcase.js", "assets/i18n/ar-demo.js", "assets/js/i18n.js"):
        assert (ROOT / rel).is_file()
    quiz = (ROOT / "assets/js/quiz-data.js").read_text(encoding="utf-8")
    game = (ROOT / "assets/js/game-data.js").read_text(encoding="utf-8")
    assert quiz.count('q("') >= 32
    assert 'id: "m1"' in game and 'id: "m4"' in game

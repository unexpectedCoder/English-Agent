"""Tests for the installable PWA shell.

These cover serving, MIME types, the manifest contents, and the registration
code. Service-worker runtime behaviour (install/activate, cache cleanup,
offline navigation fallback) cannot be exercised with Starlette's
``TestClient`` because it does not implement a service worker runtime; that
behaviour needs manual verification on a device over HTTPS (or localhost).
"""

import re
import struct

import pytest

_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def test_manifest_is_served_as_json(client):
    response = client.get("/app/manifest.webmanifest")

    assert response.status_code == 200
    assert "json" in response.headers["content-type"]
    assert not _CYRILLIC.search(response.text)

    manifest = response.json()
    assert manifest["name"] == "English Practice"
    assert manifest["short_name"] == "English"
    assert manifest["id"] == "/app"
    assert manifest["start_url"] == "/app"
    assert manifest["scope"] == "/app"
    assert manifest["display"] == "standalone"
    assert manifest["theme_color"]
    assert manifest["background_color"]

    sizes = {icon["sizes"] for icon in manifest["icons"]}
    assert "192x192" in sizes
    assert "512x512" in sizes
    for icon in manifest["icons"]:
        assert icon["type"] == "image/png"
        assert icon["src"].startswith("/app/static/icons/")


def test_service_worker_is_served_as_javascript(client):
    response = client.get("/sw.js")

    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]

    body = response.text
    assert not _CYRILLIC.search(body)
    assert "english-agent-shell" in body
    assert "/app/static/app.css" in body
    assert "/app/static/app.js" in body


def test_service_worker_precaches_the_items_page(client):
    body = client.get("/sw.js").text

    assert "english-agent-shell-v13" in body
    assert '"/app/items"' in body
    assert '"/app/static/items.js"' in body
    assert 'url.pathname.startsWith("/app/items")' in body
    assert not _CYRILLIC.search(body)


def test_app_page_links_the_pwa_shell(client):
    body = client.get("/app").text

    assert 'rel="manifest"' in body
    assert "/app/manifest.webmanifest" in body
    assert "apple-touch-icon" in body
    assert "theme-color" in body


def test_app_js_registers_the_service_worker(client):
    body = client.get("/app/static/app.js").text

    assert "serviceWorker" in body
    assert '"/sw.js"' in body
    assert 'scope: "/"' in body
    assert "isSecureContext" in body


@pytest.mark.parametrize(
    "name,size",
    [
        ("icon-192.png", 192),
        ("icon-512.png", 512),
        ("apple-touch-icon.png", 180),
    ],
)
def test_icons_are_valid_square_pngs(client, name, size):
    response = client.get(f"/app/static/icons/{name}")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"

    data = response.content
    assert data[:8] == _PNG_SIGNATURE
    width, height, bit_depth, color_type = struct.unpack(">IIBB", data[16:26])
    assert (width, height) == (size, size)
    assert bit_depth == 8
    assert color_type == 6

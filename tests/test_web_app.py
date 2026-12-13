"""Tests for the single-page learner UI served at ``/app``."""

import re

import pytest

_CYRILLIC = re.compile(r"[\u0400-\u04FF]")


def test_app_page_is_served(client):
    response = client.get("/app")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")

    body = response.text
    assert "English Practice" in body
    assert 'id="target-row"' in body
    assert "/app/static/app.js" in body
    assert "/app/static/app.css" in body
    assert "/app/report" in body
    assert not _CYRILLIC.search(body)


def test_app_page_offers_voice_input_alongside_typing(client):
    body = client.get("/app").text

    assert 'id="mic-button"' in body
    assert 'id="answer"' in body
    assert "Record answer" in body
    assert not _CYRILLIC.search(body)


def test_app_js_transcribes_without_auto_submitting(client):
    body = client.get("/app/static/app.js").text

    assert "MediaRecorder" in body
    assert "getUserMedia" in body
    assert "/transcribe" in body
    assert "insertTranscript" in body
    assert not _CYRILLIC.search(body)


def test_report_page_is_served(client):
    response = client.get("/app/report")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")

    body = response.text
    assert "Weekly report" in body
    assert "/app/static/report.js" in body
    assert "/app/static/app.css" in body
    assert not _CYRILLIC.search(body)


@pytest.mark.parametrize(
    "path",
    [
        "/app/static/app.js",
        "/app/static/app.css",
        "/app/static/report.js",
        "/sw.js",
        "/app/manifest.webmanifest",
    ],
)
def test_static_assets_are_served_in_english(client, path):
    response = client.get(path)

    assert response.status_code == 200
    assert not _CYRILLIC.search(response.text)

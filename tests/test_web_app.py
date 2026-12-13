"""Tests for the single-page learner UI served at ``/app``."""

import re

import pytest

from app.drill_service import SUPPORTED_TARGET_TYPES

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
    assert "/app/items" in body
    assert "My words" in body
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


def test_app_page_offers_voice_first_item_intake(client):
    body = client.get("/app").text

    assert 'id="item-form"' in body
    assert 'id="item-text"' in body
    assert 'id="item-mic"' in body
    assert 'id="add-item-button"' in body
    assert 'maxlength="2000"' in body
    assert 'id="item-type"' not in body
    assert 'id="item-definition"' not in body
    assert "Add a word or phrase" in body
    assert body.index('id="add-item-button"') < body.index("</form>")
    assert not _CYRILLIC.search(body)


def test_app_js_adds_items_without_starting_a_drill(client):
    body = client.get("/app/static/app.js").text

    assert '"/items/quick"' in body
    assert "async function addItem(" in body
    assert 'ui.addItemButton.addEventListener("click"' in body
    assert "Meaning:" in body
    assert not _CYRILLIC.search(body)

    add_item = body.split("async function addItem(", 1)[1].split("\n}\n", 1)[0]
    assert "/items/quick" in add_item
    assert "startDrill" not in add_item


def test_app_js_supports_voice_intake_and_spoken_replies(client):
    body = client.get("/app/static/app.js").text

    assert "MediaRecorder" in body
    assert "getUserMedia" in body
    assert '"/transcribe"' in body
    assert '"/speak"' in body
    assert "speechSynthesis" in body
    assert "utterance.rate = speechSpeed" in body
    assert "insertTranscript" in body
    assert not _CYRILLIC.search(body)


def test_app_js_applies_configured_speech_speed(client):
    body = client.get("/app/static/app.js").text

    assert "let speechSpeed = 0.85" in body
    assert 'response.headers.get("X-Speech-Speed")' in body
    assert "audio.playbackRate = speechSpeed" in body
    assert "utterance.rate = speechSpeed" in body
    assert "utterance.rate = 0.85" not in body
    assert not _CYRILLIC.search(body)


def test_app_js_hints_at_adding_items_when_nothing_is_due(client):
    body = client.get("/app/static/app.js").text

    assert "Nothing is due right now." in body
    assert "Add a word or phrase above" in body
    assert not _CYRILLIC.search(body)


def test_feedback_screen_offers_replay(client):
    body = client.get("/app").text

    assert 'id="replay-feedback"' in body
    assert "Replay feedback" in body
    assert 'id="next-button"' in body
    assert not _CYRILLIC.search(body)


def test_drill_screen_offers_replay_challenge(client):
    body = client.get("/app").text

    assert 'id="replay-challenge"' in body
    assert "Replay challenge" in body
    assert not _CYRILLIC.search(body)


def test_app_js_speaks_challenge_with_replay(client):
    body = client.get("/app/static/app.js").text

    assert "function challengeSpeech(" in body
    assert "function speakChallenge(" in body
    assert 'ui.replayChallenge.addEventListener("click", () => toggleSpeech("challenge"))' in body
    assert not _CYRILLIC.search(body)

    speech_fn = body.split("function challengeSpeech(", 1)[1].split("\n}\n", 1)[0]
    assert "prompt_en" in speech_fn
    assert "instructions_en" in speech_fn
    assert "clampSpeech" in speech_fn

    start_drill = body.split("async function startDrill()", 1)[1].split("\n}\n", 1)[0]
    assert 'showScreen("drill")' in start_drill
    assert "speakChallenge()" in start_drill

    submit = body.split("async function submitAnswer()", 1)[1].split("\n}\n", 1)[0]
    assert "stopSpeech()" in submit


def test_app_js_speaks_feedback_with_replay(client):
    body = client.get("/app/static/app.js").text

    assert "function feedbackSpeech(" in body
    assert "function speakFeedback(" in body
    assert "OUTCOME_SPEECH" in body
    assert "MAX_SPEECH_CHARS = 1200" in body
    assert 'ui.replayButton.addEventListener("click", () => toggleSpeech("feedback"))' in body
    assert not _CYRILLIC.search(body)

    speech_fn = body.split("function feedbackSpeech(", 1)[1].split("\n}\n", 1)[0]
    assert "overall_outcome" in speech_fn
    assert "feedback_to_user" in speech_fn
    assert "not_assessable_reason" in speech_fn
    assert "grammar_errors" in speech_fn
    assert "vocabulary_feedback" in speech_fn
    assert "slice(0, 2)" in speech_fn


def test_app_js_auto_speaks_feedback_and_stops_it_when_leaving(client):
    body = client.get("/app/static/app.js").text

    submit = body.split("async function submitAnswer()", 1)[1].split("\n}\n", 1)[0]
    assert 'showScreen("feedback")' in submit
    assert "speakFeedback()" in submit

    next_drill = body.split("async function nextDrill()", 1)[1].split("\n}\n", 1)[0]
    assert "stopSpeech()" in next_drill

    start_drill = body.split("async function startDrill()", 1)[1].split("\n}\n", 1)[0]
    assert "stopSpeech()" in start_drill

    assert not _CYRILLIC.search(body)


def test_app_js_cancels_stale_speech_and_toggles_stop(client):
    body = client.get("/app/static/app.js").text

    assert "new AbortController()" in body
    assert "signal: controller.signal" in body
    assert "speechAbort.abort()" in body
    assert "speechGeneration += 1" in body
    assert "generation !== speechGeneration" in body
    assert "URL.revokeObjectURL(speechUrl)" in body
    assert "function toggleSpeech(" in body
    assert "speechActive && speechSource === sourceKey" in body
    assert 'button.textContent = playing ? "Stop" : idleLabel' in body
    assert "utterance.onend = () => finishSpeech(generation)" in body
    assert not _CYRILLIC.search(body)


def test_items_page_is_served(client):
    response = client.get("/app/items")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")

    body = response.text
    assert "<title>My words</title>" in body
    assert "<h1>My words</h1>" in body
    assert 'id="item-search"' in body
    assert 'id="item-status-filter"' in body
    assert 'id="items-list"' in body
    assert 'id="load-more-button"' in body
    assert "/app/static/items.js" in body
    assert "/app/static/app.css" in body
    assert 'href="/app"' in body
    assert not _CYRILLIC.search(body)


def test_items_js_edits_and_deletes_items(client):
    body = client.get("/app/static/items.js").text

    assert "/items?" in body
    assert "async function loadItems(" in body
    assert "async function saveItem(" in body
    assert "async function deleteItem(" in body
    assert '"PATCH"' in body
    assert '"DELETE"' in body
    assert "window.confirm(" in body
    assert "This also removes its practice history." in body
    assert "innerHTML" not in body
    assert not _CYRILLIC.search(body)

    delete = body.split("async function deleteItem(", 1)[1].split(
        "\n}\n", 1
    )[0]
    assert "window.confirm(" in delete
    assert "method: \"DELETE\"" in delete


def test_items_js_practises_only_supported_item_types(client):
    body = client.get("/app/static/items.js").text

    assert "const PRACTISE_TYPES = new Set([" in body
    block = body.split("const PRACTISE_TYPES = new Set([", 1)[1].split(
        "]);", 1
    )[0]
    practise_types = set(re.findall(r'"([a-z_]+)"', block))
    assert practise_types == {
        item_type.value for item_type in SUPPORTED_TARGET_TYPES
    }

    assert '"Practise"' in body
    assert "`/app?item=${item.id}`" in body
    assert "window.location.assign(" in body
    assert 'item.status !== "archived"' in body
    assert not _CYRILLIC.search(body)


def test_app_js_starts_a_drill_for_a_requested_item(client):
    body = client.get("/app/static/app.js").text

    assert "let requestedItemId = null;" in body
    assert "new URLSearchParams(window.location.search)" in body
    assert 'params.get("item")' in body
    assert 'window.history.replaceState(null, "", "/app")' in body
    assert "requestedItemId = readRequestedItem();" in body
    assert "item_id: itemId" in body
    assert "reuse_existing: true" in body
    assert "That item cannot be practised with text drills yet." in body
    assert not _CYRILLIC.search(body)

    start = body.split("async function startDrill()", 1)[1].split(
        "\n}\n", 1
    )[0]
    assert "item_id" in start
    assert "reuse_existing: true" in start
    assert 'showScreen("drill")' in start


def test_report_page_is_served(client):
    response = client.get("/app/report")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")

    body = response.text
    assert "Weekly report" in body
    assert "report-items" in body
    assert "report-trend" in body
    assert "report-due" in body
    assert "/app/static/report.js" in body
    assert "/app/static/app.css" in body
    assert not _CYRILLIC.search(body)


@pytest.mark.parametrize(
    "path",
    [
        "/app/static/app.js",
        "/app/static/app.css",
        "/app/static/report.js",
        "/app/static/items.js",
        "/sw.js",
        "/app/manifest.webmanifest",
    ],
)
def test_static_assets_are_served_in_english(client, path):
    response = client.get(path)

    assert response.status_code == 200
    assert not _CYRILLIC.search(response.text)

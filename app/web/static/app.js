"use strict";

const el = (id) => document.getElementById(id);

const ui = {
  dueBadge: el("due-badge"),
  startScreen: el("start-screen"),
  startButton: el("start-button"),
  startNote: el("start-note"),
  itemForm: el("item-form"),
  itemText: el("item-text"),
  itemMic: el("item-mic"),
  addItemButton: el("add-item-button"),
  drillScreen: el("drill-screen"),
  drillPrompt: el("drill-prompt"),
  drillInstructions: el("drill-instructions"),
  drillTarget: el("drill-target"),
  targetRow: el("target-row"),
  replayChallenge: el("replay-challenge"),
  answer: el("answer"),
  micButton: el("mic-button"),
  submitButton: el("submit-button"),
  feedbackScreen: el("feedback-screen"),
  outcome: el("outcome"),
  feedbackText: el("feedback-text"),
  corrections: el("corrections"),
  notAssessable: el("not-assessable"),
  replayButton: el("replay-feedback"),
  nextButton: el("next-button"),
  status: el("status"),
};

const OUTCOME_LABELS = {
  success: "Target used correctly",
  partial_success: "Target used with problems",
  failure: "Target not used",
  not_assessable: "Not assessable",
};

const OUTCOME_SPEECH = {
  success: "The target was used correctly.",
  partial_success: "The target was used with some problems.",
  failure: "The target was not used.",
  not_assessable: "That answer could not be assessed reliably.",
};

let currentDrillId = null;

// Set when the items page asks for a drill on one specific word or phrase.
let requestedItemId = null;

// Voice input is a convenience layer over the text boxes. It never submits on
// its own: the transcript is placed in the box for review and editing. The
// same recorder serves the drill answer and the item intake box.
const MAX_RECORD_MS = 120000;
const AUDIO_CANDIDATES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/ogg;codecs=opus",
  "audio/mp4",
];

const ITEM_TYPE_LABELS = {
  word: "word",
  expression: "expression",
  collocation: "collocation",
  idiom: "idiom",
  phrasal_verb: "phrasal verb",
  grammar: "grammar point",
  personal_error: "personal error",
};

const VOICE_SOURCES = {
  answer: {
    button: () => ui.micButton,
    field: () => ui.answer,
    idleLabel: "Record answer",
    endpoint: () => `/drills/${currentDrillId}/transcribe`,
    drillBound: true,
    typeHint: "Type your answer instead.",
    offlineHint:
      "You appear to be offline. Reconnect to record, or type your answer.",
    deniedHint: "Microphone access was denied. You can type your answer.",
    emptyHint: "That recording was empty. Try again or type your answer.",
    longHint:
      "That recording is too long. Try a shorter one or type your answer.",
  },
  item: {
    button: () => ui.itemMic,
    field: () => ui.itemText,
    idleLabel: "Record",
    endpoint: () => "/transcribe",
    drillBound: false,
    typeHint: "Type the word or phrase instead.",
    offlineHint:
      "You appear to be offline. Reconnect to record, or type the word or phrase.",
    deniedHint:
      "Microphone access was denied. You can type the word or phrase.",
    emptyHint:
      "That recording was empty. Try again or type the word or phrase.",
    longHint:
      "That recording is too long. Try a shorter one or type the word or phrase.",
  },
};

let activeVoice = null;
let recordTimer = null;
let transcribingSource = null;
// Bumped when a recording session is discarded so a late transcription
// response cannot overwrite the state of a newer drill or item box.
let voiceGeneration = 0;

// Speech output prefers the server voice; the browser voice is the fallback
// when the server has no speech model configured (503) or is unreachable.
let speechAudio = null;
let serverSpeechDisabled = false;
// Kept so the learner can replay the most recent feedback, including after
// the browser blocked automatic speech following the request.
let lastFeedbackSpeech = "";
// The challenge is spoken when the drill appears and can be replayed after
// the browser blocked that automatic speech.
let lastChallengeSpeech = "";
// The server reports TTS_SPEED on every /speak response. The same value is
// applied to server audio (playback rate) and to the browser voice, because
// providers commonly ignore the `speed` request field.
let speechSpeed = 0.85;
// Only the newest speech request may play. Stopping or replacing speech bumps
// the generation and aborts the request still in flight.
let speechGeneration = 0;
let speechAbort = null;
let speechUrl = null;
let speechActive = false;
let speechSource = null;

function showScreen(name) {
  ui.startScreen.hidden = name !== "start";
  ui.drillScreen.hidden = name !== "drill";
  ui.feedbackScreen.hidden = name !== "feedback";
}

function setStatus(message) {
  if (message) {
    ui.status.textContent = message;
    ui.status.hidden = false;
  } else {
    ui.status.textContent = "";
    ui.status.hidden = true;
  }
}

function setBusy(button, busy) {
  button.disabled = busy;
}

function setVoiceButton(sourceKey, label, disabled, recording) {
  const button = VOICE_SOURCES[sourceKey].button();
  button.textContent = label;
  button.disabled = disabled;
  button.classList.toggle("recording", recording);
  button.setAttribute("aria-pressed", recording ? "true" : "false");
}

function voiceSupported() {
  return (
    Boolean(window.isSecureContext) &&
    typeof navigator.mediaDevices !== "undefined" &&
    typeof navigator.mediaDevices.getUserMedia === "function" &&
    typeof window.MediaRecorder !== "undefined"
  );
}

function pickAudioMimeType() {
  if (typeof window.MediaRecorder === "undefined") {
    return "";
  }
  if (typeof window.MediaRecorder.isTypeSupported !== "function") {
    return "audio/webm";
  }
  for (const type of AUDIO_CANDIDATES) {
    if (window.MediaRecorder.isTypeSupported(type)) {
      return type;
    }
  }
  return "";
}

function stopStream(stream) {
  stream.getTracks().forEach((track) => track.stop());
}

function resetVoice() {
  if (recordTimer) {
    window.clearTimeout(recordTimer);
    recordTimer = null;
  }
  if (activeVoice) {
    activeVoice.discard.value = true;
    if (activeVoice.recorder.state !== "inactive") {
      try {
        activeVoice.recorder.stop();
      } catch (_error) {
        // The recorder may already be stopping; nothing to clean up.
      }
    }
    stopStream(activeVoice.stream);
  }
  activeVoice = null;
  transcribingSource = null;
  voiceGeneration += 1;
  setVoiceButton("answer", VOICE_SOURCES.answer.idleLabel, false, false);
  setVoiceButton("item", VOICE_SOURCES.item.idleLabel, false, false);
}

async function startRecording(sourceKey) {
  const source = VOICE_SOURCES[sourceKey];
  setStatus("");
  stopSpeech();

  // Only one microphone stream may run at a time, and a new recording
  // invalidates any transcription still in flight.
  if (activeVoice || transcribingSource) {
    resetVoice();
  }

  if (!navigator.onLine) {
    setStatus(source.offlineHint);
    return;
  }

  if (source.drillBound && currentDrillId === null) {
    setStatus("Start a drill first.");
    return;
  }

  if (!voiceSupported() || !pickAudioMimeType()) {
    setStatus(`Voice input is not available right now. ${source.typeHint}`);
    return;
  }

  const mimeType = pickAudioMimeType();

  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (error) {
    if (
      error &&
      (error.name === "NotAllowedError" || error.name === "SecurityError")
    ) {
      setStatus(source.deniedHint);
    } else {
      setStatus(
        `Voice input is not available right now. ${source.typeHint}`,
      );
    }
    return;
  }

  let recorder;
  try {
    recorder = new window.MediaRecorder(stream, { mimeType });
  } catch (_error) {
    stopStream(stream);
    setStatus(`Voice input is not available right now. ${source.typeHint}`);
    return;
  }

  const chunks = [];
  const discarded = { value: false };
  const endpoint = source.endpoint();
  const drillId = currentDrillId;
  voiceGeneration += 1;
  const generation = voiceGeneration;

  recorder.addEventListener("dataavailable", (event) => {
    if (event.data && event.data.size > 0) {
      chunks.push(event.data);
    }
  });
  recorder.addEventListener("stop", () => {
    stopStream(stream);
    if (activeVoice && activeVoice.recorder === recorder) {
      activeVoice = null;
    }
    if (discarded.value) {
      return;
    }
    transcribeRecording(chunks, mimeType, {
      sourceKey,
      endpoint,
      drillId,
      generation,
    });
  });

  activeVoice = { sourceKey, recorder, stream, discard: discarded };

  try {
    recorder.start();
  } catch (_error) {
    resetVoice();
    setStatus(`Voice input is not available right now. ${source.typeHint}`);
    return;
  }

  setVoiceButton(sourceKey, "Stop", false, true);
  recordTimer = window.setTimeout(
    () => stopRecording(sourceKey),
    MAX_RECORD_MS,
  );
}

function stopRecording(sourceKey) {
  if (recordTimer) {
    window.clearTimeout(recordTimer);
    recordTimer = null;
  }
  if (
    activeVoice &&
    activeVoice.sourceKey === sourceKey &&
    activeVoice.recorder.state !== "inactive"
  ) {
    activeVoice.recorder.stop();
  }
}

async function transcribeRecording(chunks, mimeType, context) {
  const { sourceKey, endpoint, drillId, generation } = context;
  const source = VOICE_SOURCES[sourceKey];

  if (generation !== voiceGeneration) {
    return;
  }

  const type = mimeType || "audio/webm";
  const blob = new Blob(chunks, { type });

  if (!blob.size) {
    setStatus(source.emptyHint);
    setVoiceButton(sourceKey, source.idleLabel, false, false);
    return;
  }

  transcribingSource = sourceKey;
  setVoiceButton(sourceKey, "Transcribing...", true, false);

  try {
    const response = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": type },
      body: blob,
    });

    if (generation !== voiceGeneration) {
      return;
    }

    let data = null;
    try {
      data = await response.json();
    } catch (_error) {
      data = null;
    }

    if (!response.ok) {
      const detail =
        data && typeof data.detail === "string" ? data.detail : "";
      if (!navigator.onLine) {
        setStatus(source.offlineHint);
      } else if (response.status === 413) {
        setStatus(source.longHint);
      } else {
        setStatus(
          detail ||
            `Voice input is not available right now. ${source.typeHint}`,
        );
      }
      return;
    }

    const transcript =
      data && typeof data.transcript === "string"
        ? data.transcript.trim()
        : "";

    if (!transcript) {
      setStatus("No speech was detected. Try again.");
      return;
    }

    // Drop the transcript if the learner moved on to a different drill.
    const stillCurrent =
      generation === voiceGeneration &&
      (!source.drillBound || drillId === currentDrillId);
    if (stillCurrent) {
      insertTranscript(source.field(), transcript);
    }
  } catch (_error) {
    if (generation !== voiceGeneration) {
      return;
    }
    setStatus(
      navigator.onLine
        ? `Voice input is not available right now. ${source.typeHint}`
        : source.offlineHint,
    );
  } finally {
    if (generation === voiceGeneration) {
      transcribingSource = null;
      setVoiceButton(sourceKey, source.idleLabel, false, false);
    }
  }
}

function insertTranscript(field, transcript) {
  const existing = field.value.trim();
  field.value = existing ? `${existing} ${transcript}` : transcript;
  setStatus("");
  field.focus();
}

function handleVoiceClick(sourceKey) {
  if (transcribingSource === sourceKey) {
    return;
  }
  if (
    activeVoice &&
    activeVoice.sourceKey === sourceKey &&
    activeVoice.recorder.state === "recording"
  ) {
    stopRecording(sourceKey);
  } else {
    startRecording(sourceKey);
  }
}

function stopSpeech() {
  speechGeneration += 1;
  speechActive = false;
  speechSource = null;
  updateSpeechButtons();
  if (speechAbort) {
    speechAbort.abort();
    speechAbort = null;
  }
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
  if (speechAudio) {
    speechAudio.pause();
    speechAudio = null;
  }
  if (speechUrl) {
    URL.revokeObjectURL(speechUrl);
    speechUrl = null;
  }
}

function setSpeechButton(button, playing, idleLabel) {
  button.textContent = playing ? "Stop" : idleLabel;
  button.classList.toggle("playing", playing);
}

function updateSpeechButtons() {
  setSpeechButton(
    ui.replayChallenge,
    speechActive && speechSource === "challenge",
    "Replay challenge",
  );
  setSpeechButton(
    ui.replayButton,
    speechActive && speechSource === "feedback",
    "Replay feedback",
  );
}

function finishSpeech(generation) {
  if (generation !== speechGeneration) {
    return;
  }
  speechActive = false;
  speechSource = null;
  updateSpeechButtons();
}

function browserSpeak(text, generation) {
  if (generation !== speechGeneration) {
    return;
  }
  if (
    !("speechSynthesis" in window) ||
    typeof window.SpeechSynthesisUtterance !== "function"
  ) {
    finishSpeech(generation);
    return;
  }
  const utterance = new window.SpeechSynthesisUtterance(text);
  utterance.lang = "en-US";
  utterance.rate = speechSpeed;
  utterance.onend = () => finishSpeech(generation);
  utterance.onerror = () => finishSpeech(generation);
  window.speechSynthesis.speak(utterance);
}

function rememberSpeechSpeed(response) {
  const raw = response.headers.get("X-Speech-Speed");
  if (raw === null) {
    return;
  }
  const speed = Number.parseFloat(raw);
  if (Number.isFinite(speed)) {
    speechSpeed = Math.min(4, Math.max(0.25, speed));
  }
}

// The /speak endpoint accepts at most 1200 characters. Cut on a sentence
// boundary so a long evaluation is not spoken mid-word.
const MAX_SPEECH_CHARS = 1200;

function clampSpeech(text) {
  if (text.length <= MAX_SPEECH_CHARS) {
    return text;
  }
  const clipped = text.slice(0, MAX_SPEECH_CHARS);
  const boundary = Math.max(
    clipped.lastIndexOf(". "),
    clipped.lastIndexOf("? "),
    clipped.lastIndexOf("! "),
  );
  return boundary > MAX_SPEECH_CHARS / 2
    ? clipped.slice(0, boundary + 1)
    : clipped;
}

// Prefer the configured server voice. If it is unconfigured (503) or gone,
// fall back to the browser voice for this and later replies. A new reply
// aborts any earlier request so a slow response cannot speak out of order.
function speak(text, source = null) {
  if (!text) {
    return;
  }
  stopSpeech();
  const generation = speechGeneration;
  speechActive = true;
  speechSource = source;
  updateSpeechButtons();

  if (serverSpeechDisabled) {
    browserSpeak(text, generation);
    return;
  }

  const controller = new AbortController();
  speechAbort = controller;

  fetch("/speak", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
    signal: controller.signal,
  })
    .then(async (response) => {
      if (generation !== speechGeneration) {
        return;
      }
      rememberSpeechSpeed(response);
      if (!response.ok) {
        if ([404, 501, 503].includes(response.status)) {
          serverSpeechDisabled = true;
        }
        if (speechAbort === controller) {
          speechAbort = null;
        }
        throw new Error("Speech output is not available.");
      }
      const blob = await response.blob();
      if (generation !== speechGeneration) {
        return;
      }

      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      speechUrl = url;
      speechAudio = audio;
      audio.playbackRate = speechSpeed;
      audio.preservesPitch = true;

      const release = () => {
        if (speechAudio === audio) {
          speechAudio = null;
        }
        if (speechUrl === url) {
          URL.revokeObjectURL(url);
          speechUrl = null;
        }
        if (speechAbort === controller) {
          speechAbort = null;
        }
      };
      const finish = () => {
        release();
        finishSpeech(generation);
      };

      audio.addEventListener("ended", finish, { once: true });
      audio.addEventListener("error", finish, { once: true });
      try {
        await audio.play();
      } catch (_error) {
        // Keep the speech marked active; the browser voice takes over.
        release();
        browserSpeak(text, generation);
      }
    })
    .catch(() => {
      if (generation !== speechGeneration) {
        return;
      }
      browserSpeak(text, generation);
    });
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });

  let data = null;
  try {
    data = await response.json();
  } catch (_error) {
    data = null;
  }

  if (!response.ok) {
    const detail = data && data.detail;
    const message =
      typeof detail === "string" ? detail : "The request was rejected.";
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }

  return data;
}

async function refreshDue() {
  try {
    const today = await api("/today?limit=1");
    const due = today.total_due || 0;
    ui.dueBadge.hidden = due === 0;
    ui.dueBadge.textContent = due === 1 ? "1 item due" : `${due} items due`;
    return due;
  } catch (_error) {
    ui.dueBadge.hidden = true;
    return 0;
  }
}

function itemConfirmation(item) {
  const label = ITEM_TYPE_LABELS[item.item_type] || "item";
  const value = (item.value || "").trim();
  const definition = (item.definition_en || "").trim().replace(/[.!?]+$/, "");
  return {
    display: definition
      ? `Added ${label} "${value}" — ${definition}.`
      : `Added ${label} "${value}".`,
    spoken: definition
      ? `Added ${label}. ${value}. Meaning: ${definition}.`
      : `Added ${label}. ${value}.`,
  };
}

async function addItem() {
  resetVoice();
  const text = ui.itemText.value.trim();
  if (!text) {
    const message = "Say or type a word or phrase first.";
    setStatus(message);
    speak(message);
    ui.status.scrollIntoView({ block: "nearest" });
    ui.itemText.focus();
    return;
  }

  setStatus("");
  setBusy(ui.addItemButton, true);

  try {
    const item = await api("/items/quick", {
      method: "POST",
      body: JSON.stringify({ text }),
    });
    ui.itemForm.reset();
    ui.startNote.hidden = true;
    await refreshDue();
    const { display, spoken } = itemConfirmation(item);
    setStatus(display);
    speak(spoken);
    ui.itemText.focus();
  } catch (error) {
    let message;
    if (!navigator.onLine) {
      message = "You appear to be offline. Reconnect to add items.";
    } else if (error.status === 422) {
      message =
        error.message ||
        "I could not prepare that word or phrase. Check it and try again.";
    } else if (error.status === 503) {
      message = "I cannot prepare that item right now. Try again in a moment.";
    } else {
      message = "Could not add that right now. Try again.";
    }
    setStatus(message);
    speak(message);
  } finally {
    setBusy(ui.addItemButton, false);
    // The shared status line sits below the start screen; keep the result
    // visible without moving the page when it is already on screen.
    ui.status.scrollIntoView({ block: "nearest" });
  }
}

async function startDrill() {
  const itemId = requestedItemId;
  requestedItemId = null;
  setStatus("");
  resetVoice();
  stopSpeech();
  setBusy(ui.startButton, true);
  ui.startNote.hidden = true;

  try {
    const drill = await api("/drills", {
      method: "POST",
      body: JSON.stringify(
        itemId === null
          ? { reuse_existing: false }
          : { item_id: itemId, reuse_existing: true },
      ),
    });

    currentDrillId = drill.id;
    ui.drillPrompt.textContent = drill.prompt_en || "";
    ui.drillInstructions.textContent = drill.instructions_en || "";
    if (drill.target_usage_mode === "spontaneous") {
      ui.targetRow.hidden = true;
      ui.drillTarget.textContent = "";
    } else {
      ui.targetRow.hidden = false;
      ui.drillTarget.textContent = drill.target_item
        ? drill.target_item.value
        : "";
    }
    ui.answer.value = "";
    lastChallengeSpeech = challengeSpeech(drill);
    showScreen("drill");
    ui.answer.focus();
    speakChallenge();
  } catch (error) {
    if (!navigator.onLine) {
      setStatus("You appear to be offline. Reconnect and try again.");
    } else if (error.status === 404) {
      showScreen("start");
      ui.startNote.textContent =
        itemId === null
          ? "Nothing is due right now. Add a word or phrase above to " +
            "practise it now, or come back when the next items are due."
          : "That word cannot be practised right now. Choose another word " +
            "or start a drill.";
      ui.startNote.hidden = false;
    } else if (error.status === 422) {
      setStatus("That item cannot be practised with text drills yet.");
    } else if (error.status === 503) {
      setStatus("The language model is not configured yet.");
    } else {
      setStatus("Could not create a drill. Try again.");
    }
  } finally {
    setBusy(ui.startButton, false);
  }
}

async function submitAnswer() {
  resetVoice();
  const text = ui.answer.value.trim();
  if (!text) {
    setStatus("Write an answer first.");
    return;
  }

  setStatus("");
  stopSpeech();
  setBusy(ui.submitButton, true);

  try {
    const result = await api(`/drills/${currentDrillId}/response`, {
      method: "POST",
      body: JSON.stringify({ response_text: text }),
    });
    renderFeedback(result);
    showScreen("feedback");
    speakFeedback();
  } catch (error) {
    if (!navigator.onLine) {
      setStatus("You appear to be offline. Reconnect and try again.");
    } else if (error.status === 422) {
      setStatus("The answer is too short to assess. Use at least two sentences.");
    } else if (error.status === 409) {
      setStatus("This drill can no longer be answered. Start a new one.");
      showScreen("start");
      refreshDue();
    } else {
      setStatus("That did not work. Try again.");
    }
  } finally {
    setBusy(ui.submitButton, false);
  }
}

function renderFeedback(result) {
  const evaluation = (result && result.evaluation) || {};
  const outcome = evaluation.overall_outcome || "not_assessable";

  ui.outcome.textContent = OUTCOME_LABELS[outcome] || "Result";
  ui.outcome.className = `outcome ${outcome}`;
  ui.feedbackText.textContent = evaluation.feedback_to_user || "";

  ui.corrections.replaceChildren();
  const corrections = [];

  for (const error of evaluation.grammar_errors || []) {
    corrections.push(
      `${error.original} → ${error.correction} — ${error.explanation_en}`,
    );
  }
  for (const feedback of evaluation.vocabulary_feedback || []) {
    corrections.push(`${feedback.original} → ${feedback.suggestion}`);
  }

  for (const text of corrections) {
    const item = document.createElement("li");
    item.textContent = text;
    ui.corrections.append(item);
  }

  if (evaluation.not_assessable_reason) {
    ui.notAssessable.textContent = evaluation.not_assessable_reason;
    ui.notAssessable.hidden = false;
  } else {
    ui.notAssessable.textContent = "";
    ui.notAssessable.hidden = true;
  }

  lastFeedbackSpeech = feedbackSpeech(result);
}

// Speak the outcome, the learner-facing feedback, and at most two corrections.
// The server already limits corrections to two; the slice guards that rule.
function feedbackSpeech(result) {
  const evaluation = (result && result.evaluation) || {};
  const outcome = evaluation.overall_outcome || "not_assessable";
  const parts = [OUTCOME_SPEECH[outcome] || "The result is not available."];

  if (evaluation.feedback_to_user) {
    parts.push(evaluation.feedback_to_user.trim());
  }
  if (outcome === "not_assessable" && evaluation.not_assessable_reason) {
    parts.push(evaluation.not_assessable_reason.trim());
  }

  const corrections = [];
  for (const error of evaluation.grammar_errors || []) {
    const explanation = (error.explanation_en || "").trim();
    const correction = `Change ${error.original} to ${error.correction}.`;
    corrections.push(explanation ? `${correction} ${explanation}` : correction);
  }
  for (const feedback of evaluation.vocabulary_feedback || []) {
    corrections.push(`Change ${feedback.original} to ${feedback.suggestion}.`);
  }
  parts.push(...corrections.slice(0, 2));

  return clampSpeech(parts.filter(Boolean).join(" "));
}

function speakFeedback() {
  if (lastFeedbackSpeech) {
    speak(lastFeedbackSpeech, "feedback");
  }
}

function toggleSpeech(sourceKey) {
  if (speechActive && speechSource === sourceKey) {
    stopSpeech();
    return;
  }
  if (sourceKey === "challenge") {
    speakChallenge();
  } else if (sourceKey === "feedback") {
    speakFeedback();
  }
}

// The task as it appears on screen: the question and how to answer it. Prompted
// drills already quote the target in the instructions, and spontaneous drills
// must not reveal it, so the target row is not spoken separately.
function challengeSpeech(drill) {
  const parts = [];
  if (drill && drill.prompt_en) {
    parts.push(drill.prompt_en.trim());
  }
  if (drill && drill.instructions_en) {
    parts.push(drill.instructions_en.trim());
  }
  return clampSpeech(parts.filter(Boolean).join(" "));
}

function speakChallenge() {
  if (lastChallengeSpeech) {
    speak(lastChallengeSpeech, "challenge");
  }
}

async function nextDrill() {
  stopSpeech();
  await refreshDue();
  await startDrill();
}

ui.startButton.addEventListener("click", startDrill);
ui.submitButton.addEventListener("click", submitAnswer);
ui.micButton.addEventListener("click", () => handleVoiceClick("answer"));
ui.replayChallenge.addEventListener("click", () => toggleSpeech("challenge"));
ui.itemMic.addEventListener("click", () => handleVoiceClick("item"));
ui.addItemButton.addEventListener("click", addItem);
ui.replayButton.addEventListener("click", () => toggleSpeech("feedback"));
ui.nextButton.addEventListener("click", nextDrill);
ui.itemForm.addEventListener("submit", (event) => {
  event.preventDefault();
  addItem();
});
ui.answer.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
    event.preventDefault();
    submitAnswer();
  }
});

function updateConnectivityStatus() {
  if (navigator.onLine) {
    setStatus("");
  } else {
    setStatus(
      "You are offline. The app still opens, but new drills need a connection.",
    );
  }
}

window.addEventListener("online", updateConnectivityStatus);
window.addEventListener("offline", updateConnectivityStatus);

async function registerServiceWorker() {
  if (!("serviceWorker" in navigator) || !window.isSecureContext) {
    return;
  }

  try {
    // Drop any older scoped registrations (for example a previous /app
    // scope) so the root-scoped worker takes over cleanly.
    const existing = await navigator.serviceWorker.getRegistrations();
    await Promise.all(
      existing
        .filter((registration) => new URL(registration.scope).pathname !== "/")
        .map((registration) => registration.unregister()),
    );

    const registration = await navigator.serviceWorker.register("/sw.js", {
      scope: "/",
      updateViaCache: "none",
    });
    console.info("Service worker active with scope:", registration.scope);
  } catch (error) {
    console.warn("Service worker registration failed:", error);
  }
}

window.addEventListener("load", registerServiceWorker);

function readRequestedItem() {
  const params = new URLSearchParams(window.location.search);
  const raw = params.get("item");
  if (!raw) {
    return null;
  }

  window.history.replaceState(null, "", "/app");
  const itemId = Number(raw);
  return Number.isInteger(itemId) && itemId > 0 ? itemId : null;
}

requestedItemId = readRequestedItem();
if (requestedItemId !== null) {
  startDrill();
}

refreshDue();

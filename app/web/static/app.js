"use strict";

const el = (id) => document.getElementById(id);

const ui = {
  dueBadge: el("due-badge"),
  startScreen: el("start-screen"),
  startButton: el("start-button"),
  startNote: el("start-note"),
  drillScreen: el("drill-screen"),
  drillPrompt: el("drill-prompt"),
  drillInstructions: el("drill-instructions"),
  drillTarget: el("drill-target"),
  targetRow: el("target-row"),
  answer: el("answer"),
  micButton: el("mic-button"),
  submitButton: el("submit-button"),
  feedbackScreen: el("feedback-screen"),
  outcome: el("outcome"),
  feedbackText: el("feedback-text"),
  corrections: el("corrections"),
  notAssessable: el("not-assessable"),
  nextButton: el("next-button"),
  status: el("status"),
};

const OUTCOME_LABELS = {
  success: "Target used correctly",
  partial_success: "Target used with problems",
  failure: "Target not used",
  not_assessable: "Not assessable",
};

let currentDrillId = null;

// Voice input is a convenience layer over the textarea. It never submits on
// its own: the transcript is placed in the answer box for review and editing.
const MAX_RECORD_MS = 120000;
const AUDIO_CANDIDATES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/ogg;codecs=opus",
  "audio/mp4",
];

let activeRecorder = null;
let activeStream = null;
let activeDiscard = null;
let recordTimer = null;
let transcribing = false;
// Bumped when a recording session is discarded so a late transcription
// response cannot overwrite the state of a newer drill.
let voiceGeneration = 0;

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

function setMicButton(label, disabled, recording) {
  ui.micButton.textContent = label;
  ui.micButton.disabled = disabled;
  ui.micButton.classList.toggle("recording", recording);
  ui.micButton.setAttribute("aria-pressed", recording ? "true" : "false");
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
  if (activeDiscard) {
    activeDiscard.value = true;
  }
  if (activeRecorder && activeRecorder.state !== "inactive") {
    try {
      activeRecorder.stop();
    } catch (_error) {
      // The recorder may already be stopping; nothing to clean up.
    }
  }
  if (activeStream) {
    stopStream(activeStream);
  }
  activeRecorder = null;
  activeStream = null;
  activeDiscard = null;
  transcribing = false;
  voiceGeneration += 1;
  setMicButton("Record answer", false, false);
}

async function startRecording() {
  setStatus("");

  if (!navigator.onLine) {
    setStatus(
      "You appear to be offline. Reconnect to record, or type your answer.",
    );
    return;
  }

  if (!voiceSupported()) {
    setStatus(
      "Voice input is not available right now. Type your answer instead.",
    );
    return;
  }

  const mimeType = pickAudioMimeType();
  if (!mimeType) {
    setStatus(
      "Voice input is not available right now. Type your answer instead.",
    );
    return;
  }

  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (error) {
    if (
      error &&
      (error.name === "NotAllowedError" || error.name === "SecurityError")
    ) {
      setStatus("Microphone access was denied. You can type your answer.");
    } else {
      setStatus(
        "Voice input is not available right now. Type your answer instead.",
      );
    }
    return;
  }

  let recorder;
  try {
    recorder = new window.MediaRecorder(stream, { mimeType });
  } catch (_error) {
    stopStream(stream);
    setStatus(
      "Voice input is not available right now. Type your answer instead.",
    );
    return;
  }

  const chunks = [];
  const discarded = { value: false };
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
    if (activeRecorder === recorder) {
      activeRecorder = null;
    }
    if (activeStream === stream) {
      activeStream = null;
    }
    if (discarded.value) {
      return;
    }
    transcribeRecording(chunks, mimeType, drillId, generation);
  });

  activeRecorder = recorder;
  activeStream = stream;
  activeDiscard = discarded;

  try {
    recorder.start();
  } catch (_error) {
    resetVoice();
    setStatus(
      "Voice input is not available right now. Type your answer instead.",
    );
    return;
  }

  setMicButton("Stop", false, true);
  recordTimer = window.setTimeout(stopRecording, MAX_RECORD_MS);
}

function stopRecording() {
  if (recordTimer) {
    window.clearTimeout(recordTimer);
    recordTimer = null;
  }
  if (activeRecorder && activeRecorder.state !== "inactive") {
    activeRecorder.stop();
  }
}

async function transcribeRecording(chunks, mimeType, drillId, generation) {
  if (generation !== voiceGeneration) {
    return;
  }

  const type = mimeType || "audio/webm";
  const blob = new Blob(chunks, { type });

  if (!blob.size) {
    setStatus("That recording was empty. Try again or type your answer.");
    setMicButton("Record answer", false, false);
    return;
  }

  transcribing = true;
  setMicButton("Transcribing...", true, false);

  try {
    const response = await fetch(`/drills/${drillId}/transcribe`, {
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
        setStatus(
          "You appear to be offline. Reconnect and try again, or type your answer.",
        );
      } else if (response.status === 413) {
        setStatus(
          "That recording is too long. Try a shorter one or type your answer.",
        );
      } else {
        setStatus(
          detail ||
            "Voice input is not available right now. Type your answer instead.",
        );
      }
      return;
    }

    const transcript =
      data && typeof data.transcript === "string"
        ? data.transcript.trim()
        : "";

    if (!transcript) {
      setStatus("No speech was detected. Try again or type your answer.");
      return;
    }

    // Drop the transcript if the learner moved on to a different drill.
    if (generation === voiceGeneration && drillId === currentDrillId) {
      insertTranscript(transcript);
    }
  } catch (_error) {
    if (generation !== voiceGeneration) {
      return;
    }
    if (!navigator.onLine) {
      setStatus(
        "You appear to be offline. Reconnect and try again, or type your answer.",
      );
    } else {
      setStatus(
        "Voice input is not available right now. Type your answer instead.",
      );
    }
  } finally {
    if (generation === voiceGeneration) {
      transcribing = false;
      setMicButton("Record answer", false, false);
    }
  }
}

function insertTranscript(transcript) {
  const existing = ui.answer.value.trim();
  ui.answer.value = existing ? `${existing} ${transcript}` : transcript;
  setStatus("");
  ui.answer.focus();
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

async function startDrill() {
  setStatus("");
  resetVoice();
  setBusy(ui.startButton, true);
  ui.startNote.hidden = true;

  try {
    const drill = await api("/drills", {
      method: "POST",
      body: JSON.stringify({ reuse_existing: false }),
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
    showScreen("drill");
    ui.answer.focus();
  } catch (error) {
    if (!navigator.onLine) {
      setStatus("You appear to be offline. Reconnect and try again.");
    } else if (error.status === 404) {
      showScreen("start");
      ui.startNote.textContent = "Nothing is due right now. Come back later.";
      ui.startNote.hidden = false;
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
  setBusy(ui.submitButton, true);

  try {
    const result = await api(`/drills/${currentDrillId}/response`, {
      method: "POST",
      body: JSON.stringify({ response_text: text }),
    });
    renderFeedback(result);
    showScreen("feedback");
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
}

async function nextDrill() {
  await refreshDue();
  await startDrill();
}

ui.startButton.addEventListener("click", startDrill);
ui.submitButton.addEventListener("click", submitAnswer);
ui.micButton.addEventListener("click", () => {
  if (transcribing) {
    return;
  }
  if (activeRecorder && activeRecorder.state === "recording") {
    stopRecording();
  } else {
    startRecording();
  }
});
ui.nextButton.addEventListener("click", nextDrill);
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

refreshDue();

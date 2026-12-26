const $ = (selector) => document.querySelector(selector);
const fallbackCover = "/static/youpi.png";
const STATE_REFRESH_INTERVAL = 4000;
let currentState = null;
let queueRenderKey = null;
let stateRefreshInFlight = null;
let stateRefreshTimer = null;
let playbackTimeTimer = null;
let playbackElapsedBase = 0;
let playbackElapsedAt = 0;
let playbackDuration = 0;
let playbackStatus = "stopped";
let toastTimer;

async function api(url, options = {}) {
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;
  const response = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
      ...(options.headers || {}),
    },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "Une erreur est survenue.");
  return data;
}

function showMessage(element, message, error = false) {
  element.textContent = message;
  element.classList.toggle("error", error);
}

function notify(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("visible"), 2800);
}

function formatDuration(seconds) {
  if (!seconds) return "Durée inconnue";
  const minutes = Math.floor(seconds / 60);
  const remaining = seconds % 60;
  return `${minutes}:${String(remaining).padStart(2, "0")}`;
}

function formatElapsed(seconds) {
  const elapsed = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(elapsed / 3600);
  const minutes = Math.floor((elapsed % 3600) / 60);
  const remaining = elapsed % 60;
  return hours
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(remaining).padStart(2, "0")}`
    : `${minutes}:${String(remaining).padStart(2, "0")}`;
}

function renderPlaybackTime(updateAccessibleValue = false) {
  const elapsed = playbackStatus === "stopped"
    ? 0
    : playbackStatus === "playing"
      ? playbackElapsedBase + Math.floor((performance.now() - playbackElapsedAt) / 1000)
      : playbackElapsedBase;
  const durationKnown = Number.isFinite(playbackDuration) && playbackDuration > 0;
  const cappedElapsed = durationKnown ? Math.min(elapsed, playbackDuration) : elapsed;
  $("#playback-time-elapsed").textContent = formatElapsed(cappedElapsed);
  $("#playback-time-duration").textContent = formatDuration(playbackDuration);
  const progress = $("#playback-progress");
  const fill = $("#playback-progress-fill");
  progress.hidden = !durationKnown;
  if (!durationKnown) {
    fill.style.width = "0%";
    progress.removeAttribute("aria-valuenow");
    return;
  }
  const percent = playbackStatus === "stopped"
    ? 0
    : Math.min(100, Math.max(0, cappedElapsed / playbackDuration * 100));
  fill.style.width = `${percent}%`;
  if (updateAccessibleValue) {
    progress.setAttribute("aria-valuenow", String(Math.round(percent)));
  }
}

function schedulePlaybackTime() {
  clearTimeout(playbackTimeTimer);
  playbackTimeTimer = null;
  if (document.hidden) return;
  playbackTimeTimer = setTimeout(() => {
    renderPlaybackTime();
    schedulePlaybackTime();
  }, 1000);
}

function createTrackImage(track) {
  const image = document.createElement("img");
  image.src = track.thumbnail || fallbackCover;
  image.alt = "";
  image.loading = "lazy";
  image.onerror = () => { image.src = fallbackCover; };
  return image;
}

function renderSearchResult(track) {
  const row = document.createElement("div");
  row.className = "result";
  row.append(createTrackImage(track));

  const copy = document.createElement("div");
  copy.className = "item-copy";
  const title = document.createElement("span");
  title.className = "item-title";
  title.textContent = track.title;
  const meta = document.createElement("span");
  meta.className = "item-meta";
  meta.textContent = formatDuration(track.duration);
  copy.append(title, meta);

  const add = document.createElement("button");
  add.className = "small-button";
  add.type = "button";
  add.textContent = "+";
  add.setAttribute("aria-label", `Ajouter ${track.title} à la file`);
  add.title = "Ajouter à la file";
  add.addEventListener("click", async () => {
    add.disabled = true;
    try {
      await api("/api/queue", { method: "POST", body: JSON.stringify(track) });
      notify("Morceau ajouté à la file");
      await refreshState(true);
    } catch (error) {
      notify(error.message);
      add.disabled = false;
    }
  });
  row.append(copy, add);
  return row;
}

function renderQueueItem(track, index, state) {
  const item = document.createElement("li");
  item.className = "queue-item";
  if (track.id === state.current_id) item.classList.add("current");
  item.append(createTrackImage(track));

  const number = document.createElement("span");
  number.className = "queue-number";
  number.textContent = String(index + 1);
  const copy = document.createElement("div");
  copy.className = "item-copy";
  const title = document.createElement("span");
  title.className = "item-title";
  title.textContent = track.title;
  const meta = document.createElement("span");
  meta.className = "item-meta";
  meta.textContent = track.id === state.current_id
    ? `En cours · ${formatDuration(track.duration)}`
    : formatDuration(track.duration);
  copy.append(title, meta);

  const actions = document.createElement("div");
  actions.className = "queue-actions";
  [
    { label: "Monter dans la file", text: "↑", position: index - 1 },
    { label: "Descendre dans la file", text: "↓", position: index + 1 },
  ].forEach(({ label, text, position }) => {
    const button = document.createElement("button");
    button.className = "small-button";
    button.type = "button";
    button.textContent = text;
    button.title = label;
    button.setAttribute("aria-label", `${label} : ${track.title}`);
    button.disabled = position < 0 || position >= state.queue.length;
    button.addEventListener("click", () => changePosition(track.id, position));
    actions.append(button);
  });
  const remove = document.createElement("button");
  remove.className = "small-button remove";
  remove.type = "button";
  remove.textContent = "×";
  remove.title = "Retirer de la file";
  remove.setAttribute("aria-label", `Retirer ${track.title} de la file`);
  remove.addEventListener("click", async () => {
    try {
      await api(`/api/queue/${track.id}`, { method: "DELETE" });
      await refreshState(true);
    } catch (error) {
      notify(error.message);
    }
  });
  actions.append(remove);
  item.append(number, copy, actions);
  return item;
}

function renderState(state) {
  currentState = state;
  const current = state.queue.find((track) => track.id === state.current_id);
  playbackStatus = state.status;
  playbackElapsedBase = current ? Math.max(0, Number(state.elapsed_seconds) || 0) : 0;
  playbackElapsedAt = performance.now();
  const duration = Number(current?.duration);
  playbackDuration = Number.isFinite(duration) && duration > 0 ? duration : 0;
  renderPlaybackTime(true);
  $("#current-cover").src = current?.thumbnail || fallbackCover;
  $("#current-cover").onerror = () => { $("#current-cover").src = fallbackCover; };
  $("#player-heading").textContent = current?.title || "Bienvenue sur YouPi";
  $("#player-subtitle").textContent = current
    ? `${state.status === "playing" ? "Lecture en cours" : state.status === "paused" ? "Lecture en pause" : "Lecture arrêtée"} · ${formatDuration(current.duration)}`
    : "Ajoutez un titre depuis la recherche YouTube.";
  $("#player-state").textContent = state.status === "playing"
    ? "EN LECTURE"
    : state.status === "paused" ? "EN PAUSE" : "À L'ARRÊT";
  $("#volume").value = state.volume;
  $("#volume-value").value = `${state.volume}%`;
  $("#queue-count").textContent = state.queue.length;
  $("#queue-caption").textContent = state.queue.length ? `${state.queue.length} titre${state.queue.length > 1 ? "s" : ""}` : "";
  $("#queue-empty").hidden = state.queue.length > 0;
  $("#clear-queue").disabled = state.queue.length === 0;
  const nextQueueRenderKey = JSON.stringify([state.queue, state.current_id]);
  if (nextQueueRenderKey !== queueRenderKey) {
    const list = $("#queue-list");
    list.replaceChildren(...state.queue.map((track, index) => renderQueueItem(track, index, state)));
    queueRenderKey = nextQueueRenderKey;
  }
}

async function refreshState(force = false) {
  if (stateRefreshInFlight) {
    if (!force) return stateRefreshInFlight;
    await stateRefreshInFlight;
    if (stateRefreshInFlight) return stateRefreshInFlight;
  }
  stateRefreshInFlight = api("/api/state")
    .then(renderState)
    .catch((error) => {
      $("#player-subtitle").textContent = error.message;
    })
    .finally(() => {
      stateRefreshInFlight = null;
    });
  return stateRefreshInFlight;
}

function scheduleStateRefresh() {
  clearTimeout(stateRefreshTimer);
  stateRefreshTimer = null;
  if (document.hidden) return;
  stateRefreshTimer = setTimeout(async () => {
    await refreshState();
    scheduleStateRefresh();
  }, STATE_REFRESH_INTERVAL);
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    clearTimeout(stateRefreshTimer);
    stateRefreshTimer = null;
    clearTimeout(playbackTimeTimer);
    playbackTimeTimer = null;
    return;
  }
  renderPlaybackTime();
  schedulePlaybackTime();
  refreshState().finally(scheduleStateRefresh);
});

async function changePosition(trackId, position) {
  try {
    await api(`/api/queue/${trackId}/move`, {
      method: "POST",
      body: JSON.stringify({ position }),
    });
    await refreshState(true);
  } catch (error) {
    notify(error.message);
  }
}

$("#search-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  const message = $("#search-message");
  const results = $("#search-results");
  button.disabled = true;
  showMessage(message, "Recherche en cours…");
  results.replaceChildren();
  try {
    const data = await api("/api/search", {
      method: "POST",
      body: JSON.stringify({ query: $("#query").value }),
    });
    data.results.forEach((track) => results.append(renderSearchResult(track)));
    showMessage(message, data.results.length ? `${data.results.length} résultat${data.results.length > 1 ? "s" : ""}` : "Aucun résultat trouvé.");
  } catch (error) {
    showMessage(message, error.message, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelectorAll("[data-player]").forEach((button) => {
  button.addEventListener("click", async () => {
    try {
      await api(`/api/player/${button.dataset.player}`, { method: "POST" });
      await refreshState(true);
    } catch (error) {
      notify(error.message);
    }
  });
});

$("#clear-queue").addEventListener("click", async () => {
  if (!currentState?.queue.length) return;
  if (!window.confirm(
    "Vider toute la file ? Tous les titres seront supprimés et la lecture en cours sera arrêtée.",
  )) return;
  const button = $("#clear-queue");
  button.disabled = true;
  try {
    await api("/api/queue/clear", { method: "POST" });
    notify("File vidée et lecture arrêtée");
    await refreshState(true);
  } catch (error) {
    notify(error.message);
  } finally {
    button.disabled = currentState?.queue.length === 0;
  }
});

$("#volume").addEventListener("input", (event) => {
  $("#volume-value").value = `${event.target.value}%`;
});
$("#volume").addEventListener("change", async (event) => {
  try {
    await api("/api/volume", {
      method: "POST",
      body: JSON.stringify({ volume: Number(event.target.value) }),
    });
  } catch (error) {
    notify(error.message);
  }
});

refreshState();
scheduleStateRefresh();
schedulePlaybackTime();

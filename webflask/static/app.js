const $ = (selector) => document.querySelector(selector);
const fallbackCover = "/static/youpi.png";
let currentState = null;
let toastTimer;

async function api(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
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
      await refreshState();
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
      await refreshState();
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
  const list = $("#queue-list");
  list.replaceChildren(...state.queue.map((track, index) => renderQueueItem(track, index, state)));
}

async function refreshState() {
  try {
    renderState(await api("/api/state"));
  } catch (error) {
    $("#player-subtitle").textContent = error.message;
  }
}

async function changePosition(trackId, position) {
  try {
    await api(`/api/queue/${trackId}/move`, {
      method: "POST",
      body: JSON.stringify({ position }),
    });
    await refreshState();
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
      await refreshState();
    } catch (error) {
      notify(error.message);
    }
  });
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

async function scanWifi() {
  const select = $("#wifi-ssid");
  const button = $("#scan-wifi");
  const message = $("#wifi-message");
  button.disabled = true;
  showMessage(message, "Recherche des réseaux Wi-Fi…");
  try {
    const data = await api("/api/wifi/networks");
    const current = select.value;
    select.replaceChildren(new Option("Choisir un réseau…", ""));
    data.networks.forEach((network) => {
      const option = new Option(`${network.ssid} · ${network.signal}%${network.security ? ` · ${network.security}` : ""}`, network.ssid);
      select.add(option);
    });
    if (current) select.value = current;
    showMessage(message, data.networks.length ? `${data.networks.length} réseau${data.networks.length > 1 ? "x" : ""} détecté${data.networks.length > 1 ? "s" : ""}.` : "Aucun réseau détecté.");
  } catch (error) {
    showMessage(message, error.message, true);
  } finally {
    button.disabled = false;
  }
}

$("#scan-wifi").addEventListener("click", scanWifi);
$("#wifi-panel").addEventListener("toggle", () => {
  if ($("#wifi-panel").open && !$("#wifi-panel").dataset.scanned) {
    $("#wifi-panel").dataset.scanned = "true";
    scanWifi();
  }
});
$("#wifi-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button[type="submit"]');
  const message = $("#wifi-message");
  button.disabled = true;
  showMessage(message, "Connexion au réseau Wi-Fi…");
  try {
    const result = await api("/api/wifi/connect", {
      method: "POST",
      body: JSON.stringify({
        ssid: $("#wifi-ssid").value,
        password: $("#wifi-password").value,
      }),
    });
    $("#wifi-password").value = "";
    showMessage(message, result.message);
  } catch (error) {
    showMessage(message, error.message, true);
  } finally {
    button.disabled = false;
  }
});

refreshState();
setInterval(refreshState, 4000);

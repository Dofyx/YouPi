async function api(url, options = {}) {
  const csrfToken = document.querySelector('meta[name="csrf-token"]').content;
  const response = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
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

function localizedError(error) {
  if (error instanceof TypeError || error?.name === "TypeError") {
    return "Impossible de joindre l’enceinte. Vérifiez le réseau local puis réessayez.";
  }
  return error.message || "Une erreur inattendue est survenue.";
}

function renderAudioOutputs(data) {
  const select = document.querySelector("#audio-output");
  select.replaceChildren(new Option("Sortie système (par défaut)", "default"));
  const outputGroups = new Map();
  for (const output of data.outputs) {
    if (!outputGroups.has(output.kind)) {
      const group = document.createElement("optgroup");
      group.label = output.kind;
      outputGroups.set(output.kind, group);
      select.add(group);
    }
    outputGroups.get(output.kind).append(new Option(output.label, output.id));
  }
  if (data.selected !== "default" && !data.outputs.some((output) => output.id === data.selected)) {
    select.add(new Option(`Sortie enregistrée indisponible (${data.selected})`, data.selected));
  }
  select.value = data.selected;
  select.dataset.selected = data.selected;
  select.dataset.selectedAvailable = String(data.selected_available);
  select.disabled = data.outputs.length === 0;
  document.querySelector("#save-audio").disabled = data.outputs.length === 0;
  showMessage(
    document.querySelector("#audio-message"),
    data.outputs.length
      ? data.selected_available
        ? `${data.outputs.length} sortie${data.outputs.length > 1 ? "s" : ""} détectée${data.outputs.length > 1 ? "s" : ""}.`
        : "La sortie enregistrée n’est plus détectée. Branchez-la ou choisissez une sortie disponible."
      : "Aucune sortie ALSA détectée. Vérifiez le branchement et les journaux du système.",
    !data.outputs.length || !data.selected_available,
  );
}

async function scanAudio() {
  const button = document.querySelector("#refresh-audio");
  button.disabled = true;
  showMessage(document.querySelector("#audio-message"), "Détection des sorties ALSA…");
  try {
    renderAudioOutputs(await api("/api/admin/audio/outputs"));
  } catch (error) {
    showMessage(document.querySelector("#audio-message"), localizedError(error), true);
  } finally {
    button.disabled = false;
  }
}

document.querySelector("#refresh-audio").addEventListener("click", scanAudio);
document.querySelector("#audio-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const select = document.querySelector("#audio-output");
  const button = document.querySelector("#save-audio");
  const message = document.querySelector("#audio-message");
  if (select.value === select.dataset.selected) {
    if (select.dataset.selectedAvailable === "false") {
      showMessage(
        message,
        "La sortie enregistrée n’est plus détectée. Choisissez une sortie disponible.",
        true,
      );
    } else {
      showMessage(message, "Cette sortie audio est déjà appliquée.");
    }
    return;
  }
  if (!window.confirm(
    "Appliquer cette sortie redémarrera le lecteur et interrompra le morceau en cours. Continuer ?",
  )) return;
  button.disabled = true;
  showMessage(message, "Application de la sortie audio…");
  try {
    renderAudioOutputs(await api("/api/admin/audio/output", {
      method: "POST",
      body: JSON.stringify({ device: select.value }),
    }));
    showMessage(message, "Sortie audio enregistrée. Le lecteur a redémarré.");
  } catch (error) {
    showMessage(message, localizedError(error), true);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#admin-password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = document.querySelector("#admin-password-form");
  const currentPassword = document.querySelector("#current-admin-password").value;
  const newPassword = document.querySelector("#new-admin-password").value;
  const confirmation = document.querySelector("#confirm-admin-password").value;
  const button = document.querySelector("#change-admin-password");
  const message = document.querySelector("#password-message");
  if (newPassword !== confirmation) {
    showMessage(message, "La confirmation ne correspond pas au nouveau mot de passe.", true);
    return;
  }
  button.disabled = true;
  showMessage(message, "Modification du mot de passe…");
  try {
    await api("/api/admin/password", {
      method: "POST",
      body: JSON.stringify({
        current_password: currentPassword,
        new_password: newPassword,
        confirmation,
      }),
    });
    form.reset();
    showMessage(message, "Mot de passe modifié. Reconnexion nécessaire.");
    setTimeout(() => window.location.assign("/admin/login"), 1200);
  } catch (error) {
    showMessage(message, localizedError(error), true);
  } finally {
    button.disabled = false;
  }
});

async function scanWifi() {
  const button = document.querySelector("#scan-wifi");
  const select = document.querySelector("#wifi-ssid");
  const message = document.querySelector("#wifi-message");
  button.disabled = true;
  showMessage(message, "Recherche des réseaux Wi-Fi…");
  try {
    const data = await api("/api/admin/wifi/networks");
    const current = select.value;
    select.replaceChildren(new Option("Choisir un réseau…", ""));
    data.networks.forEach((network) => {
      const security = network.security ? ` · ${network.security}` : " · ouvert";
      select.add(new Option(`${network.ssid} · ${network.signal}%${security}`, network.ssid));
    });
    if (current) select.value = current;
    showMessage(
      message,
      data.networks.length
        ? `${data.networks.length} réseau${data.networks.length > 1 ? "x" : ""} détecté${data.networks.length > 1 ? "s" : ""}.`
        : "Aucun réseau détecté.",
    );
  } catch (error) {
    showMessage(message, localizedError(error), true);
  } finally {
    button.disabled = false;
  }
}

document.querySelector("#scan-wifi").addEventListener("click", scanWifi);
document.querySelector("#wifi-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!window.confirm(
    "L’enceinte va essayer de rejoindre ce réseau. Si la connexion réussit, cette page peut se déconnecter. Continuer ?",
  )) return;
  const button = document.querySelector("#connect-wifi");
  const message = document.querySelector("#wifi-message");
  button.disabled = true;
  showMessage(message, "Test de connexion au nouveau réseau…");
  try {
    const result = await api("/api/admin/wifi/connect", {
      method: "POST",
      body: JSON.stringify({
        ssid: document.querySelector("#wifi-ssid").value,
        password: document.querySelector("#wifi-password").value,
      }),
    });
    document.querySelector("#wifi-password").value = "";
    showMessage(message, result.message);
  } catch (error) {
    const disconnected = error instanceof TypeError || error?.name === "TypeError";
    showMessage(
      message,
      disconnected
        ? "La connexion au Pi a été interrompue pendant la bascule. Rejoignez le nouveau réseau Wi-Fi puis rouvrez YouPi."
        : error.message,
      true,
    );
  } finally {
    button.disabled = false;
  }
});

scanAudio();
scanWifi();

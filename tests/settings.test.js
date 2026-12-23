const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class Element {
  constructor(tagName = "div") {
    this.tagName = tagName;
    this.children = [];
    this.dataset = {};
    this.listeners = {};
    this.classList = {
      error: false,
      toggle(name, enabled) {
        this[name] = enabled;
      },
    };
    this.disabled = false;
    this.textContent = "";
    this._value = "";
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  replaceChildren(...children) {
    this.children = children;
    this._value = "";
  }

  add(child) {
    this.children.push(child);
  }

  append(...children) {
    this.children.push(...children);
  }

  get options() {
    return this.children.flatMap((child) =>
      child.tagName === "optgroup" ? child.children : [child],
    );
  }

  get value() {
    return this.options.some((option) => option.value === this._value)
      ? this._value
      : this.options[0]?.value || "";
  }

  set value(value) {
    this._value = value;
  }
}

test("groups audio outputs and applies the selected output through the admin API", async () => {
  const elements = new Map();
  for (const id of [
    "audio-output",
    "save-audio",
    "audio-message",
    "refresh-audio",
    "audio-form",
    "wifi-ssid",
    "wifi-message",
    "scan-wifi",
    "wifi-form",
    "wifi-password",
    "connect-wifi",
  ]) {
    elements.set(`#${id}`, new Element(id === "audio-output" ? "select" : "form"));
  }
  const audioOutput = elements.get("#audio-output");
  const outputs = [
    { id: "plughw:0,0", kind: "Jack", label: "Jack — Pi" },
    { id: "plughw:1,0", kind: "USB", label: "USB — DAC" },
  ];
  const requests = [];
  let nextApplyFailure;
  const document = {
    querySelector(selector) {
      if (selector === 'meta[name="csrf-token"]') return { content: "test-csrf" };
      return elements.get(selector);
    },
    createElement(tagName) {
      return new Element(tagName);
    },
  };
  const fetch = async (url, options = {}) => {
    requests.push({ url, options });
    if (url === "/api/admin/audio/output" && nextApplyFailure) {
      const failure = nextApplyFailure;
      nextApplyFailure = null;
      if (failure instanceof Error) throw failure;
      return { ok: false, json: async () => ({ error: failure }) };
    }
    const data =
      url === "/api/admin/audio/outputs"
        ? {
            ok: true,
            outputs,
            selected: "plughw:0,0",
            selected_available: true,
          }
        : url === "/api/admin/audio/output"
          ? {
              ok: true,
              outputs,
              selected: JSON.parse(options.body).device,
              selected_available: true,
            }
          : { networks: [] };
    return { ok: true, json: async () => data };
  };
  const context = {
    document,
    fetch,
    Option: function Option(label, value) {
      return { label, value };
    },
    window: { confirm: () => true },
    console,
  };

  vm.runInNewContext(
    fs.readFileSync(
      path.join(__dirname, "../webflask/static/settings.js"),
      "utf8",
    ),
    context,
  );
  await new Promise((resolve) => setImmediate(resolve));

  const groups = audioOutput.children.filter((child) => child.tagName === "optgroup");
  assert.deepEqual(
    groups.map((group) => [group.label, ...group.children.map((option) => option.value)]),
    [
      ["Jack", "plughw:0,0"],
      ["USB", "plughw:1,0"],
    ],
  );
  assert.equal(audioOutput.dataset.selected, "plughw:0,0");

  audioOutput.value = "plughw:1,0";
  await elements.get("#audio-form").listeners.submit({ preventDefault() {} });

  const applyRequest = requests.find((request) => request.url === "/api/admin/audio/output");
  assert.equal(applyRequest.options.method, "POST");
  assert.deepEqual(JSON.parse(applyRequest.options.body), { device: "plughw:1,0" });
  assert.equal(audioOutput.dataset.selected, "plughw:1,0");
  assert.equal(elements.get("#audio-message").textContent, "Sortie audio enregistrée. Le lecteur a redémarré.");

  audioOutput.value = "plughw:0,0";
  nextApplyFailure = "VLC n’a pas pu appliquer cette sortie audio.";
  await elements.get("#audio-form").listeners.submit({ preventDefault() {} });
  assert.equal(audioOutput.dataset.selected, "plughw:1,0");
  assert.equal(elements.get("#audio-message").textContent, "VLC n’a pas pu appliquer cette sortie audio.");
  assert.equal(elements.get("#audio-message").classList.error, true);

  audioOutput.value = "plughw:0,0";
  nextApplyFailure = new TypeError("NetworkError when attempting to fetch resource");
  await elements.get("#audio-form").listeners.submit({ preventDefault() {} });
  assert.equal(
    elements.get("#audio-message").textContent,
    "NetworkError when attempting to fetch resource",
  );
});

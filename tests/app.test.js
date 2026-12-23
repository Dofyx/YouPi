const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class Element {
  constructor(tagName = "div") {
    this.tagName = tagName;
    this.children = [];
    this.listeners = {};
    this.dataset = {};
    this.attributes = {};
    this.classList = {
      add() {},
      remove() {},
      toggle() {},
    };
    this.disabled = false;
    this.hidden = false;
    this.value = "";
    this.textContent = "";
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  append(...children) {
    this.children.push(...children);
  }

  replaceChildren(...children) {
    this.children = children;
  }

  setAttribute(name, value) {
    this.attributes[name] = value;
  }
}

test("queue reset asks before stopping playback and clearing every title", async () => {
  const selectors = [
    "#search-form",
    "#query",
    "#search-message",
    "#search-results",
    "#current-cover",
    "#player-heading",
    "#player-subtitle",
    "#player-state",
    "#volume",
    "#volume-value",
    "#queue-count",
    "#queue-caption",
    "#queue-empty",
    "#queue-list",
    "#toast",
    "#clear-queue",
  ];
  const elements = new Map(selectors.map((selector) => [selector, new Element()]));
  const clearButton = elements.get("#clear-queue");
  let state = {
    queue: [{ id: 8, title: "Current track", thumbnail: "/api/thumbnail/AbCdEf12345", duration: 90 }],
    current_id: 8,
    status: "playing",
    volume: 60,
  };
  let confirmResult = false;
  const confirmations = [];
  const requests = [];
  const document = {
    querySelector(selector) {
      if (selector === 'meta[name="csrf-token"]') return { content: "test-csrf" };
      return elements.get(selector);
    },
    querySelectorAll() {
      return [];
    },
    createElement(tagName) {
      return new Element(tagName);
    },
  };
  const fetch = async (url, options = {}) => {
    requests.push({ url, options });
    if (url === "/api/queue/clear") {
      state = { queue: [], current_id: null, status: "stopped", volume: 60 };
      return { ok: true, json: async () => ({ ok: true }) };
    }
    return { ok: true, json: async () => state };
  };
  const context = {
    document,
    fetch,
    window: {
      confirm(message) {
        confirmations.push(message);
        return confirmResult;
      },
    },
    clearTimeout() {},
    setTimeout() {
      return 1;
    },
    setInterval() {
      return 1;
    },
  };

  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, "../webflask/static/app.js"), "utf8"),
    context,
  );
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(clearButton.disabled, false);

  await clearButton.listeners.click();
  assert.equal(requests.some((request) => request.url === "/api/queue/clear"), false);

  confirmResult = true;
  await clearButton.listeners.click();

  assert.match(confirmations[0], /Tous les titres seront supprimés/);
  assert.match(confirmations[0], /lecture en cours sera arrêtée/);
  assert.equal(
    requests.filter((request) => request.url === "/api/queue/clear")[0].options.method,
    "POST",
  );
  assert.deepEqual(state.queue, []);
  assert.equal(clearButton.disabled, true);
  const requestCount = requests.length;
  const confirmationCount = confirmations.length;
  await clearButton.listeners.click();
  assert.equal(requests.length, requestCount);
  assert.equal(confirmations.length, confirmationCount);
});

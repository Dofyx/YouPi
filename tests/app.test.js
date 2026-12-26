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
    this.style = {};
    this.classList = {
      add() {},
      remove() {},
      toggle() {},
    };
    this.disabled = false;
    this.hidden = false;
    this.value = "";
    this.textContent = "";
    this.replaceChildrenCalls = 0;
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  append(...children) {
    this.children.push(...children);
  }

  replaceChildren(...children) {
    this.replaceChildrenCalls += 1;
    this.children = children;
  }

  setAttribute(name, value) {
    this.attributes[name] = value;
  }

  removeAttribute(name) {
    delete this.attributes[name];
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
    "#playback-time-elapsed",
    "#playback-time-duration",
    "#playback-progress",
    "#playback-progress-fill",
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
    queue: Array.from({ length: 100 }, (_, index) => ({
      id: index + 1,
      title: `Queue item ${index + 1}`,
      url: `https://www.youtube.com/watch?v=AbCdEf${String(index).padStart(6, "0")}`,
      thumbnail: "/api/thumbnail/AbCdEf12345",
      duration: 90,
    })),
    current_id: 8,
    status: "playing",
    volume: 60,
    elapsed_seconds: 65,
  };
  let confirmResult = false;
  const confirmations = [];
  const requests = [];
  const documentListeners = {};
  const scheduledTimers = [];
  const document = {
    hidden: false,
    visibilityState: "visible",
    querySelector(selector) {
      if (selector === 'meta[name="csrf-token"]') return { content: "test-csrf" };
      return elements.get(selector);
    },
    querySelectorAll() {
      return [];
    },
    addEventListener(name, callback) {
      documentListeners[name] = callback;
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
    setTimeout(callback, delay) {
      scheduledTimers.push({ callback, delay });
      return 1;
    },
    performance: { now: () => 0 },
  };

  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, "../webflask/static/app.js"), "utf8"),
    context,
  );
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(clearButton.disabled, false);
  assert.equal(elements.get("#playback-time-elapsed").textContent, "1:05");
  assert.equal(elements.get("#playback-time-duration").textContent, "1:30");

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

test("unchanged polling skips queue DOM work and pauses while the page is hidden", async () => {
  const selectors = [
    "#search-form", "#query", "#search-message", "#search-results",
    "#current-cover", "#player-heading", "#player-subtitle", "#player-state",
    "#playback-time-elapsed", "#playback-time-duration",
    "#playback-progress", "#playback-progress-fill",
    "#volume", "#volume-value", "#queue-count", "#queue-caption",
    "#queue-empty", "#queue-list", "#toast", "#clear-queue",
  ];
  const elements = new Map(selectors.map((selector) => [selector, new Element()]));
  const queueList = elements.get("#queue-list");
  const requests = [];
  const documentListeners = {};
  const scheduledTimers = [];
  let state = {
    queue: Array.from({ length: 100 }, (_, index) => ({
      id: index + 1,
      title: `A long-lived queue item ${index + 1}`,
      url: `https://www.youtube.com/watch?v=AbCdEf${String(index).padStart(6, "0")}`,
      thumbnail: "/api/thumbnail/AbCdEf12345",
      duration: 90,
    })),
    current_id: 8,
    status: "playing",
    volume: 60,
    elapsed_seconds: 65,
  };
  let now = 0;
  const document = {
    hidden: false,
    visibilityState: "visible",
    querySelector(selector) {
      if (selector === 'meta[name="csrf-token"]') return { content: "test-csrf" };
      return elements.get(selector);
    },
    querySelectorAll() { return []; },
    addEventListener(name, callback) { documentListeners[name] = callback; },
    createElement(tagName) { return new Element(tagName); },
  };
  const fetch = async (url, options = {}) => {
    requests.push({ url, options });
    return { ok: true, json: async () => state };
  };
  const context = {
    document,
    fetch,
    window: { confirm: () => false },
    clearTimeout() {},
    setTimeout(callback, delay) {
      scheduledTimers.push({ callback, delay });
      return scheduledTimers.length;
    },
    performance: { now: () => now },
  };
  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, "../webflask/static/app.js"), "utf8"),
    context,
  );
  await new Promise((resolve) => setImmediate(resolve));

  assert.equal(queueList.replaceChildrenCalls, 1);
  assert.equal(queueList.children.length, 100);
  const elapsedDisplay = elements.get("#playback-time-elapsed");
  const progress = elements.get("#playback-progress");
  const progressFill = elements.get("#playback-progress-fill");
  assert.equal(elapsedDisplay.textContent, "1:05");
  assert.equal(progress.hidden, false);
  assert.equal(progress.attributes["aria-valuenow"], "72");
  assert.ok(Math.abs(parseFloat(progressFill.style.width) - 65 / 90 * 100) < 0.001);
  now = 2100;
  scheduledTimers.filter((timer) => timer.delay === 1000).at(-1).callback();
  assert.equal(elapsedDisplay.textContent, "1:07");
  assert.equal(progress.attributes["aria-valuenow"], "72");
  assert.ok(Math.abs(parseFloat(progressFill.style.width) - 67 / 90 * 100) < 0.001);
  const createdItems = queueList.children.slice();
  const poll = scheduledTimers.find((timer) => timer.delay === 4000);
  assert.ok(poll);
  await poll.callback();

  assert.equal(requests.filter(({ url }) => url === "/api/state").length, 2);
  assert.equal(queueList.replaceChildrenCalls, 1);
  assert.deepEqual(queueList.children, createdItems);

  state = { ...state, status: "paused", elapsed_seconds: 72 };
  now = 4000;
  await poll.callback();
  assert.equal(elapsedDisplay.textContent, "1:12");
  assert.equal(progress.attributes["aria-valuenow"], "80");
  now = 15000;
  scheduledTimers.filter((timer) => timer.delay === 1000).at(-1).callback();
  assert.equal(elapsedDisplay.textContent, "1:12");
  state = {
    ...state,
    elapsed_seconds: 3661,
    queue: state.queue.map((track) => track.id === state.current_id
      ? { ...track, duration: 9000 }
      : track),
  };
  await poll.callback();
  assert.equal(elapsedDisplay.textContent, "1:01:01");

  state = {
    ...state,
    status: "stopped",
    elapsed_seconds: 30,
    queue: state.queue.map((track) => track.id === state.current_id
      ? { ...track, duration: 90 }
      : track),
  };
  await poll.callback();
  assert.equal(elapsedDisplay.textContent, "0:00");
  assert.equal(progress.attributes["aria-valuenow"], "0");
  assert.equal(progressFill.style.width, "0%");

  state = {
    ...state,
    status: "paused",
    elapsed_seconds: 30,
    queue: state.queue.map((track) => track.id === state.current_id
      ? { ...track, duration: null }
      : track),
  };
  await poll.callback();
  assert.equal(elements.get("#playback-time-duration").textContent, "Durée inconnue");
  assert.equal(progress.hidden, true);
  assert.equal("aria-valuenow" in progress.attributes, false);
  assert.equal(progressFill.style.width, "0%");

  const timersBeforeHide = scheduledTimers.length;
  document.hidden = true;
  document.visibilityState = "hidden";
  documentListeners.visibilitychange();
  assert.equal(scheduledTimers.length, timersBeforeHide);

  document.hidden = false;
  document.visibilityState = "visible";
  await documentListeners.visibilitychange();
  assert.equal(requests.filter(({ url }) => url === "/api/state").length, 7);
  assert.equal(scheduledTimers.filter((timer) => timer.delay === 4000).at(-1).delay, 4000);
});

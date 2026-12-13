/**
 * js_chat_site.cjs — a recorded chat site backed by jsdom (Phase 4-B E2E).
 *
 * The Python fixture-page wrapper (tests/fixture_page.py) spawns this script
 * and speaks one JSON object per line over stdio. The script holds a REAL
 * jsdom document built from the recorded HTML fixtures in
 * tests/fixtures/chat_page/ and answers the narrow Playwright-page surface
 * the summarizer touches (goto/locator/evaluate/wait_for_function/...).
 *
 * WHY a JS engine at all: the extractor's completion detection ships as real
 * JavaScript — the MutationObserver installer, the quiet-window predicate
 * (summarizer/extractor.py::_build_primary_check_js) and the last-container
 * reader. Running them verbatim against a real DOM (jsdom) is what makes the
 * E2E assertion "completion detected by the DOM-mutation observer" honest;
 * a Python re-implementation would only test a translation of the JS.
 *
 * Time is VIRTUAL: window.Date.now is patched to a clock the "advance"/
 * "wait_for_function" ops move forward. Streaming therefore runs in ~tens of
 * real milliseconds while exercising the real 1200 ms quiet-window logic.
 * jsdom has no layout engine, so offsetParent is polyfilled from computed
 * display (the predicate's stop-button visibility check needs it).
 *
 * Ops (request {"id", "op", ...} -> response {"id","ok",...|"error"}):
 *   init      {input_html, streaming_html, finished_html, responses, url}
 *   goto      {url}
 *   content   {}
 *   count     {selector}
 *   is_visible{selector}
 *   fill      {selector, text}
 *   click     {selector}
 *   press     {key}
 *   evaluate  {js, arg}        — runs the REAL page JS function in the window
 *   wait_for_function {js, timeout_ms, polling_ms}
 *   close     {}
 */

'use strict';

const readline = require('readline');

let JSDOM;
try {
  // Resolved via NODE_PATH=<repo>/frontend/node_modules (dev dependency of
  // the frontend test harness). A missing jsdom surfaces as init_error.
  JSDOM = require('jsdom').JSDOM;
} catch (err) {
  process.stdout.write(
    JSON.stringify({ id: 0, ok: false, error: 'jsdom-not-available: ' + err.message }) + '\n',
  );
  process.exit(0);
}

/** Send one response line; stdout is otherwise silent. */
function reply(id, payload) {
  process.stdout.write(JSON.stringify(Object.assign({ id, ok: true }, payload)) + '\n');
}

function fail(id, message) {
  process.stdout.write(JSON.stringify({ id, ok: false, error: String(message) }) + '\n');
}

// ---------------------------------------------------------------------------
// Site state
// ---------------------------------------------------------------------------

const state = {
  dom: null,
  url: '',
  now: 0, // virtual ms
  responses: [],
  exchangeIndex: 0,
  pendingPrompt: null, // textarea value awaiting submit
  stream: null, // {node, chunks, next_at, done_at, stop_button, submit_button}
  finishedHtmlText: '', // the recorded finished response (template text)
  ops: [], // every op name, in order (for Python-side assertions)
  waits: [], // one entry per wait_for_function: {polls, quiet_ms, last_mutation, final_now, resolved}
};

function stamp() {
  // Every DOM mutation marks the last-mutation stamp the same way the real
  // MutationObserver installer does (extractor.py::_INSTALL_OBSERVER_JS);
  // the observer installed by the REAL installer JS also fires on jsdom.
  state.dom.window.__nsLastMutation = state.now;
}

/** jsdom has no layout: visible = computed display != none (inline + <style>). */
function isVisible(el) {
  if (!el || !el.nodeType) return false;
  const style = state.dom.window.getComputedStyle(el);
  return style.getPropertyValue('display') !== 'none';
}

function startDom(inputHtml, url) {
  // runScripts:"outside-only" is what makes window.eval run code INSIDE the
  // jsdom realm (window/document resolve there) — without it, eval leaks to
  // the node host realm and the page JS sees no `window`.
  const dom = new JSDOM(inputHtml, {
    url: url || 'https://chat-site.example',
    runScripts: 'outside-only',
  });
  const w = dom.window;

  // Virtual clock: the page JS (installer + predicate) reads Date.now().
  const RealDate = w.Date;
  function VirtualDate(...args) {
    return new RealDate(...args);
  }
  VirtualDate.now = () => state.now;
  VirtualDate.parse = RealDate.parse;
  VirtualDate.UTC = RealDate.UTC;
  w.Date = VirtualDate;

  // The predicate checks `btn.offsetParent !== null`; give it layout-ish truth.
  Object.defineProperty(w.Element.prototype, 'offsetParent', {
    get() {
      return isVisible(this) ? {} : null;
    },
    configurable: true,
  });

  state.dom = dom;
}

/** Load the streaming fixture's exchange + composer status as templates. */
function templates(streamingHtml) {
  const t = new JSDOM(streamingHtml).window.document;
  return {
    exchange: t.querySelector('#messages .exchange'),
    stopButton: t.querySelector('.composer button[aria-label*="Stop"]'),
    submitButton: t.querySelector('.composer button[type="submit"]'),
  };
}

function beginExchange() {
  if (state.pendingPrompt === null) return; // click without a filled prompt (e.g. "New chat")
  const prompt = state.pendingPrompt;
  state.pendingPrompt = null;

  const tpl = state.tpl;
  const doc = state.dom.window.document;
  const messages = doc.querySelector('#messages');
  const composer = doc.querySelector('.composer');

  // The recorded streaming fixture is the structural template of one
  // in-flight exchange: user bubble + empty assistant container.
  const exchange = tpl.exchange.cloneNode(true);
  exchange.querySelector('.user-message').textContent = prompt;
  const assistant = exchange.querySelector('[data-message-author-role="assistant"], .assistant-message');
  assistant.textContent = '';
  messages.appendChild(exchange);

  // Streaming composer state: send hidden, stop shown (as recorded).
  const stop = tpl.stopButton.cloneNode(true);
  composer.appendChild(stop);
  const submit = composer.querySelector('button[type="submit"]');
  if (submit && tpl.submitButton) submit.classList.add('hidden');
  stamp();

  // Stream the canned response in chunks (real sites append progressively).
  const text = state.responses[state.exchangeIndex % state.responses.length];
  state.exchangeIndex += 1;
  const chunkCount = 12;
  const size = Math.max(1, Math.ceil(text.length / chunkCount));
  const chunks = [];
  for (let i = 0; i < text.length; i += size) chunks.push(text.slice(i, i + size));
  state.stream = {
    assistant,
    stop,
    submit,
    chunks,
    next_at: state.now + 400,
    done_at: state.now + 400 * chunks.length + 200,
  };
}

function finishStream() {
  // Any chunks not yet appended by the event loop (none, normally — the
  // chunk events fire before done_at) land with the final flush. The stop
  // button removal is the LAST mutation of the run.
  if (state.stream.chunks.length) {
    state.stream.assistant.textContent += state.stream.chunks.join('');
  }
  state.stream.assistant.setAttribute('data-complete', 'true');
  state.stream.stop.remove();
  if (state.stream.submit) state.stream.submit.classList.remove('hidden');
  stamp();
  state.stream = null;
}

function advance(ms) {
  const target = state.now + ms;
  // Apply every streaming event (chunk append / finish) scheduled inside
  // the [now, target] window, in order, stamping each mutation.
  while (state.stream) {
    const nextEvent = Math.min(state.stream.next_at, state.stream.done_at);
    if (nextEvent > target) break;
    state.now = nextEvent;
    if (state.stream.done_at <= state.now) {
      finishStream();
    } else {
      const chunk = state.stream.chunks.shift();
      state.stream.assistant.textContent += chunk;
      state.stream.next_at += 400;
      stamp();
    }
  }
  state.now = target; // quiet time — no mutations between events
}

/** Run a REAL page function (as shipped in summarizer/extractor.py). */
function runPageJs(js, arg) {
  const w = state.dom.window;
  const fn = w.eval('(' + js + ')');
  if (typeof fn !== 'function') {
    throw new Error('page JS did not evaluate to a function');
  }
  if (arg === null || arg === undefined) {
    return fn();
  }
  return fn(arg);
}

// ---------------------------------------------------------------------------
// Op dispatch
// ---------------------------------------------------------------------------

async function handle(msg) {
  const id = msg.id;
  state.ops.push(msg.op);
  switch (msg.op) {
    case 'init': {
      startDom(msg.input_html, msg.url);
      state.tpl = templates(msg.streaming_html);
      const fin = new JSDOM(msg.finished_html).window.document;
      const finText = fin.querySelector('[data-message-author-role="assistant"], .assistant-message');
      state.finishedHtmlText = finText ? finText.textContent.trim() : '';
      state.responses = msg.responses || [];
      return { installed: true, finished_text: state.finishedHtmlText };
    }
    case 'goto': {
      state.url = msg.url;
      return { url: state.url };
    }
    case 'content': {
      return { html: state.dom.window.document.documentElement.outerHTML };
    }
    case 'count': {
      return { count: state.dom.window.document.querySelectorAll(msg.selector).length };
    }
    case 'is_visible': {
      const el = state.dom.window.document.querySelector(msg.selector);
      return { visible: el ? isVisible(el) : false };
    }
    case 'fill': {
      const el = state.dom.window.document.querySelector(msg.selector);
      if (!el) throw new Error('no element matches ' + msg.selector);
      el.value = msg.text;
      state.pendingPrompt = msg.text;
      return { filled: true };
    }
    case 'click': {
      beginExchange();
      return { clicked: msg.selector };
    }
    case 'press': {
      if (msg.key === 'Enter') beginExchange();
      return { pressed: msg.key };
    }
    case 'evaluate': {
      return { result: runPageJs(msg.js, msg.arg) };
    }
    case 'wait_for_function': {
      const started = state.now;
      let polls = 0;
      let lastMutation = 0;
      for (;;) {
        advance(msg.polling_ms);
        polls += 1;
        lastMutation = state.dom.window.__nsLastMutation || 0;
        if (runPageJs(msg.js)) {
          const entry = {
            resolved: true,
            polls,
            quiet_ms: state.now - lastMutation,
            last_mutation: lastMutation,
            final_now: state.now,
            virtual_elapsed_ms: state.now - started,
          };
          state.waits.push(entry);
          return entry;
        }
        if (state.now - started >= msg.timeout_ms) {
          const entry = { resolved: false, polls, final_now: state.now };
          state.waits.push(entry);
          throw new Error('page predicate not satisfied within ' + msg.timeout_ms + ' ms');
        }
        // Keep the event loop alive for stdin traffic between polls.
        await new Promise((resolve) => setImmediate(resolve));
      }
    }
    case 'snapshot': {
      return {
        exchanges: state.dom.window.document.querySelectorAll('#messages .exchange').length,
        assistants: state.dom.window.document.querySelectorAll(
          '[data-message-author-role="assistant"], .assistant-message',
        ).length,
        last_text: (() => {
          const els = state.dom.window.document.querySelectorAll(
            '[data-message-author-role="assistant"], .assistant-message',
          );
          return els.length ? els[els.length - 1].textContent : '';
        })(),
        ops: state.ops.slice(),
        waits: state.waits.slice(),
      };
    }
    case 'close': {
      state.dom.window.close();
      return { closed: true };
    }
    default:
      throw new Error('unknown op ' + msg.op);
  }
}

const rl = readline.createInterface({ input: process.stdin, terminal: false });
rl.on('line', (line) => {
  if (!line.trim()) return;
  let msg;
  try {
    msg = JSON.parse(line);
  } catch (err) {
    fail(-1, 'bad json line: ' + err.message);
    return;
  }
  // Ops run concurrently at await points (a pending wait_for_function loop
  // yields via setImmediate, so evaluate ops interleave) — the same way a
  // real Playwright page serves concurrent evaluate/wait calls.
  (async () => {
    try {
      reply(msg.id, await handle(msg));
    } catch (err) {
      fail(msg.id, err && err.message ? err.message : err);
    }
  })();
});
rl.on('close', () => process.exit(0));

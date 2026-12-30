import * as api from './api.js';
import { byId, codeBlock, h } from './dom.js';

const KEY = 'dxr_YOUR_APP_KEY';
const start = (extra = '') => `from dexora import init${extra}\n\ninit(endpoint="${api.API_ORIGIN}", api_key="${KEY}", agent_name="myagent")`;

const WAYS = {
  sample: {
    label: 'I have no agent yet',
    steps: () => {
      const code = h('div', {}, h('p', {}, 'Loading...'));
      fetch('first_agent.py').then((res) => (res.ok ? res.text() : Promise.reject())).then((text) => {
        code.replaceChildren(codeBlock(text.replace('http://localhost:8000', api.API_ORIGIN).replace(KEY, currentKey || KEY)));
      }).catch(() => code.replaceChildren(h('p', { class: 'cf-error' }, 'Could not load the example.')));
      return [
        h('p', {}, 'Run this small support agent on your computer. The customer asks for a call, and the agent sends an email. Then ask Why?'),
        codeBlock('pip install dexora openai'),
        h('p', {}, 'Save it as first_agent.py. It needs a free model key from ', h('a', { href: 'https://console.groq.com/keys', rel: 'noopener', target: '_blank' }, 'Groq'), ' in GROQ_API_KEY. Then run: python first_agent.py'),
        code,
      ];
    },
  },
  langchain: {
    label: 'LangChain or LangGraph',
    steps: () => [
      codeBlock('pip install "dexora[langchain]"'),
      h('p', {}, 'Add the handler where you start your agent, and run the agent as usual:'),
      codeBlock(`${start()}\n\nfrom dexora.sdk.adapters.langchain import DexoraCallbackHandler\n\nagent.invoke(inputs, config={"callbacks": [DexoraCallbackHandler()]})`),
    ],
  },
  python: {
    label: 'My own Python code',
    steps: () => [
      codeBlock('pip install dexora'),
      h('p', {}, 'Mark the function that calls the model, and the function that runs the agent. Then run your program as usual:'),
      codeBlock(`${start(', trace')}\n\n@trace(span_type="llm_call")\ndef choose(model, messages, tools):  # Why? needs these three names\n    return client.chat.completions.create(model=model, messages=messages, tools=tools)\n\n@trace()\ndef agent(request): ...  # your agent, which calls choose()`),
    ],
  },
  otel: {
    label: 'OpenTelemetry',
    steps: () => [
      codeBlock('pip install "dexora[otel]"'),
      codeBlock(`${start()}\n\nfrom dexora.sdk.adapters.otel_bridge import DexoraSpanProcessor\n\nprovider.add_span_processor(DexoraSpanProcessor())  # your TracerProvider`),
      h('p', { class: 'why-meta' }, 'This shows steps, times, errors and tokens. Most OpenTelemetry spans have no prompt, so Why? needs one of the other ways.'),
    ],
  },
};

let currentKey = '';
let chosen = 'sample';

/** How to record an agent. Dexora does not run it: it stays a program on the user's side. */
export function recordSteps() {
  const box = h('div', { class: 'stack' });
  const draw = () => {
    box.replaceChildren(...WAYS[chosen].steps());
    if (currentKey) fillIn(box);
  };
  const buttons = Object.entries(WAYS).map(([name, way]) => h('button', {
    class: 'btn btn-secondary choice', type: 'button', 'aria-pressed': String(name === chosen),
    onClick: () => {
      chosen = name;
      buttons.forEach((b, i) => b.setAttribute('aria-pressed', String(Object.keys(WAYS)[i] === name)));
      draw();
    },
  }, way.label));
  draw();
  return h('div', { class: 'stack' },
    h('div', { class: 'choices', role: 'group', 'aria-label': 'What is your agent built with?' }, buttons), box);
}

function fillIn(box) {
  for (const code of box.querySelectorAll('code')) {
    if (code.textContent.includes(KEY)) code.textContent = code.textContent.replaceAll(KEY, currentKey);
  }
}

/** Put a key made just now into the code on this page. */
export function useKey(key) {
  currentKey = key;
  fillIn(byId('connect-content'));
}

export function resetRecord() {
  currentKey = '';
  chosen = 'sample';
}

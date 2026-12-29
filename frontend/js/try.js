import * as api from './api.js';
import { checkBadge, claimList, enableJudgeSteps, scoreText } from './checks.js';
import { byId, errorState, h, loadingState, str } from './dom.js';
import { stillHere } from './router.js';

const EXAMPLE = {
  question: 'How long do refunds take?',
  documents: 'Refunds are paid within 14 days of the request. The customer pays for return shipping.',
  answer: 'Refunds are paid within 14 days. Return shipping is free.',
};
const FIELDS = Object.keys(EXAMPLE);
const field = (name) => byId(`try-${name}`);
let run = 0;

/** Documents are separated by a line with three dashes. */
export function splitDocuments(text) {
  return text.split(/^[ \t]*---[ \t]*$/m).map((part) => part.trim()).filter(Boolean);
}

export function resetTry() {
  run++;
  FIELDS.forEach((name) => { field(name).value = ''; });
  byId('try-result').replaceChildren();
  byId('try-submit').disabled = false;
}

function result(check) {
  return h('div', {},
    h('div', { class: 'check-summary glass-panel' },
      h('div', { class: 'check-row-head' },
        checkBadge(check),
        scoreText(check) && h('span', { class: 'check-score' }, scoreText(check))),
      h('p', { class: 'attr-hint check-judge' },
        `Judged by ${str(check.judge_model)}. The judge is a language model and can be wrong. This check was not stored.`)),
    claimList(check));
}

async function submit(event) {
  event.preventDefault();
  const box = byId('try-result');
  const documents = splitDocuments(field('documents').value).map((content) => ({ content }));
  const answer = field('answer').value.trim();
  if (!documents.length || !answer) {
    box.replaceChildren(errorState('Enter at least one document and an answer.'));
    return;
  }
  const mine = ++run;
  const here = stillHere();
  const current = () => mine === run && here();
  byId('try-submit').disabled = true;
  box.replaceChildren(loadingState('Checking each claim against the documents...'));
  try {
    const data = await api.checkNow({ question: field('question').value.trim(), documents, answer });
    if (current()) box.replaceChildren(result({ ...data, status: 'completed', documents }));
  } catch (err) {
    if (!current()) return;
    box.replaceChildren(err.code === 'JUDGE_DISABLED'
      ? h('div', { class: 'notice notice-warning', role: 'alert' },
        h('p', {}, 'Checking is off on this server.'), enableJudgeSteps())
      : errorState(`Could not check this answer: ${err.message}`));
  } finally {
    if (mine === run) byId('try-submit').disabled = false;
  }
}

byId('try-form').addEventListener('submit', submit);
byId('try-example').addEventListener('click', () => {
  FIELDS.forEach((name) => { field(name).value = EXAMPLE[name]; });
});

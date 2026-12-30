import * as api from './api.js';
import { byId, codeBlock, errorState, h, isUuid, loadingState, num, pick, str, timeEl } from './dom.js';
import { pagedList } from './pagedlist.js';
import { findQuote } from './quote.js';
import { getCurrentView, stillHere } from './router.js';

const VERDICTS = {
  supported: { label: 'Supported', cls: 'badge-success', help: 'Every claim has a quote that was found in the retrieved documents.' },
  unsupported: { label: 'Unsupported', cls: 'badge-error', help: 'At least one claim is contradicted by the retrieved documents or is not in them.' },
  unverified: { label: 'Unverified', cls: 'badge-warning', help: 'At least one claim could not be confirmed: its quote is not in the documents or shows a different number, the judge skipped it, or the documents were cut.' },
  no_claims: { label: 'No claims', cls: 'badge-muted', help: 'The answer makes no factual claims, for example because it declined to answer. There was nothing to check.' },
};
const STATUSES = {
  pending: { label: 'Waiting', cls: 'badge-info' },
  running: { label: 'Checking', cls: 'badge-info' },
  error: { label: 'Check failed', cls: 'badge-warning' },
  skipped: { label: 'Skipped', cls: 'badge-muted' },
};
const CLAIM_HELP = {
  unverified: 'Not confirmed. Read the documents before you rely on this claim.',
  unsupported: 'The documents contradict this claim or do not contain it.',
};
// Counter tile -> list filter.
const FILTERS = [
  { key: 'all', label: 'All', query: {} },
  { key: 'unsupported', label: 'Unsupported', query: { verdict: 'unsupported' } },
  { key: 'unverified', label: 'Unverified', query: { verdict: 'unverified' } },
  { key: 'supported', label: 'Supported', query: { verdict: 'supported' } },
  { key: 'no_claims', label: 'No claims', query: { verdict: 'no_claims' } },
  { key: 'pending', label: 'In progress', query: { status: 'pending' } },
  { key: 'error', label: 'Failed', query: { status: 'error' } },
  { key: 'skipped', label: 'Skipped', query: { status: 'skipped' } },
];
const LIST_POLL_MS = 10000;
// The Docker commands only make sense where the server runs on this machine.
const IS_LOCAL = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);

const isActive = (check) => check.status === 'pending' || check.status === 'running';

/** Verdict when the check completed, otherwise its status. Never a verdict for an unfinished check. */
export function checkBadge(check) {
  const info = check.status === 'completed'
    ? pick(VERDICTS, check.verdict, null)
    : pick(STATUSES, check.status, null);
  if (!info) return h('span', { class: 'badge badge-muted' }, check.verdict || check.status || 'unknown');
  return h('span', { class: `badge ${info.cls}`, title: info.help }, info.label);
}

const claimsOf = (check) =>
  (check.status === 'completed' && Array.isArray(check.claims) ? check.claims : []).filter((c) => c && typeof c === 'object');

/** "1 of 3 claims supported", or null when the check has no result to show. */
export function scoreText(check) {
  const claims = claimsOf(check);
  if (!claims.length) return null;
  const ok = claims.filter((c) => c.verdict === 'supported').length;
  return `${ok} of ${claims.length} ${claims.length === 1 ? 'claim' : 'claims'} supported`;
}

// ── List ──
let filter = FILTERS[0];
let agentName = '';
let counts = {};

const list = pagedList({
  container: byId('check-list'),
  moreBtn: byId('btn-more-checks'),
  renderItem: checkRow,
  fetchPage: async (page) => {
    const data = await api.listChecks({ ...page, ...filter.query, agentName });
    let items = Array.isArray(data.checks) ? data.checks : [];
    if (filter.query.status === 'pending' && !page.cursor) {
      // The "In progress" count includes running checks, but the status filter matches one value.
      const running = await api.listChecks({ status: 'running', agentName, limit: 100 });
      items = [...(running.checks || []), ...items];
    }
    return { ...data, items };
  },
  onState: (state, detail) => {
    const box = byId('check-state');
    if (state === 'loading') {
      box.replaceChildren(loadingState('Loading checks...'));
    } else if (state === 'error') {
      box.replaceChildren(errorState(`Could not load checks: ${detail.message}`, () => loadChecks()));
    } else {
      counts = detail.counts && typeof detail.counts === 'object' ? detail.counts : {};
      renderFilters();
      byId('judge-banner').replaceChildren(...(detail.judge_enabled === false ? [judgeOffNotice()] : []));
      box.replaceChildren(...(detail.count ? [] : [emptyState()]));
      // The live socket needs Redis, which is optional, so also look again while work is in progress.
      if (num(counts.pending) > 0 && getCurrentView() === 'view-checks') list.refreshSoon(LIST_POLL_MS);
    }
  },
});

export function loadChecks(opts) {
  return list.load(opts);
}

export function refreshChecks() {
  list.refreshSoon();
}

export function setCheckAgent(name) {
  agentName = name;
  list.load();
}

export function resetChecks() {
  list.reset();
  filter = FILTERS[0];
  agentName = '';
  for (const id of ['check-state', 'check-filters', 'judge-banner', 'check-detail']) byId(id).replaceChildren();
}

function renderFilters() {
  const box = byId('check-filters');
  const focusedKey = box.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  const total = Object.values(counts).reduce((sum, n) => sum + num(n), 0);
  box.replaceChildren(...FILTERS.map((f) => h('button', {
    type: 'button',
    class: `count-tile count-${f.key}`,
    'data-key': f.key,
    'aria-pressed': String(f === filter),
    onClick: () => { filter = f; renderFilters(); list.load(); },
  },
  h('span', { class: 'count-value' }, (f.key === 'all' ? total : num(counts[f.key])).toLocaleString()),
  h('span', { class: 'count-label' }, f.label))));
  if (focusedKey) box.querySelector(`[data-key="${focusedKey}"]`)?.focus();
}

function checkRow(check) {
  const flagged = claimsOf(check).filter((c) => c.verdict === 'unsupported');
  const isFlagged = check.status === 'completed' && check.verdict === 'unsupported';
  const score = scoreText(check);
  return h('li', {}, h('a', {
    class: `check-row${isFlagged ? ' check-row-flagged' : ''}`,
    href: isUuid(check.trace_id) ? `#/checks/${check.trace_id}` : '#/checks',
  },
  h('span', { class: 'check-row-head' },
    checkBadge(check),
    score && h('span', { class: 'check-score' }, score),
    h('span', { class: 'check-agent' }, check.agent_name || '—'),
    timeEl(check.created_at)),
  h('span', { class: 'check-question' }, check.question || 'No question recorded'),
  isFlagged && flagged.length
    ? h('span', { class: 'check-flag' },
      h('strong', {}, 'Not supported: '), flagged[0].text,
      flagged.length > 1 && ` (+${flagged.length - 1} more)`)
    : h('span', { class: 'check-answer' },
      (check.status === 'error' || check.status === 'skipped') && check.error ? check.error : check.answer || 'No answer recorded')));
}

export function enableJudgeSteps() {
  return [
    IS_LOCAL
      ? h('p', {}, 'To turn it on, set these in ', h('code', {}, '.env'), ' and run ', h('code', {}, 'docker compose up -d'), ':')
      : h('p', {}, 'To turn it on, set these in your host\'s environment settings and restart the service:'),
    codeBlock('JUDGE_ENABLED=true\nJUDGE_API_URL=https://api.groq.com/openai/v1/chat/completions\nJUDGE_MODEL=openai/gpt-oss-120b\nJUDGE_API_KEY=your-key'),
    h('p', {},
      h('strong', {}, 'This sends the question, the retrieved documents and the answer to JUDGE_API_URL. '),
      'To keep that text on your own machine, point it at a local OpenAI-compatible server such as Ollama, which needs no key.'),
  ];
}

function judgeOffNotice() {
  return h('div', { class: 'notice notice-warning', role: 'status' },
    h('h2', {}, 'Checking is off'),
    h('p', {}, 'The judge is turned off or not fully configured. Traces are stored, but answers are not being checked against their documents.'),
    h('details', {}, h('summary', {}, 'How to turn it on'), enableJudgeSteps()));
}

/** How to connect an app. Shown wherever there is nothing yet. */
export function connectSteps() {
  return h('ol', {},
    h('li', {}, h('p', {}, 'Create a key for your app on the ', h('a', { href: '#/connect' }, 'Connect'), ' page. You can also import runs from Langfuse there.')),
    h('li', {}, h('p', {}, 'Install the SDK in your app:'), codeBlock('pip install "dexora[langchain]"')),
    h('li', {}, h('p', {}, 'Add the handler to your LangChain or LangGraph agent:'), codeBlock(agentSnippet())));
}

function agentSnippet() {
  return `from dexora import init
from dexora.sdk.adapters.langchain import DexoraCallbackHandler

init(endpoint="${api.API_ORIGIN}", api_key="dxr_YOUR_INGEST_KEY", agent_name="myagent")

agent.invoke(inputs, config={"callbacks": [DexoraCallbackHandler()]})`;
}

function emptyState() {
  if (filter !== FILTERS[0] || agentName) {
    return h('div', { class: 'empty-state' },
      h('p', {}, 'No checks match these filters.'),
      h('button', {
        class: 'btn btn-secondary', type: 'button',
        onClick: () => { filter = FILTERS[0]; byId('filter-check-agent').value = ''; setCheckAgent(''); },
      }, 'Clear filters'));
  }
  return h('div', { class: 'onboarding' },
    h('p', {}, 'No app yet? ', h('a', { href: '#/try' }, 'Paste an answer and its documents'), ' to see what a check does.'),
    h('h2', {}, 'Send an answer to check'),
    h('p', {}, 'Runs that retrieved documents are checked by themselves. Without a framework, send one like this:'),
    codeBlock(firstTraceSnippet()),
    h('p', { class: 'empty-hint' }, 'Already sent one? Look under ', h('a', { href: '#/' }, 'Runs'), '.'));
}

function firstTraceSnippet() {
  return `from dexora import init, log_rag

init(
    endpoint="${api.API_ORIGIN}",
    api_key="dxr_YOUR_INGEST_KEY",
    agent_name="myapp",
)

log_rag(
    question="How long do refunds take?",
    documents=["Refunds are paid within 14 days of the request."],
    answer="Refunds are paid within 14 days and include shipping costs.",
)`;
}

// ── Detail ──
export function loadCheckDetail(traceId) {
  const box = byId('check-detail');
  if (!isUuid(traceId)) {
    box.replaceChildren(errorState('This is not a valid run id.'));
    return;
  }
  watchCheck(traceId, box, renderFull);
}

/** Compact check status inside the trace page. */
export function mountCheckSummary(traceId, box) {
  watchCheck(traceId, box, renderSummary);
}

/** Loads a check into `box`, and keeps loading while it is waiting or running. */
function watchCheck(traceId, box, render) {
  const active = stillHere();
  let polls = 0;

  const schedule = () => setTimeout(load, polls++ < 15 ? 2000 : 6000);

  function display(check) {
    if (!active()) return;
    box.replaceChildren(render(check, rerun));
    if (isActive(check)) schedule();
  }

  async function load() {
    if (!active()) return;
    try {
      display(await api.getCheck(traceId));
    } catch (err) {
      if (!active()) return;
      if (err.code === 'CHECK_NOT_FOUND') box.replaceChildren(notCheckedYet(rerun));
      else if (err.status === 404) box.replaceChildren(errorState('This run does not exist. It may have been deleted.'));
      else box.replaceChildren(errorState(`Could not load the check: ${err.message}`, load));
    }
  }

  async function rerun(event) {
    const btn = event.currentTarget;
    btn.disabled = true;
    try {
      const check = await api.runCheck(traceId);
      if (!active()) return;
      polls = 0;
      display(check);
    } catch (err) {
      if (!active()) return;
      btn.disabled = false;
      box.querySelector('.rerun-error')?.remove();
      btn.after(h('div', { class: 'notice notice-warning rerun-error', role: 'alert' },
        err.code === 'JUDGE_DISABLED'
          ? [h('p', {}, 'Checking is off on this server.'), enableJudgeSteps()]
          : h('p', {}, `Could not start the check: ${err.message}`)));
    }
  }

  box.replaceChildren(loadingState('Loading check...'));
  load();
}

const rerunButton = (rerun, label = 'Re-check') =>
  h('button', { class: 'btn btn-secondary', type: 'button', onClick: rerun }, label);

function notCheckedYet(rerun) {
  return h('div', { class: 'notice' },
    h('p', {}, 'This run has not been checked.'),
    rerunButton(rerun, 'Run check'));
}

function progress(check) {
  return h('div', { class: 'notice', role: 'status' },
    h('div', { class: 'cf-status' }, h('div', { class: 'spinner-sm' }),
      check.status === 'running' ? 'Checking the answer against its documents...' : 'Waiting to be checked...'),
    num(check.attempts) > 1 && h('p', { class: 'attr-hint' }, `Attempt ${check.attempts}`),
    check.error && h('p', { class: 'attr-hint' }, `Last problem: ${str(check.error)}`));
}

/** What to say about a check that has no result. Null when it completed. */
function statusNotice(check, rerun) {
  if (isActive(check)) return progress(check);
  if (check.status === 'error') {
    return h('div', { class: 'notice notice-error', role: 'alert' },
      h('p', {}, h('strong', {}, 'The check failed, so there is no result. ')),
      h('p', { class: 'wrap' }, check.error || 'No reason was recorded.'),
      rerunButton(rerun));
  }
  if (check.status === 'skipped') {
    return h('div', { class: 'notice' },
      h('p', {}, h('strong', {}, 'This run was not checked. ')),
      h('p', { class: 'wrap' }, check.error || 'No reason was recorded.'),
      rerunButton(rerun));
  }
  return null;
}

function renderSummary(check, rerun) {
  const notice = statusNotice(check, rerun);
  return h('div', {},
    h('div', { class: 'check-row-head' },
      checkBadge(check),
      scoreText(check) && h('span', { class: 'check-score' }, scoreText(check)),
      h('a', { class: 'btn btn-secondary', href: `#/checks/${encodeURIComponent(str(check.trace_id))}` }, 'View claims')),
    notice);
}

function renderFull(check, rerun) {
  const documents = Array.isArray(check.documents) ? check.documents : [];
  const completed = check.status === 'completed';
  const verdict = completed ? pick(VERDICTS, check.verdict, null) : null;

  return h('div', {},
    h('div', { class: 'check-summary glass-panel' },
      h('div', { class: 'check-row-head' },
        checkBadge(check),
        scoreText(check) && h('span', { class: 'check-score' }, scoreText(check)),
        h('span', { class: 'check-agent' }, check.agent_name),
        timeEl(check.created_at)),
      verdict && h('p', {}, verdict.help),
      h('div', { class: 'check-actions' },
        h('a', { class: 'btn btn-secondary', href: `#/traces/${encodeURIComponent(str(check.trace_id))}` }, completed && check.verdict === 'unsupported' ? 'Open the run to ask why' : 'View run'),
        completed && rerunButton(rerun)),
      completed && check.judge_model && h('p', { class: 'attr-hint check-judge' },
        `Judged by ${str(check.judge_model)}. The judge is a language model and can be wrong.`)),
    statusNotice(check, rerun),
    h('div', { class: 'qa-grid' },
      textPanel('Question', check.question, 'No question recorded.'),
      textPanel('Answer', check.answer, 'No answer recorded.')),
    claimList(check),
    documents.length > 0 && h('section', { class: 'documents' },
      h('h2', {}, `Retrieved documents (${documents.length})`),
      documents.map((doc, i) => h('details', { class: 'glass-panel document' },
        h('summary', {}, documentName(doc, i)),
        h('div', { class: 'document-text' }, contentOf(doc) || 'This document is empty.')))));
}

/** The claims of a finished check, each next to its evidence. Null when there are none. */
export function claimList(check) {
  const claims = claimsOf(check);
  const documents = Array.isArray(check.documents) ? check.documents : [];
  return claims.length > 0 && h('section', { class: 'claims' },
    h('h2', {}, 'Claims'),
    h('ol', { class: 'claim-list' }, claims.map((claim) => h('li', {}, claimCard(claim, documents)))));
}

function textPanel(title, text, fallback) {
  return h('section', { class: 'attr-panel' }, h('h2', {}, title), h('p', { class: 'wrap' }, text || fallback));
}

const contentOf = (doc) => str(doc?.content);

function documentName(doc, index) {
  const name = doc?.id || doc?.metadata?.source || doc?.metadata?.title;
  return name ? `Document ${index + 1}: ${str(name)}` : `Document ${index + 1}`;
}

function claimCard(claim, documents) {
  const known = pick(VERDICTS, claim.verdict, null);
  const tone = known && claim.verdict !== 'no_claims' ? claim.verdict : 'other';
  return h('article', { class: `claim claim-${tone}` },
    h('div', { class: 'claim-main' },
      h('span', { class: `badge ${known ? known.cls : 'badge-muted'}` }, known ? known.label : claim.verdict || 'unknown'),
      h('p', { class: 'claim-text wrap' }, claim.text),
      h('p', { class: 'claim-help' }, pick(CLAIM_HELP, claim.verdict, null)),
      claim.reason && h('p', { class: 'claim-reason wrap' }, !claim.reason.startsWith?.('[Dexora:') && h('strong', {}, 'Judge: '), claim.reason)),
    h('div', { class: 'claim-evidence' }, evidence(claim, documents)));
}

function evidence(claim, documents) {
  const doc = Number.isInteger(claim.doc_index) ? documents[claim.doc_index] : undefined;
  const quote = typeof claim.quote === 'string' && claim.quote.trim() ? claim.quote : null;
  const quoteBlock = (label) => quote && [h('p', { class: 'evidence-label' }, label), h('blockquote', { class: 'wrap' }, quote)];

  if (!doc) {
    return [
      h('p', { class: 'evidence-none' }, 'No document was cited for this claim.'),
      quoteBlock('Quote given by the judge'),
    ];
  }

  const content = contentOf(doc);
  const range = quote && findQuote(content, quote);
  const box = h('div', { class: 'document-text', tabindex: '0', role: 'group', 'aria-label': documentName(doc, claim.doc_index) });
  if (range) {
    const mark = h('mark', {}, content.slice(range[0], range[1]));
    box.append(content.slice(0, range[0]), mark, content.slice(range[1]));
    // Scroll the quote into view inside its box, without moving the page.
    requestAnimationFrame(() => {
      box.scrollTop = mark.offsetTop - box.clientHeight / 2 + mark.offsetHeight / 2;
    });
  } else {
    box.append(content || 'This document is empty.');
  }
  return [
    h('p', { class: 'evidence-label' }, documentName(doc, claim.doc_index)),
    box,
    !range && quoteBlock(claim.verdict === 'supported' ? 'Quote given by the judge' : 'Quote given by the judge, not found in this document'),
  ];
}


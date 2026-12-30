import * as api from './api.js';
import { toast } from './components.js';
import { h } from './dom.js';

/** Provider and key. `done` runs after the key was saved. */
export function modelKeyForm(done, extra = null) {
  const own = api.getWorkspace()?.model_key;
  const provider = h('select', { id: 'model-provider', class: 'input-field' },
    api.getProviders().map((p) => h('option', { value: p.id, selected: p.id === own?.provider }, p.name)));
  const key = h('input', { type: 'password', id: 'model-key', class: 'input-field', required: true, minlength: '8', maxlength: '512', autocomplete: 'off', spellcheck: 'false' });
  const error = h('p', { class: 'cf-error hidden', role: 'alert' });
  const button = h('button', { class: 'btn btn-primary', type: 'submit' }, own ? 'Replace key' : 'Save key');
  return h('form', {
    class: 'try-form',
    onSubmit: async (e) => {
      e.preventDefault();
      button.disabled = true;
      try {
        await api.saveModelKey({ provider: provider.value, key: key.value.trim() });
        toast('Model key saved', 'success');
        await done();
      } catch (err) {
        error.textContent = err.message;
        error.classList.remove('hidden');
        button.disabled = false;
      }
    },
  },
  h('label', { for: 'model-provider' }, 'Provider'), provider,
  h('label', { for: 'model-key' }, 'API key'), key,
  h('div', { class: 'try-actions' }, button, extra), error);
}

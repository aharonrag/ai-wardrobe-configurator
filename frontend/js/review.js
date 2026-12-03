// Review page: sends the saved draft with the customer's contact details as a quotation request.
import { submitDraft } from './state/draft.js';

export const REFERENCE_KEY = 'wardrobe_last_reference';

const form = document.getElementById('quotationForm');
const submitButton = form?.querySelector('button[type="submit"]');
const problem = document.createElement('p');
problem.className = 'text-xs text-error';
problem.setAttribute('role', 'alert');
submitButton?.before(problem);

// One key per submit intent: a retry after a network failure reuses it, so it cannot create a
// second request. A fresh key is made only after the server refused the details.
let idempotencyKey = crypto.randomUUID();

form?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const value = (name) => form.elements[name].value;
  problem.textContent = '';
  submitButton.disabled = true;
  try {
    const reference = await submitDraft({
      customer_name: value('fullName'),
      phone: value('phone'),
      email: value('email'),
      customer_notes: value('requirements'),
    }, idempotencyKey);
    try {
      sessionStorage.setItem(REFERENCE_KEY, reference);
    } catch (e) {
      // The confirmation page then shows no reference; the request itself is saved.
    }
    window.location.href = 'confirmation.html';
  } catch (error) {
    if (error.status === 422) idempotencyKey = crypto.randomUUID();
    problem.textContent = `Your request was not sent: ${error.message}`;
    submitButton.disabled = false;
  }
});

// Confirmation page: shows the reference of the request just submitted, if this tab has one.
const REFERENCE_KEY = 'wardrobe_last_reference';

let reference = null;
try {
  reference = sessionStorage.getItem(REFERENCE_KEY);
} catch (e) {
  // No storage: the page shows its general confirmation only.
}

const heading = document.querySelector('h1');
if (reference && heading) {
  const line = document.createElement('p');
  line.className = 'font-body text-sm text-on-surface-variant mb-6';
  line.append('Your request reference: ');
  const code = document.createElement('strong');
  code.className = 'font-mono text-on-surface';
  code.id = 'requestReference';
  code.textContent = reference; // textContent: the value is never parsed as HTML
  line.append(code);
  heading.after(line);
}

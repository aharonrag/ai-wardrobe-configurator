// The customer's draft design. The backend saves it in the database; this browser keeps only the
// draft's id, its session token (the only key to it, decision Q1: no account, no cross-device
// resume) and a copy of the latest revision so pages can render without waiting. Requests are
// serialised so edits cannot overtake each other.
import {
  applyDraftOperations as applyOnServer, createDesign, getDraft, restoreDraftState, submitQuotationRequest,
} from '../api/client.js';

const KEY = 'wardrobe_draft_session';
const DEFAULT_REQUEST = { type: 'hinged', dimensions: { width: 2400, height: 2400, depth: 600 }, template: 'mixed' };

let queue = Promise.resolve();
let refreshed = null; // one server check per page load

function readSession() {
  try {
    const session = JSON.parse(localStorage.getItem(KEY));
    return session?.id && session?.token ? session : null;
  } catch (e) {
    return null;
  }
}

function writeSession(session) {
  try {
    localStorage.setItem(KEY, JSON.stringify(session));
  } catch (e) {
    // Storage unavailable: the page keeps working with the returned design until it is closed.
  }
  return session.design;
}

const keep = (design) => {
  const session = readSession();
  return session ? writeSession({ ...session, design }) : design;
};

// Runs `task` after every earlier draft request has finished.
function enqueue(task) {
  const result = queue.then(task);
  queue = result.catch(() => {});
  return result;
}

export function loadDraft() {
  return readSession()?.design ?? null;
}

export function clearDraft() {
  refreshed = null;
  try {
    localStorage.removeItem(KEY);
  } catch (e) {
    // Nothing stored, nothing to clear.
  }
}

export async function createDraft({ type, dimensions, template }) {
  const { design, session_token: token } = await createDesign(type, dimensions, {}, template);
  refreshed = Promise.resolve(design);
  return writeSession({ id: design.design_id, token, design });
}

// After a failed save, bring the local copy back in line with the server, then report the error.
async function recover(error) {
  const session = readSession();
  if (error.status === 404) {
    clearDraft();
    throw new Error('This design has expired or was already submitted. Start a new design.');
  }
  if (error.status === 409 && session) {
    try {
      keep(await getDraft(session.id, session.token));
    } catch (e) {
      // Keep the original error below.
    }
  }
  throw error;
}

// The saved draft (checked with the server once per page load), or a new default one.
export function ensureDraft() {
  if (!refreshed) {
    refreshed = enqueue(async () => {
      const session = readSession();
      if (!session) return createDraft(DEFAULT_REQUEST);
      try {
        return keep(await getDraft(session.id, session.token));
      } catch (error) {
        if (error.status !== 404) return session.design ?? Promise.reject(error);
        clearDraft();
        return createDraft(DEFAULT_REQUEST);
      }
    });
    refreshed.catch(() => { refreshed = null; });
  }
  return refreshed;
}

// Applies a batch to the current draft. Batches run one after another, each on the result of the previous.
export async function applyDraftOperations(operations) {
  await ensureDraft();
  return enqueue(async () => {
    const { id, token, design } = readSession() ?? {};
    if (!id) throw new Error('Start a new design first.');
    try {
      return keep(await applyOnServer(id, token, design.revision, operations));
    } catch (error) {
      return recover(error);
    }
  });
}

// Puts back an earlier revision of this draft (undo of an applied proposal) as a new revision.
export async function restoreDraft(earlier) {
  await ensureDraft();
  return enqueue(async () => {
    const { id, token, design } = readSession() ?? {};
    if (!id) throw new Error('Start a new design first.');
    try {
      return keep(await restoreDraftState(id, token, design.revision, earlier));
    } catch (error) {
      return recover(error);
    }
  });
}

// Sends the current draft with the customer's details. `idempotencyKey` stays the same across
// retries of one submit, so a lost response never creates a second request.
export async function submitDraft(contact, idempotencyKey) {
  await ensureDraft();
  return enqueue(async () => {
    const { id, token, design } = readSession() ?? {};
    if (!id) throw new Error('There is no design to submit. Start a new design.');
    try {
      const { reference } = await submitQuotationRequest(token, {
        design_id: id, revision: design.revision, idempotency_key: idempotencyKey, ...contact,
      });
      clearDraft();
      return reference;
    } catch (error) {
      return recover(error);
    }
  });
}

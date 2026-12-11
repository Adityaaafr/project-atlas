/**
 * PROJECT ATLAS — Engineering Black Box store (Level 2)
 *
 * The data lives in `handover.json` next to this file (committed to git, so it survives restarts).
 * This module reads it, searches it, adds entries to it and turns it into a Markdown handover.
 *
 * Works in two places:
 *   - Node (validator, handover-cli.js): reads/writes the file with node:fs.
 *   - Browser dashboard: reads the file over HTTP (read-only; add entries with the CLI).
 */

export const BLACK_BOX_STATUS = {
  implemented: true,
  message: 'Black Box handover stored in candidate/black-box/handover.json.',
};

const HANDOVER_URL = new URL('./handover.json', import.meta.url);
const IS_NODE = typeof window === 'undefined';

const SECTIONS = [
  ['verifiedFacts', 'Verified facts and limits'],
  ['outdatedOrFalseClaims', 'Outdated / false claims: do NOT repeat'],
  ['workcellChanges', 'What changed in the workcell'],
  ['keyFiles', 'Code files that matter'],
  ['nextActions', 'Next actions for the next engineer'],
];

/** Read the whole handover document from disk (Node) or over HTTP (browser). */
async function loadHandover() {
  if (IS_NODE) {
    const fs = await import('node:fs');
    return JSON.parse(fs.readFileSync(HANDOVER_URL, 'utf8'));
  }
  const res = await fetch(HANDOVER_URL);
  return res.json();
}

/** Write the whole handover document back to disk (Node only). */
async function writeHandover(doc) {
  const fs = await import('node:fs');
  fs.writeFileSync(HANDOVER_URL, `${JSON.stringify(doc, null, 2)}\n`, 'utf8');
}

/**
 * Save a new engineering record (persists to handover.json).
 * @param {{ category: string, status: string, topic: string, statement?: string, claim?: string,
 *           truth?: string, citations: string[], howVerified?: string }} entry
 */
export async function saveEntry(entry) {
  if (!IS_NODE) return { ok: false, message: 'Read-only in the browser. Use: node candidate/black-box/handover-cli.js add ...' };
  const validCategories = SECTIONS.map(([key]) => key);
  if (!validCategories.includes(entry?.category)) {
    return { ok: false, message: `category must be one of: ${validCategories.join(', ')}` };
  }
  if (!Array.isArray(entry.citations) || entry.citations.length === 0) {
    return { ok: false, message: 'Every entry needs at least one citation (shift record or source file).' };
  }
  const doc = await loadHandover();
  const id = entry.id || `E-${String(doc.entries.length + 1).padStart(2, '0')}`;
  const saved = { id, ...entry };
  doc.entries.push(saved);
  doc.meta.lastUpdated = new Date().toISOString().slice(0, 10);
  await writeHandover(doc);
  return { ok: true, entry: saved };
}

/** List all stored entries. */
export async function listEntries() {
  const doc = await loadHandover();
  return { ok: true, entries: doc.entries };
}

/**
 * Find entries by category, status, or free text (matches topic, statement, claim, truth, citations).
 * @param {{ category?: string, status?: string, text?: string }} query
 */
export async function queryEntries(query = {}) {
  const doc = await loadHandover();
  const text = (query.text || '').toLowerCase();
  const entries = doc.entries.filter((e) =>
    (!query.category || e.category === query.category) &&
    (!query.status || e.status === query.status) &&
    (!text || JSON.stringify(e).toLowerCase().includes(text))
  );
  return { ok: true, entries };
}

/** Build a Markdown shift-handover a fresh teammate or AI chat can read in one go. */
export async function exportHandover() {
  const doc = await loadHandover();
  const lines = [
    `# ${doc.meta.title}`,
    '',
    `_Last updated ${doc.meta.lastUpdated} by ${doc.meta.updatedBy}. Generated from handover.json; do not edit by hand._`,
    '',
    `**How to use:** ${doc.meta.howToUse}`,
    '',
    '## Current state',
    doc.currentState.summary,
    '',
  ];
  for (const [key, heading] of SECTIONS) {
    lines.push(`## ${heading}`, '');
    for (const e of doc.entries.filter((x) => x.category === key)) {
      if (e.claim) {
        lines.push(`- **${e.id} [${e.status}] ${e.topic}:** Claim: ${e.claim}`);
        lines.push(`  - **Truth:** ${e.truth}`);
      } else {
        lines.push(`- **${e.id} [${e.status}] ${e.topic}:** ${e.statement}`);
      }
      lines.push(`  - Sources: ${e.citations.join('; ')}`);
      if (e.howVerified) lines.push(`  - How verified: ${e.howVerified}`);
    }
    lines.push('');
  }
  lines.push('## Shift records referenced');
  for (const [id, file] of Object.entries(doc.meta.sourceRecords)) lines.push(`- ${id}: ${file}`);
  lines.push('');
  return { ok: true, summary: lines.join('\n') };
}

#!/usr/bin/env node
/**
 * Command-line access to the Engineering Black Box (candidate/black-box/handover.json).
 *
 *   node candidate/black-box/handover-cli.js summary             print the full handover (Markdown)
 *   node candidate/black-box/handover-cli.js export              rewrite handover.md from handover.json
 *   node candidate/black-box/handover-cli.js query <text>        search all entries, e.g. "speed"
 *   node candidate/black-box/handover-cli.js list <category>     verifiedFacts | outdatedOrFalseClaims | workcellChanges | keyFiles | nextActions
 *   node candidate/black-box/handover-cli.js add '<json>'        add an entry, e.g.
 *     '{"category":"verifiedFacts","status":"VERIFIED","topic":"...","statement":"...","citations":["packages/..."]}'
 */

import fs from 'node:fs';
import { exportHandover, queryEntries, saveEntry } from './store.js';

const [command, arg] = process.argv.slice(2);

/** Print entries one per line: id, status, topic and the main sentence. */
function printEntries(entries) {
  for (const e of entries) console.log(`${e.id} [${e.status}] ${e.topic}: ${e.claim ? `CLAIM ${e.claim} | TRUTH ${e.truth}` : e.statement}`);
  console.log(`(${entries.length} entries)`);
}

if (command === 'summary') {
  console.log((await exportHandover()).summary);
} else if (command === 'export') {
  const target = new URL('./handover.md', import.meta.url);
  fs.writeFileSync(target, (await exportHandover()).summary, 'utf8');
  console.log('Wrote candidate/black-box/handover.md');
} else if (command === 'query' && arg) {
  printEntries((await queryEntries({ text: arg })).entries);
} else if (command === 'list' && arg) {
  printEntries((await queryEntries({ category: arg })).entries);
} else if (command === 'add' && arg) {
  const res = await saveEntry(JSON.parse(arg));
  console.log(res.ok ? `Saved ${res.entry.id}. Run "export" to refresh handover.md.` : res.message);
} else {
  console.log('Usage: summary | export | query <text> | list <category> | add <json>');
}

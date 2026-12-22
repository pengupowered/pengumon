// The dossier dialog's Markdown renderer.

import test from 'node:test';
import assert from 'node:assert/strict';
import { dashboard } from './page-stub.mjs';

const { renderMarkdown } = await dashboard('dialogs/dossier/markdown.js');

test('an outage list under an item is a list of its own, not one run-on paragraph', () => {
  const { body } = renderMarkdown('## 1. Summary\n- **Outages:** 2.\n  - Oct 9 <first>\n  - Oct 8 second\n- next');
  assert.equal(body, '<h4>Summary</h4><ul><li><strong>Outages:</strong> 2.<ul><li>Oct 9 &lt;first&gt;</li><li>Oct 8 second</li></ul></li><li>next</li></ul>');
});

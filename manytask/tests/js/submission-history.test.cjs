const {test} = require('node:test');
const assert = require('node:assert/strict');
const {historyLink} = require('../../manytask/static/js/submission-history.js');

test('only same-origin HTTP links can download private snapshots', () => {
    const page = 'https://course.example/test/';
    assert.equal(historyLink('/api/test/attempt/snapshot', page, true), 'https://course.example/api/test/attempt/snapshot');
    assert.equal(historyLink('https://outside.example/snapshot.zip', page, true), null);
    assert.equal(historyLink('javascript:alert(1)', page, false), null);
    assert.equal(historyLink('https://user:secret@gitlab.example/pipeline', page, false), null);
    assert.equal(historyLink('https://gitlab.example/pipeline', page, false), 'https://gitlab.example/pipeline');
});

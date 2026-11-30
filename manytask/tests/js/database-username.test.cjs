const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const template = readFileSync(path.join(__dirname, '../../manytask/templates/database.html'), 'utf8');
const source = template.slice(template.indexOf('function formatUsername('), template.indexOf('function formatTaskScore('));

function createElement(tagName) {
    return {
        tagName,
        attributes: {},
        children: [],
        setAttribute(name, value) { this.attributes[name] = value; },
        append(...children) { this.children.push(...children); },
        addEventListener(name, listener) { this[name] = listener; },
    };
}

function renderUsername({username, repoUrl, writeText}) {
    const status = {textContent: ''};
    const harness = vm.createContext({
        document: {
            createElement,
            getElementById(id) {
                assert.equal(id, 'username-copy-status');
                return status;
            },
        },
        navigator: {clipboard: {writeText}},
    });
    vm.runInContext(source, harness);
    const {children: [label, button]} = harness.formatUsername({
        getValue: () => username,
        getRow: () => ({getData: () => ({repo_url: repoUrl})}),
    });
    return {label, button, status};
}

test('copies the exact username and keeps the repository link independently clickable', async () => {
    const username = 'Alice_Name-01';
    const repoUrl = 'https://example.test/students/Alice_Name-01';
    const copied = [];
    const {label, button, status} = renderUsername({
        username,
        repoUrl,
        writeText: async value => copied.push(value),
    });
    assert.equal(label.tagName, 'a');
    assert.equal(label.textContent, username);
    assert.equal(label.href, repoUrl);
    assert.equal(label.target, '_blank');
    assert.equal(button.tagName, 'button');
    assert.equal(button.attributes['aria-label'], `Copy username ${username}`);

    let propagationStopped = false;
    await button.click({stopPropagation() { propagationStopped = true; }});

    assert.deepEqual(copied, [username]);
    assert.equal(propagationStopped, true);
    assert.equal(status.textContent, `Copied ${username}`);
});

test('offers copying without a repository link and reports clipboard rejection', async () => {
    const {label, button, status} = renderUsername({
        username: 'alice',
        async writeText() { throw new Error('Clipboard blocked'); },
    });
    assert.equal(label.tagName, 'span');
    assert.equal(label.textContent, 'alice');

    await button.click({stopPropagation() {}});

    assert.equal(status.textContent, 'Could not copy alice');
});

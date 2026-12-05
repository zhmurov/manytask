'use strict';

function historyLink(value, pageUrl, sameOrigin) {
    if (!value) return null;
    const url = new URL(value, pageUrl);
    const origin = new URL(pageUrl).origin;
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return null;
    if (sameOrigin && url.origin !== origin) return null;
    return url.href;
}

function submissionHistoryRow(attempt, document) {
    const row = document.createElement('tr');
    const text = (value) => {
        const cell = row.insertCell();
        cell.textContent = value ?? '—';
        return cell;
    };
    const link = (value, label, sameOrigin) => {
        const cell = text('—');
        const url = historyLink(value, document.URL, sameOrigin);
        if (!url) return;
        const anchor = document.createElement('a');
        anchor.href = url;
        anchor.textContent = label;
        if (!sameOrigin) {
            anchor.target = '_blank';
            anchor.rel = 'noopener noreferrer';
        }
        cell.replaceChildren(anchor);
    };

    const revision = text(attempt.revision_sha?.slice(0, 12));
    revision.title = attempt.revision_sha ?? '';
    text(attempt.submit_time ? new Date(attempt.submit_time).toLocaleString() : null);
    text(attempt.outcome ? `${attempt.verdict} · ${attempt.outcome.replaceAll('_', ' ')}` : attempt.verdict);
    text(attempt.failure_stage);
    text(attempt.reported_score);
    text(attempt.applied_score);
    link(attempt.run_url, 'View pipeline', false);
    link(attempt.download_url, 'Download ZIP', true);
    return row;
}

function initSubmissionHistory(document) {
    const modal = document.getElementById('submission-history');
    if (!modal) return;
    const heading = document.getElementById('submission-history-title');
    const status = document.getElementById('submission-history-status');
    const table = document.getElementById('submission-history-table');
    const body = table.tBodies[0];
    const more = document.getElementById('submission-history-more');
    const studentForm = document.getElementById('submission-history-student');
    const username = document.getElementById('submission-history-username');

    let historyUrl;
    let activeRequest;
    let nextCursor;

    async function loadHistory(beforeId) {
        activeRequest?.abort();
        activeRequest = new AbortController();
        const {signal} = activeRequest;
        if (!beforeId) {
            body.replaceChildren();
            table.hidden = true;
        }
        more.hidden = true;
        status.textContent = 'Loading attempts…';

        try {
            const url = new URL(historyUrl, document.URL);
            const target = username?.value.trim();
            if (target) url.searchParams.set('username', target);
            if (beforeId) url.searchParams.set('before_id', beforeId);
            const response = await fetch(url, {signal, headers: {Accept: 'application/json'}});
            if (!response.ok || response.redirected) throw new Error('History request failed');
            const history = await response.json();
            if (signal.aborted) return;
            for (const attempt of history.attempts) body.append(submissionHistoryRow(attempt, document));
            table.hidden = body.rows.length === 0;
            status.textContent = table.hidden ? 'No attempts recorded for this task.' : '';
            nextCursor = history.next_before_id;
            more.hidden = !nextCursor;
        } catch (_error) {
            if (signal.aborted) return;
            status.textContent = 'Could not load submission history.';
            more.hidden = !beforeId;
        }
    }

    modal.addEventListener('show.bs.modal', (event) => {
        const trigger = event.relatedTarget;
        if (!trigger?.dataset.historyUrl) return;
        historyUrl = trigger.dataset.historyUrl;
        heading.textContent = `Submission history · ${trigger.dataset.taskName}`;
        loadHistory();
    });
    modal.addEventListener('hide.bs.modal', () => activeRequest?.abort());
    more.addEventListener('click', () => loadHistory(nextCursor));
    studentForm?.addEventListener('submit', (event) => {
        event.preventDefault();
        loadHistory();
    });
}

if (typeof document !== 'undefined') initSubmissionHistory(document);
if (typeof module !== 'undefined') module.exports = {historyLink};

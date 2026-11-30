import { api } from './api.js';
import { node, button, message, setupHistory } from './ui.js';
import { renderQuotations } from './quotations.js';
import { renderReview, renderEvidence } from './review.js';

const $ = (id) => document.getElementById(id);
const history = setupHistory();
let record = null;
let selectedTab = 'confirmation';
let pollTimer;
let sourceVisible = false;

function issues(parent, values = []) {
    for (const value of values) parent.append(node('p', value, 'issue'));
}
async function post(action, body = {}) {
    const id = record.id;
    const updated = await api(`/rfqs/${id}/${action}`, {
        method: 'POST',
        body: { version: record.version, ...body },
    });
    if (record?.id !== id) return false;
    record = updated;
    render();
    await list();
    if (record.processing.status === 'running') schedulePoll();
    return true;
}
async function refreshRFQ() {
    const id = record?.id;
    if (!id) return;
    const updated = await api(`/rfqs/${id}`);
    if (record?.id !== id) return;
    record = updated;
    render();
    await list();
}
function schedulePoll() {
    clearTimeout(pollTimer);
    const id = record?.id;
    if (!id) return;
    pollTimer = setTimeout(async () => {
        try {
            const updated = await api(`/rfqs/${id}`);
            if (record?.id !== id) return;
            if (updated.version !== record.version) {
                record = updated;
                render();
                await list();
            }
            if (record.processing.status === 'running') schedulePoll();
        } catch (error) {
            message(error.message, true);
        }
    }, 1500);
}
async function list() {
    const records = await api('/rfqs');
    $('rfq-list').replaceChildren();
    for (const item of records) {
        const choice = button(
            '',
            async () => {
                clearTimeout(pollTimer);
                record = await api(`/rfqs/${item.id}`);
                selectedTab = record.vendor_selection
                    ? 'quotes'
                    : 'confirmation';
                $('create-panel').hidden = true;
                history.select();
                message();
                render();
                await list();
                if (record.processing.status === 'running') schedulePoll();
            },
            true,
        );
        choice.append(
            node('span', item.title),
            node('span', item.business_status, 'history-state'),
        );
        choice.setAttribute('aria-current', String(record?.id === item.id));
        $('rfq-list').append(choice);
    }
    if (!records.length)
        $('rfq-list').append(node('p', 'No saved RFQs.', 'muted'));
}
function showTab() {
    for (const tab of ['facts', 'confirmation', 'quotes'])
        $(tab + '-panel').hidden = tab !== selectedTab;
    for (const choice of document.querySelectorAll('[data-tab]'))
        choice.setAttribute(
            'aria-pressed',
            String(choice.dataset.tab === selectedTab),
        );
}
function openTab(tab) {
    selectedTab = tab;
    if (tab === 'quotes') sourceVisible = false;
    showTab();
    updateSourceView();
}
function renderProcessing(progress) {
    const running = progress.status === 'running';
    const stages = {
        queued: 'Starting analysis',
        reading: 'Reading documents',
        extracting: 'Extracting shipment requirements',
        summarizing: 'Summarizing requirements',
    };
    const bar = $('analysis-progress');
    bar.hidden = !running;
    bar.setAttribute(
        'aria-valuetext',
        stages[progress.stage] || 'Analyzing RFQ',
    );
    $('rfq').setAttribute('aria-busy', String(running));
    const text = progress.error || '';
    $('processing').textContent = text;
    $('processing').hidden = running || !text;
    $('processing').className = progress.error ? 'processing-error' : 'muted';
    $('analyze').disabled = running;
    $('analyze').hidden = Boolean(record?.vendor_selection);
    $('analyze').textContent = running
        ? 'Analyzing…'
        : progress.status === 'failed'
          ? 'Retry analysis'
          : 'Analyze documents';
}
function render() {
    $('create-panel').hidden = true;
    $('rfq').hidden = false;
    $('title').textContent = record.title;
    $('business-status').textContent =
        record.business_status +
        (record.source_reference
            ? ` · Source RFQ ${record.source_reference}`
            : '');
    $('business-status').hidden = Boolean(record.vendor_selection);
    $('review-label').textContent =
        record.business_status === 'Confirmed'
            ? record.review_label || 'Shipment confirmed'
            : '';
    const progress = record.processing;
    renderProcessing(progress);
    $('upload-form').querySelector('button').disabled =
        progress.status === 'running';
    $('upload-form').closest('details').hidden = Boolean(
        record.vendor_selection,
    );
    const documents = $('documents'),
        previous = documents.value;
    documents.replaceChildren();
    for (const doc of record.documents) {
        const option = node('option', doc.name);
        option.value = doc.id;
        documents.append(option);
    }
    if (record.documents.some((doc) => doc.id === previous))
        documents.value = previous;
    showDocument();
    $('source-text').replaceChildren();
    const pages = record.results.facts?.pages || record.results.reading || [];
    if (!pages.length && record.description)
        $('source-text').append(node('pre', record.description));
    for (const page of pages) {
        $('source-text').append(
            node(
                'h3',
                `${page.document || record.documents[0]?.name || 'Source'} · page ${page.document_page || page.page} · ${page.method}`,
            ),
            node('pre', page.text),
        );
        if (page.issue) issues($('source-text'), [page.issue]);
    }
    $('review-overview').replaceChildren();
    $('review-overview').hidden = true;
    renderFacts();
    renderConfirmation();
    renderQuotations($('quotes-panel'), record, post, refreshRFQ);
    showTab();
    updateSourceView();
    if (progress.status === 'running') {
        for (const element of document.querySelectorAll(
            '#facts-panel input, #facts-panel textarea, #facts-panel select, #facts-panel button, #confirmation-panel input, #confirmation-panel textarea, #confirmation-panel select, #confirmation-panel button, #quotes-panel input, #quotes-panel textarea, #quotes-panel select, #quotes-panel button',
        ))
            element.disabled = true;
    }
    else if (record.vendor_selection) {
        for (const element of document.querySelectorAll(
            '#facts-panel input, #facts-panel textarea, #facts-panel select, #facts-panel button',
        ))
            element.disabled = true;
    }
}
function showDocument() {
    const id = $('documents').value;
    $('source-pdf').hidden = !id;
    $('documents').hidden = !id;
    if (id && sourceVisible) {
        const url = `${location.origin}/api/rfqs/${record.id}/documents/${id}`;
        if ($('source-pdf').src !== url) $('source-pdf').src = url;
    }
}
function updateSourceView() {
    $('source-panel').hidden = !sourceVisible;
    $('review-layout').classList.toggle('source-hidden', !sourceVisible);
    $('toggle-source').textContent = sourceVisible
        ? 'Hide source'
        : 'Show source';
    if (sourceVisible) showDocument();
}
function focusEvidence(segmentId, chunkId) {
    const segment = record.results.facts?.chunks
        .find((chunk) => chunk.id === chunkId)
        ?.segments.find((item) => item.id === segmentId);
    const page = record.results.facts?.pages.find(
        (item) => item.page === segment?.page,
    );
    if (!page) {
        sourceVisible = true;
        updateSourceView();
        message(
            'This proposal has no verified source location. Inspect the document directly.',
        );
        return;
    }
    const document =
        record.documents.find((item) => item.name === page?.document) ||
        record.documents[0];
    if (!document) return;
    sourceVisible = true;
    updateSourceView();
    $('documents').value = document.id;
    $('source-pdf').src =
        `${location.origin}/api/rfqs/${record.id}/documents/${document.id}#page=${page?.document_page || page?.page || 1}`;
    $('source-panel').scrollIntoView({ behavior: 'smooth', block: 'start' });
}
function renderFacts() {
    renderEvidence($('facts-panel'), record, focusEvidence);
}
function renderConfirmation() {
    renderReview($('confirmation-panel'), record, {
        action: post,
        showSource: focusEvidence,
        next: () => openTab('quotes'),
    });
}

$('toggle-source').addEventListener('click', () => {
    sourceVisible = !sourceVisible;
    updateSourceView();
});
$('documents').addEventListener('change', showDocument);
for (const choice of document.querySelectorAll('[data-tab]'))
    choice.addEventListener('click', () => openTab(choice.dataset.tab));
for (const id of ['show-create', 'new-rfq-shortcut'])
    $(id).addEventListener('click', async () => {
        clearTimeout(pollTimer);
        record = null;
        $('rfq').hidden = true;
        $('create-panel').hidden = false;
        history.select();
        message();
        $('create-form').elements.namedItem('title').focus();
        try {
            await list();
        } catch (error) {
            message(error.message, true);
        }
    });
$('logout').addEventListener('click', async () => {
    try {
        await api('/auth/logout', { method: 'POST' });
        location.assign('/login.html');
    } catch (error) {
        message(error.message, true);
    }
});
$('analyze').addEventListener('click', async () => {
    const id = record.id;
    selectedTab = 'confirmation';
    showTab();
    message();
    renderProcessing({ status: 'running', stage: 'queued' });
    try {
        await post('analyze');
    } catch (error) {
        if (record?.id === id) {
            renderProcessing(record.processing);
            message(error.message, true);
        }
    }
});
$('create-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.currentTarget,
        submit = form.querySelector('button');
    if (
        !form.elements.namedItem('files').files.length &&
        !form.elements.namedItem('description').value.trim()
    ) {
        message('Upload a PDF or add a description.', true);
        return;
    }
    submit.disabled = true;
    try {
        record = await api('/rfqs', {
            method: 'POST',
            body: {
                title: form.elements.namedItem('title').value,
                description: form.elements.namedItem('description').value,
            },
        });
        if (form.elements.namedItem('files').files.length) {
            const body = new FormData();
            for (const file of form.elements.namedItem('files').files)
                body.append('files', file);
            record = await api(`/rfqs/${record.id}/documents`, {
                method: 'POST',
                body,
            });
        }
        form.reset();
        selectedTab = 'confirmation';
        $('create-panel').hidden = true;
        render();
        await list();
        message('RFQ uploaded.');
    } catch (error) {
        message(error.message, true);
        if (record) {
            render();
            await list();
        }
    } finally {
        submit.disabled = false;
    }
});
$('create-form')
    .elements.namedItem('files')
    .addEventListener('change', (event) => {
        const title = $('create-form').elements.namedItem('title');
        if (!title.value && event.target.files[0])
            title.value = event.target.files[0].name
                .replace(/\.pdf$/i, '')
                .slice(0, 160);
    });
$('upload-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.currentTarget,
        body = new FormData();
    for (const file of form.files.files) body.append('files', file);
    try {
        record = await api(`/rfqs/${record.id}/documents`, {
            method: 'POST',
            body,
        });
        form.reset();
        render();
        await list();
    } catch (error) {
        message(error.message, true);
    }
});
try {
    const currentUser = await api('/me');
    $('account').textContent = currentUser.display_name || currentUser.username;
    if (currentUser.role === 'admin') location.replace('/admin.html');
    else if (currentUser.role === 'vendor')
        location.replace('/contractor.html');
    else await list();
} catch (error) {
    if (error.status === 401) location.replace('/login.html');
    else message(error.message, true);
}

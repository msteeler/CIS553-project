import { api } from './api.js';
import { node, field, button, message, readable, setupHistory } from './ui.js';
import { renderBudget } from './budget.js';

const $ = (id) => document.getElementById(id);
const history = setupHistory();
const names = {
    origin: 'Pickup location',
    destination: 'Delivery location',
    cargo: 'Cargo',
    weight: 'Shipment weight',
    dimensions: 'Packaged dimensions',
    pickup_window: 'Pickup dates',
    delivery_window: 'Delivery dates',
    transportation: 'Service',
    special_requirements: 'Special requirements',
};
let current = null,
    tab = 'rfq',
    quotationState = '';
function showTab() {
    for (const name of ['rfq', 'budget', 'offer'])
        $(name + '-panel').hidden = tab !== name;
    for (const item of document.querySelectorAll('[data-tab]'))
        item.setAttribute('aria-pressed', String(item.dataset.tab === tab));
}
async function open(id, selected = 'rfq') {
    current = await api(`/opportunities/${id}`);
    tab = selected;
    history.select();
    message();
    render();
}
async function lists() {
    const [available, quotes] = await Promise.all([
        api('/opportunities'),
        api('/contractor/quotations'),
    ]);
    $('available-rfqs').replaceChildren();
    renderMyQuotations(quotes);
    for (const item of available)
        $('available-rfqs').append(
            button(item.title, () => open(item.id), true),
        );
    if (!available.length)
        $('available-rfqs').append(
            node('p', 'No published RFQs yet.', 'muted'),
        );
}
function renderMyQuotations(quotes) {
    quotationState = JSON.stringify(quotes);
    $('my-quotations').replaceChildren();
    const updates = new Map();
    for (const item of quotes) {
        const result = item.decision?.status;
        const label =
            result === 'selected'
                ? 'Selected'
                : result === 'not_selected'
                  ? 'Not selected'
                  : item.status;
        $('my-quotations').append(
            button(
                `${item.title} · ${label}${!result && item.rfq_status === 'closed' ? ' · RFQ closed' : ''}`,
                () => open(item.publication_id, 'offer'),
                true,
            ),
        );
        if (result && (!updates.has(item.rfq_id) || result === 'selected'))
            updates.set(item.rfq_id, item);
    }
    if (!quotes.length)
        $('my-quotations').append(node('p', 'No quotations yet.', 'muted'));
    const notices = $('notifications');
    notices.hidden = !updates.size;
    notices.replaceChildren(node('h2', 'Notifications'));
    const list = node('div', null, 'notification-list');
    for (const item of updates.values()) {
        const text =
            item.decision.status === 'selected'
                ? 'Your quotation was selected'
                : 'Your quotation was not selected';
        const notice = button(
            `${item.title} — ${text}`,
            () => open(item.publication_id, 'offer'),
            true,
        );
        notice.title = new Date(item.decision.confirmed_at).toLocaleString();
        list.append(notice);
    }
    notices.append(list);
}
async function refreshDecisions() {
    if (document.hidden) return;
    try {
        const quotes = await api('/contractor/quotations');
        if (JSON.stringify(quotes) === quotationState) return;
        renderMyQuotations(quotes);
        if (current) {
            const id = current.rfq.id,
                updated = await api(`/opportunities/${id}`);
            if (current?.rfq.id === id) {
                current = updated;
                render();
            }
        }
    } catch (error) {
        if (error.status === 401) location.replace('/login.html');
    }
}
async function save(path, body) {
    const id = current.rfq.id;
    try {
        const updated = await api(`/opportunities/${id}/${path}`, {
            method: 'POST',
            body: { version: current.quotation.version, ...body },
        });
        if (current?.rfq.id === id) {
            current = updated;
            render();
        }
        await lists();
        return true;
    } catch (error) {
        message(error.message, true);
        return false;
    }
}
function render() {
    $('empty').hidden = true;
    $('opportunity').hidden = false;
    const { rfq, quotation } = current,
        editable = rfq.status === 'open' && quotation.status !== 'submitted';
    $('title').textContent = rfq.title;
    const details = $('rfq-panel');
    details.replaceChildren(
        node('h2', 'Published shipment requirements'),
        node('p', rfq.summary),
    );
    if (rfq.input_basis === 'custom_scenario')
        details.append(
            node(
                'p',
                'The approved requirements include analyst-supplied changes to the source RFQ.',
                'issue',
            ),
        );
    const table = node('table');
    for (const [key, value] of Object.entries(rfq.requirements)) {
        const row = node('tr');
        row.append(node('th', names[key] || key), node('td', readable(value)));
        table.append(row);
    }
    details.append(table);
    if (rfq.documents.length) {
        const source = node('details', null, 'review-notes');
        source.append(node('summary', 'View original RFQ documents'));
        const select = node('select');
        select.setAttribute('aria-label', 'Published source document');
        for (const document of rfq.documents) {
            const option = node('option', document.name);
            option.value = document.id;
            select.append(option);
        }
        const frame = node('iframe');
        frame.title = 'Published RFQ source';
        frame.loading = 'lazy';
        const load = () => {
            frame.src = `/api/opportunities/${rfq.id}/documents/${select.value}`;
        };
        select.addEventListener('change', load);
        source.addEventListener('toggle', () => {
            if (source.open) load();
        });
        source.append(select, frame);
        details.append(source);
    }
    renderBudget($('budget-panel'), {
        requirements: rfq.requirements,
        quotation,
        references: current.pricing_reference,
        editable,
        calculate: async (budget) => {
            await save('estimates', {
                reference_revision: current.pricing_reference.revision,
                route_snapshot_id: quotation.route.id,
                budget,
            });
        },
        findLocations: (addresses) => save('locations', { addresses }),
        calculateDistance: (choices) =>
            save('route', {
                location_snapshot_id: quotation.locations.id,
                choices,
            }),
        refresh: async () => {
            await api('/pricing/refresh', { method: 'POST' });
            current = await api(`/opportunities/${rfq.id}`);
            render();
            message('Fuel price updated.');
        },
    });
    const offer = $('offer-panel');
    offer.replaceChildren(node('h2', 'Your quotation'));
    if (quotation.decision)
        offer.append(
            node(
                'p',
                quotation.decision.status === 'selected'
                    ? 'Your quotation was selected.'
                    : 'Your quotation was not selected.',
                'success',
            ),
        );
    else if (quotation.status === 'submitted')
        offer.append(
            node(
                'p',
                `Quotation submitted ${new Date(quotation.submitted_at).toLocaleString()}. The analyst can now review it.`,
                'success',
            ),
        );
    else if (!editable)
        offer.append(
            node(
                'p',
                'This RFQ version is closed; your saved work remains available.',
                'issue',
            ),
        );
    const last = quotation.estimates.at(-1);
    const amount = field(
        'Offered price (USD)',
        quotation.offer?.amount_usd ?? last?.breakdown_usd.total,
        'number',
    );
    amount.input.min = '.01';
    amount.input.step = '.01';
    amount.input.required = true;
    const delivery = field(
        'Promised delivery date',
        quotation.offer?.delivery_date ?? rfq.requirements.delivery_window.end,
        'date',
    );
    delivery.input.required = true;
    const conditions = field(
        'Conditions (optional)',
        quotation.offer?.conditions ?? '',
        'textarea',
    );
    conditions.input.maxLength = 5000;
    const form = node('form');
    form.append(amount.box, delivery.box, conditions.box);
    const collect = () => ({
        amount_usd: amount.input.value,
        delivery_date: delivery.input.value,
        conditions: conditions.input.value,
    });
    if (editable) {
        const actions = node('div', null, 'actions');
        actions.append(
            button(
                'Save quotation draft',
                () => save('quotation', { offer: collect(), finalize: false }),
                true,
            ),
        );
        const submit = node('button', 'Submit quotation');
        submit.type = 'submit';
        actions.append(submit);
        form.append(actions);
        form.addEventListener('submit', async (event) => {
            event.preventDefault();
            if (!form.reportValidity()) return;
            submit.disabled = true;
            try {
                if (
                    await save('quotation', {
                        offer: collect(),
                        finalize: true,
                    })
                )
                    message('Quotation submitted to the RFQ analyst.');
            } finally {
                submit.disabled = false;
            }
        });
    }
    else
        for (const input of [amount.input, delivery.input, conditions.input])
            input.disabled = true;
    offer.append(form);
    showTab();
}
$('browse-rfqs').addEventListener('click', history.open);
for (const item of document.querySelectorAll('[data-tab]'))
    item.addEventListener('click', () => {
        tab = item.dataset.tab;
        showTab();
    });
$('refresh-list').addEventListener('click', async () => {
    try {
        await lists();
        if (current) {
            current = await api(`/opportunities/${current.rfq.id}`);
            render();
        }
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
try {
    const user = await api('/me');
    $('account').textContent = user.display_name || user.username;
    if (user.role === 'admin') location.replace('/admin.html');
    else if (user.role === 'analyst') location.replace('/dashboard.html');
    else {
        await lists();
        setInterval(refreshDecisions, 15000);
        document.addEventListener('visibilitychange', refreshDecisions);
    }
} catch (error) {
    if (error.status === 401) location.replace('/login.html');
    else message(error.message, true);
}

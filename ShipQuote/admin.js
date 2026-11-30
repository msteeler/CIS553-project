import { api } from './api.js';
import { node, button, message, setupHistory } from './ui.js';

const $ = (id) => document.getElementById(id),
    history = setupHistory();
const titles = {
    users: 'Users',
    rfqs: 'RFQs',
    publications: 'Published RFQs',
    quotations: 'Quotations',
    sessions: 'Sessions',
    admin_events: 'Admin activity',
};
const sessionTime = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/Detroit',
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    second: '2-digit',
    timeZoneName: 'short',
});
let selected = 'users',
    offset = 0;

async function loadTables() {
    const data = await api('/admin/tables');
    $('database').textContent =
        `${data.database === 'sqlite' ? 'SQLite' : data.database} · Passwords and session secrets are hidden.`;
    $('tables').replaceChildren();
    for (const item of data.tables) {
        const choice = button(
            `${titles[item.name] || item.name} (${item.count})`,
            async () => {
                selected = item.name;
                offset = 0;
                await loadRows();
                history.select();
            },
            true,
        );
        choice.setAttribute('aria-current', String(item.name === selected));
        choice.dataset.table = item.name;
        $('tables').append(choice);
    }
}

async function act(path, body, notice) {
    await api(`/admin/${path}`, { method: 'POST', body });
    await Promise.all([loadRows(), loadTables()]);
    message(notice);
}

function control(table, row) {
    if (table === 'users' && row.role !== 'admin')
        return button(
            row.is_active ? 'Disable' : 'Enable',
            () =>
                act(
                    `users/${row.id}/access`,
                    {
                        active: !row.is_active,
                        previous_active: row.is_active,
                    },
                    row.is_active
                        ? 'Account disabled. Active sessions ended.'
                        : 'Account enabled.',
                ),
            true,
        );
    if (table === 'rfqs')
        return button(
            row.data.archived ? 'Restore' : 'Archive',
            () =>
                act(
                    `rfqs/${row.id}/archive`,
                    {
                        archived: !row.data.archived,
                        version: row.version,
                    },
                    row.data.archived
                        ? 'RFQ restored. Bidding remains closed.'
                        : 'RFQ archived. Files and bids are preserved.',
                ),
            true,
        );
    return node('span', '—');
}

export function renderRows(container, data) {
    container.replaceChildren(node('h2', titles[data.table] || data.table));
    if (!data.rows.length) {
        container.append(node('p', 'No records.'));
        return;
    }
    const wrap = node('div', null, 'table-scroll'),
        table = node('table', null, 'admin-table'),
        header = node('tr');
    const labels =
        data.table === 'sessions'
            ? { user_id: 'User', expires: 'Expires at' }
            : {};
    for (const name of data.columns)
        header.append(node('th', labels[name] || name.replaceAll('_', ' ')));
    const actions = ['users', 'rfqs'].includes(data.table);
    if (actions) header.append(node('th', 'Action'));
    table.append(header);
    for (const row of data.rows) {
        const line = node('tr');
        for (const name of data.columns) {
            const cell = node('td'),
                value = row[name];
            if (value !== null && typeof value === 'object') {
                const details = node('details');
                details.append(
                    node('summary', 'View JSON'),
                    node('pre', JSON.stringify(value, null, 2)),
                );
                cell.append(details);
            }
            else if (
                data.table === 'sessions' &&
                name === 'expires' &&
                value != null
            ) {
                cell.textContent = sessionTime.format(
                    new Date(Number(value) * 1000),
                );
            }
            else cell.textContent = value == null ? '—' : String(value);
            line.append(cell);
        }
        if (actions) {
            const cell = node('td');
            cell.append(control(data.table, row));
            line.append(cell);
        }
        table.append(line);
    }
    wrap.append(table);
    container.append(wrap);
    const pages = node('div', null, 'actions'),
        previous = button(
            'Previous',
            async () => {
                offset = Math.max(0, offset - 25);
                await loadRows();
            },
            true,
        ),
        next = button(
            'Next',
            async () => {
                offset += 25;
                await loadRows();
            },
            true,
        );
    previous.disabled = data.offset === 0;
    next.disabled = data.offset + data.rows.length >= data.total;
    previous.dataset.unavailable = String(previous.disabled);
    next.dataset.unavailable = String(next.disabled);
    pages.append(
        previous,
        node(
            'span',
            `${data.offset + 1}–${data.offset + data.rows.length} of ${data.total}`,
        ),
        next,
    );
    container.append(pages);
}

async function loadRows() {
    const table = selected,
        page = offset,
        data = await api(`/admin/tables/${table}?offset=${page}`);
    if (selected !== table || offset !== page) return;
    renderRows($('records'), data);
    for (const item of $('tables').querySelectorAll('button'))
        item.setAttribute(
            'aria-current',
            String(item.dataset.table === selected),
        );
}
$('refresh').addEventListener('click', async () => {
    try {
        await Promise.all([loadTables(), loadRows()]);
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
    $('account').textContent = user.username;
    if (user.role !== 'admin')
        location.replace(
            user.role === 'vendor' ? '/contractor.html' : '/dashboard.html',
        );
    else {
        await loadTables();
        await loadRows();
    }
} catch (error) {
    if (error.status === 401) location.replace('/login.html');
    else message(error.message, true);
}

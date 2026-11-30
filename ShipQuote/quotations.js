import { node, field, button, information, readable, select } from './ui.js';

export function renderQuotations(panel, record, onAction, onRefresh) {
    panel.replaceChildren(node('h2', 'Publish RFQ & review quotations'));
    const publication = record.publication;
    const winner = record.vendor_selection;
    if (winner) {
        const notice = node('div', null, 'success');
        notice.setAttribute('role', 'status');
        notice.append(
            node(
                'div',
                `Vendor confirmed: ${winner.contractor_name} · $${winner.offer.amount_usd} · Delivery ${winner.offer.delivery_date}`,
            ),
        );
        if (winner.note) {
            const note = node('div');
            note.append(
                node('strong', 'Selection note: '),
                node('span', winner.note),
            );
            notice.append(note);
        }
        panel.append(notice);
    }
    else if (publication) {
        panel.append(
            node(
                'p',
                `Published ${new Date(publication.published_at).toLocaleString()} · Contractors can view this confirmed snapshot.`,
                'muted',
            ),
        );
        if (
            record.results.confirmed?.requirements_revision !==
                publication.requirements_revision ||
            record.business_status !== 'Confirmed'
        ) panel.append(
                node(
                    'p',
                    'You are editing a draft. Contractors continue to see the published snapshot.',
                    'issue',
                ),
            );
    }
    else panel.append(
            node(
                'p',
                'Publish a confirmed RFQ to make its requirements and source documents available to contractors.',
            ),
        );
    const actions = node('div', null, 'actions');
    if (!winner) {
        const publish = button(
            publication ? 'Publish current revision' : 'Publish RFQ',
            () => onAction('publish'),
        );
        publish.disabled =
            !record.results.confirmed || record.business_status !== 'Confirmed';
        actions.append(publish);
        if (publication)
            actions.append(button('Close RFQ', () => onAction('close'), true));
    }
    actions.append(button('Refresh quotations', onRefresh, true));
    panel.append(actions);
    const quotes = record.quotations || [];
    panel.append(node('h3', `Submitted quotations (${quotes.length})`));
    if (!quotes.length) {
        panel.append(
            node(
                'p',
                'Submitted contractor quotations will appear here.',
                'muted',
            ),
        );
        return;
    }
    const snapshot = record.comparison_publication;
    const selected = new Set(
        quotes
            .filter((quote) => quote.publication_id === snapshot?.id)
            .map((quote) => quote.id),
    );
    const comparison = record.results.comparison;
    const current = comparison?.is_current;
    const checks = new Map(
        (current ? comparison.rows : []).map((row) => [row.quotation_id, row]),
    );
    const ranks = new Map(
        (current ? comparison.rows : []).map((row, index) => [
            row.quotation_id,
            index,
        ]),
    );
    const ordered = current
        ? [...quotes].sort(
              (a, b) =>
                  (ranks.get(a.id) ?? Infinity) - (ranks.get(b.id) ?? Infinity),
          )
        : quotes;
    const wrap = node('div', null, 'table-scroll'),
        table = node('table', null, 'quotation-table');
    const header = node('tr');
    for (const label of [
        winner ? 'Result' : 'Compare',
        'Contractor',
        'Offered price',
        'Delivery',
        'Conditions',
    ])
        header.append(node('th', label));
    table.append(header);
    const compare = button('Compare selected quotations', () =>
        onAction('compare', { quotation_ids: [...selected] }),
    );
    function updateChoice() {
        compare.disabled = selected.size < 2;
        compare.dataset.unavailable = String(compare.disabled);
    }
    for (const quote of ordered) {
        const row = node('tr');
        const cell = node('td');
        choice = node('input');
        choice.type = 'checkbox';
        choice.checked = selected.has(quote.id);
        choice.disabled = quote.publication_id !== snapshot?.id;
        choice.setAttribute('aria-label', `Compare ${quote.contractor_name}`);
        choice.addEventListener('change', () => {
            if (choice.checked) selected.add(quote.id);
            else selected.delete(quote.id);
            updateChoice();
        });

        if (winner) {
            cell.append(
                node(
                    quote.id === winner.quotation_id ? 'strong' : 'span',
                    quote.id === winner.quotation_id
                        ? 'Selected'
                        : 'Not selected',
                ),
            );
        }
        else cell.append(choice);
        row.append(cell);

        const contractor = node('td', quote.contractor_name);
        contractor.title = quote.contractor_name;
        const conditions = node('td');
        if (quote.offer.conditions?.trim()) {
            const details = node('details');
            details.append(
                node('summary', 'View conditions'),
                node('p', quote.offer.conditions),
            );
            conditions.append(details);
        }
        else conditions.textContent = 'None stated';
        row.append(
            contractor,
            node('td', `$${quote.offer.amount_usd}`),
            node('td', quote.offer.delivery_date),
            conditions,
        );
        const check = checks.get(quote.id);
        if (check)
            row.children[3].append(
                node(
                    'p',
                    {
                        within_window: 'Within delivery window',
                        late: 'Late',
                        too_early: 'Before permitted delivery',
                    }[check.delivery_status],
                    'muted',
                ),
            );
        if (quote.publication_id !== snapshot?.id)
            row.lastChild.append(
                node('p', 'Earlier published version', 'muted'),
            );
        table.append(row);
    }
    updateChoice();
    wrap.append(table);
    panel.append(wrap);
    if (winner) return;
    panel.append(compare);
    if (!comparison) return;
    if (!current) {
        panel.append(
            node(
                'p',
                'This comparison uses an earlier version. Compare the current quotations again.',
                'issue',
            ),
        );
        return;
    }
    const heading = node('div', null, 'field-heading');
    heading.append(
        information(
            'Comparison results',
            'Prices and delivery windows are checked automatically. Route, equipment, capacity and special-requirement compliance still need verification.',
        ),
        node('h3', 'Comparison results'),
    );
    panel.append(
        heading,
        node(
            'p',
            `${comparison.rows.length} offers compared. Required delivery: ${readable(comparison.inputs.requirements.delivery_window)}.`,
        ),
        node('p', 'Priority: earliest permitted delivery, then lowest price.'),
    );
    const recommend = button('Generate recommendation', async () => {
        recommend.textContent = 'Reviewing quotations…';
        try {
            await onAction('recommend');
        } finally {
            if (recommend.isConnected)
                recommend.textContent = 'Generate recommendation';
        }
    });
    recommend.disabled = comparison.rows.length < 2;
    recommend.dataset.unavailable = String(recommend.disabled);
    panel.append(recommend);
    const recommendation = record.results.recommendation;
    if (recommendation?.is_current) {
        panel.append(
            node('h3', 'Recommendation'),
            node('p', recommendation.explanation),
        );
        const review = recommendation.ai_review;
        if (review.status === 'unavailable')
            panel.append(node('p', review.message, 'muted'));
        if (review.notes.length) {
            const details = node('details');
            details.append(
                node(
                    'summary',
                    `AI condition concerns to review (${review.notes.length})`,
                ),
            );
            for (const note of review.notes) {
                details.append(
                    node(
                        'h3',
                        checks.get(note.quotation_id)?.contractor_name ||
                            'Offer',
                    ),
                    node('p', note.concern),
                    node('blockquote', note.condition_excerpt),
                    node('blockquote', note.requirement_excerpt),
                );
            }
            panel.append(details);
        }
    }
    const eligible = comparison.rows.filter(
        (row) => row.delivery_status === 'within_window',
    );
    if (!eligible.length) return;
    const saved = record.results.selection;
    const previous =
        saved?.is_current &&
        eligible.some((row) => row.quotation_id === saved.quotation_id)
            ? saved.quotation_id
            : eligible.length === 1
              ? eligible[0].quotation_id
              : '';
    const preferred = select(
        'Vendor to confirm',
        [
            ['', 'Select an offer'],
            ...eligible.map((row) => [
                row.quotation_id,
                `${row.contractor_name} — $${row.amount_usd}`,
            ]),
        ],
        previous,
    );
    const note = field(
        'Selection note (optional)',
        saved?.is_current ? saved.note : '',
        'textarea',
    );
    note.input.maxLength = 2000;
    const confirm = button('Confirm vendor', () =>
        onAction('confirm-vendor', {
            quotation_id: preferred.input.value,
            note: note.input.value,
        }),
    );
    const update = () => {
        confirm.disabled = !preferred.input.value;
        confirm.dataset.unavailable = String(confirm.disabled);
    };
    preferred.input.addEventListener('change', update);
    update();
    panel.append(preferred.box, note.box, confirm);
}

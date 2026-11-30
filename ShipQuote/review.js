import { node, field, button, select, readable, information } from './ui.js';

const names = {
    origin: 'Pickup location',
    destination: 'Delivery location',
    cargo: 'Cargo',
    weight: 'Total shipment weight',
    dimensions: 'Packaged dimensions',
    pickup_window: 'Pickup dates',
    delivery_window: 'Delivery dates',
    transportation: 'Service',
    special_requirements: 'Special requirements',
};
const selectedScopes = new Map();

function valueEditor(value, kind) {
    const box = node('div', null, 'row');
    if (kind === 'quantity') {
        const amount = field('Amount', value?.amount, 'number'),
            unit = select(
                'Unit',
                [
                    ['lb', 'lb'],
                    ['kg', 'kg'],
                ],
                value?.unit || 'lb',
            );
        amount.input.min = '0';
        amount.input.step = 'any';
        box.append(amount.box, unit.box);
        return {
            box,
            read: () => ({
                amount: amount.input.value,
                unit: unit.input.value,
            }),
        };
    }
    if (kind === 'dimensions') {
        const inputs = [
            'First dimension',
            'Second dimension',
            'Third dimension',
        ].map((label, index) => field(label, value?.values?.[index], 'number'));
        for (const entry of inputs) {
            entry.input.min = '0';
            entry.input.step = 'any';
            box.append(entry.box);
        }
        const unit = select(
            'Unit',
            ['in', 'ft', 'cm', 'm'].map((x) => [x, x]),
            value?.unit || 'in',
        );
        const axes = select(
            'Order',
            [
                ['unspecified', 'Unspecified — needs clarification'],
                ['length_width_height', 'Length × width × height'],
            ],
            value?.axis_order || 'unspecified',
        );
        box.append(unit.box, axes.box);
        return {
            box,
            read: () => ({
                values: inputs.map((x) => x.input.value),
                unit: unit.input.value,
                axis_order: axes.input.value,
            }),
        };
    }
    if (kind === 'dates') {
        const start = field('From', value?.start, 'date'),
            end = field('Through / deadline', value?.end, 'date');
        box.append(start.box, end.box);
        return {
            box,
            read: () => ({
                start: start.input.value || null,
                end: end.input.value || null,
            }),
        };
    }
    if (kind === 'mode') {
        const choice = select(
            'Select the permitted service',
            [
                ['', 'Choose explicitly'],
                ['FTL', 'FTL / dedicated truck'],
                ['LTL', 'LTL'],
            ],
            ['FTL', 'LTL'].includes(value) ? value : '',
        );
        box.append(choice.box);
        return { box, read: () => choice.input.value || null };
    }
    const text = field(
        kind === 'list' ? 'One requirement per line' : 'Value',
        kind === 'list' ? (value || []).join('\n') : value,
        'textarea',
    );
    box.append(text.box);
    return {
        box,
        read: () =>
            kind === 'list'
                ? text.input.value
                      .split('\n')
                      .map((x) => x.trim())
                      .filter(Boolean)
                : text.input.value || null,
    };
}
function kind(value, key) {
    if (key === 'special_requirements') return 'list';
    if (key === 'transportation') return 'mode';
    if (key === 'dimensions' || Array.isArray(value?.values))
        return 'dimensions';
    if (
        key?.endsWith('_window') ||
        (value && typeof value === 'object' && 'start' in value)
    )
        return 'dates';
    if (key === 'weight' || value?.amount) return 'quantity';
    return 'text';
}

function ready(field, value) {
    if (['origin', 'destination', 'cargo'].includes(field))
        return typeof value === 'string' && Boolean(value.trim());
    if (field === 'transportation') return ['FTL', 'LTL'].includes(value);
    const positive = (value) =>
        value !== '' &&
        value != null &&
        Number.isFinite(Number(value)) &&
        Number(value) > 0;
    if (field === 'weight')
        return positive(value?.amount) && ['lb', 'kg'].includes(value?.unit);
    if (field === 'dimensions')
        return (
            value?.values?.length === 3 &&
            value.values.every(positive) &&
            value.axis_order === 'length_width_height' &&
            ['in', 'ft', 'cm', 'm'].includes(value.unit)
        );
    if (field.endsWith('_window'))
        return (
            Boolean(value?.start || value?.end) &&
            (!value.start || !value.end || value.start <= value.end)
        );
    return (
        Array.isArray(value) &&
        value.every((item) => typeof item === 'string' && Boolean(item.trim()))
    );
}

function badge(item) {
    return node(
        'span',
        item.level === 'provided' ? 'Your input' : `${item.label} confidence`,
        `confidence confidence-${item.level}`,
    );
}
function sourceButton(item, showSource) {
    const fact = [...(item.candidates || []), ...(item.context || [])].find(
        (fact) => fact.evidence?.length,
    );
    return fact
        ? button(
              'Source',
              () => showSource(fact.evidence[0].segment_id, fact.chunk_id),
              true,
          )
        : null;
}

export function renderReview(panel, record, { action, showSource, next }) {
    panel.replaceChildren(
        node(
            'h2',
            record.vendor_selection
                ? 'Confirmed shipment'
                : 'Extracted shipment results',
        ),
    );
    if (record.vendor_selection) {
        for (const [key, value] of Object.entries(
            record.comparison_publication?.requirements ||
                record.results.confirmed?.requirements ||
                {},
        )) {
            const row = node('section', null, 'extracted-field');
            row.dataset.field = key;
            row.append(
                node('h3', names[key] || key),
                node('p', readable(value), 'extracted-value'),
            );
            panel.append(row);
        }
        return;
    }
    const profile = record.extraction_review;
    if (!profile) {
        panel.append(
            node(
                'p',
                record.processing.status === 'running'
                    ? 'Analyzing documents…'
                    : 'Analyze an RFQ to see the extracted shipment information.',
            ),
        );
        return;
    }
    let scope =
        selectedScopes.get(record.id) ||
        record.results.confirmation_draft?.scope ||
        profile.scope_options[0]?.id;
    if (!profile.views[scope]) scope = profile.scope_options[0]?.id;
    const view = profile.views[scope];
    if (!view) return;
    if (profile.scope_options.length > 1) {
        const choice = select(
            'Shipment / route',
            profile.scope_options.map((item) => [item.id, item.label]),
            scope,
        );
        choice.input.addEventListener('change', () => {
            selectedScopes.set(record.id, choice.input.value);
            renderReview(panel, record, { action, showSource, next });
        });
        panel.append(choice.box);
    }
    const confidence = node('section', null, 'confidence-summary'),
        heading = node('div', null, 'field-heading');
    heading.append(
        node(
            'strong',
            `Overall confidence: ${view.level[0].toUpperCase() + view.level.slice(1)}`,
        ),
        information('Extraction confidence', profile.description),
    );
    confidence.append(
        heading,
        node(
            'p',
            `${view.counts.high} high · ${view.counts.medium} medium · ${view.counts.low} low${view.counts.provided ? ` · ${view.counts.provided} supplied by you` : ''}`,
        ),
    );
    panel.append(confidence);
    if (profile.reading_issues.length)
        panel.append(
            node(
                'p',
                `${profile.reading_issues.length} source page(s) need a reading check. Available results are shown below.`,
                'issue',
            ),
        );
    const summary = record.results.summary;
    if (summary) {
        const section = node('section', null, 'shipment-summary');
        section.append(node('h3', 'RFQ summary'));
        for (const claim of summary.claims.slice(0, 3))
            section.append(node('p', claim.text));
        if (summary.claims.length > 3) {
            const rest = node('div');
            rest.hidden = true;
            for (const claim of summary.claims.slice(3))
                rest.append(node('p', claim.text));
            const more = button(
                'Read full summary',
                () => {
                    rest.hidden = !rest.hidden;
                    more.textContent = rest.hidden
                        ? 'Read full summary'
                        : 'Show less';
                },
                true,
            );
            section.append(more, rest);
        }
        panel.append(section);
    }
    const readers = {},
        actions = node('div', null, 'actions'),
        status = node('p', null, 'review-status');
    const collect = () => ({
        scope,
        requirements: Object.fromEntries(
            Object.entries(readers).map(([key, read]) => [key, read()]),
        ),
    });
    const continueButton = button(
        summary ? 'Confirm shipment & continue' : 'Continue to summary',
        async () => {
            if (summary) {
                if (
                    (await action('confirmation', {
                        draft: collect(),
                        finalize: true,
                    })) !== false
                )
                    next();
            }
            else await action('summarize', { draft: collect() });
        },
    );
    function availability() {
        const values = collect().requirements,
            missing = Object.entries(values)
                .filter(([key, entry]) => !ready(key, entry.value))
                .map(([key]) => names[key]);
        const pickup = values.pickup_window?.value,
            delivery = values.delivery_window?.value;
        if (
            !missing.length &&
            pickup &&
            delivery &&
            (pickup.start || pickup.end) > (delivery.end || delivery.start)
        )
            missing.push('Delivery after pickup');
        continueButton.disabled = summary
            ? Boolean(missing.length)
            : !profile.can_summarize;
        continueButton.dataset.unavailable = String(continueButton.disabled);
        status.textContent = missing.length
            ? `${missing.join(', ')} need information before confirmation.${summary ? '' : ' You can continue to the summary.'}`
            : summary
              ? 'You can confirm these shipment values or review any field.'
              : 'You can continue, or review any field first.';
    }
    for (const [key, item] of Object.entries(view.fields)) {
        const entry = structuredClone(item.entry),
            section = node('section', null, 'extracted-field');
        section.dataset.field = key;
        const heading = node('div', null, 'extracted-heading'),
            label = node('h3', names[key]),
            confidence = badge(item),
            tools = node('div', null, 'field-actions');
        heading.append(label, confidence, tools);
        section.append(heading);
        const preview = node('div', null, 'extracted-value');
        const showValue = (value) => {
            preview.replaceChildren();
            if (Array.isArray(value) && value.length > 3) {
                const rest = node('p', value.slice(3).join('\n'));
                rest.hidden = true;
                const more = button(
                    `Show all ${value.length} requirements`,
                    () => {
                        rest.hidden = !rest.hidden;
                        more.textContent = rest.hidden
                            ? `Show all ${value.length} requirements`
                            : 'Show less';
                    },
                    true,
                );
                preview.append(
                    node('p', value.slice(0, 3).join('\n')),
                    more,
                    rest,
                );
            }
            else preview.append(node('p', readable(value)));
        };
        showValue(entry.value);
        section.append(preview);
        if (item.level !== 'high' && item.level !== 'provided')
            section.append(node('p', item.reason, 'confidence-reason'));
        if (entry.value == null) {
            for (const fact of item.candidates
                .filter((fact) => fact.value != null)
                .slice(0, 3))
                section.append(
                    node(
                        'p',
                        `${readable(fact.value)}${fact.conditions?.length ? ' — ' + fact.conditions.join('; ') : ''}`,
                        'source-proposal',
                    ),
                );
            for (const fact of item.candidates.filter(
                (fact) => fact.value == null,
            ))
                for (const text of fact.conditions || [])
                    section.append(node('p', text, 'source-proposal'));
            for (const fact of item.context
                .filter(
                    (fact) =>
                        typeof fact.value === 'string' &&
                        fact.field !== 'pickup_schedule',
                )
                .slice(0, 2))
                section.append(node('p', fact.value, 'source-proposal'));
            const schedules = item.context.filter(
                (fact) => fact.field === 'pickup_schedule',
            );
            if (schedules.length)
                section.append(
                    node(
                        'p',
                        'Listed pickup dates are available; choose one when reviewing the shipment.',
                        'source-proposal',
                    ),
                );
        }
        const source = sourceButton(item, showSource);
        if (source) tools.append(source);
        let editor;
        const holder = node('div', null, 'requirement-editor');
        holder.hidden = true;
        function build(value = entry.value) {
            editor = valueEditor(value, kind(value, key));
            holder.replaceChildren(editor.box);
            const choices = item.candidates.filter(
                (fact) =>
                    fact.field === key &&
                    fact.confidence.level !== 'low' &&
                    ready(key, fact.value) &&
                    !(
                        key === 'weight' &&
                        fact.conditions.some((text) =>
                            /per[- ](?:box|pallet)|each (?:box|pallet)/i.test(
                                text,
                            ),
                        )
                    ),
            );
            const unique = [
                ...new Map(
                    choices.map((fact) => [JSON.stringify(fact.value), fact]),
                ).values(),
            ];
            if (unique.length) {
                const choice = select('Use an extracted value', [
                    ['', 'Choose a source value'],
                    ...unique.map((fact, index) => [
                        String(index),
                        readable(fact.value),
                    ]),
                ]);
                choice.input.addEventListener('change', () => {
                    if (choice.input.value !== '') {
                        build(unique[Number(choice.input.value)].value);
                        changed();
                    }
                });
                holder.prepend(choice.box);
            }
            if (key === 'pickup_window') {
                const dates = [
                    ...new Set(
                        item.context
                            .filter((fact) => fact.field === 'pickup_schedule')
                            .flatMap((fact) =>
                                String(fact.value)
                                    .split(',')
                                    .map((value) => value.trim()),
                            ),
                    ),
                ];
                if (dates.length) {
                    const choice = select('Listed pickup dates', [
                        ['', 'Choose a date'],
                        ...dates.map((date) => [date, date]),
                    ]);
                    choice.input.addEventListener('change', () => {
                        if (choice.input.value) {
                            build({
                                start: choice.input.value,
                                end: choice.input.value,
                            });
                            changed();
                        }
                    });
                    holder.prepend(choice.box);
                }
            }
        }
        function changed() {
            confidence.textContent = 'Your input';
            confidence.className = 'confidence confidence-provided';
            showValue(editor.read());
            availability();
        }
        holder.addEventListener('input', changed);
        holder.addEventListener('change', changed);
        const review = button(
            'Review',
            () => {
                if (!editor) build();
                holder.hidden = !holder.hidden;
                review.textContent = holder.hidden ? 'Review' : 'Close editor';
                review.setAttribute('aria-expanded', String(!holder.hidden));
            },
            true,
        );
        review.setAttribute('aria-expanded', 'false');
        tools.append(review);
        section.append(holder);
        readers[key] = () => ({
            value: editor ? editor.read() : structuredClone(entry.value),
            note: entry.note || '',
        });
        panel.append(section);
    }
    if (summary)
        actions.append(
            button(
                'Save changes',
                () => action('confirmation', { draft: collect() }),
                true,
            ),
        );
    actions.append(continueButton);
    panel.append(status, actions);
    availability();
}

export function renderEvidence(panel, record, showSource) {
    panel.replaceChildren(node('h2', 'Source evidence'));
    const facts = record.results.facts?.facts || [],
        levels = record.extraction_review?.facts || {};
    if (!facts.length) {
        panel.append(node('p', 'Analyze an RFQ to see its source facts.'));
        return;
    }
    const filter = select(
            'Show facts',
            [
                ['low', 'Low confidence'],
                ['all', 'All extracted facts'],
            ],
            'low',
        ),
        list = node('div');
    function draw() {
        list.replaceChildren();
        facts.forEach((fact, index) => {
            const level = levels['fact-' + (index + 1)] || {
                level: 'low',
                label: 'Low',
                reason: 'Source checks are unavailable.',
            };
            if (filter.input.value === 'low' && level.level !== 'low') return;
            const row = node('section', null, 'extracted-field'),
                heading = node('div', null, 'extracted-heading');
            heading.append(
                node(
                    'h3',
                    names[fact.field] || fact.field.replaceAll('_', ' '),
                ),
                badge(level),
            );
            row.append(
                heading,
                node('p', readable(fact.value)),
                node('p', level.reason, 'confidence-reason'),
            );
            if (fact.evidence.length)
                row.append(
                    button(
                        'View source',
                        () =>
                            showSource(
                                fact.evidence[0].segment_id,
                                fact.chunk_id,
                            ),
                        true,
                    ),
                );
            list.append(row);
        });
        if (!list.childElementCount)
            list.append(node('p', 'No low-confidence source facts.'));
    }
    filter.input.addEventListener('change', draw);
    panel.append(filter.box, list);
    draw();
}

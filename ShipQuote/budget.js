import { node, field, button, message } from './ui.js';
import { renderRoute } from './routing.js';

export function renderBudget(
    container,
    {
        requirements,
        quotation,
        references,
        editable,
        calculate,
        refresh,
        findLocations,
        calculateDistance,
    },
) {
    container.replaceChildren(node('h2', 'Your cost estimate'));
    const saved = [...quotation.estimates].reverse();
    const display = (estimate) => {
        const box = node('section', null, 'card'),
            costs = estimate.breakdown_usd,
            incomplete = costs.total == null;
        box.append(
            node(
                'p',
                incomplete
                    ? 'Budget before extra costs'
                    : 'Estimated budget total',
            ),
            node(
                'p',
                `$${costs.total ?? costs.subtotal_before_extra_costs} USD`,
                'total',
            ),
        );
        const table = node('table');
        const labels = {
            fuel: 'Fuel',
            non_fuel_operating: 'Truck operating cost',
            extra_costs: 'Extra costs',
            base_cost: 'Base cost',
            markup: 'Markup',
            total: 'Total',
        };
        for (const [key, label] of Object.entries(labels)) {
            if (incomplete && ['base_cost', 'markup', 'total'].includes(key))
                continue;
            const row = node('tr');
            row.append(
                node('td', label),
                node('td', costs[key] == null ? 'Unknown' : `$${costs[key]}`),
            );
            table.append(row);
        }
        if (incomplete) {
            const row = node('tr');
            row.append(
                node('td', 'Markup on known costs'),
                node('td', `$${costs.markup_before_extra_costs}`),
            );
            table.append(row);
            box.append(
                node(
                    'p',
                    'Extra costs remain unknown; the subtotal excludes them.',
                    'issue',
                ),
            );
        }
        box.append(
            table,
            node(
                'p',
                `${estimate.total_miles} miles · ${new Date(estimate.created_at).toLocaleString()}`,
                'muted',
            ),
        );
        if (estimate.assumptions) {
            const a = estimate.assumptions;
            box.append(
                node(
                    'p',
                    `${a.truck_mpg} MPG · $${a.non_fuel_usd_per_mile}/mile · ${a.markup_percent}% markup`,
                    'muted',
                ),
            );
        }
        if (estimate.is_current === false)
            box.append(
                node(
                    'p',
                    'Saved calculation from an earlier route or pricing method.',
                    'muted',
                ),
            );
        return box;
    };
    if (saved.length) {
        container.append(display(saved[0]));
        if (saved.length > 1) {
            const history = node('details', null, 'review-notes');
            history.append(
                node('summary', `Previous calculations (${saved.length - 1})`),
            );
            for (const estimate of saved.slice(1))
                history.append(display(estimate));
            container.append(history);
        }
    }
    if (!editable) return;
    container.append(
        node(
            'p',
            'Your calculations are private. Choose your offered price in Your quotation.',
            'muted',
        ),
    );
    if (requirements.transportation === 'LTL')
        container.append(
            node(
                'p',
                'This budget assumes a dedicated truck. Shared LTL pricing requires carrier rates.',
                'issue',
            ),
        );
    let routeDirty = false;
    const form = node('form'),
        submit = node('button', 'Calculate dedicated-truck budget');
    submit.type = 'submit';
    const routeBox = node('section');
    renderRoute(routeBox, {
        requirements,
        locations: quotation.locations,
        route: quotation.route,
        findLocations,
        calculateDistance,
        onDirty: () => {
            routeDirty = true;
            submit.disabled = true;
            submit.textContent = 'Save the route changes first';
        },
    });
    container.append(routeBox);
    if (!references || references.status !== 'ready') {
        for (const text of references?.issues || [
            'Load current pricing references.',
        ])
            container.append(node('p', text, 'issue'));
        container.append(button('Load latest fuel price', refresh, true));
        return;
    }
    const { diesel } = references;
    container.append(
        node(
            'p',
            `U.S. diesel: $${diesel.price_usd_per_us_gal}/gal · EIA observation ${diesel.observation_date}`,
            'muted',
        ),
    );
    const assumptions = saved[0]?.assumptions || {},
        inputs = node('div', null, 'pricing-inputs'),
        fields = {};
    const definitions = [
        [
            'truck_mpg',
            'Fuel efficiency (MPG)',
            '6',
            'US miles per US gallon for the truck you plan to use.',
        ],
        [
            'non_fuel_usd_per_mile',
            'Non-fuel cost (USD/mile)',
            '1.50',
            'Driver, maintenance, insurance and other operating costs excluding diesel.',
        ],
        [
            'markup_percent',
            'Markup (%)',
            '20',
            'Percentage added to the base cost; this is not a profit-margin percentage.',
        ],
    ];
    for (const [key, label, placeholder, help] of definitions) {
        const item = field(label, assumptions[key] ?? '', 'number', help);
        item.input.placeholder = placeholder;
        item.input.required = true;
        item.input.min = key === 'truck_mpg' ? '.01' : '0';
        item.input.step = 'any';
        fields[key] = item.input;
        inputs.append(item.box);
    }
    const extras = field(
        'Extra costs (USD, if known)',
        saved[0]?.breakdown_usd.extra_costs,
        'number',
        'Permits, tolls, handling and other fees. Enter 0 only if none apply; leave blank if unknown.',
    );
    extras.input.min = '0';
    extras.input.step = '.01';
    extras.input.placeholder = 'e.g. 100';
    form.append(inputs, extras.box, submit);
    submit.disabled = !quotation.route;
    if (submit.disabled) submit.textContent = 'Calculate road distance first';
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        if (form.reportValidity()) submitAction();
    });
    async function submitAction() {
        if (routeDirty || !quotation.route) return;
        submit.disabled = true;
        try {
            await calculate({
                ...Object.fromEntries(
                    Object.entries(fields).map(([key, input]) => [
                        key,
                        input.value,
                    ]),
                ),
                extra_costs_usd:
                    extras.input.value === '' ? null : extras.input.value,
            });
        } catch (error) {
            message(error.message, true);
        } finally {
            submit.disabled = routeDirty;
        }
    }
    container.append(form);
    container.append(button('Load latest fuel price', refresh, true));
}

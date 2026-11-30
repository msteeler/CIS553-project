import { node, field, select, message } from './ui.js';

export function renderRoute(
    container,
    {
        requirements,
        locations,
        route,
        findLocations,
        calculateDistance,
        onDirty,
    },
) {
    container.append(node('h3', 'Route distance'));
    if (route) {
        const names = {
            empty: 'To pickup',
            loaded: 'Pickup to delivery',
            return: 'Return',
        };
        container.append(
            node(
                'p',
                `${Number(route.distance_mi).toFixed(1)} road miles · ${Object.entries(
                    route.miles_by_leg,
                )
                    .map(
                        ([key, value]) =>
                            `${names[key]} ${Number(value).toFixed(1)}`,
                    )
                    .join(' · ')}`,
                'pricing-route',
            ),
        );
        const stops = node('details', null, 'review-notes');
        stops.append(node('summary', 'Route locations & limits'));
        for (const [key, location] of Object.entries(route.selected_locations))
            stops.append(
                node(
                    'p',
                    `${{ pickup: 'Pickup', delivery: 'Delivery', truck_start: 'Truck start' }[key]}: ${location.label} (${location.lat}, ${location.lng})`,
                ),
            );
        stops.append(
            node(
                'p',
                'Generic truck route; actual vehicle dimensions, load restrictions, toll costs and live traffic are not checked.',
            ),
        );
        for (const warning of route.warnings)
            stops.append(
                node(
                    'p',
                    warning.message || 'Inspect the routing warning.',
                    'issue',
                ),
            );
        stops.append(
            node(
                'p',
                'Routing: openrouteservice · Map data © OpenStreetMap contributors.',
                'muted',
            ),
        );
        container.append(stops);
    }
    const editor = node('details', null, 'review-notes');
    editor.open = !route;
    editor.append(
        node('summary', route ? 'Change route' : 'Find route locations'),
    );
    const form = node('form'),
        addresses = locations?.addresses || {};
    const pickup = field(
        'Pickup address',
        addresses.pickup ?? requirements.origin,
    );
    const delivery = field(
        'Delivery address',
        addresses.delivery ?? requirements.destination,
    );
    const atPickup = select(
        'Truck starting point',
        [
            ['', 'Choose starting point'],
            ['true', 'Already at pickup'],
            ['false', 'Another address'],
        ],
        locations ? String(locations.truck_at_pickup) : '',
    );
    atPickup.input.required = true;
    const start = field('Truck starting address', addresses.truck_start ?? '');
    const returnLeg = node('input');
    returnLeg.type = 'checkbox';
    returnLeg.checked = locations?.return_to_start ?? false;
    const returnLabel = node('label');
    returnLabel.append(
        returnLeg,
        document.createTextNode(' Include return to the truck starting point'),
    );
    for (const item of [pickup, delivery, start]) {
        item.input.maxLength = 1000;
        item.input.minLength = 3;
    }
    pickup.input.required = delivery.input.required = true;
    const toggleStart = () => {
        start.box.hidden = atPickup.input.value !== 'false';
        start.input.required = atPickup.input.value === 'false';
    };
    toggleStart();
    atPickup.input.addEventListener('change', toggleStart);
    const find = node('button', 'Find address matches');
    find.type = 'submit';
    form.append(
        pickup.box,
        delivery.box,
        atPickup.box,
        start.box,
        returnLabel,
        find,
    );
    editor.append(form);
    const matching = node('form');
    form.addEventListener('input', () => {
        onDirty();
        matching.hidden = true;
    });
    form.addEventListener('change', () => {
        onDirty();
        matching.hidden = true;
    });
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (!form.reportValidity()) return;
        find.disabled = true;
        find.textContent = 'Finding addresses…';
        try {
            await findLocations({
                pickup: pickup.input.value,
                delivery: delivery.input.value,
                truck_start:
                    atPickup.input.value === 'true' ? '' : start.input.value,
                truck_at_pickup: atPickup.input.value === 'true',
                return_to_start: returnLeg.checked,
            });
        } catch (error) {
            message(error.message, true);
        } finally {
            find.disabled = false;
            find.textContent = 'Find address matches';
        }
    });
    if (locations) {
        const selected = {};
        let complete = true;
        matching.append(node('h3', 'Confirm address matches'));
        for (const [key, candidates] of Object.entries(locations.candidates)) {
            const label = {
                pickup: 'Pickup',
                delivery: 'Delivery',
                truck_start: 'Truck start',
            }[key];
            if (!candidates.length) {
                matching.append(
                    node(
                        'p',
                        `${label}: no match. Refine the address and search again.`,
                        'issue',
                    ),
                );
                complete = false;
                continue;
            }
            const choice = select(
                label,
                [
                    ['', 'Choose address match'],
                    ...candidates.map((item) => [
                        item.id,
                        `${item.label}${item.layer ? ` (${item.layer})` : ''}`,
                    ]),
                ],
                route?.selected_locations[key]?.id ??
                    (candidates.length === 1 ? candidates[0].id : ''),
            );
            choice.input.required = true;
            selected[key] = choice.input;
            matching.append(choice.box);
        }
        const calculate = node('button', 'Calculate road distance');
        calculate.type = 'submit';
        calculate.disabled = !complete;
        matching.append(calculate);
        matching.addEventListener('change', onDirty);
        matching.addEventListener('submit', async (event) => {
            event.preventDefault();
            if (!matching.reportValidity()) return;
            calculate.disabled = true;
            calculate.textContent = 'Calculating distance…';
            try {
                await calculateDistance(
                    Object.fromEntries(
                        Object.entries(selected).map(([key, input]) => [
                            key,
                            input.value,
                        ]),
                    ),
                );
            } catch (error) {
                message(error.message, true);
            } finally {
                calculate.disabled = !complete;
                calculate.textContent = 'Calculate road distance';
            }
        });
        editor.append(matching);
    }
    container.append(editor);
}

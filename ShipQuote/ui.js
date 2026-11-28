let fieldSequence = 0;
export function node(tag, text, className) {
    const item = document.createElement(tag);
    if (text != null) item.textContent = text;
    if (className) item.className = className;
    return item;
}
export function message(text = "", error = false) { document.getElementById("message").textContent = text; document.getElementById("message").className = error ? "error" : ""; }
export function select(label, options, value = "") {
    const input = document.createElement("select");
    input.setAttribute("aria-label", label);
    for (const [id, text] of options) { const option = node("option", text); option.value = id; input.append(option); }
    input.value = value;
    const box = node("label", label); box.append(input);
    return {box, input};
}
export function information(label, text, id = "") {
    const info = node("details", null, "field-help"), icon = node("summary", "!");
    icon.setAttribute("aria-label", `About ${label}`); icon.title = text;
    const tip = node("span", text, "field-tip"); if (id) tip.id = id;
    info.append(icon, tip);
    info.addEventListener("keydown", event => { if (event.key === "Escape") { info.open = false; icon.focus(); } });
    info.addEventListener("focusout", event => { if (!info.contains(event.relatedTarget)) info.open = false; });
    return info;
}
export function field(label, value = "", type = "text", help = "") {
    const input = document.createElement(type === "textarea" ? "textarea" : "input");
    if (type !== "textarea") input.type = type;
    input.value = value == null ? "" : String(value);
    let box;
    if (help) {
        input.id = `field-${++fieldSequence}`;
        const heading = node("div", null, "field-heading"), title = node("label", label);
        title.htmlFor = input.id;
        const helpId = `${input.id}-help`, info = information(label, help, helpId);
        input.setAttribute("aria-describedby", helpId);
        heading.append(info, title);
        box = node("div", null, "form-field"); box.append(heading, input);
    } else { box = node("label", label); box.append(input); }
    return {box, input};
}

export function button(label, callback, secondary = false) {
    const item = node("button", label, secondary ? "secondary" : ""); item.type = "button";
    item.addEventListener("click", async () => {
        item.disabled = true; message();
        try { await callback(); } catch (error) { message(error.message, true); }
        finally { if (item.isConnected) item.disabled = item.dataset.unavailable === "true"; }
    });
    return item;
}

export function readable(value) {
    if (value === null) return "Not specified";
    if (typeof value === "string") return value;
    if (Array.isArray(value)) return value.join("\n");
    if ("amount" in value) return `${value.amount} ${value.unit}`;
    if ("values" in value) return `${value.values.join(" × ")} ${value.unit} (${value.axis_order === "unspecified" ? "axes unspecified" : "length × width × height"})`;
    return `${value.start || "unspecified"} to ${value.end || "unspecified"}`;
}

export function setupHistory() {
    const panel = document.getElementById('history-sidebar');
    const layout = document.getElementById('workspace-layout');
    const toggle = document.getElementById('history-toggle');
    const collapse = document.getElementById('close-history');
    const desktop = window.matchMedia('(min-width: 801px)');
    function setCollapsed(collapsed) {
        layout.classList.toggle('sidebar-collapsed',collapsed);
        panel.hidden = collapsed;
        for (const control of [toggle,collapse]) control.setAttribute('aria-expanded',String(!collapsed));
    }
    function open() { setCollapsed(false); (panel.querySelector('nav button') || collapse).focus(); }
    function close() { setCollapsed(true); toggle.focus(); }
    toggle.addEventListener('click',()=>panel.hidden ? open() : close());
    collapse.addEventListener('click',close);
    desktop.addEventListener('change',()=>setCollapsed(!desktop.matches));
    setCollapsed(!desktop.matches);
    return {open,close,select:()=>{if(!desktop.matches)close();}};
}

document.addEventListener("pointerdown", event => {
    for (const help of document.querySelectorAll(".field-help[open]")) if (!help.contains(event.target)) help.open = false;
});

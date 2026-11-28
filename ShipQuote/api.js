let csrf = "";

export async function api(path, {method = "GET", body, ...options} = {}) {
    const headers = new Headers(options.headers);
    if (csrf && method !== "GET") headers.set("X-CSRF-Token", csrf);
    if (body && !(body instanceof FormData)) {
        headers.set("Content-Type", "application/json");
        body = JSON.stringify(body);
    }
    const response = await fetch(`/api${path}`, {method, body, ...options, headers, credentials: "same-origin"});
    const data = await response.json();
    if (!response.ok) {
        const error = new Error(typeof data.detail === "string" ? data.detail : "Check the supplied fields.");
        error.status = response.status;
        throw error;
    }
    if (data.csrf) csrf = data.csrf;
    return data;
}

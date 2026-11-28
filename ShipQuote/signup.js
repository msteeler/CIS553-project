import {api} from "./api.js";
const form = document.getElementById("signupForm");
const message = document.getElementById("signup-message");
form.addEventListener("submit", async event => {
    event.preventDefault();
    if (form.password.value !== form.confirmPassword.value) {
        message.textContent = "Passwords do not match.";
        return;
    }
    const button = form.querySelector("button");
    button.disabled = true;
    try {
        const user = await api("/auth/register", {method: "POST", body: {username: form.username.value, password: form.password.value, role: form.accountType.value}});
        window.location.assign(user.role === "vendor" ? "./contractor.html" : "./dashboard.html");
    } catch (error) { message.textContent = error.message; }
    finally { button.disabled = false; }
});

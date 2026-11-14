const loginForm = document.getElementById("login-container");
const usernameInput = document.getElementById("login-username");
const passwordInput = document.getElementById("login-password");
const loginMessage = document.getElementById("login-message");

if (loginForm) {
    loginForm.addEventListener("submit", (event) => {
        event.preventDefault();

        const username = usernameInput.value.trim();
        if (!username || !passwordInput.value.trim()) {
            loginMessage.textContent = "Please enter both a username and password.";
            return;
        }

        localStorage.setItem("shipquote.username", username);
        window.location.href = "profile.html";
    });
}

function displaySavedUsername() {
    const username = localStorage.getItem("shipquote.username") || "";
    document.querySelectorAll("[data-username]").forEach((element) => {
        element.textContent = username;
    });
    document.querySelectorAll("[data-profile-greeting]").forEach((element) => {
        element.textContent = username ? `Hello, ${username}!` : "Hello!";
    });
}

displaySavedUsername();

const headerMount = document.querySelector("[data-site-header]");
if (headerMount) {
    fetch("header.html")
        .then((response) => {
            if (!response.ok) {
                throw new Error(`Header request failed: ${response.status}`);
            }
            return response.text();
        })
        .then((headerMarkup) => {
            headerMount.outerHTML = headerMarkup;
            displaySavedUsername();
        })
        .catch((error) => {
            console.error("Unable to load the shared header.", error);
        });
}
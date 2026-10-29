const loginForm = document.getElementById("login-container");
const usernameInput = document.getElementById("login-username");
const passwordInput = document.getElementById("login-password");
const loginMessage = document.getElementById("login-message");

loginForm.addEventListener("submit", (event) => {
    event.preventDefault();

    if (!usernameInput.value.trim() || !passwordInput.value.trim()) {
        loginMessage.textContent = "Please enter both a username and password.";
        return;
    }

    loginMessage.textContent = "Login successful.";
});
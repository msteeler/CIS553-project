import { api } from './api.js';
const form = document.getElementById('login-container');
const message = document.getElementById('login-message');
form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const button = document.getElementById('enter-btn');
    button.disabled = true;
    try {
        const user = await api('/auth/login', {
            method: 'POST',
            body: {
                username: document.getElementById('login-username').value,
                password: document.getElementById('login-password').value,
            },
        });
        window.location.assign(
            {
                admin: './admin.html',
                vendor: './contractor.html',
                analyst: '/dashboard.html',
            }[user.role],
        );
    } catch (error) {
        message.textContent = error.message;
    } finally {
        button.disabled = false;
    }
});
document
    .getElementById('signup-btn')
    .addEventListener('click', () => window.location.assign('./signup.html'));

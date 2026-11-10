/*
========================================
ShipQuote Sign-Up Form Validation
========================================
*/

// Find the sign-up form using its HTML ID
const form = document.getElementById("signupForm");

// Listen for the form submission
form.addEventListener("submit", function(event) {

    // Prevent the browser from submitting the form
    event.preventDefault();

    // Get the passwords entered by the user
    const password = document.getElementById("password").value;
    const confirmPassword = document.getElementById("confirmPassword").value;

    // Check whether both passwords match
    if (password !== confirmPassword) {
        alert("Passwords do not match!");
        return;
    }

    // Display a message when validation passes
    alert("ShipQuote form validation successful!");

});

const loginForm = document.getElementById("login-container");
const usernameInput = document.getElementById("login-username");
const passwordInput = document.getElementById("login-password");
const loginMessage = document.getElementById("login-message");
const signupForm = document.getElementById("signupForm");
const signupMessage = document.getElementById("signup-message");
// Browser-only demo storage is inspectable and editable through DevTools.
// TODO: Look into fixing this if we have more time! (I went this route because it's a whole lot less complicated.)
const accountStorageKey = "shipquote.accounts";
const profileCookieName = "shipquote.profile";
const passwordHashIterations = 310000;

function getAccounts() {
    const accounts = JSON.parse(localStorage.getItem(accountStorageKey) || "[]");
    if (!Array.isArray(accounts)) {
        throw new Error("Saved account data is invalid.");
    }
    return accounts;
}

function encodeBytes(bytes) {
    return btoa(String.fromCharCode(...bytes));
}

async function hashPassword(password, salt) {
    const key = await crypto.subtle.importKey(
        "raw",
        new TextEncoder().encode(password),
        "PBKDF2",
        false,
        ["deriveBits"]
    );
    const hash = await crypto.subtle.deriveBits(
        {
            name: "PBKDF2",
            salt,
            iterations: passwordHashIterations,
            hash: "SHA-256",
        },
        key,
        256
    );
    return encodeBytes(new Uint8Array(hash));
}

function saveProfileCookie(profile) {
    const secure = window.location.protocol === "https:" ? "; Secure" : "";
    document.cookie = `${profileCookieName}=${encodeURIComponent(JSON.stringify(profile))}; Path=/; Max-Age=604800; SameSite=Strict${secure}`;
}

function getProfileFromCookie() {
    const cookie = document.cookie
        .split("; ")
        .find((part) => part.startsWith(`${profileCookieName}=`));
    if (!cookie) {
        return null;
    }

    try {
        return JSON.parse(decodeURIComponent(cookie.slice(profileCookieName.length + 1)));
    } catch (error) {
        console.error("Unable to read the saved profile cookie.", error);
        return null;
    }
}

// TODO: More user account settings:
/* 
    - if user is logged in and accesses signup/login, redirect them to their profile
    - if user isn't logged in and accesses anything besides signup/login, redirect them to login
    - if username is the same as another user in the system, sign up should be rejected
*/
if (signupForm) {
    signupForm.addEventListener("submit", async (event) => {
        event.preventDefault();

        const username = document.getElementById("username").value.trim();
        const fullName = document.getElementById("fullName").value.trim();
        const email = document.getElementById("email").value.trim();
        const passwordInput = document.getElementById("password");
        const confirmPasswordInput = document.getElementById("confirmPassword");
        const submitButton = signupForm.querySelector('button[type="submit"]');

        if (passwordInput.value !== confirmPasswordInput.value) {
            signupMessage.textContent = "Passwords do not match.";
            passwordInput.value = "";
            confirmPasswordInput.value = "";
            return;
        }

        submitButton.disabled = true;
        try {
            const accounts = getAccounts();
            if (accounts.some((account) => account.username.toLowerCase() === username.toLowerCase())) {
                signupMessage.textContent = "That username is already in use.";
                return;
            }

            const salt = crypto.getRandomValues(new Uint8Array(16));
            const account = {
                username,
                fullName,
                email,
                accountType: document.getElementById("accountType").value,
                passwordSalt: encodeBytes(salt),
                passwordHash: await hashPassword(passwordInput.value, salt),
            };
            accounts.push(account);
            localStorage.setItem(accountStorageKey, JSON.stringify(accounts));
            saveProfileCookie({ username: account.username, fullName: account.fullName });
            window.location.href = "profile.html";
        } catch (error) {
            console.error("Unable to create account.", error);
            signupMessage.textContent = "Unable to create your account. Please try again.";
        } finally {
            passwordInput.value = "";
            confirmPasswordInput.value = "";
            submitButton.disabled = false;
        }
    });
}

if (loginForm) {
    loginForm.addEventListener("submit", async (event) => {
        event.preventDefault();

        const username = usernameInput.value.trim();
        if (!username || !passwordInput.value) {
            loginMessage.textContent = "Please enter both a username and password.";
            return;
        }

        try {
            const account = getAccounts().find(
                (savedAccount) => savedAccount.username.toLowerCase() === username.toLowerCase()
            );
            const salt = account ? Uint8Array.from(atob(account.passwordSalt), (byte) => byte.charCodeAt(0)) : null;
            const passwordHash = account ? await hashPassword(passwordInput.value, salt) : "";

            if (!account || passwordHash !== account.passwordHash) {
                loginMessage.textContent = "Invalid username or password.";
                return;
            }

            saveProfileCookie({ username: account.username, fullName: account.fullName });
            window.location.href = "profile.html";
        } catch (error) {
            console.error("Unable to log in.", error);
            loginMessage.textContent = "Unable to log in. Please try again.";
        } finally {
            passwordInput.value = "";
        }
    });
}

const signupButton = document.getElementById("signup-btn");
if (signupButton) {
    signupButton.addEventListener("click", () => {
        window.location.href = "signup.html";
    });
}

function displaySavedProfile() {
    const profile = getProfileFromCookie();
    document.querySelectorAll("[data-username]").forEach((element) => {
        element.textContent = profile?.username || "";
    });
    document.querySelectorAll("[data-profile-greeting]").forEach((element) => {
        element.textContent = profile?.username ? `Hello, ${profile.username}!` : "Hello!";
    });
    document.querySelectorAll("[data-full-name]").forEach((element) => {
        element.textContent = profile?.fullName || "";
    });
}

displaySavedProfile();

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
            displaySavedProfile();
        })
        .catch((error) => {
            console.error("Unable to load the shared header.", error);
        });
}

const profileRfqList = document.querySelector("[data-profile-rfq-list]");
const profileRfqStorageKey = "shipquote.rfqs";
const createRfqButton = document.getElementById("create-rfq-button");
const profileRfqEmpty = document.querySelector("[data-profile-rfq-empty]");

function getUserRfqStorageKey(username = getProfileFromCookie()?.username) {
    if (!username) {
        return null;
    }
    return `${profileRfqStorageKey}:${encodeURIComponent(username.toLowerCase())}`;
}

function getCurrentUserRfqs() {
    const storageKey = getUserRfqStorageKey();
    const rfqs = storageKey ? JSON.parse(localStorage.getItem(storageKey) || "[]") : [];
    if (!Array.isArray(rfqs)) {
        throw new Error("Saved RFQ data is invalid.");
    }
    return rfqs;
}

function renderProfileRfqs() {
    if (!profileRfqList) {
        return;
    }

    profileRfqList.querySelectorAll("[data-saved-rfq]").forEach((entry) => {
        entry.remove();
    });

    try {
        const savedRfqs = getCurrentUserRfqs();
        savedRfqs.forEach((rfq) => {
            const entry = document.createElement("div");
            entry.className = "profile-rfq-entry";
            entry.setAttribute("data-saved-rfq", "");
            entry.dataset.rfqId = rfq.id;

            const info = document.createElement("div");
            info.className = "profile-rfq-info";

            const title = document.createElement("h3");
            title.className = "profile-rfq-title";
            title.textContent = rfq.title;

            const status = document.createElement("p");
            status.className = "profile-rfq-status";
            status.textContent = rfq.status || "In Progress";

            const editButton = document.createElement("button");
            editButton.className = "profile-rfq-btn";
            editButton.type = "button";
            editButton.textContent = "Edit";

            const deleteButton = document.createElement("button");
            deleteButton.className = "profile-rfq-delete-btn";
            deleteButton.type = "button";
            deleteButton.setAttribute("aria-label", `Delete ${rfq.title}`);
            const deleteIcon = document.createElement("img");
            deleteIcon.src = "../ShipQuote-assets/trash-icon.png";
            deleteIcon.alt = "";
            deleteIcon.setAttribute("aria-hidden", "true");
            deleteButton.append(deleteIcon);

            const actions = document.createElement("div");
            actions.className = "profile-rfq-actions";
            actions.append(editButton, deleteButton);

            info.append(title, status);
            entry.append(info, actions);
            profileRfqList.append(entry);
        });
        if (profileRfqEmpty) {
            profileRfqEmpty.hidden = savedRfqs.length > 0;
        }
    } catch (error) {
        console.error("Unable to load the user's RFQs.", error);
        if (profileRfqEmpty) {
            profileRfqEmpty.textContent = "Unable to load your RFQs.";
            profileRfqEmpty.hidden = false;
        }
    }
}

function createRFQ() {
    window.location.href = "create-rfq.html";
}

if (createRfqButton) {
    createRfqButton.addEventListener("click", createRFQ);
}

if (profileRfqList) {
    profileRfqList.addEventListener("click", (event) => {
        const deleteButton = event.target.closest(".profile-rfq-delete-btn");
        if (deleteButton) {
            const entry = deleteButton.closest(".profile-rfq-entry");
            const storageKey = getUserRfqStorageKey();
            if (entry.hasAttribute("data-saved-rfq") && storageKey) {
                try {
                    const savedRfqs = getCurrentUserRfqs().filter((rfq) => rfq.id !== entry.dataset.rfqId);
                    localStorage.setItem(storageKey, JSON.stringify(savedRfqs));
                    renderProfileRfqs();
                } catch (error) {
                    console.error("Unable to delete the RFQ.", error);
                }
            }
        } else if (event.target.closest(".profile-rfq-btn")) {
            window.location.href = "edit-rfq.html";
        }
    });
}

renderProfileRfqs();

async function loadRfqPipeline() {
    const pipeline = document.querySelector("[data-rfq-pipeline]");
    if (!pipeline) {
        return;
    }

    const modules = ["create-rfq-pipeline/create-rfq-describe.html"];
    for (const modulePath of modules) {
        const response = await fetch(modulePath);
        if (!response.ok) {
            throw new Error(`Unable to load ${modulePath}: ${response.status}`);
        }
        pipeline.insertAdjacentHTML("beforeend", await response.text());
    }

    const form = document.getElementById("rfq-describe-form");
    const uploadButton = document.getElementById("rfq-upload-btn");
    const fileInput = document.getElementById("rfq-pdf-files");
    const fileNames = document.querySelector("[data-rfq-upload-files]");
    const formMessage = document.querySelector("[data-rfq-form-message]");

    uploadButton.addEventListener("click", () => fileInput.click());
    fileInput.addEventListener("change", () => {
        const files = Array.from(fileInput.files);
        const invalidFile = files.find((file) =>
            file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")
        );
        if (invalidFile) {
            fileInput.value = "";
            fileNames.textContent = "";
            formMessage.textContent = "Please select PDF documents only.";
            return;
        }
        fileNames.textContent = files.length
            ? `Selected: ${files.map((file) => file.name).join(", ")}`
            : "";
        formMessage.textContent = "";
    });

    form.addEventListener("submit", (event) => {
        event.preventDefault();
        const profile = getProfileFromCookie();
        const storageKey = getUserRfqStorageKey(profile?.username);
        if (!storageKey) {
            formMessage.textContent = "Please log in before creating an RFQ.";
            return;
        }

        try {
            const savedRfqs = getCurrentUserRfqs();
            const rfq = {
                id: crypto.randomUUID(),
                title: document.getElementById("rfq-title").value.trim(),
                description: document.getElementById("rfq-description").value.trim(),
                status: "In Progress",
                documents: Array.from(fileInput.files, (file) => ({
                    name: file.name,
                    size: file.size,
                })),
                createdAt: new Date().toISOString(),
            };
            savedRfqs.push(rfq);
            localStorage.setItem(storageKey, JSON.stringify(savedRfqs));
            window.location.href = "profile.html";
        } catch (error) {
            console.error("Unable to save the RFQ.", error);
            formMessage.textContent = "Unable to save your RFQ. Please try again.";
        }
    });
}

loadRfqPipeline().catch((error) => {
    console.error("Unable to initialize the RFQ pipeline.", error);
    const pipeline = document.querySelector("[data-rfq-pipeline]");
    if (pipeline) {
        pipeline.textContent = "Unable to load the RFQ form. Please try again later.";
    }

       

});

 // ========================================
    // REVIEW RFQ PAGE
    // ========================================

    // Read the information passed in the URL.
    const reviewUrlParams = new URLSearchParams(window.location.search);

    // Get the ID of the selected RFQ.
    const selectedRfqId = reviewUrlParams.get("id");

    // Display the selected RFQ ID in the console.
    console.log("Selected RFQ ID:", selectedRfqId);


// ========================================
// DISPLAY SELECTED RFQ
// ========================================

function displayReviewRfq(rfq) {

    // Find the RFQ title on the Review page.
    const titleElement = document.getElementById("review-rfq-title");

    // Only run this function on the Review RFQ page.
    if (!titleElement || !rfq) {
        return;
    }

    // Display the selected RFQ information.
    titleElement.textContent = rfq.title;

    document.getElementById("review-rfq-description").textContent =
        rfq.description;

    document.getElementById("review-rfq-agency").textContent =
        rfq.agency;

    document.getElementById("review-rfq-subtier").textContent =
        rfq.subtier;

    document.getElementById("review-rfq-office").textContent =
        rfq.office;

    document.getElementById("review-rfq-response-date").textContent =
        rfq.responseDate;

    document.getElementById("review-rfq-notice-type").textContent =
        rfq.noticeType;

    document.getElementById("review-rfq-updated-date").textContent =
        rfq.updatedDate;

    document.getElementById("review-rfq-published-date").textContent =
        rfq.publishedDate;
}

function getSelectedReviewRfq(rfqId, rfqList) {

    // Search the RFQ list for the matching ID.
    const selectedRfq = rfqList.find((rfq) => {
        return String(rfq.id) === String(rfqId);
    });

    // Return the matching RFQ.
    return selectedRfq;
}


// ========================================
// LOAD SELECTED RFQ ON REVIEW PAGE
// ========================================

function loadSelectedReviewRfq(rfqList) {

    // Check whether we are on the Review RFQ page.
    const reviewTitle = document.getElementById("review-rfq-title");

    if (!reviewTitle) {
        return;
    }

    // Get the RFQ ID from the URL.
    const urlParams = new URLSearchParams(window.location.search);
    const rfqId = urlParams.get("id");

    // Make sure an RFQ ID was provided.
    if (!rfqId) {
        console.log("No RFQ ID was provided.");
        return;
    }

    // Find the RFQ matching the selected ID.
    const selectedRfq = getSelectedReviewRfq(rfqId, rfqList);

    // Display the selected RFQ.
    if (selectedRfq) {
        displayReviewRfq(selectedRfq);
    } else {
        console.log("RFQ not found:", rfqId);
    }
}


// ========================================
// TEMPORARY RFQ DATA FOR TESTING
// ========================================

const testReviewRfqs = [
    {
        id: "marine-engine",
        title: "Marine Engine Replacement Parts",
        description: "Supply replacement engine components.",
        agency: "Department of the Navy",
        subtier: "Naval Sea Systems Command",
        office: "Fleet Readiness Center",
        responseDate: "December 18, 2026",
        noticeType: "Solicitation",
        updatedDate: "November 3, 2026",
        publishedDate: "October 28, 2026"
    },
    {
        id: "shipping-services",
        title: "Shipping Services",
        description: "Transport equipment from Detroit to Chicago.",
        agency: "Department of Transportation",
        subtier: "Federal Highway Administration",
        office: "Transportation Services",
        responseDate: "December 20, 2026",
        noticeType: "Solicitation",
        updatedDate: "November 15, 2026",
        publishedDate: "November 10, 2026"
    }
];

// Run the test only on the Review RFQ page.
if (document.getElementById("review-rfq-title")) {
    loadSelectedReviewRfq(testReviewRfqs);
}




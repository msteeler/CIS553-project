const loginForm = document.getElementById("login-container");
const usernameInput = document.getElementById("login-username");
const passwordInput = document.getElementById("login-password");
const loginMessage = document.getElementById("login-message");
const signupForm = document.getElementById("signupForm");
const signupMessage = document.getElementById("signup-message");

const storageKeys = {
    accounts: "shipquote.accounts",
    rfqs: "shipquote.rfqs",
};
const profileCookieName = "shipquote.profile";
const passwordHashIterations = 310000;

function readStoredJson(key, fallback) {
    const rawValue = localStorage.getItem(key);
    if (rawValue === null) {
        return fallback;
    }
    return JSON.parse(rawValue);
}

function writeStoredJson(key, value) {
    localStorage.setItem(key, JSON.stringify(value));
}

function getAccounts() {
    const accounts = readStoredJson(storageKeys.accounts, []);
    return accounts;
}

function saveAccounts(accounts) {
    writeStoredJson(storageKeys.accounts, accounts);
}

function encodeBytes(bytes) {
    return btoa(String.fromCharCode(...bytes));
}

async function hashPassword(password, salt) {
    const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveBits"]);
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
    const cookie = document.cookie.split("; ").find((part) => part.startsWith(`${profileCookieName}=`));
    if (!cookie) return null;

    try {
        return JSON.parse(decodeURIComponent(cookie.slice(profileCookieName.length + 1)));
    } catch (error) {
        console.error("Unable to read the saved profile cookie", error);
        return null;
    }
}

function getUserRfqStorageKey(username = getProfileFromCookie()?.username) {
    if (!username) return null;
    return `${storageKeys.rfqs}:${encodeURIComponent(username.toLowerCase())}`;
}

function getCurrentUserRfqs() {
    const storageKey = getUserRfqStorageKey();
    if (!storageKey) {
        return [];
    }
    const rfqs = readStoredJson(storageKey, []);
    return rfqs;
}

function saveCurrentUserRfqs(rfqs, username = getProfileFromCookie()?.username) {
    const storageKey = getUserRfqStorageKey(username);
    if (!storageKey) throw new Error("Error: No user is logged in");
    writeStoredJson(storageKey, rfqs);
}

if (signupForm) {
    signupForm.addEventListener("submit", async (event) => {
        event.preventDefault();

        const username = document.getElementById("username").value.trim();
        const fullName = document.getElementById("fullName").value.trim();
        const email = document.getElementById("email").value.trim();
        const signupPasswordInput = document.getElementById("password");
        const confirmPasswordInput = document.getElementById("confirmPassword");
        const submitButton = signupForm.querySelector('button[type="submit"]');

        if (signupPasswordInput.value !== confirmPasswordInput.value) {
            signupMessage.textContent = "Passwords do not match.";
            signupPasswordInput.value = "";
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
                passwordHash: await hashPassword(signupPasswordInput.value, salt),
            };
            accounts.push(account);
            saveAccounts(accounts);
            saveProfileCookie({ username: account.username, fullName: account.fullName });
            window.location.href = "profile.html";
        } catch (error) {
            console.error("Unable to create account.", error);
            signupMessage.textContent = "Unable to create your account. Please try again.";
        } finally {
            signupPasswordInput.value = "";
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

const signupNavigationButton = document.getElementById("login-signup-btn");
if (signupNavigationButton) {
    signupNavigationButton.addEventListener("click", (event) => {
        if (signupNavigationButton.tagName === "BUTTON" && signupNavigationButton.type !== "button") {
            event.preventDefault();
        }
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
            console.error("Unable to load the shared header", error);
        });
}

const profileRfqList = document.querySelector("[data-profile-rfq-list]");
const createRfqButton = document.getElementById("create-rfq-button");
const profileRfqEmpty = document.querySelector("[data-profile-rfq-empty]");

function renderProfileRfqs() {
    if (!profileRfqList) return;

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
            if (entry && entry.hasAttribute("data-saved-rfq")) {
                try {
                    const savedRfqs = getCurrentUserRfqs().filter((rfq) => rfq.id !== entry.dataset.rfqId);
                    saveCurrentUserRfqs(savedRfqs);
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
    if (!pipeline) return;

    const modules = ["create-rfq-pipeline/create-rfq-describe.html"];
    for (const modulePath of modules) {
        const response = await fetch(modulePath);
        if (!response.ok) throw new Error(`Unable to load ${modulePath}: ${response.status}`);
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
        if (!profile?.username) {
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
            saveCurrentUserRfqs(savedRfqs, profile.username);
            window.location.href = "profile.html";
        } catch (error) {
            console.error("Unable to save the RFQ.", error);
            formMessage.textContent = "Unable to save your RFQ. Please try again.";
        }
    });
}

loadRfqPipeline().catch((error) => {
    const pipeline = document.querySelector("[data-rfq-pipeline]");
    if (pipeline) {
        pipeline.textContent = "Unable to load the RFQ form. Please try again later.";
    }
});
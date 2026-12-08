// Keep the one-time value in this document while Django translates the receipt.
const receipt = document.querySelector("[data-receipt-url]");
history.replaceState(history.state, "", receipt.dataset.receiptUrl);

document.addEventListener("submit", async (event) => {
    const form = event.target;
    const secret = document.getElementById("secret")?.value;
    if (!secret || !form.matches(".language-selector") || !event.submitter) return;
    event.preventDefault();
    if (form.getAttribute("aria-busy") === "true") return;
    form.setAttribute("aria-busy", "true");

    try {
        const response = await fetch(form.action, {
            method: "POST",
            body: new FormData(form, event.submitter),
            credentials: "same-origin",
        });
        if (!response.ok) throw new Error();
        const page = new DOMParser().parseFromString(await response.text(), "text/html");
        if (!page.querySelector("[data-receipt-url]")) throw new Error();
        page.getElementById("secret").value = secret;
        page.getElementById("one-time-key").hidden = false;
        page.getElementById("issued-prefix").hidden = true;
        document.documentElement.lang = page.documentElement.lang;
        document.title = page.title;
        document.body.replaceChildren(...page.body.childNodes);
        document.querySelector('.language-selector [aria-pressed="true"]').focus();
    } catch {
        form.removeAttribute("aria-busy");
        document.getElementById("language-error").hidden = false;
    }
});

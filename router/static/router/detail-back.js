const backLink = document.getElementById("detail-back");
const referrer = document.referrer ? new URL(document.referrer) : null;
const fromConsole = referrer?.origin === location.origin && referrer.pathname.startsWith("/console/");
const savedBack = history.state?.detailBack;
const back = savedBack ?? (fromConsole ? { url: referrer.href, hasHistory: history.length > 1 } : null);

if (back) {
    backLink.href = back.url;
    if (!savedBack) {
        history.replaceState({ ...history.state, detailBack: back }, "");
    }

    backLink.addEventListener("click", (event) => {
        if (!back.hasHistory || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
            return;
        }
        event.preventDefault();
        history.back();
    });
}

// Reload the current GET after setting Django's cookie. This keeps the detail's
// history entry, including the filtered list or report its Back link returns to.
const selector = document.querySelector(".language-selector");
let useNativeSubmission = false;
selector.addEventListener("submit", async (event) => {
    const submitter = event.submitter;
    if (!submitter || useNativeSubmission) return;
    event.preventDefault();
    if (selector.getAttribute("aria-busy") === "true") return;
    selector.setAttribute("aria-busy", "true");
    try {
        const data = new FormData(selector, submitter);
        data.delete("next");
        const result = await fetch(selector.action, {
            method: "POST", body: data, headers: { Accept: "application/json" },
        });
        if (result.status !== 204) throw new Error();
        location.reload();
    } catch {
        useNativeSubmission = true;
        selector.requestSubmit(submitter);
    }
});

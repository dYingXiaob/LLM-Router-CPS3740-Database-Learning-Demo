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

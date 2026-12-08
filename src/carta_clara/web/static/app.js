// Form behaviour on top of HTMX. It lives in a file because the Content-Security-Policy
// blocks inline handlers (`hx-on`). Without JavaScript the form still works.
(() => {
  const networkError = document.getElementById("fallo-red");
  const result = document.getElementById("resultado");
  const submit = document.querySelector(".letter-form button[type=submit]");
  if (!networkError || !result || !submit) return;

  document.body.addEventListener("htmx:beforeRequest", () => {
    networkError.hidden = true;
    // The waiting screen takes the place of the page, from the top.
    window.scrollTo(0, 0);
  });
  // Not `afterSwap`: HTMX swaps the answer in before it removes the waiting screen.
  // `focus` alone may centre a long result and leave the verdict above the screen.
  document.body.addEventListener("htmx:afterSettle", () => {
    result.focus({ preventScroll: true });
    result.scrollIntoView();
  });
  // No answer, or one without a view. The form is back: focus the button, next to the message.
  document.body.addEventListener("htmx:afterRequest", (event) => {
    if (event.detail.successful) return;
    networkError.hidden = false;
    submit.focus();
    // After an immediate failure the button never lost the focus, so `focus` does not scroll.
    submit.scrollIntoView({ block: "center" });
  });
})();

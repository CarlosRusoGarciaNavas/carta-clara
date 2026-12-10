// Form behaviour on top of HTMX. It lives in a file because the Content-Security-Policy
// blocks inline handlers (`hx-on`). Without JavaScript the form still works.
(() => {
  // The buttons of an error card are links to a field of the form. Jumping to an anchor does
  // not always move the focus there: this does, so the next key lands in the field. For the
  // file field it also opens the file picker, which «Probar con otro archivo» promises (#111):
  // still inside the click, or the browser refuses to open it.
  document.addEventListener("click", (event) => {
    const link = event.target.closest?.("a[data-focus-field]");
    const field = link && document.getElementById(link.dataset.focusField);
    if (!field) return;
    event.preventDefault();
    field.focus({ preventScroll: true });
    (field.closest(".dropzone") ?? field).scrollIntoView({ block: "center" });
    if (field.type !== "file") return;
    try {
      if (field.showPicker) field.showPicker();
      else field.click();
    } catch {
      // Refused by the browser: the field has the focus, one more key opens it.
    }
  });

  // «De la carta a la respuesta» (#110): its animation waits until the figure is on screen, or it
  // would play below the fold, unseen. Without the script, or without `IntersectionObserver`, it
  // is never paused: it plays on load. A low threshold, so that a figure taller than the screen
  // still starts.
  const figure = document.querySelector(".example-figure");
  if (figure && "IntersectionObserver" in window) {
    figure.classList.add("is-paused");
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        figure.classList.remove("is-paused");
        observer.disconnect();
      },
      { threshold: 0.1 },
    );
    observer.observe(figure);
  }

  const networkError = document.getElementById("fallo-red");
  const result = document.getElementById("resultado");
  const submit = document.querySelector(".letter-form button[type=submit]");
  const slowNotice = document.getElementById("espera-larga");
  if (!networkError || !result || !submit || !slowNotice) return;

  // A notice when the answer takes longer than usual (#119). Writing text into an empty status
  // region is announced reliably; a change made only with CSS is not. Timed, not real progress.
  const SLOW_AFTER_MS = 20000;
  let slowTimer;
  const resetSlowNotice = () => {
    clearTimeout(slowTimer);
    slowNotice.textContent = "";
  };

  document.body.addEventListener("htmx:beforeRequest", () => {
    resetSlowNotice();
    slowTimer = setTimeout(() => {
      slowNotice.textContent = slowNotice.dataset.message;
    }, SLOW_AFTER_MS);
    networkError.hidden = true;
    // A failed request swaps nothing in: the result of the previous letter would come back
    // under the form, which now holds another letter, and be taken for its result.
    result.replaceChildren();
    // The waiting screen takes the place of the page, from the top.
    window.scrollTo(0, 0);
  });
  // Not `afterSwap`: HTMX swaps the answer in before it removes the waiting screen. The
  // stylesheet keeps that screen until now (`htmx-settling`), so the form never flashes (#110).
  // `focus` alone may centre a long result and leave the verdict above the screen.
  document.body.addEventListener("htmx:afterSettle", () => {
    result.focus({ preventScroll: true });
    result.scrollIntoView();
  });
  // No answer, or one without a view. The form is back: focus the button, next to the message.
  document.body.addEventListener("htmx:afterRequest", (event) => {
    resetSlowNotice();
    if (event.detail.successful) return;
    networkError.hidden = false;
    submit.focus();
    // After an immediate failure the button never lost the focus, so `focus` does not scroll.
    submit.scrollIntoView({ block: "center" });
  });
})();

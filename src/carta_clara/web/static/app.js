// Form behaviour on top of HTMX. It lives in a file because the Content-Security-Policy
// blocks inline handlers (`hx-on`). Without JavaScript the form still works.
(() => {
  const networkError = document.getElementById("fallo-red");
  const result = document.getElementById("resultado");
  if (!networkError || !result) return;

  const showNetworkError = (visible) => () => { networkError.hidden = !visible; };
  document.body.addEventListener("htmx:beforeRequest", showNetworkError(false));
  document.body.addEventListener("htmx:responseError", showNetworkError(true));
  document.body.addEventListener("htmx:sendError", showNetworkError(true));
  document.body.addEventListener("htmx:afterSwap", () => result.focus());
})();

// «Copiar resumen», «Imprimir» and, on mobile, «Compartir» (#68). Progressive enhancement:
// the buttons are created here, so without JavaScript there are none. The text comes from the
// `<template data-summary>` the server renders with the result (`summary.py`): never from the
// page, so «Tu carta» and its dialog never get into it. Nothing is sent to the server.
(() => {
  const SVG = "http://www.w3.org/2000/svg";
  const CONFIRM_MS = 2000;

  const summary = () => document.querySelector("template[data-summary]")?.content.textContent.trim() ?? "";

  const button = (label, className) => {
    const node = document.createElement("button");
    node.type = "button";
    node.className = `btn btn-small btn-verdict ${className}`;
    node.textContent = label;
    return node;
  };

  // The arrow out of a tray of the mockup (`Movil-Resultado.dc.html`).
  const shareIcon = () => {
    const svg = document.createElementNS(SVG, "svg");
    for (const [name, value] of Object.entries({ "aria-hidden": "true", width: "20", height: "20", viewBox: "0 0 24 24", fill: "none" })) {
      svg.setAttribute(name, value);
    }
    for (const d of ["M12 3v12M12 3L8 7m4-4l4 4", "M5 12v7a2 2 0 002 2h10a2 2 0 002-2v-7"]) {
      const path = document.createElementNS(SVG, "path");
      for (const [name, value] of Object.entries({ d, stroke: "currentColor", "stroke-width": "1.9", "stroke-linecap": "round", "stroke-linejoin": "round" })) {
        path.setAttribute(name, value);
      }
      svg.append(path);
    }
    return svg;
  };

  const enhance = () => {
    const slot = document.querySelector('[data-slot="copiar-imprimir"]');
    if (!slot || slot.childElementCount || !summary()) return;
    const copy = button("Copiar resumen", "action-desktop");
    copy.dataset.summaryAction = "copiar";
    const print = button("Imprimir", "action-desktop");
    print.dataset.summaryAction = "imprimir";
    const share = button("", "btn-icon action-mobile");
    share.dataset.summaryAction = "compartir";
    share.setAttribute("aria-label", "Compartir o copiar resumen");
    share.append(shareIcon());
    // Announces the outcome: the label of the button alone is not read again.
    const status = document.createElement("p");
    status.className = "visually-hidden";
    status.setAttribute("role", "status");
    status.dataset.summaryStatus = "";
    slot.append(copy, print, share, status);
  };

  const timers = new WeakMap();
  const announce = (trigger, message) => {
    const status = trigger.parentElement.querySelector("[data-summary-status]");
    status.textContent = message;
    if (trigger.dataset.summaryAction === "copiar") trigger.textContent = message;
    clearTimeout(timers.get(trigger));
    timers.set(
      trigger,
      setTimeout(() => {
        status.textContent = "";
        if (trigger.dataset.summaryAction === "copiar") trigger.textContent = "Copiar resumen";
      }, CONFIRM_MS),
    );
  };

  const copy = async (trigger) => {
    try {
      // Missing outside a secure context (HTTPS or localhost).
      if (!navigator.clipboard?.writeText) throw new Error("no clipboard");
      await navigator.clipboard.writeText(summary());
      announce(trigger, "Copiado");
    } catch {
      announce(trigger, "No se ha podido copiar");
    }
  };

  const share = async (trigger) => {
    if (typeof navigator.share !== "function") return copy(trigger);
    try {
      await navigator.share({ title: "Carta Clara", text: summary() });
    } catch (error) {
      // Closing the share sheet is not a failure; anything else falls back to copying.
      if (error?.name !== "AbortError") await copy(trigger);
    }
  };

  document.addEventListener("click", (event) => {
    const trigger = event.target.closest?.("[data-summary-action]");
    if (!trigger) return;
    const action = trigger.dataset.summaryAction;
    if (action === "copiar") copy(trigger);
    else if (action === "compartir") share(trigger);
    else if (action === "imprimir") window.print();
  });

  // Printed, every quote is open (the stylesheet does the same where it can). Also for Ctrl+P.
  let closed = [];
  window.addEventListener("beforeprint", () => {
    closed = [...document.querySelectorAll(".explanation details.quote:not([open])")];
    closed.forEach((details) => { details.open = true; });
  });
  window.addEventListener("afterprint", () => {
    closed.forEach((details) => { details.open = false; });
    closed = [];
  });

  enhance();
  // With HTMX the result arrives after the page loads.
  document.body.addEventListener("htmx:afterSettle", enhance);
})();

// Drag and drop for the PDF, on top of the native file input (ADR 008). Without JavaScript the
// input stays visible and works on its own. Only the name, size and type of the file are used:
// its content is neither read nor sent until the form is submitted.
(() => {
  const input = document.getElementById("archivo");
  const zone = input?.closest(".dropzone");
  const chosen = document.getElementById("archivo-elegido");
  const remove = document.getElementById("archivo-quitar");
  const alerts = document.querySelectorAll("[data-file-error]");
  if (!zone || !chosen || !remove) return;

  const maxBytes = Number(input.dataset.maxBytes);

  const formatSize = (bytes) => {
    const kilobytes = Math.max(1, Math.round(bytes / 1024));
    const [value, unit, digits] = kilobytes < 1024
      ? [kilobytes, "KB", 0]
      : [kilobytes / 1024, "MB", 1];
    return `${value.toLocaleString("es-ES", { maximumFractionDigits: digits })} ${unit}`;
  };

  // Value of `data-file-error` for the alert to show, or null if the files can be sent.
  const findError = (files) => {
    if (files.length > 1) return "varios";
    const [file] = files;
    if (!file) return null;
    if (file.type !== "application/pdf" && !/\.pdf$/i.test(file.name)) return "tipo";
    return file.size > maxBytes ? "tamano" : null;
  };

  // Rejected files also clear the previous one: never send a letter other than the last one tried.
  const choose = (files) => {
    const error = findError(files);
    if (error) input.value = "";
    else if (input.files !== files) input.files = files;

    const [file] = input.files;
    chosen.textContent = file ? `${file.name} (${formatSize(file.size)})` : "";
    remove.hidden = !file;
    for (const alert of alerts) alert.hidden = alert.dataset.fileError !== error;
  };

  input.addEventListener("change", () => choose(input.files));
  // The browser may keep the chosen file when reloading or going back. Without one there is
  // nothing to show, and an alert from a drop during the page load must stay.
  window.addEventListener("pageshow", () => {
    if (input.files.length) choose(input.files);
  });
  remove.addEventListener("click", () => {
    input.value = "";
    choose(input.files);
    input.focus();
  });

  const hasFiles = (event) => event.dataTransfer?.types.includes("Files");
  const highlight = (active) => zone.classList.toggle("dropzone-over", active);

  // On the whole page: a PDF dropped outside the area would open and the form would be lost.
  document.addEventListener("dragover", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    const inside = zone.contains(event.target);
    event.dataTransfer.dropEffect = inside ? "copy" : "none";
    highlight(inside);
  });
  document.addEventListener("dragleave", (event) => {
    // `relatedTarget` is what the pointer enters: null when it leaves the window.
    if (!zone.contains(event.relatedTarget)) highlight(false);
  });
  document.addEventListener("drop", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    highlight(false);
    // Some drags announce files but deliver none: keep the one already chosen.
    const { files } = event.dataTransfer;
    if (files.length && zone.contains(event.target)) choose(files);
  });

  zone.classList.add("dropzone-enhanced");
  // Touch screens have nothing to drag from: there the title is still "Elegir el PDF".
  if (window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
    document.getElementById("archivo-elegir").hidden = true;
    document.getElementById("archivo-arrastrar").hidden = false;
  }
})();

// «Ver en la carta» (#108): each link opens the letter in a side dialog, at its quote.
// Progressive enhancement: without JavaScript the link jumps to the letter at the end of the
// result. The text is moved, not copied, so there is one copy and no repeated ids. Events are
// delegated to `document` because HTMX swaps the result in after the page loads.
(() => {
  let opener = null;

  const parts = () => {
    const dialog = document.getElementById("carta-dialogo");
    const text = document.getElementById("carta-texto");
    if (!dialog || !text || typeof dialog.showModal !== "function") return null;
    return {
      dialog,
      text,
      slot: dialog.querySelector("[data-letter-slot]"),
      about: dialog.querySelector("[data-letter-about]"),
      home: document.querySelector("[data-letter-home]"),
    };
  };

  const open = (link, { dialog, text, slot, about }) => {
    opener = link;
    about.textContent = link.dataset.about ?? "";
    slot.append(text);
    // `~=` matches one id of the list; the ids are `cita-<number>`, safe in a selector.
    const hits = text.querySelectorAll(`mark[data-quotes~="${link.dataset.letterQuote}"]`);
    hits.forEach((hit) => hit.classList.add("is-current"));
    dialog.showModal();
    hits[0]?.scrollIntoView({ block: "center" });
  };

  document.addEventListener("click", (event) => {
    const link = event.target.closest?.("a[data-letter-quote]");
    const found = link && parts();
    if (found) {
      event.preventDefault();
      open(link, found);
      return;
    }
    const dialog = event.target.closest?.("dialog.letter-dialog");
    if (!dialog) return;
    // The close button, or a click on the backdrop (the dialog itself, outside its content).
    if (event.target.closest("[data-letter-close]") || event.target === dialog) dialog.close();
  });

  // `close` does not bubble: listened for in the capture phase. Escape closes natively.
  document.addEventListener(
    "close",
    (event) => {
      if (!event.target.matches?.("dialog.letter-dialog")) return;
      const found = parts();
      if (found?.home) {
        found.text.querySelectorAll(".is-current").forEach((hit) => hit.classList.remove("is-current"));
        found.home.append(found.text);
      }
      // Back to the link that opened it, so the keyboard user carries on where they were.
      if (opener?.isConnected) opener.focus();
      opener = null;
    },
    true,
  );
})();

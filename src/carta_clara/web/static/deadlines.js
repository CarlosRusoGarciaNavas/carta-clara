// Countdown and «Añadir al calendario» for a deadline with an exact date (ADR 009, #109).
// Progressive enhancement: the server marks a deadline with `data-deadline` only when its
// verified text holds a single `dd/mm/aaaa` date. The days left are counted here, with the
// device's date, and the calendar file is built here: nothing is sent to the server. The
// deadline as the letter says it stays on screen; this only adds next to it.
(() => {
  const SVG = "http://www.w3.org/2000/svg";
  const DAY_MS = 24 * 60 * 60 * 1000;
  const SOON_DAYS = 7;

  // `YYYY-MM-DD` as a local date at midnight, the way the letter means it.
  const parseDate = (iso) => {
    const [year, month, day] = iso.split("-").map(Number);
    return new Date(year, month - 1, day);
  };

  const today = () => {
    const now = new Date();
    return new Date(now.getFullYear(), now.getMonth(), now.getDate());
  };

  // Rounded: a change to or from summer time makes a day 23 or 25 hours long.
  const daysLeft = (due) => Math.round((due - today()) / DAY_MS);

  const countdown = (days, shown) => {
    if (days < 0) return { text: `Venció el ${shown}`, tone: "badge-overdue" };
    if (days === 0) return { text: "Vence hoy", tone: "badge-warning" };
    const text = days === 1 ? "Queda 1 día" : `Quedan ${days} días`;
    return { text, tone: days <= SOON_DAYS ? "badge-warning" : "" };
  };

  // The calendar of the mockup (`Componentes.dc.html`, «Plazos»).
  const calendarIcon = () => {
    const svg = document.createElementNS(SVG, "svg");
    for (const [name, value] of Object.entries({ "aria-hidden": "true", width: "16", height: "16", viewBox: "0 0 24 24", fill: "none" })) {
      svg.setAttribute(name, value);
    }
    const rect = document.createElementNS(SVG, "rect");
    for (const [name, value] of Object.entries({ x: "3.5", y: "5", width: "17", height: "15", rx: "2", stroke: "currentColor", "stroke-width": "1.8" })) {
      rect.setAttribute(name, value);
    }
    const path = document.createElementNS(SVG, "path");
    for (const [name, value] of Object.entries({ d: "M3.5 10h17M8 3v4M16 3v4", stroke: "currentColor", "stroke-width": "1.8", "stroke-linecap": "round" })) {
      path.setAttribute(name, value);
    }
    svg.append(rect, path);
    return svg;
  };

  // --- The calendar file (RFC 5545) ---------------------------------------------------------

  const escapeText = (text) => text.replace(/\\/g, "\\\\").replace(/\r?\n/g, "\\n").replace(/([,;])/g, "\\$1");

  // Lines of at most 75 octets; the next ones start with a space.
  const fold = (line) => {
    const encoder = new TextEncoder();
    const parts = [];
    let current = "";
    for (const char of line) {
      const limit = parts.length ? 74 : 75;
      if (encoder.encode(current + char).length > limit) {
        parts.push(current);
        current = "";
      }
      current += char;
    }
    parts.push(current);
    return parts.join("\r\n ");
  };

  const compact = (date) =>
    `${date.getFullYear()}${String(date.getMonth() + 1).padStart(2, "0")}${String(date.getDate()).padStart(2, "0")}`;

  const calendarFile = ({ due, title, text }) => {
    const next = new Date(due.getFullYear(), due.getMonth(), due.getDate() + 1);
    const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d+/, "");
    const uid = crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`;
    const lines = [
      "BEGIN:VCALENDAR",
      "VERSION:2.0",
      "PRODID:-//Carta Clara//ES",
      "CALSCALE:GREGORIAN",
      "METHOD:PUBLISH",
      "BEGIN:VEVENT",
      `UID:${uid}@carta-clara`,
      `DTSTAMP:${stamp}`,
      `DTSTART;VALUE=DATE:${compact(due)}`,
      `DTEND;VALUE=DATE:${compact(next)}`,
      `SUMMARY:${escapeText(`Plazo: ${title}`)}`,
      `DESCRIPTION:${escapeText(`Según tu carta: ${text}. Comprueba la fecha en la carta original.`)}`,
      "TRANSP:TRANSPARENT",
      "END:VEVENT",
      "END:VCALENDAR",
    ];
    return `${lines.map(fold).join("\r\n")}\r\n`;
  };

  const download = (group) => {
    const { deadline, deadlineTitle, deadlineText } = group.dataset;
    const content = calendarFile({ due: parseDate(deadline), title: deadlineTitle, text: deadlineText });
    const url = URL.createObjectURL(new Blob([content], { type: "text/calendar;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `plazo-${deadline}.ics`;
    link.hidden = true;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  };

  // --- On the page ----------------------------------------------------------------------------

  const enhance = () => {
    for (const group of document.querySelectorAll("[data-deadline]:not([data-deadline-ready])")) {
      group.dataset.deadlineReady = "";
      const due = parseDate(group.dataset.deadline);
      if (Number.isNaN(due.getTime())) continue;
      const days = daysLeft(due);
      const { text, tone } = countdown(days, group.dataset.deadlineShown);
      const badge = document.createElement("span");
      badge.className = `badge countdown ${tone}`.trim();
      badge.textContent = text;
      group.append(badge);
      // Nothing to put in a calendar once it has passed.
      if (days < 0) continue;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn btn-small btn-secondary btn-calendar";
      button.dataset.calendar = "";
      // Several deadlines may have one: the hidden part says which.
      const which = document.createElement("span");
      which.className = "visually-hidden";
      which.textContent = ` el plazo «${group.dataset.deadlineText}»`;
      button.append(calendarIcon(), "Añadir al calendario", which);
      group.append(button);
    }
  };

  document.addEventListener("click", (event) => {
    const trigger = event.target.closest?.("[data-calendar]");
    const group = trigger?.closest("[data-deadline]");
    if (group) download(group);
  });

  enhance();
  // With HTMX the result arrives after the page loads.
  document.body.addEventListener("htmx:afterSettle", enhance);
})();

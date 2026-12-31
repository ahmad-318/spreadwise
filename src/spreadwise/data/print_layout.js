// Prepares a report for printing. render.py runs this inside the page and uses what it returns.
//
// Many reports are PDFs that were converted to HTML, with one <div id="pf..."> per page.
// Chromium would print them on Letter paper and cut off the right-hand columns, so we give
// each of those pages its own paper size. Other reports are printed on A4.
async () => {
  if (document.querySelector("parsererror")) {
    return { valid: false, pages: 0, failedFonts: 0 };
  }

  // Measure pages with their print styles, which can differ from their screen styles.
  for (const sheet of document.styleSheets) {
    for (const rule of sheet.cssRules) {
      if (rule instanceof CSSMediaRule && rule.media.mediaText === "print") {
        rule.media.mediaText = "all";
      }
    }
  }

  const pages = [...document.querySelectorAll('div[id^="pf"][class^="pf"]')];
  const paperNames = new Map();
  let css = "@page { size: A4; margin: 0 }";

  for (const page of pages) {
    const box = page.getBoundingClientRect();
    const size = `${Math.ceil(box.width)}px ${Math.ceil(box.height)}px`;
    if (!paperNames.has(size)) {
      const name = `paper${paperNames.size}`;
      paperNames.set(size, name);
      css += ` @page ${name} { size: ${size}; margin: 0 }`;
    }
    page.style.page = paperNames.get(size);
    page.style.margin = "0";
    page.style.breakAfter = "page";
    // Paper sizes are ignored inside absolutely positioned elements, and any space around
    // a page pushes part of it onto the next sheet.
    for (let parent = page.parentElement; parent; parent = parent.parentElement) {
      parent.style.position = "static";
      parent.style.margin = "0";
      parent.style.padding = "0";
    }
  }

  if (pages.length > 0) {
    // Without these two lines, Chromium adds a blank page at the end.
    const last = pages[pages.length - 1];
    last.style.breakAfter = "auto";
    document.body.style.page = last.style.page;
  }

  const style = document.createElementNS("http://www.w3.org/1999/xhtml", "style");
  style.textContent = css;
  document.head.append(style);

  // Chromium loads a font only once text using it is on screen. Printing before that uses
  // a substitute font, which changes the spacing and can add stray characters.
  const fonts = await Promise.allSettled([...document.fonts].map((font) => font.load()));
  const failedFonts = fonts.filter((font) => font.status === "rejected").length;

  return { valid: true, pages: pages.length, failedFonts };
}

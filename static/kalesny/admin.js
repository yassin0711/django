// Names for the controls that the admin theme leaves without one.
(() => {
  const name = (selector, text) => document.querySelectorAll(selector).forEach((element) => {
    if (!element.hasAttribute("aria-label")) element.setAttribute("aria-label", text);
  });
  name("[data-lte-toggle=sidebar]", "Show or hide the menu");
  name("#searchbar", "Search");
  name(".login-box [name=username]", "Email");
  name(".login-box [name=password]", "Password");

  // Editable lists: each field takes the title of its column and the name of its row.
  document.querySelectorAll("#result_list tbody tr").forEach((row) => {
    const subject = row.querySelector("th")?.textContent.trim() ?? "";
    row.querySelectorAll("td").forEach((cell) => {
      const title = row.closest("table").tHead?.rows[0]?.cells[cell.cellIndex]?.textContent.trim();
      cell.querySelectorAll("input:not([type=hidden], .action-select), select").forEach((field) => {
        if (title && !field.hasAttribute("aria-label")) field.setAttribute("aria-label", `${title}, ${subject}`);
      });
    });
  });

  // The password form has labels, but not tied to their fields.
  document.querySelectorAll(".form-group").forEach((group) => {
    const label = group.querySelector("label:not([for])");
    const field = group.querySelector("input[id]:not([type=hidden])");
    if (label && field && !label.contains(field)) label.htmlFor = field.id;
  });

  // These roles hide from screen readers that the menus are lists.
  document.querySelectorAll("ul[role=menu], ul[role=navigation]").forEach((list) => list.removeAttribute("role"));
})();

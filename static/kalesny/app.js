document.addEventListener("click", (event) => {
  const opener = event.target.closest("[data-dialog]");
  if (opener) document.getElementById(opener.dataset.dialog).showModal();

  if (event.target.closest("[data-close]")) event.target.closest("dialog").close();
  if (event.target.matches("dialog")) event.target.close(); // the backdrop

  const dismiss = event.target.closest("[data-dismiss]");
  if (dismiss) leave(dismiss.closest(".notice"));

  const copy = event.target.closest("[data-copy]");
  if (copy) {
    const status = copy.nextElementSibling;
    navigator.clipboard.writeText(copy.dataset.copy).then(
      () => { status.textContent = "Copied"; },
      () => { status.textContent = "Could not copy"; },
    ).finally(() => setTimeout(() => { status.textContent = ""; }, 2500));
  }

  const peek = event.target.closest("[data-peek]");
  if (peek) {
    const input = document.getElementById(peek.dataset.peek);
    const visible = input.type === "password";
    input.type = visible ? "text" : "password";
    peek.setAttribute("aria-pressed", visible);
  }

  const amount = event.target.closest("[data-amount]");
  if (amount) {
    const input = amount.closest(".field").querySelector(".amount input");
    input.value = amount.dataset.amount;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }

  if (event.target.closest("[data-print]")) window.print();

  const link = event.target.closest("a[href]");
  if (
    link && !event.defaultPrevented && event.button === 0 &&
    !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) &&
    !link.target && !link.hasAttribute("download") && link.origin === location.origin &&
    link.pathname + link.search !== location.pathname + location.search
  ) document.documentElement.classList.add("is-loading");
});

function leave(notice) {
  notice.classList.add("is-leaving");
  setTimeout(() => notice.remove(), 250);
}

// Good news disappears by itself, unless somebody is reading or using it.
document.querySelectorAll(".toast").forEach((toast) => {
  let timer;
  const stop = () => clearTimeout(timer);
  const wait = () => { stop(); timer = setTimeout(() => leave(toast), 7000); };
  for (const name of ["pointerenter", "focusin"]) toast.addEventListener(name, stop);
  for (const name of ["pointerleave", "focusout"]) toast.addEventListener(name, wait);
  wait();
});

// One click, one request.
document.addEventListener("submit", (event) => {
  if (event.defaultPrevented) return;
  event.target.querySelectorAll("button[type=submit]").forEach((button) => { button.disabled = true; });
  event.submitter?.setAttribute("aria-busy", "true");
  document.documentElement.classList.add("is-loading");
});
window.addEventListener("pageshow", () => {
  document.documentElement.classList.remove("is-loading");
  document.querySelectorAll("button[type=submit]").forEach((button) => {
    button.disabled = false;
    button.removeAttribute("aria-busy");
  });
});

// Balance left after the amount being typed. Computed in millimes: no rounding errors.
document.querySelectorAll("[data-balance]").forEach((input) => {
  const output = document.getElementById(input.dataset.output);
  const balance = Math.round(Number(input.dataset.balance) * 1000);
  const update = () => {
    const left = balance - Math.round(Number(input.value) * 1000);
    const tooMuch = left < 0;
    input.setCustomValidity(tooMuch ? "This is more than the available balance." : "");
    input.setAttribute("aria-invalid", tooMuch);
    output.classList.toggle("errorlist", tooMuch);
    output.textContent = tooMuch
      ? `Not enough money: ${dinars(-left / 1000)} missing.`
      : input.value ? `Balance after: ${dinars(left / 1000)}` : "";
  };
  input.addEventListener("input", update);
  update();
});

function dinars(value) {
  return `${Number(value).toLocaleString("en-US", { minimumFractionDigits: 3 })} DT`;
}

// A refused field loses its mark as soon as it is corrected.
document.addEventListener("change", (event) => {
  const input = event.target;
  if (input.getAttribute("aria-invalid") === "true" && !input.dataset.balance && input.checkValidity()) {
    input.removeAttribute("aria-invalid");
  }
  if (input.matches("input[type=file][data-preview]")) showPreview(input);
});

function showPreview(input) {
  let image = input.parentElement.querySelector(".preview");
  const file = input.files[0];
  if (image) URL.revokeObjectURL(image.src);
  if (!file?.type.startsWith("image/")) {
    image?.remove();
    return;
  }
  if (!image) {
    image = Object.assign(document.createElement("img"), { className: "preview", alt: "Chosen image" });
    input.after(image);
  }
  image.src = URL.createObjectURL(file);
}

// Demo card: turn it over, show or hide its number.
document.querySelectorAll("[data-flip]").forEach((button) => {
  const flip = document.getElementById(button.dataset.flip);
  const [front, back] = flip.querySelectorAll(".bank-card");
  button.addEventListener("click", () => {
    const turned = flip.classList.toggle("is-turned");
    button.setAttribute("aria-pressed", turned);
    front.setAttribute("aria-hidden", turned);
    back.setAttribute("aria-hidden", !turned);
  });
});
document.querySelectorAll("[data-reveal]").forEach((button) => {
  const flip = document.getElementById(button.dataset.reveal);
  const digits = flip.querySelector("[data-digits]");
  button.addEventListener("click", () => {
    const visible = button.getAttribute("aria-pressed") !== "true";
    button.setAttribute("aria-pressed", visible);
    digits.textContent = visible ? digits.dataset.full : digits.dataset.masked;
    button.querySelector("[data-off]").hidden = visible;
    button.querySelector("[data-on]").hidden = !visible;
    // The number is on the front.
    if (visible && flip.classList.contains("is-turned")) document.querySelector("[data-flip]").click();
  });
});

// The card drawn next to its form follows what is being chosen.
document.querySelectorAll("form[data-card-preview]").forEach((form) => {
  const card = document.getElementById(form.dataset.cardPreview);
  const update = () => {
    const data = new FormData(form);
    const type = form.querySelector("[name=card_type]:checked");
    card.className = `bank-card bank-card--${data.get("design") || "door"}`;
    card.querySelector(".bank-card-title").textContent =
      data.get("nickname").trim() || type?.dataset.label || card.dataset.title;
    card.querySelector("[data-holder]").textContent = data.get("name").toUpperCase();
    if (type) {
      const logo = type.parentElement.querySelector(".network").cloneNode(true);
      card.querySelector(".network").replaceWith(logo);
    }
  };
  form.addEventListener("input", update);
  update();
});

// Balance line: the value of the day under the pointer or the keyboard cursor.
document.querySelectorAll(".line-chart").forEach((chart) => {
  const points = JSON.parse(document.getElementById(chart.dataset.points).textContent);
  const width = Number(chart.dataset.width);
  const height = Number(chart.dataset.height);
  const cursor = chart.querySelector(".line-cursor");
  let current = points.length - 1;
  const show = (index) => {
    current = Math.max(0, Math.min(points.length - 1, index));
    const [x, y, day, balance] = points[current];
    cursor.hidden = false;
    cursor.style.left = `${(x / width) * 100}%`;
    cursor.classList.toggle("is-late", x > width / 2);
    cursor.querySelector("i").style.top = `${(y / height) * 100}%`;
    cursor.querySelector("b").textContent = dinars(balance);
    cursor.querySelector("span").textContent = day;
    chart.setAttribute("aria-valuenow", current);
    chart.setAttribute("aria-valuetext", `${day}: ${dinars(balance)}`);
  };
  chart.addEventListener("pointermove", (event) => {
    const box = chart.getBoundingClientRect();
    show(Math.round(((event.clientX - box.left) / box.width) * (points.length - 1)));
  });
  chart.addEventListener("pointerleave", () => { cursor.hidden = true; });
  chart.addEventListener("focus", () => show(current));
  chart.addEventListener("blur", () => { cursor.hidden = true; });
  chart.addEventListener("keydown", (event) => {
    const step = { ArrowLeft: -1, ArrowRight: 1, PageDown: -30, PageUp: 30 }[event.key];
    if (event.key === "Home") show(0);
    else if (event.key === "End") show(points.length - 1);
    else if (step) show(current + step);
    else return;
    event.preventDefault();
  });
});

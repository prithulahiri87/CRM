const knowledgeForm = document.querySelector("#knowledge-upload");
const knowledgeCatalog = document.querySelector("#knowledge-catalog");
if (knowledgeForm && knowledgeCatalog) {
  const catalog = JSON.parse(knowledgeCatalog.textContent);
  const board = knowledgeForm.querySelector("#knowledge-board");
  const schoolClass = knowledgeForm.querySelector("#knowledge-class");
  const moduleSelect = knowledgeForm.querySelector("#knowledge-module");
  const fill = (select, items, placeholder, label) => {
    const current = select.value;
    select.replaceChildren();
    const first = document.createElement("option");
    first.value = "";
    first.textContent = placeholder;
    select.appendChild(first);
    items.forEach((item) => {
      const option = document.createElement("option");
      option.value = item.id;
      option.textContent = label(item);
      select.appendChild(option);
    });
    if (items.some((item) => item.id === current)) select.value = current;
  };
  const syncModules = () => {
    const modules = catalog.modules.filter((item) => item.class_id === schoolClass.value);
    fill(moduleSelect, modules, "Choose a module", (item) => `${item.subject} · ${item.title}`);
  };
  const syncClasses = () => {
    const classes = catalog.classes.filter((item) => item.board_id === board.value);
    fill(schoolClass, classes, "Choose a class", (item) => item.name);
    syncModules();
  };
  board.addEventListener("change", syncClasses);
  schoolClass.addEventListener("change", syncModules);
  syncClasses();
}

const tabs = document.querySelectorAll(".record-tabs button");
tabs.forEach((button) => {
  button.addEventListener("click", () => {
    const name = button.dataset.tab;
    tabs.forEach((item) => item.classList.toggle("active", item === button));
    document.querySelectorAll(".tab-page").forEach((panel) => {
      panel.hidden = panel.id !== `tab-${name}`;
    });
    if (name === "details") {
      document.querySelector("#edit-record")?.scrollIntoView({ block: "nearest" });
    }
  });
});

const input = document.querySelector("#global-search");
const box = document.querySelector("#search-results");
let timer = 0;
if (input && box) {
  input.addEventListener("input", () => {
    window.clearTimeout(timer);
    const query = input.value.trim();
    if (query.length < 2) {
      box.hidden = true;
      box.innerHTML = "";
      return;
    }
    timer = window.setTimeout(async () => {
      const response = await fetch(`/admin/api/search?q=${encodeURIComponent(query)}`);
      const payload = await response.json();
      const results = payload.results || [];
      if (!results.length) {
        box.innerHTML = "<p>No matching students, schools, or modules.</p>";
      } else {
        box.innerHTML = results
          .map(
            (row) =>
              `<a href="${row.href}"><b></b><small></small></a>`
          )
          .join("");
        box.querySelectorAll("a").forEach((link, index) => {
          link.querySelector("b").textContent = results[index].title;
          link.querySelector("small").textContent = `${results[index].kind} · ${results[index].meta}`;
        });
      }
      box.hidden = false;
    }, 180);
  });
  document.addEventListener("click", (event) => {
    if (!event.target.closest(".search")) box.hidden = true;
  });
}

// Макет вкладки «Оформление документации» — вся логика демонстрационная, без сервера.

const $ = (sel) => document.querySelector(sel);

// ---------- Тост ----------
const toast = $("#toast");
let toastTimer;
function showToast(msg) {
  toast.textContent = msg;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 2600);
}

// ---------- Вкладки ----------
const tabs = [
  { btn: $("#tab-docs"), view: $("#view-docs") },
  { btn: $("#tab-shields"), view: $("#view-shields") },
];
tabs.forEach(({ btn, view }) => {
  btn.addEventListener("click", () => {
    tabs.forEach((t) => {
      t.btn.classList.toggle("active", t.btn === btn);
      t.btn.setAttribute("aria-selected", t.btn === btn ? "true" : "false");
      t.view.classList.toggle("hidden", t.view !== view);
    });
  });
});

// ---------- Шаг 1: загрузка (демо-файлы по кругу) ----------
const sampleFiles = [
  { name: "120_155-16-2-АР1.5_ТЧ.docx", type: "tc", label: "Текстовая часть" },
  { name: "120_155-16-2-АР1.5_ГЧ.pdf", type: "gc", label: "Графическая часть" },
];
let nextFile = 0;
const filelist = $("#filelist");
const asisNote = $("#asis-note");
const btnRun = $("#btn-run");

function refreshState() {
  const hasFiles = filelist.children.length > 0;
  btnRun.disabled = !hasFiles;
  asisNote.style.display = filelist.querySelector(".ftype.gc") ? "block" : "none";
}

$("#btn-add").addEventListener("click", () => {
  const f = sampleFiles[nextFile % sampleFiles.length];
  nextFile += 1;
  const row = document.createElement("div");
  row.className = "file";
  row.innerHTML =
    `<span class="ftype ${f.type}">${f.label}</span>` +
    `<span class="fname">${f.name}</span>` +
    `<button class="del" aria-label="Удалить файл">✕</button>`;
  row.querySelector(".del").addEventListener("click", () => {
    row.remove();
    refreshState();
  });
  filelist.appendChild(row);
  refreshState();
  showToast(`Тип определён автоматически: ${f.label.toLowerCase()}`);
});
refreshState();

// ---------- Шаг 2: слои оформления ----------
// Оба слоя независимы: ГОСТ — регламентированные формы, Нео-Терм — фирменный стиль.
function bindProfileToggle(id, onMsg, offMsg) {
  const el = $(id);
  el.querySelector("input").addEventListener("change", (e) => {
    el.classList.toggle("on", e.target.checked);
    showToast(e.target.checked ? onMsg : offMsg);
  });
}
bindProfileToggle(
  "#prof-gost",
  "Регламентированные формы по ГОСТ подключены",
  "ГОСТ-слой отключён — документ без титула, содержания и штампов (оффер)"
);
const profNt = $("#prof-nt");
bindProfileToggle(
  "#prof-nt",
  "Фирменный стиль Нео-Терм применён к текстовой части",
  "Фирменный стиль Нео-Терм отключён"
);

// ---------- Шаг 4: запуск + прогресс ----------
const progress = $("#progress");
const progressBar = $("#progress-bar");
const progtxt = $("#progtxt");
const result = $("#result");
const isDemo = new URLSearchParams(location.search).get("demo") === "result";
const stages = [
  "Применяю стили и собираю содержание…",
  "Заполняю штампы — 16 правил основной надписи…",
  "Проверяю сходимость: содержание / штамп / факт…",
  "Формирую предпросмотр и протокол изменений…",
];

btnRun.addEventListener("click", () => {
  btnRun.disabled = true;
  result.classList.add("hidden");
  progress.classList.remove("hidden");
  progtxt.classList.remove("hidden");
  let pct = 0;
  let stage = 0;
  progressBar.style.width = "0%";
  progtxt.textContent = stages[0];
  const timer = setInterval(() => {
    pct += 8 + Math.random() * 10;
    if (pct >= 100) {
      pct = 100;
      clearInterval(timer);
      progressBar.style.width = "100%";
      setTimeout(() => {
        progress.classList.add("hidden");
        progtxt.classList.add("hidden");
        preview.classList.remove("hidden");
        preview.scrollIntoView({ behavior: "smooth", block: "nearest" });
        btnRun.disabled = false;
        if (isDemo) setTimeout(() => $("#btn-accept").click(), 700);
      }, 350);
      return;
    }
    const s = Math.min(stages.length - 1, Math.floor((pct / 100) * stages.length));
    if (s !== stage) {
      stage = s;
      progtxt.textContent = stages[stage];
    }
    progressBar.style.width = pct + "%";
  }, 260);
});

// ---------- Предпросмотр: правки на месте + переход к файлам ----------
const preview = $("#preview");
const editCount = $("#edit-count");
const edited = new Set();
preview.addEventListener("input", (e) => {
  if (e.target.hasAttribute && e.target.hasAttribute("contenteditable")) edited.add(e.target);
});
preview.addEventListener("focusout", (e) => {
  if (!e.target.hasAttribute || !e.target.hasAttribute("contenteditable")) return;
  if (edited.has(e.target)) {
    editCount.textContent = edited.size;
    showToast("Правка применена — уйдёт в файл и в протокол (код РУЧН)");
  }
});
$("#btn-accept").addEventListener("click", () => {
  $("#res-pdf").style.display = $("#pdf-opt").checked ? "" : "none";
  result.classList.remove("hidden");
  result.scrollIntoView({ behavior: "smooth", block: "nearest" });
});
$("#btn-repreview").addEventListener("click", () => {
  preview.classList.remove("hidden");
  preview.scrollIntoView({ behavior: "smooth", block: "nearest" });
});

// ---------- Результат: скачивание и протокол ----------
document.querySelectorAll("[data-dl]").forEach((b) => {
  b.addEventListener("click", () =>
    showToast(`Макет: файл ${b.dataset.dl} не формируется — здесь будет скачивание`)
  );
});

const protocol = $("#protocol");
$("#btn-proto").addEventListener("click", () => {
  const willShow = protocol.classList.contains("hidden");
  protocol.classList.toggle("hidden");
  $("#btn-proto").textContent = willShow ? "Скрыть протокол" : "Открыть протокол";
  if (willShow) protocol.scrollIntoView({ behavior: "smooth", block: "nearest" });
});

// ---------- Демо-режим для просмотра состояний (?demo=result, ?demo=preview, ?ntoff, ?goff) ----------
if (new URLSearchParams(location.search).get("demo") === "preview") {
  $("#btn-add").click();
  $("#btn-add").click();
  preview.classList.remove("hidden");
}
if (isDemo) {
  $("#btn-add").click();
  $("#btn-add").click();
  btnRun.click();
}
if (new URLSearchParams(location.search).has("ntoff")) {
  const cb = profNt.querySelector("input");
  cb.checked = false;
  cb.dispatchEvent(new Event("change"));
}
if (new URLSearchParams(location.search).has("goff")) {
  const cb = $("#prof-gost").querySelector("input");
  cb.checked = false;
  cb.dispatchEvent(new Event("change"));
}

/* Small progressive enhancements shared by the application templates. */
(function () {
  "use strict";
  if (window.__appEnhancements) return;
  window.__appEnhancements = true;

  // select[data-searchable]: adds a "type to search" box that narrows the options.
  function enhanceSelect(select) {
    select.setAttribute("data-search-ready", "");
    var all = Array.prototype.map.call(select.options, function (o) { return o; });
    var box = document.createElement("input");
    box.type = "search";
    box.className = "form-control form-control-sm select-search";
    box.placeholder = "Type to search…";
    box.setAttribute("aria-label", "Search " + (select.labels && select.labels[0] ? select.labels[0].textContent.replace(/:$/, "") : "options"));
    select.insertAdjacentElement("beforebegin", box);
    box.addEventListener("input", function () {
      var terms = box.value.toLowerCase().split(/\s+/).filter(Boolean);
      var previous = select.value;
      select.innerHTML = "";
      all.forEach(function (o) {
        var text = o.text.toLowerCase();
        if (!o.value || terms.every(function (t) { return text.indexOf(t) !== -1; })) select.appendChild(o);
      });
      var matches = Array.prototype.filter.call(select.options, function (o) { return o.value; });
      if (terms.length && matches.length && !matches.some(function (o) { return o.value === previous; })) {
        select.value = matches[0].value;
      } else {
        select.value = previous;
      }
      if (select.value !== previous) select.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }

  // [data-filter-target="#id"]: filters the labelled checkboxes/rows inside the target.
  function enhanceFilter(box) {
    box.setAttribute("data-filter-ready", "");
    box.addEventListener("input", function () {
      var target = document.querySelector(box.getAttribute("data-filter-target"));
      if (!target) return;
      var terms = box.value.toLowerCase().split(/\s+/).filter(Boolean);
      target.querySelectorAll("[data-filter-item]").forEach(function (item) {
        var text = item.textContent.toLowerCase();
        item.style.display = terms.every(function (t) { return text.indexOf(t) !== -1; }) ? "" : "none";
      });
    });
  }

  // select[data-division-source]: choosing an option that carries data-division fills the
  // form's select[data-division-target]. The highest-priority source with a division wins
  // (the recipient's division beats the destination's).
  function syncDivision(form) {
    var target = form.querySelector("select[data-division-target]");
    if (!target) return;
    var sources = Array.prototype.slice.call(form.querySelectorAll("select[data-division-source]"));
    sources.sort(function (a, b) { return +b.getAttribute("data-division-source") - +a.getAttribute("data-division-source"); });
    for (var i = 0; i < sources.length; i++) {
      var option = sources[i].selectedOptions[0];
      if (option && option.getAttribute("data-division")) { target.value = option.getAttribute("data-division"); return; }
    }
  }

  // [data-division-filter="#asset-choices"] on a division select: shows only the items in the
  // target whose data-division matches, and unticks the hidden ones.
  function filterByDivision(select) {
    var target = document.querySelector(select.getAttribute("data-division-filter"));
    if (!target) return;
    var division = select.value;
    target.querySelectorAll("[data-division]").forEach(function (item) {
      var show = !division || item.getAttribute("data-division") === division;
      item.classList.toggle("d-none", !show);
      if (!show) item.querySelectorAll("input[type=checkbox]").forEach(function (box) { box.checked = false; });
    });
    var empty = target.querySelector("[data-division-empty]");
    if (empty) empty.classList.toggle("d-none", !!target.querySelector("[data-division]:not(.d-none)"));
  }

  // [data-check-all="#table"]: ticks or unticks every visible checkbox in the target.
  function enhanceCheckAll(box) {
    box.setAttribute("data-check-ready", "");
    box.addEventListener("change", function () {
      var target = document.querySelector(box.getAttribute("data-check-all"));
      if (!target) return;
      target.querySelectorAll("input[type=checkbox][data-check-item]").forEach(function (item) {
        if (item.offsetParent !== null) item.checked = box.checked;
      });
    });
  }

  // [data-show-when="field=value"]: shown only while that radio/select in the form has that value.
  function toggleSections(form) {
    form.querySelectorAll("[data-show-when]").forEach(function (el) {
      var rule = el.getAttribute("data-show-when").split("="), field = form.elements[rule[0]];
      // A radio group comes back as a RadioNodeList whose value is the checked radio's value.
      el.classList.toggle("d-none", !field || field.value !== rule[1]);
    });
  }

  document.addEventListener("change", function (e) {
    var el = e.target;
    if (el.form && el.form.querySelector("[data-show-when]")) toggleSections(el.form);
    if (el.matches && el.matches("select[data-division-source]") && el.form) syncDivision(el.form);
    if (el.matches && el.matches("select[data-division-filter]")) filterByDivision(el);
  });

  function enhance(root) {
    root = root || document;
    root.querySelectorAll("select[data-searchable]:not([data-search-ready])").forEach(enhanceSelect);
    root.querySelectorAll("[data-filter-target]:not([data-filter-ready])").forEach(enhanceFilter);
    root.querySelectorAll("[data-check-all]:not([data-check-ready])").forEach(enhanceCheckAll);
    root.querySelectorAll("select[data-division-filter]").forEach(filterByDivision);
    root.querySelectorAll("form").forEach(function (form) { if (form.querySelector("[data-show-when]")) toggleSections(form); });
  }

  document.addEventListener("htmx:afterSwap", function (e) { enhance(e.target); });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { enhance(); });
  else enhance();
})();

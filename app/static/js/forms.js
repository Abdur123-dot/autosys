/*
 * Form helpers used on several pages.
 *
 * 1. "Other…" boxes: a <select data-other-target="ID"> shows the element ID
 *    (a text box for a value that is not in the list) only while "Other…" is
 *    chosen. Without JavaScript the box is simply always visible.
 *
 * 2. Searchable dropdowns.
 *
 * Every <select data-searchable> becomes a Tom Select box you can type into
 * (app/static/vendor/tom-select). It is progressive enhancement: if the
 * library fails to load or JavaScript is off, the plain <select> is still
 * there and the form works the same way, because the server only ever sees
 * the <select>'s value.
 */
// Value of the "Other…" choice (app/services/vehicle_catalogue.py and
// app/inventory/forms.py use the same value).
const OTHER = "__other__";

(function () {
  document.querySelectorAll("select[data-other-target]").forEach(function (select) {
    const box = document.getElementById(select.dataset.otherTarget);
    if (!box) return;
    const update = () => { box.hidden = select.value !== OTHER; };
    select.addEventListener("change", update);
    update();
  });
})();

(function () {
  if (!window.TomSelect) return;

  document.querySelectorAll("select[data-searchable]").forEach(function (select) {
    new TomSelect(select, {
      maxOptions: null,         // list every option (the default stops at 50)
      allowEmptyOption: true,   // keep the "Choose…" placeholder
      refreshThrottle: 0,       // search at once (the default waits 0.3 s, and a quick Enter picked the old choice)
      // "Other…" never matches what is typed, so give it a tiny score: it then
      // stays at the end of every search, ready when a vehicle is not listed.
      score: function (search) {
        const score = this.getScoreFunction(search);
        return function (item) {
          return item.value === OTHER ? 0.0001 : score(item);
        };
      },
      // Enter picks the best match. Without this, a chosen "Other…" stays
      // highlighted (it is in every search), so Enter would pick it again.
      onType: function (typed) {
        const first = this.selectable()[0];
        if (typed && first) this.setActiveOption(first);
      },
      render: {
        no_results: function () {
          const text = (window.autosysText || {}).noMatch || "No match.";
          return '<div class="no-results">' + text + "</div>";
        },
      },
    });
  });
})();

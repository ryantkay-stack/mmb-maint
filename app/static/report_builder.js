/* Report builder (Release A). Every change works with buttons; dragging is a faster way to add and reorder columns.
 * The server checks the definition (see app/reports/engine.py). This script only keeps the page in step with it. */
(function () {
  "use strict";

  var DATA = JSON.parse(document.getElementById("builder-data").textContent);
  var LIMITS = DATA.limits;
  var def = DATA.definition;
  var source = def.source;
  var OP_LABELS = {
    "=": "is", "<>": "is not", "<": "is before or less than", "<=": "is on or before",
    ">": "is after or more than", ">=": "is on or after", "between": "is between",
    "contains": "contains", "in": "is one of"
  };
  var LITERAL_OPS = {
    yes_no: ["="], text: ["=", "<>", "contains"],
    number: ["=", "<>", "<", "<=", ">", ">="], date: ["=", "<>", "<", "<=", ">", ">="]
  };
  var PARAM_FILTER_OP = {date_range: "between", yes_no: "=", pick_many: "in", pick_one: "=", text: "contains"};
  var PICK_TYPES = ["pick_one", "pick_many"];
  var pendingPreview = null;

  // ---- Lookups -----------------------------------------------------------------------------------

  function fields() { return DATA.fields[source] || []; }
  function fieldByKey(key) {
    for (var i = 0; i < fields().length; i++) { if (fields()[i].key === key) return fields()[i]; }
    return null;
  }
  function ownFormulaNames() { return (def.formulas || []).map(function (f) { return f.name; }); }
  function libraryEntries() { return DATA.library || []; }
  function libraryByName(name) {
    for (var i = 0; i < libraryEntries().length; i++) { if (libraryEntries()[i].name === name) return libraryEntries()[i]; }
    return null;
  }
  function isFormulaName(key) { return ownFormulaNames().indexOf(key) >= 0 || !!libraryByName(key); }
  function labelOf(key) {
    var f = fieldByKey(key);
    if (f) return f.label;
    return key;
  }
  function allNames() {
    var names = fields().map(function (f) { return { value: f.key, label: f.label }; });
    ownFormulaNames().forEach(function (n) { names.push({ value: n, label: n + " (formula)" }); });
    libraryEntries().forEach(function (e) { names.push({ value: e.name, label: e.name + " (shared formula)" }); });
    return names;
  }
  function filterableFields() { return fields(); }
  function numericNames() {
    var names = fields().filter(function (f) { return f.kind === "number"; }).map(function (f) { return { value: f.key, label: f.label }; });
    ownFormulaNames().forEach(function (n) { names.push({ value: n, label: n + " (formula)" }); });
    libraryEntries().forEach(function (e) { names.push({ value: e.name, label: e.name + " (shared formula)" }); });
    return names;
  }
  function totalLabel(t, i) {
    if (t.fn === "count") return (i + 1) + ". Count";
    var word = {sum: "Total", avg: "Average", min: "Lowest", max: "Highest"}[t.fn] || t.fn;
    return (i + 1) + ". " + word + " of " + labelOf(t.of);
  }

  // ---- Small DOM helpers ----------------------------------------------------------------------------

  function el(tag, props, children) {
    var node = document.createElement(tag);
    props = props || {};
    Object.keys(props).forEach(function (k) {
      if (k === "text") node.textContent = props[k];
      else if (k === "className") node.className = props[k];
      else if (k === "on") Object.keys(props.on).forEach(function (ev) { node.addEventListener(ev, props.on[ev]); });
      else if (k === "attrs") Object.keys(props.attrs).forEach(function (a) { node.setAttribute(a, props.attrs[a]); });
      else node[k] = props[k];
    });
    (children || []).forEach(function (c) { if (c !== null && c !== undefined) node.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return node;
  }
  function select(options, value, onChange, label) {
    var s = el("select", {on: {change: onChange}, attrs: {"aria-label": label || ""}});
    options.forEach(function (o) {
      var opt = el("option", {value: o.value, text: o.label});
      if (String(o.value) === String(value)) opt.selected = true;
      s.appendChild(opt);
    });
    return s;
  }
  function button(text, onClick, extraClass) {
    return el("button", {type: "button", className: "button secondary " + (extraClass || ""), text: text, on: {click: onClick}});
  }
  function item(content, controls) {
    return el("li", {className: "item"}, [el("div", {className: "item-body"}, content), el("div", {className: "item-controls"}, controls)]);
  }
  function moveButtons(list, index, onChange) {
    var up = button("Up", function () { if (index > 0) { list.splice(index - 1, 0, list.splice(index, 1)[0]); onChange(); } });
    var down = button("Down", function () { if (index < list.length - 1) { list.splice(index + 1, 0, list.splice(index, 1)[0]); onChange(); } });
    up.setAttribute("aria-label", "Move up"); down.setAttribute("aria-label", "Move down");
    return [up, down];
  }
  function removeButton(list, index, onChange, label) {
    var b = button("Remove", function () { list.splice(index, 1); onChange(); });
    b.setAttribute("aria-label", "Remove " + (label || "this item"));
    return b;
  }
  function kindLabel(kind) {
    return {text: "text", number: "number", date: "date", yes_no: "yes or no"}[kind] || kind;
  }

  // ---- Sections -------------------------------------------------------------------------------------

  function renderPalette() {
    var list = document.getElementById("palette");
    list.innerHTML = "";
    fields().forEach(function (f) {
      var li = el("li", {className: "item draggable", attrs: {"data-key": f.key, "data-kind": "field"}}, [
        el("div", {className: "item-body"}, [el("strong", {text: f.label}), " ", el("span", {className: "muted", text: "(" + kindLabel(f.kind) + ")"})]),
        el("div", {className: "item-controls"}, [button("Add column", function () { addColumn(f.key, "field"); })])
      ]);
      list.appendChild(li);
    });
    var hiddenCount = DATA.hidden[source] || 0;
    if (hiddenCount) {
      list.appendChild(el("li", {className: "muted", text: "Not available to your account: " + hiddenCount + " field(s), such as cost fields."}));
    }
    var fl = document.getElementById("palette-formulas");
    fl.innerHTML = "";
    libraryEntries().forEach(function (e) {
      fl.appendChild(el("li", {className: "item draggable", attrs: {"data-key": e.name, "data-kind": "formula"}}, [
        el("div", {className: "item-body"}, [el("strong", {text: e.name}), " ", el("span", {className: "muted", text: e.description || e.expression})]),
        el("div", {className: "item-controls"}, [button("Add column", function () { addColumn(e.name, "formula"); })])
      ]));
    });
    ownFormulaNames().forEach(function (n) {
      fl.appendChild(el("li", {className: "item draggable", attrs: {"data-key": n, "data-kind": "formula"}}, [
        el("div", {className: "item-body"}, [el("strong", {text: n}), " ", el("span", {className: "muted", text: "(this report)"})]),
        el("div", {className: "item-controls"}, [button("Add column", function () { addColumn(n, "formula"); })])
      ]));
    });
    if (!libraryEntries().length && !ownFormulaNames().length) {
      fl.appendChild(el("li", {className: "muted", text: "No shared formulas yet."}));
    }
  }

  function renderColumns() {
    var list = document.getElementById("columns");
    list.innerHTML = "";
    if (!def.columns.length) list.appendChild(el("li", {className: "muted empty-drop", text: "Drop fields here, or press Add column."}));
    def.columns.forEach(function (c, i) {
      var mv = moveButtons(def.columns, i, changed);
      list.appendChild(el("li", {className: "item", attrs: {"data-index": String(i)}}, [
        el("div", {className: "item-body"}, [el("strong", {text: labelOf(c.key)}), " ", el("span", {className: "muted", text: c.kind === "formula" ? "(formula)" : ""})]),
        el("div", {className: "item-controls"}, [mv[0], mv[1], removeButton(def.columns, i, changed, labelOf(c.key))])
      ]));
    });
  }

  function addColumn(key, kind) {
    if (def.columns.length >= LIMITS.columns) return;
    def.columns.push({kind: kind, key: key});
    changed();
  }

  function renderGroups() {
    var list = document.getElementById("groups");
    list.innerHTML = "";
    def.groups.forEach(function (g, i) {
      var sel = select(allNames(), g.key, function (e) { g.key = e.target.value; changed(); }, "Group field");
      var desc = el("input", {type: "checkbox", checked: !!g.desc, on: {change: function (e) { g.desc = e.target.checked; schedulePreview(); }}});
      var mv = moveButtons(def.groups, i, changed);
      list.appendChild(item([el("span", {text: "Level " + (i + 1) + ": "}), sel, el("label", {className: "inline"}, [desc, " Z to A"])],
        [mv[0], mv[1], removeButton(def.groups, i, changed, "group")]));
    });
    var add = document.getElementById("group-add");
    add.innerHTML = "";
    allNames().forEach(function (n) { add.appendChild(el("option", {value: n.value, text: n.label})); });
  }

  function renderTotals() {
    var list = document.getElementById("totals");
    list.innerHTML = "";
    def.totals.forEach(function (t, i) {
      var fnSel = select([{value: "count", label: "Count"}, {value: "sum", label: "Total"}, {value: "avg", label: "Average"},
        {value: "min", label: "Lowest"}, {value: "max", label: "Highest"}], t.fn, function (e) {
          t.fn = e.target.value;
          if (t.fn === "count") t.of = "";
          else if (!t.of) { var n = numericNames()[0]; t.of = n ? n.value : ""; }
          changed();
        }, "Total type");
      var children = [fnSel];
      if (t.fn !== "count") {
        children.push(el("span", {text: " of "}));
        children.push(select(numericNames(), t.of, function (e) { t.of = e.target.value; schedulePreview(); }, "Field to total"));
      }
      list.appendChild(item(children, [removeButton(def.totals, i, function () { removeTotal(i); }, "total")]));
    });
    if (!def.totals.length) list.appendChild(el("li", {className: "muted", text: "No totals yet."}));
    renderChart();
    renderHaving();
  }

  function removeTotal(index) {
    def.totals.splice(index, 1);
    def.having = def.having.filter(function (h) { return h.total !== index; })
      .map(function (h) { return {total: h.total > index ? h.total - 1 : h.total, op: h.op, value: h.value}; });
    if (def.chart && def.chart.total === index) def.chart = null;
    else if (def.chart && def.chart.total > index) def.chart.total -= 1;
    changed();
  }

  function renderHaving() {
    var list = document.getElementById("having");
    list.innerHTML = "";
    var totalOptions = def.totals.map(function (t, i) { return {value: i, label: totalLabel(t, i)}; });
    def.having.forEach(function (h, i) {
      var totalSel = select(totalOptions, h.total, function (e) { h.total = parseInt(e.target.value, 10); schedulePreview(); }, "Total to compare");
      var opSel = select([{value: ">", label: "is greater than"}, {value: ">=", label: "is at least"}, {value: "<", label: "is less than"},
        {value: "<=", label: "is at most"}, {value: "=", label: "is exactly"}, {value: "<>", label: "is not"}], h.op,
        function (e) { h.op = e.target.value; schedulePreview(); }, "Comparison");
      var val = el("input", {type: "number", step: "any", value: h.value, on: {input: function (e) { h.value = e.target.value; schedulePreview(); }}});
      val.setAttribute("aria-label", "Number to compare with");
      list.appendChild(item([totalSel, " ", opSel, " ", val], [removeButton(def.having, i, changed, "condition")]));
    });
  }

  function renderSort() {
    var list = document.getElementById("sort");
    list.innerHTML = "";
    def.sort.forEach(function (s, i) {
      var sel = select(allNames(), s.key, function (e) { s.key = e.target.value; schedulePreview(); }, "Sort field");
      var desc = el("input", {type: "checkbox", checked: !!s.desc, on: {change: function (e) { s.desc = e.target.checked; schedulePreview(); }}});
      var mv = moveButtons(def.sort, i, changed);
      list.appendChild(item([sel, el("label", {className: "inline"}, [desc, " Z to A"])], [mv[0], mv[1], removeButton(def.sort, i, changed, "sort")]));
    });
    if (!def.sort.length) list.appendChild(el("li", {className: "muted", text: "Rows keep their order unless you add a sort."}));
  }

  function renderFilters() {
    var list = document.getElementById("filters");
    list.innerHTML = "";
    var questions = def.parameters.map(function (p) { return {value: "q:" + p.name, label: "Question: " + p.label}; });
    def.filters.forEach(function (f, i) {
      var fieldSel = select(filterableFields().map(function (x) { return {value: x.key, label: x.label}; }), f.key,
        function (e) { f.key = e.target.value; f.param = null; f.value = ""; f.op = defaultOpFor(f.key); changed(); }, "Field to filter");
      var kind = (fieldByKey(f.key) || {}).kind || "text";
      var modeOptions = [{value: "", label: "Fixed value"}].concat(questions);
      var modeSel = select(modeOptions, f.param ? "q:" + f.param : "", function (e) {
        var v = e.target.value;
        if (v) { f.param = v.slice(2); var q = def.parameters.filter(function (p) { return p.name === f.param; })[0];
          f.op = q ? (PARAM_FILTER_OP[q.type] || "=") : "="; }
        else { f.param = null; f.op = defaultOpFor(f.key); f.value = ""; }
        changed();
      }, "Value from");
      var children = [fieldSel, " "];
      if (f.param) {
        children.push(el("span", {text: "is the answer to " + ((def.parameters.filter(function (p) { return p.name === f.param; })[0] || {label: f.param}).label)}));
        children.push(" ");
        children.push(modeSel);
      } else {
        var ops = LITERAL_OPS[kind] || LITERAL_OPS.text;
        var opSel = select(ops.map(function (o) { return {value: o, label: OP_LABELS[o]}; }), f.op,
          function (e) { f.op = e.target.value; schedulePreview(); }, "Comparison");
        if (ops.indexOf(f.op) < 0) f.op = ops[0];
        children.push(opSel, " ", literalInput(f, kind), " ", modeSel);
      }
      list.appendChild(item(children, [removeButton(def.filters, i, changed, "filter")]));
    });
    if (!def.filters.length) list.appendChild(el("li", {className: "muted", text: "No filters. Every row is included."}));
  }

  function defaultOpFor(key) {
    var f = fieldByKey(key);
    return (LITERAL_OPS[(f || {}).kind || "text"] || ["="])[0];
  }

  function literalInput(f, kind) {
    var type = kind === "date" ? "date" : (kind === "number" ? "number" : "text");
    if (kind === "yes_no") {
      return select([{value: "yes", label: "Yes"}, {value: "no", label: "No"}], f.value || "yes",
        function (e) { f.value = e.target.value; schedulePreview(); }, "Value");
    }
    var input = el("input", {type: type, value: f.value || "", on: {input: function (e) { f.value = e.target.value; schedulePreview(); }}});
    input.setAttribute("aria-label", "Value to match");
    return input;
  }

  function renderParams() {
    var list = document.getElementById("params");
    list.innerHTML = "";
    def.parameters.forEach(function (p, i) {
      var nameIn = el("input", {value: p.name, placeholder: "name", on: {input: function (e) { p.name = e.target.value; schedulePreview(); }}});
      nameIn.setAttribute("aria-label", "Question name (letters, numbers and underscores)");
      var labelIn = el("input", {value: p.label, on: {input: function (e) { p.label = e.target.value; schedulePreview(); }}});
      labelIn.setAttribute("aria-label", "Question text shown to the person");
      var typeSel = select(DATA.paramTypes.map(function (t) { return {value: t.key, label: t.label}; }), p.type,
        function (e) { p.type = e.target.value; p.default = null; changed(); }, "Question type");
      var required = el("input", {type: "checkbox", checked: !!p.required, on: {change: function (e) { p.required = e.target.checked; schedulePreview(); }}});
      var ask = el("input", {type: "checkbox", checked: !!p.ask_every_time, on: {change: function (e) { p.ask_every_time = e.target.checked; schedulePreview(); }}});
      var children = [
        el("label", {className: "stack-label", text: "Question name"}), nameIn,
        el("label", {className: "stack-label", text: "Shown as"}), labelIn,
        el("label", {className: "stack-label", text: "Type"}), typeSel,
        el("label", {className: "inline"}, [required, " Required"]),
        el("label", {className: "inline"}, [ask, " Ask every time (never pre-filled)"]),
        el("label", {className: "stack-label", text: "Default answer"}), defaultInput(p)
      ];
      if (p.type === "number") {
        var mn = el("input", {type: "number", step: "any", value: p.min == null ? "" : p.min, on: {input: function (e) { p.min = e.target.value; schedulePreview(); }}});
        var mx = el("input", {type: "number", step: "any", value: p.max == null ? "" : p.max, on: {input: function (e) { p.max = e.target.value; schedulePreview(); }}});
        mn.setAttribute("aria-label", "Smallest value"); mx.setAttribute("aria-label", "Largest value");
        children.push(el("label", {className: "stack-label", text: "Smallest and largest allowed"}), el("div", {className: "row"}, [mn, mx]));
      }
      if (PICK_TYPES.indexOf(p.type) >= 0) {
        var opts = el("textarea", {rows: 2, value: (p.options || []).join(", "), on: {input: function (e) {
          p.options = e.target.value.split(",").map(function (s) { return s.trim(); }).filter(Boolean); schedulePreview(); }}});
        opts.textContent = (p.options || []).join(", ");
        opts.setAttribute("aria-label", "Choices, separated by commas");
        var fieldOpts = [{value: "", label: "(type the choices above)"}].concat(fields().filter(function (f) { return f.kind === "text"; })
          .map(function (f) { return {value: f.key, label: "Take choices from: " + f.label}; }));
        children.push(el("label", {className: "stack-label", text: "Choices, separated by commas"}), opts,
          select(fieldOpts, p.options_field || "", function (e) { p.options_field = e.target.value || null; changed(); }, "Choices from a field"));
      }
      list.appendChild(item(children, [removeButton(def.parameters, i, changed, "question")]));
    });
    if (!def.parameters.length) list.appendChild(el("li", {className: "muted", text: "No questions. The report runs straight away."}));
  }

  function defaultInput(p) {
    if (p.type === "date_range") {
      return select(DATA.quick.map(function (q) { return {value: q[0], label: q[1]}; }), typeof p.default === "string" ? p.default : "last_30",
        function (e) { p.default = e.target.value; schedulePreview(); }, "Default range");
    }
    if (p.type === "yes_no") {
      return select([{value: "", label: "None"}, {value: "yes", label: "Yes"}, {value: "no", label: "No"}], p.default || "",
        function (e) { p.default = e.target.value; schedulePreview(); }, "Default answer");
    }
    if (p.type === "pick_many") return el("span", {className: "muted", text: "Nothing is ticked unless you choose a default in the report."});
    var type = p.type === "date" ? "date" : (p.type === "number" ? "number" : "text");
    if (PICK_TYPES.indexOf(p.type) >= 0) type = "text";
    var input = el("input", {type: type, value: p.default == null ? "" : p.default, on: {input: function (e) { p.default = e.target.value; schedulePreview(); }}});
    input.setAttribute("aria-label", "Default answer");
    return input;
  }

  function renderOwnFormulas() {
    var list = document.getElementById("own-formulas");
    list.innerHTML = "";
    def.formulas.forEach(function (f, i) {
      var nameIn = el("input", {value: f.name, on: {input: function (e) { f.name = e.target.value; schedulePreview(); }}});
      nameIn.setAttribute("aria-label", "Formula name");
      var text = el("textarea", {rows: 2, on: {input: function (e) { f.text = e.target.value; schedulePreview(); }}});
      text.textContent = f.text || "";
      text.setAttribute("aria-label", "Formula rule");
      list.appendChild(item([el("label", {className: "stack-label", text: "Name"}), nameIn, el("label", {className: "stack-label", text: "Rule"}), text],
        [removeButton(def.formulas, i, changed, "formula")]));
    });
    if (!def.formulas.length) list.appendChild(el("li", {className: "muted", text: "No formulas of its own."}));
  }

  function renderChart() {
    var type = document.getElementById("chart-type");
    var total = document.getElementById("chart-total");
    type.value = def.chart ? def.chart.type : "";
    total.innerHTML = "";
    def.totals.forEach(function (t, i) { total.appendChild(el("option", {value: String(i), text: totalLabel(t, i)})); });
    if (def.chart) total.value = String(def.chart.total);
  }

  function renderAll() {
    renderPalette();
    renderColumns();
    renderGroups();
    renderTotals();
    renderSort();
    renderFilters();
    renderParams();
    renderOwnFormulas();
    renderChart();
    renderHaving();
  }

  // ---- Changes and preview ----------------------------------------------------------------------------

  function changed() { renderAll(); schedulePreview(); }

  function schedulePreview() {
    clearTimeout(pendingPreview);
    pendingPreview = setTimeout(preview, 600);
  }

  function preview() {
    var status = document.getElementById("preview-status");
    var errors = document.getElementById("preview-errors");
    var body = document.getElementById("preview-body");
    status.textContent = "Checking the report…";
    fetch(DATA.previewUrl, {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(collect()), credentials: "same-origin"
    }).then(function (r) { return r.json(); }).then(function (data) {
      errors.innerHTML = "";
      if (data.errors && data.errors.length) {
        errors.hidden = false;
        data.errors.forEach(function (msg) { errors.appendChild(el("div", {text: msg})); });
        status.textContent = "Fix the problems above to see the preview.";
        body.innerHTML = "";
        return;
      }
      errors.hidden = true;
      body.innerHTML = data.html || "";
      status.textContent = (data.truncated ? "Preview of the first rows only. " : "") +
        "The saved report shows every row, on screen, in print and in exports.";
    }).catch(function () {
      status.textContent = "The preview could not be updated. Check your connection and try again.";
    });
  }

  function collect() {
    return {
      source: source, title: "", columns: def.columns, groups: def.groups, totals: def.totals, sort: def.sort,
      filters: def.filters.map(function (f) {
        return {key: f.key, op: f.op, param: f.param || null, value: f.param ? null : f.value};
      }),
      having: def.having, formulas: def.formulas, parameters: def.parameters,
      remember_answers: document.getElementById("remember").checked, chart: chartValue()
    };
  }

  function chartValue() {
    var type = document.getElementById("chart-type").value;
    if (!type) return null;
    return {type: type, total: parseInt(document.getElementById("chart-total").value || "0", 10)};
  }

  // ---- Buttons and drag and drop ------------------------------------------------------------------------

  document.addEventListener("click", function (e) {
    var action = e.target && e.target.getAttribute && e.target.getAttribute("data-action");
    if (!action) return;
    if (action === "add-group") {
      if (def.groups.length >= LIMITS.groups) return;
      var key = document.getElementById("group-add").value;
      if (key) { def.groups.push({key: key, desc: false}); changed(); }
    } else if (action === "add-total") {
      if (def.totals.length >= LIMITS.totals) return;
      def.totals.push({fn: "count", of: ""}); changed();
    } else if (action === "add-having") {
      if (!def.totals.length) return;
      def.having.push({total: 0, op: ">", value: "0"}); changed();
    } else if (action === "add-sort") {
      def.sort.push({key: allNames()[0] ? allNames()[0].value : "", desc: false}); changed();
    } else if (action === "add-filter") {
      if (def.filters.length >= LIMITS.filters) return;
      var first = filterableFields()[0];
      def.filters.push({key: first ? first.key : "", op: defaultOpFor(first ? first.key : ""), param: null, value: ""}); changed();
    } else if (action === "add-param") {
      if (def.parameters.length >= LIMITS.parameters) return;
      var n = def.parameters.length + 1;
      def.parameters.push({name: "question_" + n, label: "Question " + n, type: "date_range", required: false,
        ask_every_time: false, default: "last_30", min: null, max: null, options: [], options_field: null});
      changed();
    } else if (action === "add-formula") {
      if (def.formulas.length >= LIMITS.formulas) return;
      def.formulas.push({name: "formula_" + (def.formulas.length + 1), text: ""}); changed();
    }
  });

  document.getElementById("preview-now").addEventListener("click", preview);
  document.getElementById("remember").addEventListener("change", schedulePreview);
  document.getElementById("chart-type").addEventListener("change", function () { def.chart = chartValue(); schedulePreview(); });
  document.getElementById("chart-total").addEventListener("change", function () { def.chart = chartValue(); schedulePreview(); });

  document.getElementById("builder-form").addEventListener("submit", function () {
    document.getElementById("definition-field").value = JSON.stringify(collect());
  });

  if (window.Sortable) {
    var palette = document.getElementById("palette");
    var paletteFormulas = document.getElementById("palette-formulas");
    var columns = document.getElementById("columns");
    [palette, paletteFormulas].forEach(function (p) {
      Sortable.create(p, {group: {name: "report-columns", pull: "clone", put: false}, sort: false});
    });
    Sortable.create(columns, {
      group: {name: "report-columns", put: true}, animation: 120,
      onAdd: function (evt) {
        var key = evt.item.getAttribute("data-key");
        var kind = evt.item.getAttribute("data-kind");
        evt.item.parentNode.removeChild(evt.item);
        if (key && def.columns.length < LIMITS.columns) def.columns.splice(evt.newIndex, 0, {kind: kind, key: key});
        changed();
      },
      onEnd: function (evt) {
        if (evt.from !== columns || evt.oldIndex === evt.newIndex) return;
        var moved = def.columns.splice(evt.oldIndex, 1)[0];
        def.columns.splice(evt.newIndex, 0, moved);
        changed();
      }
    });
  }

  renderAll();
  schedulePreview();
})();

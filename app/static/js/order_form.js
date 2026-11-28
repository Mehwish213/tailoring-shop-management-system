// Adds / removes garment rows on the "New order" page.
(function () {
  var container = document.getElementById("items");
  var template = document.getElementById("itemTemplate");
  var counter = 0;

  function addRow() {
    var html = template.innerHTML.replace(/__IDX__/g, counter);
    var wrapper = document.createElement("div");
    wrapper.innerHTML = html.trim();
    var row = wrapper.firstElementChild;
    row.querySelector(".remove-item").addEventListener("click", function () {
      if (container.children.length > 1) { row.remove(); renumber(); }
    });
    container.appendChild(row);
    bindReferencePreview(row);
    counter += 1;
    renumber();
  }

  function renumber() {
    Array.prototype.forEach.call(container.children, function (row, i) {
      row.querySelector(".row-number").textContent = i + 1;
    });
  }

  function bindReferencePreview(row) {
    var input = row.querySelector(".reference-image-input");
    if (!input) return;
    input.addEventListener("change", function () {
      var preview = row.querySelector(".reference-preview");
      preview.innerHTML = "";
      var file = input.files[0];
      if (!file) return;
      if (!/^image\/(png|jpeg|gif|webp)$/.test(file.type)) {
        preview.innerHTML = '<div class="text-danger small">Choose a PNG, JPG, GIF or WEBP image.</div>';
        input.value = "";
        return;
      }
      if (file.size > 5 * 1024 * 1024) {
        preview.innerHTML = '<div class="text-danger small">Image must be smaller than 5 MB.</div>';
        input.value = "";
        return;
      }
      var url = URL.createObjectURL(file);
      preview.innerHTML = '<img src="' + url + '" class="thumb" style="width:120px;height:120px;object-fit:cover" alt="Reference preview">' +
        '<button type="button" class="btn btn-sm btn-outline-danger ms-2 remove-reference">Remove / replace</button>';
      preview.querySelector(".remove-reference").addEventListener("click", function () {
        input.value = "";
        preview.innerHTML = "";
      });
    });
  }

  function toggleMethod() {
    var method = document.querySelector("input[name=measurement_method]:checked");
    var box = document.getElementById("suitBox");
    if (box) { box.classList.toggle("d-none", !method || method.value !== "REFERENCE_SUIT"); }
  }

  document.getElementById("addItem").addEventListener("click", addRow);
  document.querySelectorAll("input[name=measurement_method]").forEach(function (r) {
    r.addEventListener("change", toggleMethod);
  });
  addRow();
  toggleMethod();
})();

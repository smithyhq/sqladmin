// One delete dialog serves every delete link: point its button at the link's
// URL. htmx follows the server's HX-Redirect header after the delete.
function prepareDeleteModal(element) {
  if (typeof htmx === "undefined") {
    throw new Error(
      "SQLAdmin: htmx is not loaded, so Delete does nothing. A template that " +
      "replaces base.html must load it before main.js; see \"Upgrading " +
      "templates that override SQLAdmin's\" in the docs."
    );
  }

  var name = String(element.data("name"));
  var pk = String(element.data("pk"));
  var text = document.getElementById("modal-delete-text");
  // An overridden delete.html may not have the translated data-template.
  var template = text.dataset.template || "This will permanently delete {name} {pk}?";
  text.textContent = template.split("{name}").join(name).split("{pk}").join(pk);

  var button = document.getElementById("modal-delete-button");
  button.setAttribute("hx-delete", element.data("url"));
  htmx.process(button, true); // re-read the changed hx-delete
}

$(document).on('show.bs.modal', '#modal-delete', function (event) {
  prepareDeleteModal($(event.relatedTarget));
});

document.addEventListener('htmx:response:error', function (event) {
  if (event.target.id !== 'modal-delete-button') {
    return;
  }

  const ctx = event.detail.ctx;
  const contentType = ctx.response.headers.get('Content-Type') || '';

  if (contentType.includes('text/html')) {
    document.open();
    document.write(ctx.text);
    document.close();
  } else {
    alert(ctx.text);
  }
});

// No response at all: the network failed or the request was aborted.
document.addEventListener('htmx:error', function (event) {
  if (event.target.id !== 'modal-delete-button') {
    return;
  }

  const message = event.target.dataset.errorText || 'The request failed';
  alert(event.detail.error ? message + ': ' + event.detail.error : message);
});

// Handle import modal
$(document).on('shown.bs.modal', '#modal-import', function (event) {
  const trigger = $(event.relatedTarget);
  const frm = $('#modal-import-form');
  const importUrl = trigger.data('url');

  if (importUrl) {
    frm.attr('action', importUrl);
  }

  $('#csvfile').val('');
  $('#csvfile-name').text($('#csvfile-name').data('empty-text'));
  $('#csvfile-button').removeClass('disabled').attr('aria-disabled', 'false');
  $('#continue-on-error').prop('checked', false);
  $('#modal-import-text').text('').attr('class', 'd-none');
  $('#modal-import-progress').addClass('d-none');
  $('#modal-import-progress-bar').css('width', '0%');
  $('#modal-import-progress-text').text(
    formatImportTemplate(
      $('#modal-import-progress-text').data('initial-template'),
      { processed: 0, total: 0 }
    )
  );
});

$(document).on('change', '#csvfile', function () {
  const fileInput = this;
  const file = fileInput && fileInput.files && fileInput.files.length ? fileInput.files[0] : null;
  $('#csvfile-name').text(file ? file.name : $('#csvfile-name').data('empty-text'));
});

function setImportInputsDisabled(disabled) {
  $('#csvfile').prop('disabled', disabled);
  $('#continue-on-error').prop('disabled', disabled);
  $('#csvfile-button')
    .toggleClass('disabled', disabled)
    .attr('aria-disabled', disabled ? 'true' : 'false');
}

let missedRowsCsvUrl = null;
let missedRowsTxtUrl = null;
let activeImportController = null;
let importInProgress = false;
let persistingTickerId = null;
let persistingStartedAtMs = null;
let lastProgressSnapshot = { processed: 0, total: 0, imported: 0, skipped: 0 };

function stopPersistingTicker() {
  if (persistingTickerId) {
    clearInterval(persistingTickerId);
    persistingTickerId = null;
  }
  persistingStartedAtMs = null;
}

function renderPersistingProgressText() {
  if (persistingStartedAtMs == null) {
    return;
  }

  const elapsedSeconds = Math.max(
    0,
    Math.floor((Date.now() - persistingStartedAtMs) / 1000)
  );

  $('#modal-import-progress-text').text(
    formatImportTemplate(
      $('#modal-import-progress-text').data('persisting-template'),
      {
        imported: lastProgressSnapshot.imported,
        skipped: lastProgressSnapshot.skipped,
        processed: lastProgressSnapshot.processed,
        total: lastProgressSnapshot.total,
        seconds: elapsedSeconds,
      }
    )
  );
}

function startPersistingTicker(processed, total, imported, skipped) {
  lastProgressSnapshot = {
    processed: processed,
    total: total,
    imported: imported,
    skipped: skipped,
  };

  if (persistingTickerId) {
    return;
  }

  persistingStartedAtMs = Date.now();
  renderPersistingProgressText();
  persistingTickerId = setInterval(renderPersistingProgressText, 1000);
}

function updateImportProgress(processed, total, imported, skipped) {
  const safeTotal = total > 0 ? total : 1;
  const percentage = Math.min(100, Math.round((processed / safeTotal) * 100));
  const isPersistingPhase = arguments.length > 4 && arguments[4] === 'persisting';

  lastProgressSnapshot = {
    processed: processed,
    total: total,
    imported: imported,
    skipped: skipped,
  };

  $('#modal-import-progress').removeClass('d-none');
  $('#modal-import-progress-bar').css('width', percentage + '%');

  if (isPersistingPhase) {
    startPersistingTicker(processed, total, imported, skipped);
    return;
  }

  stopPersistingTicker();
  $('#modal-import-progress-text').text(
    formatImportTemplate(
      $('#modal-import-progress-text').data('progress-template'),
      { imported: imported, skipped: skipped, processed: processed, total: total }
    )
  );
}

function revokeMissedRowsUrls() {
  if (missedRowsCsvUrl) {
    URL.revokeObjectURL(missedRowsCsvUrl);
    missedRowsCsvUrl = null;
  }
  if (missedRowsTxtUrl) {
    URL.revokeObjectURL(missedRowsTxtUrl);
    missedRowsTxtUrl = null;
  }
}

function csvCell(value) {
  const text = value == null ? '' : String(value);
  return '"' + text.replace(/"/g, '""') + '"';
}

function buildMissedRowsCsv(missedRows) {
  if (!missedRows.length) {
    return '';
  }

  const dataColumns = Object.keys(missedRows[0].data || {});
  const header = ['line', 'errors'].concat(dataColumns);
  const lines = [header.map(csvCell).join(',')];

  missedRows.forEach(function (row) {
    const errorText = JSON.stringify(row.errors || {});
    const rowValues = [row.line, errorText];

    dataColumns.forEach(function (column) {
      rowValues.push((row.data || {})[column]);
    });

    lines.push(rowValues.map(csvCell).join(','));
  });

  return lines.join('\n');
}

function buildMissedRowsTxt(missedRows) {
  return missedRows.map(function (row) {
    return [
      'Line: ' + row.line,
      'Data: ' + JSON.stringify(row.data || {}),
      'Errors: ' + JSON.stringify(row.errors || {})
    ].join('\n');
  }).join('\n\n');
}

function createDownloadUrl(content, mimeType) {
  const blob = new Blob([content], { type: mimeType });
  return URL.createObjectURL(blob);
}

function updateMissedRowsDownloads(missedRows) {
  revokeMissedRowsUrls();

  if (!missedRows.length) {
    $('#modal-import-result-missed').addClass('d-none');
    $('#modal-import-download-csv').attr('href', '#');
    $('#modal-import-download-txt').attr('href', '#');
    return;
  }

  const csvContent = buildMissedRowsCsv(missedRows);
  const txtContent = buildMissedRowsTxt(missedRows);

  missedRowsCsvUrl = createDownloadUrl(csvContent, 'text/csv;charset=utf-8');
  missedRowsTxtUrl = createDownloadUrl(txtContent, 'text/plain;charset=utf-8');

  $('#modal-import-download-csv').attr('href', missedRowsCsvUrl);
  $('#modal-import-download-txt').attr('href', missedRowsTxtUrl);
  $('#modal-import-result-missed').removeClass('d-none');
}

function showImportResult(result) {
  const title = result.ok ? 'Import completed' : 'Import failed';
  const summary = result.summary || 'No summary available.';
  const missedRows = result.missed_rows || [];

  $('#modal-import-result-title').text(title);
  $('#modal-import-result-summary').text(summary);

  updateMissedRowsDownloads(missedRows);

  showModal('modal-import-result');
}

$('#modal-import-refresh').on('click', function () {
  window.location.reload();
});

$(document).on('hidden.bs.modal', '#modal-import-result', function () {
  revokeMissedRowsUrls();
});

$(document).on('hidden.bs.modal', '#modal-import', function () {
  if (importInProgress && activeImportController) {
    activeImportController.abort();
  }
});

$(document).on('click', '#modal-import-cancel', function () {
  if (importInProgress && activeImportController) {
    activeImportController.abort();
  }
});

$(document).on('submit', '#modal-import-form', function (e) {
  e.preventDefault();

  const frm = $(this);
  const submitButton = $('#modal-import-button');
  const csvInput = $('#csvfile')[0];
  const continueCheckbox = $('#continue-on-error');
  const file = csvInput && csvInput.files ? csvInput.files[0] : null;

  if (importInProgress) {
    return;
  }

  if (!file) {
    $('#modal-import-text').text('Please select a CSV file.').attr('class', 'alert alert-danger');
    return;
  }

  const formData = new FormData();
  formData.append('csvfile', file);
  formData.append('continue_on_error', $('#continue-on-error').is(':checked') ? '1' : '0');

  activeImportController = new AbortController();
  importInProgress = true;
  submitButton.prop('disabled', true);
  setImportInputsDisabled(true);
  stopPersistingTicker();
  updateImportProgress(0, 0, 0, 0);

  fetch(frm.attr('action'), {
    method: frm.attr('method'),
    body: formData,
    signal: activeImportController.signal,
    headers: {
      Accept: 'application/x-ndjson'
    }
  })
    .then(async function (response) {
      if (!response.ok || !response.body) {
        const message = await response.text();
        throw new Error(message || 'An error occurred while importing CSV.');
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let finalResult = null;

      while (true) {
        const chunk = await reader.read();
        if (chunk.done) {
          break;
        }

        buffer += decoder.decode(chunk.value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        lines.forEach(function (line) {
          if (!line.trim()) {
            return;
          }

          const event = JSON.parse(line);
          if (event.type === 'progress') {
            updateImportProgress(
              event.processed,
              event.total,
              event.imported,
              event.skipped,
              event.phase
            );
          } else if (event.type === 'result') {
            finalResult = event;
          }
        });
      }

      if (!finalResult) {
        throw new Error('Import did not return a final result.');
      }

      importInProgress = false;
      stopPersistingTicker();
      $('#modal-import').modal('hide');
      showImportResult(finalResult);
    })
    .catch(function (error) {
      if (error && error.name === 'AbortError') {
        $('#modal-import-text').text('Import canceled from browser. Server may still finalize in-flight work.');
        $('#modal-import-text').attr('class', 'alert alert-warning');
        return;
      }

      $('#modal-import-text').text(error.message || 'An error occurred while importing CSV.');
      $('#modal-import-text').attr('class', 'alert alert-danger');
    })
    .finally(function () {
      importInProgress = false;
      stopPersistingTicker();
      activeImportController = null;
      submitButton.prop('disabled', false);
      setImportInputsDisabled(false);
    });
});

// One-time secret modal
document.addEventListener('DOMContentLoaded', function () {
  var modalEl = document.getElementById('modal-secret');
  if (!modalEl) {
    return;
  }
  document.getElementById('modal-secret-trigger').click();
  var nextUrl = modalEl.dataset.nextUrl;
  if (nextUrl) {
    modalEl.addEventListener('hidden.bs.modal', function () {
      window.location.replace(nextUrl);
    });
  }
  var copyButton = document.getElementById('modal-secret-copy');
  var secretValueInput = document.getElementById('modal-secret-value');
  if (copyButton && secretValueInput) {
    copyButton.addEventListener('click', function () {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(secretValueInput.value);
      }
    });
  }
});

// Search
$(document).on('click', '#search-button', function () {
  var searchTerm = encodeURIComponent($("#search-input").val());

  newUrl = "";
  if (window.location.search && window.location.search.indexOf('search=') != -1) {
    newUrl = window.location.search.replace(/search=[^&]*/, "search=" + searchTerm);
  } else if (window.location.search) {
    newUrl = window.location.search + "&search=" + searchTerm;
  } else {
    newUrl = window.location.search + "?search=" + searchTerm;
  }
  window.location.href = newUrl;
});

// Reset search
$(document).on('click', '#search-reset', function () {
  if (window.location.search && window.location.search.indexOf('search=') != -1) {
    window.location.href = window.location.search.replace(/search=[^&]*/, "");
  }
});

// Press enter to search
$(document).on('keypress', '#search-input', function (e) {
  if (e.which === 13) {
    $('#search-button').trigger('click');
  }
});

// Init a timeout variable to be used below
var timeout = null;
// Search
$(document).on('keyup', '#search-input', function (e) {
  clearTimeout(timeout);
  if ($(this).data('searchAutoSubmit') === false) {
    return;
  }
  // Make a new timeout set to go off in 1000ms (1 second)
  timeout = setTimeout(function () {
    $('#search-button').trigger('click');
  }, 1000);
});

// Date picker
$(':input[data-role="datepicker"]:not([readonly])').each(function () {
  $(this).flatpickr({
    enableTime: false,
    allowInput: true,
    dateFormat: "Y-m-d",
  });
});

// DateTime picker
$(':input[data-role="datetimepicker"]:not([readonly])').each(function () {
  $(this).flatpickr({
    enableTime: true,
    allowInput: true,
    enableSeconds: true,
    time_24hr: true,
    dateFormat: "Y-m-d H:i:s",
  });
});

// Ajax Refs
$(':input[data-role="select2-ajax"]').each(function () {
  var $select = $(this);

  var allowBlank = !!$select.data("allowBlank");
  var isMultiple = !!$select.prop("multiple");
  var placeholderText = $select.attr("placeholder") || "Search";
  var originalName = $select.attr("name");

  var select2AjaxOptions = {
    minimumInputLength: 1,
    placeholder: placeholderText,
    ajax: {
      url: $select.data("url"),
      dataType: 'json',
      data: function (params) {
        return {
          name: originalName,
          term: params.term,
        }
      }
    }
  };

  if (allowBlank && !isMultiple) {
    select2AjaxOptions.allowClear = true;
  }

  $select.select2(select2AjaxOptions);

  var existing_data = $select.data("json") || [];
  existing_data.forEach(function (data) {
    var option = new Option(data.text, data.id, true, true);
    $select.append(option);
  });

  $select.trigger('change');
});


// Checkbox select. This and the bulk delete and custom action handlers below
// listen on the document, so they also work after the list was swapped.
$(document).on('click', '#select-all', function () {
  $('input.select-box:checkbox').prop('checked', this.checked);
});

// The list's sort, page and page size links swap #list-content with htmx
// (list_links in list.html).
function isListLink(element) {
  return element instanceof HTMLAnchorElement &&
    element.closest('#list-content [hx-boost\\:inherited]') !== null;
}

function loadAsPage(link) {
  window.location.href = link.href;
}

// An error page or a response without the list (such as a proxy's login page)
// would empty the list: load the link as a normal page instead. Cancelling
// here also keeps the URL out of the history.
document.addEventListener('htmx:before:swap', function (event) {
  if (!isListLink(event.target)) {
    return;
  }
  var ctx = event.detail.ctx;
  var page = new DOMParser().parseFromString(ctx.text || '', 'text/html');
  if (ctx.response.status >= 400 || !page.getElementById('list-content')) {
    event.preventDefault();
    loadAsPage(event.target);
    return;
  }
  // A search typed while the request ran would fire on the new, empty search
  // box. A full page load dropped it too.
  clearTimeout(timeout);
  // Tooltips of the rows about to be removed.
  document.querySelectorAll('#list-content [data-bs-toggle="tooltip"]').forEach(function (element) {
    var tooltip = window.tabler.bootstrap.Tooltip.getInstance(element);
    if (tooltip) {
      tooltip.dispose();
    }
  });
});

// Firefox also fails a loading swap with a network error when the user leaves
// the page, for example with an Edit link. That navigation must win.
// (pagehide comes too late for this in Firefox.) Firefox reports that error
// at once; a download, a mailto: link or a stopped page load also fires
// beforeunload but keeps the page, so the flag clears again after a second.
var leavingPage = false;
window.addEventListener('beforeunload', function () {
  leavingPage = true;
  setTimeout(function () {
    leavingPage = false;
  }, 1000);
});
document.addEventListener('htmx:before:request', function (event) {
  if (isListLink(event.target)) {
    leavingPage = false;
    // A sort or page click wins over a search still waiting to run.
    clearTimeout(timeout);
  }
});

// No response at all: the network failed.
document.addEventListener('htmx:error', function (event) {
  if (isListLink(event.target) && !leavingPage) {
    loadAsPage(event.target);
  }
});

// Tabler sets up tooltips only on page load; same delay as tabler.min.js.
document.addEventListener('htmx:after:swap', function () {
  document.querySelectorAll('#list-content [data-bs-toggle="tooltip"]').forEach(function (element) {
    window.tabler.bootstrap.Tooltip.getOrCreateInstance(element, { delay: { show: 50, hide: 50 } });
  });
});

// Like a normal link to the current URL, clicking the current page or page
// size replaces the history entry instead of adding one.
document.addEventListener('htmx:before:history:update', function (event) {
  var action = event.detail.history;
  if (isListLink(event.detail.sourceElement) &&
      action.path === window.location.pathname + window.location.search) {
    action.type = 'replace';
  }
});

// The language links outside the list keep the URL of the page load: move
// them to the URL htmx pushed, so a switch keeps the sort and page.
document.addEventListener('htmx:after:history:update', function () {
  document.querySelectorAll('a[data-lang]').forEach(function (link) {
    var url = new URL(window.location.href);
    url.searchParams.set('lang', link.dataset.lang);
    link.href = url.href;
  });
});

function showModal(modalId) {
  var modalElement = document.getElementById(modalId);
  if (!modalElement) {
    return;
  }
  // Use Tabler bundled Bootstrap.
  window.tabler.bootstrap.Modal.getOrCreateInstance(modalElement).show();
}

// Bulk delete
$(document).on('click', '#action-delete', function () {
  var pks = [];
  $('.select-box').each(function () {
    if ($(this).is(':checked')) {
      pks.push($(this).siblings().get(0).value);
    }
  });

  // Build the URL from the attribute, not from .data("url"), which holds the
  // URL of the previous bulk delete. Bootstrap opens the dialog before this
  // handler runs, so prepare it again with the selected rows.
  $('#action-delete').data("pk", pks);
  $('#action-delete').data("url", $(this).attr('data-url') + '?pks=' + pks.join(","));
  prepareDeleteModal($('#action-delete'));
  showModal('modal-delete');
});

// Custom actions
function submitCustomAction(url, method) {
  if (method !== 'POST') {
    window.location.href = url;
    return;
  }

  var form = document.createElement('form');
  form.method = 'POST';
  form.action = url;
  form.style.display = 'none';
  document.body.appendChild(form);
  form.submit();
}

$(document).on('click', "[id^='action-custom-']", function () {
  var pks = [];
  $('.select-box').each(function () {
    if ($(this).is(':checked')) {
      pks.push($(this).siblings().get(0).value);
    }
  });

  submitCustomAction(
    $(this).attr('data-url') + '?pks=' + pks.join(","),
    $(this).attr('data-action-method')
  );
});

// Select2 Tags
$(':input[data-role="select2-tags"]').each(function () {
  $(this).select2({
    tags: true,
    multiple: true,
  });

  existing_data = $(this).data("json") || [];
  for (var i = 0; i < existing_data.length; i++) {
    var option = new Option(existing_data[i], existing_data[i], true, true);
    $(this).append(option).trigger('change');
  }
});

function copyToClipboard(element, value) {
  navigator.clipboard.writeText(value)
    .then(() => {
      const alertElement = element.nextElementSibling;
      if (
        alertElement &&
        alertElement.classList.contains('alert') &&
        alertElement.classList.contains('alert-primary')
      ) {
        alertElement.classList.remove('fade');
        setTimeout(() => {
          alertElement.classList.add('fade');
        }, 2000);
      }
    })
    .catch(err => {
      console.error('Failed to copy text: ', err);
    });
}

// Automatically resize textarea on input events.
$('.autoresize-textarea').each(function () {
  const $textarea = $(this);
  if (!$textarea) return;

  const updateTextareaHeight = () => {
    $textarea.css('height', 'auto');
    $textarea.css('height', $textarea[0].scrollHeight + 'px');
  };

  $textarea.on('input propertychange', function () {
    updateTextareaHeight();
  });

  updateTextareaHeight(); // Resize on start
});


// Displays the number of characters in the text field.
$('.chars-count-label').each(function () {
  const $charsCountLabel = $(this);
  if (!$charsCountLabel) return;

  const $textarea = $charsCountLabel.prev('textarea');
  if (!$textarea.length) return;

  const $maxLength = parseInt($textarea.attr('maxlength'), 10) || 0;

  const updateCharsCountLabel = () => {
    if (!$charsCountLabel.length) return;

    const $currentLength = $textarea.val().length;
    $charsCountLabel.text(`Number of characters: ${$currentLength}${$maxLength ? ` / ${$maxLength}` : ''}`);
    $charsCountLabel.toggleClass('warning', $maxLength > 0 && $currentLength >= $maxLength);
  };

  $textarea.on('input propertychange', function () {
    updateCharsCountLabel();
  });

  updateCharsCountLabel(); // Show on start
});

// Substitute %(name)s placeholders in a translated template with values, so
// scripts only inject numbers and the surrounding text keeps its language.
function formatImportTemplate(template, values) {
  return String(template || '').replace(/%\((\w+)\)s/g, function (match, key) {
    return Object.prototype.hasOwnProperty.call(values, key) ? values[key] : match;
  });
}

// Remember which sidebar category groups are expanded.
//
// The menu is server rendered, so every click on it reloads the whole page.
// Without this, each navigation resets every group back to its default state.
// The expanded groups are stored per admin instance, and Bootstrap's dropdowns
// are configured with `data-bs-auto-close="false"` so toggling one group never
// touches the others.
(function () {
  var navbar = document.querySelector('[data-sqladmin-menu]');
  if (!navbar) return;

  var storageKey = 'sqladmin:menu:' + (navbar.getAttribute('data-sqladmin-menu') || '');

  // localStorage throws when it is unavailable (private mode, disabled site
  // data) and the stored value can be stale, so every access is guarded. A
  // failure only costs the user the remembered state, the menu still works.
  function readExpanded() {
    try {
      var stored = JSON.parse(window.localStorage.getItem(storageKey));
      return Array.isArray(stored) ? stored : [];
    } catch (error) {
      return [];
    }
  }

  function writeExpanded(names) {
    try {
      window.localStorage.setItem(storageKey, JSON.stringify(names));
    } catch (error) {
      // Ignored on purpose, see above.
    }
  }

  function categoryNameOf(element) {
    var item = element && element.closest
      ? element.closest('[data-sqladmin-menu-category]')
      : null;
    return item ? item.getAttribute('data-sqladmin-menu-category') : null;
  }

  function rememberCategory(name, isExpanded) {
    var names = readExpanded().filter(function (stored) { return stored !== name; });
    if (isExpanded) names.push(name);
    writeExpanded(names);
  }

  // Bootstrap marks both the toggle and the menu with `show`, and reads the
  // class back off the toggle to decide what a click should do. Restoring only
  // one of the two makes the next click a no-op.
  var expanded = readExpanded();
  Array.prototype.forEach.call(
    navbar.querySelectorAll('[data-sqladmin-menu-category]'),
    function (item) {
      var name = item.getAttribute('data-sqladmin-menu-category');
      if (expanded.indexOf(name) === -1) return;

      var toggle = item.querySelector('[data-bs-toggle="dropdown"]');
      var dropdown = item.querySelector('.dropdown-menu');
      if (!toggle || !dropdown) return;

      toggle.classList.add('show');
      toggle.setAttribute('aria-expanded', 'true');
      dropdown.classList.add('show');
    }
  );

  document.addEventListener('shown.bs.dropdown', function (event) {
    var name = categoryNameOf(event.target);
    if (name !== null) rememberCategory(name, true);
  });

  document.addEventListener('hidden.bs.dropdown', function (event) {
    var name = categoryNameOf(event.target);
    if (name !== null) rememberCategory(name, false);
  });
})();

// File inputs (FileInputWidget)

function fileInputContainer(element) {
  return $(element).closest('[data-role="file-input-container"]');
}

// The clear button empties the input. On an optional field it also asks the
// server to remove the stored file. A required field has no clear flag: its
// stored file is kept, so it is not struck through.
$(document).on('click', '[data-role="clear-file-input"]', function () {
  const $container = fileInputContainer(this);
  const fileInput = $container.find('input[type="file"]').get(0);
  if (!fileInput) return;

  fileInput.value = '';
  delete fileInput.dataset.preloaded;
  const $clearFlag = $container.find('[data-role="clear-file-flag"]');
  if ($clearFlag.length === 0) return;
  $clearFlag.val('on');
  $container
    .find('[data-role="file-current-value"]')
    .addClass('text-decoration-line-through');
});

// A file the user picks replaces the stored one, so it cancels a clear.
$(document).on('change', '[data-role="file-input-container"] input[type="file"]', function () {
  const $container = fileInputContainer(this);
  delete this.dataset.preloaded;
  $container.find('[data-role="clear-file-flag"]').val('');
  $container
    .find('[data-role="file-current-value"]')
    .removeClass('text-decoration-line-through');
});

// A preloaded file the user left as it is is not sent back: the server keeps
// the stored file for an empty input, instead of writing a copy of it.
$(document).on('submit', 'form:has([data-role="file-input-container"])', function () {
  $(this)
    .find('[data-role="file-input-container"] input[type="file"]')
    .each(function () {
      if (this.dataset.preloaded) {
        this.value = '';
      }
    });
});

// Puts the stored file embedded in the page into its file input, as if the
// user picked it.
async function handlePreloadedFile(container) {
  const $container = $(container);
  const base64Data = $container.attr('data-base64');
  const filename = $container.attr('data-filename');
  const mimetype = $container.attr('data-mimetype') || 'application/octet-stream';
  const fileInput = $container.find('input[type="file"]').get(0);
  if (!base64Data || !filename || !fileInput) return;

  // Setting `input.files` from a DataTransfer needs Safari 14.1+. Where it is
  // not supported this throws, and the catch below leaves the input empty on
  // purpose: an empty input keeps the stored file.
  try {
    const bytes = Uint8Array.from(window.atob(base64Data), (c) => c.charCodeAt(0));
    const file = new File([bytes], filename, { type: mimetype });
    const dt = new DataTransfer();
    dt.items.add(file);
    fileInput.files = dt.files;
    fileInput.dataset.preloaded = '1';
  } catch (error) {
    // The input stays empty, which keeps the stored file.
    console.error(`Could not preload the stored file "${filename}"`, error);
  }
}

$(document).ready(async function () {
  const containers = $('[data-role="file-input-container"][data-base64]').get();
  await Promise.all(containers.map(handlePreloadedFile));
});

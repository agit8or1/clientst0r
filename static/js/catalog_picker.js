/* Price book item picker for the quote, invoice and contract editors
 * (roadmap 68.3 / 68.4). No inline handlers (CSP).
 *
 * Markup:
 *   <div data-catalog-picker data-lookup-url="/pricing/items/lookup/"
 *        data-distributor-url="/pricing/items/0/distributor-price/"
 *        data-client-select="select[name=client_org]"
 *        data-desc=".li-desc" data-price=".li-price" data-qty=".li-qty" data-item=".li-item">
 *     ... rows (tr) each with those inputs and a button.catalog-pick ...
 *   </div>
 * Picking an item fills the row's description and unit price with the
 * customer's resolved price and stores the item id in the row's hidden item
 * input; the server snapshots cost and list price on save. Prices stay
 * editable.
 */
(function () {
  'use strict';

  function csrfToken() {
    var el = document.querySelector('input[name="csrfmiddlewaretoken"]');
    if (el) return el.value;
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  function clientId(root) {
    var sels = (root.dataset.clientSelect || '').split('|');
    for (var i = 0; i < sels.length; i++) {
      var el = sels[i] && document.querySelector(sels[i]);
      if (el && el.value) return el.value;
    }
    return root.dataset.client || '';
  }

  function text(tag, cls, value) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (value !== undefined && value !== null) el.textContent = value;
    return el;
  }

  function setup(root) {
    var panel = text('div', 'catalog-panel card shadow-sm p-2 mt-2');
    panel.hidden = true;
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', 'Pick a price book item');
    var head = text('div', 'd-flex gap-2 align-items-center mb-2');
    var search = document.createElement('input');
    search.type = 'search';
    search.className = 'form-control form-control-sm';
    search.placeholder = 'Search the price book by SKU, name or category';
    search.setAttribute('aria-label', 'Search the price book');
    var close = text('button', 'btn btn-sm btn-outline-secondary', 'Close');
    close.type = 'button';
    head.appendChild(search);
    head.appendChild(close);
    var status = text('div', 'small text-muted mb-1');
    status.setAttribute('aria-live', 'polite');
    var list = text('div', 'list-group list-group-flush catalog-results');
    panel.appendChild(head);
    panel.appendChild(status);
    panel.appendChild(list);
    root.appendChild(panel);

    var activeRow = null;
    var timer = null;
    var meta = {};

    function q(row, key) {
      var sel = root.dataset[key];
      return sel ? row.querySelector(sel) : null;
    }

    function showSku(row, sku) {
      var badge = row.querySelector('.catalog-sku');
      if (badge) {
        badge.textContent = sku || '';
        badge.hidden = !sku;
      }
    }

    function apply(row, item) {
      var idEl = q(row, 'item');
      if (idEl) idEl.value = item.id;
      var desc = q(row, 'desc');
      if (desc) desc.value = item.name;
      var price = q(row, 'price');
      if (price && item.unit_price !== null) price.value = item.unit_price;
      var unit = row.querySelector('.bundle-unit');
      if (unit && !unit.value && item.unit) unit.value = item.unit;
      var period = row.querySelector('.bundle-period');
      if (period && item.recurring && item.billing_frequency) {
        var opt = period.querySelector('option[value="' + item.billing_frequency + '"]');
        if (opt) period.value = item.billing_frequency;
      } else if (period && !item.recurring) {
        period.value = 'one_time';
      }
      showSku(row, item.sku);
      [desc, price].forEach(function (el) {
        if (el) el.dispatchEvent(new Event('input', { bubbles: true }));
      });
      if (item.missing) {
        status.textContent = item.sku + ': ' + item.reason + ' Enter the price by hand.';
      } else {
        panel.hidden = true;
      }
    }

    function render(data) {
      list.textContent = '';
      meta = data;
      if (!data.items || !data.items.length) {
        status.textContent = 'No matching items.';
        return;
      }
      status.textContent = data.items.length + ' item(s). Prices are this customer\'s prices.';
      data.items.forEach(function (item) {
        var row = text('div', 'list-group-item d-flex flex-wrap gap-2 align-items-center');
        var pick = text('button', 'btn btn-sm btn-link text-start flex-grow-1 p-0');
        pick.type = 'button';
        pick.appendChild(text('code', 'me-1', item.sku));
        pick.appendChild(document.createTextNode(item.name));
        var info = text('span', 'small text-muted');
        var bits = [];
        bits.push(item.missing ? 'no price' : item.unit_price + ' ' + item.currency + (item.unit ? ' / ' + item.unit : ''));
        if (item.recurring) bits.push(item.billing_frequency_label);
        if (item.unit_cost !== undefined) bits.push('cost ' + (item.unit_cost === null ? 'unknown' : item.unit_cost));
        if (item.margin_pct !== undefined) bits.push('margin ' + item.margin_pct + '%');
        if (item.below_minimum) bits.push('below minimum');
        info.textContent = bits.join(' · ');
        pick.addEventListener('click', function () { if (activeRow) apply(activeRow, item); });
        row.appendChild(pick);
        row.appendChild(info);
        if (data.can_refresh_distributor && item.has_distributor && root.dataset.distributorUrl) {
          var dist = text('button', 'btn btn-sm btn-outline-secondary', 'Distributor price');
          dist.type = 'button';
          dist.title = 'Copy the distributor\'s current price into the price book cost';
          dist.addEventListener('click', function () { refresh(item, dist); });
          row.appendChild(dist);
        }
        list.appendChild(row);
      });
    }

    function load() {
      var url = new URL(root.dataset.lookupUrl, window.location.origin);
      url.searchParams.set('q', search.value || '');
      var c = clientId(root);
      if (c) url.searchParams.set('client', c);
      var qty = activeRow && q(activeRow, 'qty');
      if (qty && qty.value) url.searchParams.set('qty', qty.value);
      status.textContent = 'Searching…';
      fetch(url.toString(), { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
        .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
        .then(function (res) {
          if (!res.ok) { status.textContent = res.d.error || 'The price book could not be read.'; list.textContent = ''; return; }
          render(res.d);
        })
        .catch(function () { status.textContent = 'The price book could not be read.'; });
    }

    function refresh(item, btn) {
      btn.disabled = true;
      var body = new URLSearchParams();
      var c = clientId(root);
      if (c) body.set('client', c);
      fetch(root.dataset.distributorUrl.replace('/0/', '/' + item.id + '/'), {
        method: 'POST', credentials: 'same-origin', body: body,
        headers: { 'Accept': 'application/json', 'X-CSRFToken': csrfToken() }
      }).then(function (r) { return r.json(); })
        .then(function (d) { status.textContent = d.message || ''; load(); })
        .catch(function () { status.textContent = 'The distributor price could not be read.'; })
        .finally(function () { btn.disabled = false; });
    }

    search.addEventListener('input', function () {
      clearTimeout(timer);
      timer = setTimeout(load, 250);
    });
    search.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); clearTimeout(timer); load(); }
      if (e.key === 'Escape') { panel.hidden = true; }
    });
    close.addEventListener('click', function () { panel.hidden = true; });

    root.addEventListener('click', function (e) {
      var btn = e.target.closest('.catalog-pick');
      if (btn && root.contains(btn)) {
        activeRow = btn.closest('tr');
        panel.hidden = false;
        search.focus();
        load();
        return;
      }
      var un = e.target.closest('.catalog-unlink');
      if (un && root.contains(un)) {
        var row = un.closest('tr');
        var idEl = q(row, 'item');
        if (idEl) { idEl.value = ''; idEl.dispatchEvent(new Event('change', { bubbles: true })); }
        showSku(row, '');
      }
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('[data-catalog-picker]').forEach(setup);
  });
})();

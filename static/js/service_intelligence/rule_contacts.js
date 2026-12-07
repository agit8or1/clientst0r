// Communication rule form (115.1): the contact list shows the contacts of
// the customer chosen in "Contact's customer", loaded when it changes.
(function () {
  'use strict';
  function wire(contact) {
    var customer = document.getElementById(contact.dataset.contactsFor);
    var url = contact.form && contact.form.dataset.contactsUrl;
    if (!customer || !url) { return; }
    customer.addEventListener('change', function () {
      var chosen = customer.value;
      contact.innerHTML = '';
      var blank = document.createElement('option');
      blank.value = '';
      blank.textContent = '---------';
      contact.appendChild(blank);
      if (!chosen) { return; }
      contact.disabled = true;
      fetch(url + '?customer=' + encodeURIComponent(chosen),
            {credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}})
        .then(function (r) {
          if (!r.ok) { throw new Error('HTTP ' + r.status); }
          return r.json();
        })
        .then(function (data) {
          (data.contacts || []).forEach(function (c) {
            var opt = document.createElement('option');
            opt.value = String(c.id);
            opt.textContent = c.name;
            contact.appendChild(opt);
          });
        })
        .catch(function () {
          blank.textContent = 'Could not load contacts: save to reload the list';
        })
        .then(function () { contact.disabled = false; });
    });
  }
  document.addEventListener('DOMContentLoaded', function () {
    var lists = document.querySelectorAll('select[data-contacts-for]');
    for (var i = 0; i < lists.length; i++) { wire(lists[i]); }
  });
})();

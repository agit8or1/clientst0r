/* 116.23 custom sections: show a conditional field only while the field it
   depends on has the configured value. The server applies the same rule, so
   this is a convenience, not a check. */
(function () {
    'use strict';
    function valueOf(form, name) {
        var el = form.querySelector('[name="' + name + '"]');
        if (!el) { return ''; }
        if (el.type === 'checkbox') { return el.checked ? 'yes' : 'no'; }
        return (el.value || '').trim().toLowerCase();
    }
    function truthy(v) { return ['yes', 'true', '1', 'on'].indexOf(v) !== -1; }
    function refresh(form) {
        form.querySelectorAll('[data-c360-show-if]').forEach(function (el) {
            var want = (el.getAttribute('data-c360-show-value') || '').trim().toLowerCase();
            var src = form.querySelector('[name="' + el.getAttribute('data-c360-show-if') + '"]');
            var have = valueOf(form, el.getAttribute('data-c360-show-if'));
            var show = src && src.type === 'checkbox' ? (have === 'yes') === truthy(want) : have === want;
            var wrap = el.closest('[data-c360-field]') || el.parentNode;
            wrap.hidden = !show;
        });
    }
    document.querySelectorAll('form[data-c360-custom-form]').forEach(function (form) {
        refresh(form);
        form.addEventListener('change', function () { refresh(form); });
        form.addEventListener('input', function () { refresh(form); });
    });
}());

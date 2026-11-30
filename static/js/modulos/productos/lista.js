'use strict';

(function () {
    const list = document.querySelector('[data-product-list]');
    if (!list) return;

    const toolbar = list.querySelector('#bulk-productos');
    const master = list.querySelector('#pl-select-all');
    const rows = Array.from(list.querySelectorAll('.pl-row-select'));
    const count = list.querySelector('[data-selection-count]');

    function updateSelection() {
        const selected = rows.filter((checkbox) => checkbox.checked);

        if (toolbar) toolbar.hidden = selected.length === 0;
        if (count) {
            count.textContent = `${selected.length} seleccionado${selected.length === 1 ? '' : 's'}`;
        }
        if (master) {
            master.checked = rows.length > 0 && selected.length === rows.length;
            master.indeterminate = selected.length > 0 && selected.length < rows.length;
        }

        rows.forEach((checkbox) => {
            const row = checkbox.closest('tr');
            if (row) row.classList.toggle('is-selected', checkbox.checked);
        });
    }

    if (master) {
        master.addEventListener('change', function () {
            rows.forEach((checkbox) => {
                checkbox.checked = master.checked;
            });
            updateSelection();
        });
    }

    rows.forEach((checkbox) => {
        checkbox.addEventListener('change', updateSelection);
    });

    const clearSelection = list.querySelector('[data-clear-selection]');
    if (clearSelection) {
        clearSelection.addEventListener('click', function () {
            rows.forEach((checkbox) => {
                checkbox.checked = false;
            });
            if (toolbar) {
                const state = toolbar.querySelector('[name="estado"]');
                if (state) state.value = '';
            }
            updateSelection();
            if (master) master.focus();
        });
    }

    const menus = Array.from(list.querySelectorAll('.pl-action-menu'));
    menus.forEach((menu) => {
        menu.addEventListener('toggle', function () {
            if (!menu.open) return;
            menus.forEach((otherMenu) => {
                if (otherMenu !== menu) otherMenu.open = false;
            });
        });
    });

    document.addEventListener('click', function (event) {
        if (event.target.closest('.pl-action-menu')) return;
        menus.forEach((menu) => {
            menu.open = false;
        });
    });

    document.addEventListener('keydown', function (event) {
        if (event.key !== 'Escape') return;
        menus.forEach((menu) => {
            if (!menu.open) return;
            menu.open = false;
            menu.querySelector('summary').focus();
        });
    });

    updateSelection();
})();

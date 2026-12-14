/* ═══════════════════════════════════════════════════════
   dashboard.js
   Responsabilidad: abrir y cerrar el menú lateral del panel
   en pantallas pequeñas (hamburguesa + fondo oscuro).
   ═══════════════════════════════════════════════════════ */

'use strict';

(function () {
    const sidebar = document.getElementById('sidebar');
    const overlay = document.getElementById('dashboardOverlay');
    const toggle = document.getElementById('menuToggle');

    if (sidebar && overlay && toggle) {
        const pantallaMovil = window.matchMedia('(max-width: 768px)');

        function setMenu(abierto, devolverFoco) {
            sidebar.classList.toggle('is-open', abierto);
            overlay.classList.toggle('is-open', abierto);
            document.body.classList.toggle('menu-open', abierto);

            toggle.setAttribute('aria-expanded', String(abierto));
            toggle.setAttribute(
                'aria-label',
                abierto ? 'Cerrar menú' : 'Abrir menú'
            );

            if (abierto && devolverFoco) {
                const primero = sidebar.querySelector('a, summary, button');
                if (primero) primero.focus();
            } else if (!abierto && devolverFoco) {
                toggle.focus();
            }
        }

        toggle.addEventListener('click', function () {
            const abierto = sidebar.classList.contains('is-open');
            setMenu(!abierto, true);
        });

        overlay.addEventListener('click', function () {
            setMenu(false, true);
        });

        document.addEventListener('keydown', function (event) {
            if (
                event.key === 'Escape' &&
                sidebar.classList.contains('is-open')
            ) {
                setMenu(false, true);
            }
        });

        pantallaMovil.addEventListener('change', function (event) {
            if (!event.matches) {
                setMenu(false, false);
            }
        });
    }

    document.addEventListener('click', function (event) {
        const opener = event.target.closest('[data-dashboard-dialog-open]');
        if (opener) {
            const dialog = document.getElementById(
                opener.dataset.dashboardDialogOpen
            );

            if (dialog && typeof dialog.showModal === 'function') {
                dialog.showModal();
            }
            return;
        }

        const closer = event.target.closest('[data-dashboard-dialog-close]');
        if (closer) {
            const dialog = closer.closest('dialog');
            if (dialog) dialog.close();
            return;
        }

        const variantAdd = event.target.closest('[data-edit-variant-add]');
        if (variantAdd) {
            const dialog = variantAdd.closest('dialog');
            const firstInput = dialog && dialog.querySelector(
                '.dashboard-edit-variants__table tbody tr:last-child input:not([type="hidden"]):not([type="checkbox"])'
            );
            if (firstInput) {
                firstInput.scrollIntoView({ block: 'center', behavior: 'smooth' });
                firstInput.focus();
            }
        }
    });

    document
        .querySelectorAll('[data-dashboard-dialog-autoshow]')
        .forEach(function (dialog) {
            if (typeof dialog.showModal === 'function') {
                dialog.showModal();
            }
        });

    document.querySelectorAll('[data-character-counter]').forEach(function (counter) {
        const field = document.getElementById(counter.dataset.fieldId);
        if (!field) return;

        const limit = counter.dataset.limit;
        const update = function () {
            const length = field.value.length;
            counter.textContent = limit
                ? `${length} / ${limit}`
                : `${length} caracteres`;
        };

        field.addEventListener('input', update);
        update();
    });

    document.querySelectorAll('.categories-status-toggle input[type="checkbox"]').forEach(function (checkbox) {
        const badge = checkbox.closest('.categories-status-toggle')
            .querySelector('[data-category-visibility]');
        if (!badge) return;

        const update = function () {
            const active = checkbox.checked;
            checkbox.setAttribute('aria-checked', String(active));
            badge.classList.toggle('is-hidden', !active);
            badge.textContent = active
                ? badge.dataset.activeLabel
                : badge.dataset.inactiveLabel;
        };

        checkbox.addEventListener('change', update);
        update();
    });
})();
(function () {
  let ddCounter = 0;

  function closeAll(exceptWrap) {
    document.querySelectorAll('.solace-dd.is-open').forEach((wrap) => {
      if (wrap === exceptWrap) return;
      wrap.classList.remove('is-open');
      const trig = wrap.querySelector('.solace-dd-trigger');
      const menu = wrap.querySelector('.solace-dd-menu');
      if (trig) trig.setAttribute('aria-expanded', 'false');
      if (menu) menu.classList.remove('is-open');
    });
  }

  function enhanceSelect(select) {
    if (!select || select.dataset.solaceEnhanced === '1') return;
    if (select.multiple || (select.size && select.size > 1)) return;

    select.dataset.solaceEnhanced = '1';
    ddCounter += 1;
    const menuId = 'solace-dd-menu-' + ddCounter;

    const wrap = document.createElement('div');
    wrap.className = 'solace-dd';
    if (select.classList.contains('solace-select')) wrap.classList.add('is-compact');
    if (select.closest('.form-field')) wrap.classList.add('is-full');
    if (select.hidden) wrap.hidden = true;

    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'solace-dd-trigger';
    trigger.setAttribute('aria-haspopup', 'listbox');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.setAttribute('aria-controls', menuId);
    if (select.id) {
      trigger.dataset.forSelect = select.id;
      const lbl = document.querySelector(`label[for="${CSS.escape(select.id)}"]`);
      if (lbl) {
        if (!lbl.id) lbl.id = 'solace-lbl-' + ddCounter;
        trigger.setAttribute('aria-labelledby', lbl.id);
      }
    }
    const ariaLabel = select.getAttribute('aria-label');
    if (ariaLabel && !trigger.hasAttribute('aria-labelledby')) {
      trigger.setAttribute('aria-label', ariaLabel);
    }

    const valueSpan = document.createElement('span');
    valueSpan.className = 'solace-dd-value';

    const arrowSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    arrowSvg.setAttribute('class', 'solace-dd-arrow');
    arrowSvg.setAttribute('fill', 'none');
    arrowSvg.setAttribute('stroke', 'currentColor');
    arrowSvg.setAttribute('stroke-width', '2');
    arrowSvg.setAttribute('viewBox', '0 0 24 24');
    arrowSvg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', 'M19 9l-7 7-7-7');
    path.setAttribute('stroke-linecap', 'round');
    path.setAttribute('stroke-linejoin', 'round');
    arrowSvg.appendChild(path);

    trigger.appendChild(valueSpan);
    trigger.appendChild(arrowSvg);

    const menu = document.createElement('div');
    menu.className = 'solace-dd-menu';
    menu.id = menuId;
    menu.setAttribute('role', 'listbox');
    if (ariaLabel) menu.setAttribute('aria-label', ariaLabel);

    select.parentNode.insertBefore(wrap, select);
    wrap.appendChild(select);
    select.classList.add('solace-dd-native');
    select.tabIndex = -1;
    select.setAttribute('aria-hidden', 'true');
    wrap.appendChild(trigger);
    wrap.appendChild(menu);

    function syncFromSelect() {
      wrap.hidden = Boolean(select.hidden);
      trigger.disabled = Boolean(select.disabled);
      const selectedOpt = select.options[select.selectedIndex];
      valueSpan.textContent = selectedOpt ? selectedOpt.textContent : '';
      menu.textContent = '';

      Array.from(select.options).forEach((opt, idx) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'solace-dd-option' + (opt.selected ? ' is-active' : '');
        btn.setAttribute('role', 'option');
        btn.setAttribute('aria-selected', opt.selected ? 'true' : 'false');
        btn.textContent = opt.textContent;
        btn.dataset.value = opt.value;
        btn.dataset.index = String(idx);
        if (opt.disabled) btn.disabled = true;

        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (opt.disabled) return;
          select.selectedIndex = idx;
          select.value = opt.value;
          select.dispatchEvent(new Event('change', { bubbles: true }));
          syncFromSelect();
          closeAll();
          trigger.focus();
        });
        menu.appendChild(btn);
      });
    }

    function openMenu(focusActive) {
      if (trigger.disabled) return;
      closeAll(wrap);
      wrap.classList.add('is-open');
      menu.classList.add('is-open');
      trigger.setAttribute('aria-expanded', 'true');
      const active = menu.querySelector('.solace-dd-option.is-active:not(:disabled)') || menu.querySelector('.solace-dd-option:not(:disabled)');
      if (active) {
        active.scrollIntoView({ block: 'nearest' });
        if (focusActive) active.focus();
      }
    }

    trigger.addEventListener('click', (e) => {
      e.stopPropagation();
      if (wrap.classList.contains('is-open')) {
        closeAll();
      } else {
        openMenu(false);
      }
    });

    trigger.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        openMenu(true);
      } else if (e.key === 'Escape') {
        closeAll();
      }
    });

    menu.addEventListener('keydown', (e) => {
      const opts = Array.from(menu.querySelectorAll('.solace-dd-option:not(:disabled)'));
      const currentIdx = opts.indexOf(document.activeElement);
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        const next = opts[(currentIdx + 1) % opts.length];
        if (next) next.focus();
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        const prev = opts[(currentIdx - 1 + opts.length) % opts.length];
        if (prev) prev.focus();
      } else if (e.key === 'Home') {
        e.preventDefault();
        if (opts[0]) opts[0].focus();
      } else if (e.key === 'End') {
        e.preventDefault();
        if (opts[opts.length - 1]) opts[opts.length - 1].focus();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        closeAll();
        trigger.focus();
      }
    });

    select.addEventListener('change', syncFromSelect);

    const observer = new MutationObserver(() => syncFromSelect());
    observer.observe(select, { attributes: true, attributeFilter: ['hidden', 'disabled'], childList: true });

    syncFromSelect();
  }

  function initSolaceDropdowns(root) {
    const scope = root || document;
    const selector = 'select.toolbar-select, select.filter-select, select.fw-status-select, .form-field select, select.solace-select';
    scope.querySelectorAll(selector).forEach(enhanceSelect);
  }

  document.addEventListener('click', (e) => {
    if (!e.target.closest('.solace-dd')) closeAll();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeAll();
  });

  window.initSolaceDropdowns = initSolaceDropdowns;
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => initSolaceDropdowns(document));
  } else {
    initSolaceDropdowns(document);
  }
})();

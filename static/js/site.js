// Site-wide setup that needs Bootstrap and AOS. Loaded with `defer`, after
// both libraries, so it runs once the page has been parsed.
(function () {
  if (window.AOS) {
    // Scroll animations on larger screens only: on phones they cost a lot of
    // CPU for little benefit, so content is simply shown.
    AOS.init({ duration: 800, once: true, disable: window.innerWidth < 768 });
  }
  if (window.bootstrap) {
    document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(function (el) {
      new bootstrap.Tooltip(el);
    });
  }

  // The OpenWidget chat is a third-party script; start it once the visitor
  // interacts with the page (or opens the chat button), so it doesn't compete
  // with the page's own content.
  function startChat() {
    if (typeof window.__owStart === 'function') window.__owStart();
  }
  // Behaviour that used to live in inline onclick/onsubmit/onchange
  // attributes. Keeping it here lets the Content-Security-Policy forbid
  // inline scripts ('unsafe-inline').

  // <form data-confirm="..."> / <button data-confirm="...">: ask first.
  document.addEventListener('submit', function (event) {
    var message = event.target.getAttribute('data-confirm');
    if (message && !window.confirm(message)) event.preventDefault();
  }, true);
  document.addEventListener('click', function (event) {
    var el = event.target.closest('[data-confirm]:not(form)');
    if (el && !window.confirm(el.getAttribute('data-confirm'))) event.preventDefault();
  }, true);

  // <select data-autosubmit>: submit its form when the choice changes.
  document.addEventListener('change', function (event) {
    if (event.target.matches('select[data-autosubmit]') && event.target.form) event.target.form.submit();
  });

  // Product cards with data-quickview-hover show their quick-view button on hover.
  document.addEventListener('mouseover', function (event) {
    var card = event.target.closest('[data-quickview-hover]');
    var btn = card && card.querySelector('.quick-view-btn');
    if (btn) btn.classList.remove('d-none');
  });
  document.addEventListener('mouseout', function (event) {
    var card = event.target.closest('[data-quickview-hover]');
    if (!card || card.contains(event.relatedTarget)) return;
    var btn = card.querySelector('.quick-view-btn');
    if (btn) btn.classList.add('d-none');
  });

  window.addEventListener('load', function () {
    ['scroll', 'pointerdown', 'keydown', 'touchstart'].forEach(function (evt) {
      window.addEventListener(evt, startChat, { once: true, passive: true });
    });
  });
})();

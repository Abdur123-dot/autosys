/*
 * Public site behaviour: mobile menu and scroll reveals.
 * (The hero card and tagline animations are React islands, frontend/islands.jsx.) Everything is progressive: without JavaScript the
 * page is fully visible (the "js" class that hides content is only added by
 * the inline script in _page.html). Scroll effects use IntersectionObserver,
 * never a scroll listener, and respect prefers-reduced-motion.
 */
(function () {
  const root = document.documentElement;
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // The light / dark toggle lives in theme.js (shared with the app screens).

  // ---------- Mobile menu: full height panel, links arrive one by one ----------
  const toggle = document.querySelector("[data-menu-toggle]");
  const menu = document.getElementById("mobile-menu");
  if (toggle && menu) {
    const setOpen = (open) => {
      toggle.setAttribute("aria-expanded", String(open));
      toggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
      document.body.style.overflow = open ? "hidden" : "";
      if (open) {
        menu.hidden = false;
        requestAnimationFrame(() => menu.classList.add("is-open"));
      } else {
        menu.classList.remove("is-open");
        setTimeout(() => { if (!menu.classList.contains("is-open")) menu.hidden = true; }, reducedMotion ? 0 : 300);
      }
    };
    toggle.addEventListener("click", () => setOpen(toggle.getAttribute("aria-expanded") !== "true"));
    menu.addEventListener("click", (event) => { if (event.target.closest("a")) setOpen(false); });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && toggle.getAttribute("aria-expanded") === "true") {
        setOpen(false);
        toggle.focus();
      }
    });
  }

  // ---------- Scroll reveal: each section rises and fades in once ----------
  const revealables = document.querySelectorAll("[data-reveal]");
  if ("IntersectionObserver" in window) {
    const revealer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("is-visible");
        revealer.unobserve(entry.target);          // reveal once, never replay
      });
    }, { rootMargin: "0px 0px -10% 0px", threshold: 0.1 });
    revealables.forEach((el) => revealer.observe(el));
  } else {
    revealables.forEach((el) => el.classList.add("is-visible"));
  }

  // The tagline's word by word reveal is a React + Framer Motion island
  // (frontend/islands.jsx), not part of this file.
})();

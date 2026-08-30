(function () {
  "use strict";

  var page = document.querySelector(".mkt");
  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  if (!page || reduceMotion || !("IntersectionObserver" in window)) {
    return;
  }

  var items = page.querySelectorAll(
    ".mkt-hero .col-12, .mkt-card, .mkt-visual, .mkt-icon-ribbon, .mkt-callout, .mkt-cta > .container"
  );

  var observer = new IntersectionObserver(function (entries) {
    entries.forEach(function (entry) {
      if (!entry.isIntersecting) return;
      entry.target.classList.add("is-visible");
      observer.unobserve(entry.target);
    });
  }, { rootMargin: "0px 0px -8%", threshold: 0.12 });

  items.forEach(function (item, index) {
    item.classList.add("mkt-reveal");
    item.style.setProperty("--reveal-delay", (index % 3) * 55 + "ms");
    observer.observe(item);
  });
}());

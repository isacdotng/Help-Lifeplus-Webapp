// Optional rotating headline. No-ops unless a #app element is present and the
// Typewriter library loaded, so pages without it (the cooperative homepage uses
// a static heading) don't throw.
(function () {
    var app = document.getElementById('app');
    if (!app || typeof Typewriter === 'undefined') { return; }

    var typewriter = new Typewriter(app, { loop: true, delay: 45 });

    typewriter
        .pauseFor(1500)
        .typeString('Contribute together.')
        .pauseFor(1600)
        .deleteAll()
        .typeString('Support one another.')
        .pauseFor(1600)
        .deleteAll()
        .typeString('Build towards a better future.')
        .pauseFor(2200)
        .start();
})();

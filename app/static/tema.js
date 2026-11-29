// Tema claro u oscuro. Se carga en <head> sin defer para aplicarlo antes
// de pintar la pagina. Archivo propio por la CSP (sin scripts en linea).
(function () {
    "use strict";

    var raiz = document.documentElement;
    var guardado = null;

    try { guardado = localStorage.getItem("cerberos-tema"); } catch (e) {}

    var oscuro = guardado
        ? guardado === "oscuro"
        : window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;

    function aplicar(esOscuro) {
        raiz.setAttribute("data-tema", esOscuro ? "oscuro" : "claro");
        document.querySelectorAll("[data-cambiar-tema]").forEach(function (b) {
            b.textContent = esOscuro ? "Tema claro" : "Tema oscuro";
            b.setAttribute("aria-label", esOscuro ? "Cambiar a tema claro" : "Cambiar a tema oscuro");
            b.setAttribute("aria-pressed", esOscuro ? "true" : "false");
        });
    }

    aplicar(oscuro);

    document.addEventListener("DOMContentLoaded", function () {
        aplicar(raiz.getAttribute("data-tema") === "oscuro");
        document.querySelectorAll("[data-cambiar-tema]").forEach(function (b) {
            b.addEventListener("click", function () {
                var nuevo = raiz.getAttribute("data-tema") !== "oscuro";
                aplicar(nuevo);
                try { localStorage.setItem("cerberos-tema", nuevo ? "oscuro" : "claro"); } catch (e) {}
            });
        });
    });
}());

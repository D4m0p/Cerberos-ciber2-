// Cerberos: reloj de la credencial y cuenta regresiva de la sesion.
// Archivo propio para cumplir la CSP (script-src 'self'): sin scripts en linea.

(function () {
    "use strict";

    var reloj = document.querySelector("[data-reloj]");
    var restante = document.querySelector("[data-sesion-hasta]");

    function dosDigitos(n) {
        return n < 10 ? "0" + n : String(n);
    }

    function actualizar() {
        var ahora = new Date();

        if (reloj) {
            reloj.textContent =
                dosDigitos(ahora.getHours()) + ":" +
                dosDigitos(ahora.getMinutes()) + ":" +
                dosDigitos(ahora.getSeconds());
        }

        if (restante) {
            var hasta = Number(restante.getAttribute("data-sesion-hasta")) * 1000;
            var segundos = Math.max(0, Math.round((hasta - ahora.getTime()) / 1000));
            restante.textContent = segundos > 0
                ? Math.floor(segundos / 60) + " min " + dosDigitos(segundos % 60) + " s"
                : "vencida";
        }
    }

    actualizar();
    setInterval(actualizar, 1000);

    // Confirmacion antes de acciones que no se deshacen (aprobar, rechazar, ejecutar)
    document.querySelectorAll("form[data-confirmar]").forEach(function (form) {
        form.addEventListener("submit", function (evento) {
            if (!window.confirm(form.getAttribute("data-confirmar"))) {
                evento.preventDefault();
            }
        });
    });
}());

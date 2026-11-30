// Cerberos: reloj de la credencial y cuenta regresiva de la sesion.
// Archivo propio para cumplir la CSP (script-src 'self'): sin scripts en linea.

(function () {
    "use strict";

    var reloj = document.querySelector("[data-reloj]");
    var restante = document.querySelector("[data-sesion-restante]");
    // El servidor manda los segundos que quedan; la hora de cierre se calcula aquí
    var hasta = restante
        ? Date.now() + Number(restante.getAttribute("data-sesion-restante")) * 1000
        : 0;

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

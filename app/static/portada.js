// Cerberos: tres anillos borromeos en 3D dibujados en un canvas 2D.
// Cada anillo es un guardian (identificar, autenticar, autorizar). Estan
// entrelazados de forma que, si se quita uno, los otros dos quedan sueltos.
// Sin librerias externas: proyeccion en perspectiva y segmentos ordenados
// por profundidad. Archivo propio por la CSP (script-src 'self').

(function () {
    "use strict";

    var lienzo = document.querySelector("[data-anillos]");
    if (!lienzo || !lienzo.getContext) { return; }

    var ctx = lienzo.getContext("2d");
    var botones = Array.prototype.slice.call(document.querySelectorAll("[data-anillo]"));
    var ayuda = document.querySelector("[data-ayuda]");
    var sinMovimiento = window.matchMedia &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    // ---------- Geometria ----------
    // Tres elipses perpendiculares (eje largo en X, Y y Z): anillos borromeos.
    var A = 1.0, B = 0.56, RADIO_TUBO = 0.075, PASOS = 150;

    function punto(i, t) {
        var c = A * Math.cos(t), s = B * Math.sin(t);
        if (i === 0) { return [c, s, 0]; }
        if (i === 1) { return [0, c, s]; }
        return [s, 0, c];
    }

    // Direccion en que se aleja cada anillo al entrar o al separarse
    var EJES = [[0, 0, 1], [1, 0, 0], [0, 1, 0]];

    // ---------- Estado ----------
    var giro = { x: -0.45, y: 0.6 };
    var velocidad = { x: 0, y: sinMovimiento ? 0 : 0.0035 };
    var arrastre = null;
    var inicio = performance.now();
    var resaltado = -1;
    var quitado = -1;
    // Desplazamiento animado de cada anillo (0 = en su lugar)
    var desp = [0, 0, 0], despMeta = [0, 0, 0];
    var opac = [1, 1, 1], opacMeta = [1, 1, 1];
    var sacudida = 0;

    function colores() {
        var e = getComputedStyle(lienzo.closest(".portada") || document.documentElement);
        return [
            e.getPropertyValue("--anillo-0").trim() || "#ececea",
            e.getPropertyValue("--anillo-1").trim() || "#e94bc9",
            e.getPropertyValue("--anillo-2").trim() || "#9c9ca3"
        ];
    }

    function rgb(color) {
        var m = color.match(/^#([0-9a-f]{6})$/i);
        if (!m) { return [200, 200, 200]; }
        var n = parseInt(m[1], 16);
        return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
    }

    function rotar(p, ax, ay) {
        var x = p[0], y = p[1], z = p[2];
        var cy = Math.cos(ay), sy = Math.sin(ay);
        var x1 = x * cy + z * sy, z1 = -x * sy + z * cy;
        var cx = Math.cos(ax), sx = Math.sin(ax);
        return [x1, y * cx - z1 * sx, y * sx + z1 * cx];
    }

    // a sobre b con opacidad t, como color CSS opaco
    function mezclar(a, b, t) {
        var r = Math.round(a[0] * t + b[0] * (1 - t));
        var g = Math.round(a[1] * t + b[1] * (1 - t));
        var z = Math.round(a[2] * t + b[2] * (1 - t));
        return "rgb(" + r + "," + g + "," + z + ")";
    }

    function suavizar(t) { return 1 - Math.pow(1 - t, 3); }

    // ---------- Tamano ----------
    var ancho = 0, alto = 0, dpr = 1;
    function medir() {
        var r = lienzo.getBoundingClientRect();
        dpr = Math.min(window.devicePixelRatio || 1, 2);
        ancho = r.width; alto = r.height;
        lienzo.width = Math.round(ancho * dpr);
        lienzo.height = Math.round(alto * dpr);
    }
    if (window.ResizeObserver) { new ResizeObserver(medir).observe(lienzo); }
    window.addEventListener("resize", medir);
    medir();

    // ---------- Dibujo ----------
    function dibujar(ahora) {
        // Entrada: los anillos llegan separados y se entrelazan (1,8 s)
        var t = sinMovimiento ? 1 : Math.min(1, (ahora - inicio) / 1800);
        var entrada = 1 - suavizar(t);

        for (var k = 0; k < 3; k++) {
            desp[k] += (despMeta[k] - desp[k]) * 0.08;
            opac[k] += (opacMeta[k] - opac[k]) * 0.1;
        }

        if (!arrastre) {
            giro.y += velocidad.y; giro.x += velocidad.x;
            velocidad.x *= 0.95;
            if (!sinMovimiento) { velocidad.y += (0.0035 - velocidad.y) * 0.02; }
        }
        sacudida *= 0.92;

        var cols = colores().map(rgb);
        var fondo = rgb(getComputedStyle(document.documentElement).getPropertyValue("--fondo").trim());
        var escala = Math.min(ancho, alto) * 0.36;
        var cx = ancho / 2, cy = alto / 2;
        var segmentos = [];

        for (var i = 0; i < 3; i++) {
            if (opac[i] < 0.02) { continue; }
            var lejos = entrada * 2.4 + desp[i];
            var bamboleo = Math.sin(ahora / 90 + i * 2) * sacudida * 0.25;
            var prev = null;
            for (var n = 0; n <= PASOS; n++) {
                var p = punto(i, (n / PASOS) * Math.PI * 2);
                p = [p[0] + EJES[i][0] * lejos, p[1] + EJES[i][1] * lejos, p[2] + EJES[i][2] * lejos];
                p = rotar(p, giro.x + bamboleo, giro.y + entrada * 2.2);
                var f = 3.4 / (3.4 + p[2]);
                var q = [cx + p[0] * escala * f, cy + p[1] * escala * f, p[2], f];
                if (prev) {
                    segmentos.push({ a: prev, b: q, z: (prev[2] + q[2]) / 2, i: i });
                }
                prev = q;
            }
        }

        // Lo mas lejano primero: asi cada anillo tapa al que pasa por detras
        segmentos.sort(function (s1, s2) { return s2.z - s1.z; });

        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, ancho, alto);
        // Extremos redondeados: el volumen va dentro del mismo trazo, asi que
        // el solape entre segmentos vecinos no deja marcas
        ctx.lineCap = "round";

        for (var j = 0; j < segmentos.length; j++) {
            var s = segmentos[j];
            var c = cols[s.i];
            var luz = 0.62 + 0.38 * Math.max(0, Math.min(1, (1.2 - s.z) / 2.4));
            var alfa = opac[s.i] * (resaltado === -1 || resaltado === s.i ? 1 : 0.28);
            var grosor = RADIO_TUBO * 2 * escala * (s.a[3] + s.b[3]) / 2;

            // Colores opacos (mezclados con el fondo a mano): si fueran
            // semitransparentes, los segmentos que se solapan dejarian marcas.
            var base = [c[0] * luz, c[1] * luz, c[2] * luz];
            var sombra = mezclar([base[0] * 0.55, base[1] * 0.55, base[2] * 0.55], fondo, alfa);
            var cuerpo = mezclar(base, fondo, alfa);
            var claro = mezclar([base[0] + (255 - base[0]) * 0.45, base[1] + (255 - base[1]) * 0.45,
                base[2] + (255 - base[2]) * 0.45], fondo, alfa);

            // Degradado a lo ancho del tubo, con el brillo del lado de la luz
            // (arriba a la izquierda): da volumen sin dibujar lineas aparte.
            var dx = s.b[0] - s.a[0], dy = s.b[1] - s.a[1];
            var largo = Math.sqrt(dx * dx + dy * dy) || 1;
            var nx = -dy / largo, ny = dx / largo;
            var mx = (s.a[0] + s.b[0]) / 2, my = (s.a[1] + s.b[1]) / 2, m = grosor / 2;
            // Posicion del brillo segun cuanto mira el borde hacia la luz:
            // varia de forma continua, sin saltos de un lado al otro.
            var haciaLuz = -(nx + ny) * 0.7071;
            var p = 0.5 + 0.28 * haciaLuz;
            var degradado = ctx.createLinearGradient(mx - nx * m, my - ny * m, mx + nx * m, my + ny * m);
            degradado.addColorStop(0, sombra);
            degradado.addColorStop(Math.max(0.04, p - 0.24), cuerpo);
            degradado.addColorStop(p, claro);
            degradado.addColorStop(Math.min(0.96, p + 0.2), cuerpo);
            degradado.addColorStop(1, sombra);

            ctx.strokeStyle = degradado;
            ctx.lineWidth = grosor;
            ctx.beginPath(); ctx.moveTo(s.a[0], s.a[1]); ctx.lineTo(s.b[0], s.b[1]); ctx.stroke();
        }

        requestAnimationFrame(dibujar);
    }
    requestAnimationFrame(dibujar);

    // ---------- Arrastrar para girar; tocar para sacudir ----------
    lienzo.addEventListener("pointerdown", function (e) {
        arrastre = { x: e.clientX, y: e.clientY, movido: 0 };
        lienzo.setPointerCapture(e.pointerId);
    });
    lienzo.addEventListener("pointermove", function (e) {
        if (!arrastre) { return; }
        var dx = e.clientX - arrastre.x, dy = e.clientY - arrastre.y;
        arrastre.movido += Math.abs(dx) + Math.abs(dy);
        giro.y += dx * 0.008; giro.x += dy * 0.008;
        velocidad.y = dx * 0.002; velocidad.x = dy * 0.002;
        arrastre.x = e.clientX; arrastre.y = e.clientY;
    });
    function soltar() {
        if (arrastre && arrastre.movido < 4) { sacudida = 1; }
        arrastre = null;
    }
    lienzo.addEventListener("pointerup", soltar);
    lienzo.addEventListener("pointercancel", soltar);

    // ---------- Guardianes: resaltar y quitar ----------
    var NOMBRES = ["identificar", "autenticar", "autorizar"];

    function aplicarQuitado() {
        for (var k = 0; k < 3; k++) {
            opacMeta[k] = k === quitado ? 0 : 1;
            // Sin uno, los otros dos se alejan: ya nada los sostiene juntos
            despMeta[k] = quitado === -1 ? 0 : (k === quitado ? 3 : (k === (quitado + 1) % 3 ? 0.62 : -0.62));
        }
        botones.forEach(function (b) {
            b.setAttribute("aria-pressed", Number(b.getAttribute("data-anillo")) === quitado ? "true" : "false");
        });
        if (ayuda) {
            ayuda.textContent = quitado === -1
                ? "Arrastre los anillos para girarlos. Pulse un guardián para quitarlo."
                : "Sin " + NOMBRES[quitado] + ", los otros dos anillos se separan: ningún control protege por sí solo. Púlselo de nuevo para devolverlo.";
        }
    }

    botones.forEach(function (b) {
        var i = Number(b.getAttribute("data-anillo"));
        b.addEventListener("mouseenter", function () { resaltado = i; });
        b.addEventListener("focus", function () { resaltado = i; });
        b.addEventListener("mouseleave", function () { resaltado = -1; });
        b.addEventListener("blur", function () { resaltado = -1; });
        b.addEventListener("click", function () {
            quitado = quitado === i ? -1 : i;
            resaltado = -1;
            aplicarQuitado();
        });
    });
}());

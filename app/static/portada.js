// Cerberos: tres anillos borromeos en 3D con WebGL propio (sin librerias).
// Cada anillo es un guardian (identificar, autenticar, autorizar). Estan
// entrelazados de forma que, si se quita uno, los otros dos quedan sueltos.
// Cada anillo es una malla de tubo continua con prueba de profundidad por
// pixel, asi que no hay costuras. Archivo propio por la CSP (script-src 'self').

(function () {
    "use strict";

    var lienzo = document.querySelector("[data-anillos]");
    if (!lienzo) { return; }

    var gl = lienzo.getContext("webgl", { antialias: true, alpha: true, premultipliedAlpha: false });
    if (!gl) { lienzo.hidden = true; return; }

    var botones = Array.prototype.slice.call(document.querySelectorAll("[data-anillo]"));
    var ayuda = document.querySelector("[data-ayuda]");
    var sinMovimiento = window.matchMedia &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    // ---------- Geometria: tubo alrededor de una elipse ----------
    // Tres elipses perpendiculares (eje largo en X, Y y Z): anillos borromeos.
    var A = 1.0, B = 0.56, RADIO = 0.08, LARGO = 220, LADOS = 28;

    function centro(i, t) {
        var c = A * Math.cos(t), s = B * Math.sin(t);
        if (i === 0) { return [c, s, 0]; }
        if (i === 1) { return [0, c, s]; }
        return [s, 0, c];
    }

    // Normal del plano de cada elipse (tambien, direccion en que se aleja)
    var NORMAL_PLANO = [[0, 0, 1], [1, 0, 0], [0, 1, 0]];

    function resta(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
    function cruz(a, b) { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; }
    function unitario(a) { var l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; }

    function mallaTubo(i) {
        var pos = [], nor = [], idx = [];
        for (var u = 0; u <= LARGO; u++) {
            var t = (u / LARGO) * Math.PI * 2;
            var c = centro(i, t);
            var tan = unitario(resta(centro(i, t + 0.001), centro(i, t - 0.001)));
            var lado = NORMAL_PLANO[i];             // perpendicular a la tangente
            var otro = unitario(cruz(tan, lado));   // en el plano, hacia afuera
            for (var v = 0; v <= LADOS; v++) {
                var a = (v / LADOS) * Math.PI * 2;
                var n = [
                    Math.cos(a) * otro[0] + Math.sin(a) * lado[0],
                    Math.cos(a) * otro[1] + Math.sin(a) * lado[1],
                    Math.cos(a) * otro[2] + Math.sin(a) * lado[2]
                ];
                pos.push(c[0] + n[0] * RADIO, c[1] + n[1] * RADIO, c[2] + n[2] * RADIO);
                nor.push(n[0], n[1], n[2]);
            }
        }
        var fila = LADOS + 1;
        for (var u2 = 0; u2 < LARGO; u2++) {
            for (var v2 = 0; v2 < LADOS; v2++) {
                var k = u2 * fila + v2;
                idx.push(k, k + fila, k + 1, k + 1, k + fila, k + fila + 1);
            }
        }
        return { pos: new Float32Array(pos), nor: new Float32Array(nor), idx: new Uint16Array(idx) };
    }

    // ---------- Sombreadores ----------
    var VS = [
        "attribute vec3 aPos;",
        "attribute vec3 aNor;",
        "uniform mat4 uModelo;",
        "uniform mat4 uProyeccion;",
        "uniform vec3 uDesplazamiento;",
        "varying vec3 vNor;",
        "varying vec3 vPos;",
        "void main() {",
        "  vec4 p = uModelo * vec4(aPos + uDesplazamiento, 1.0);",
        "  vNor = mat3(uModelo) * aNor;",
        "  vPos = p.xyz;",
        "  gl_Position = uProyeccion * p;",
        "}"
    ].join("\n");

    var FS = [
        "precision mediump float;",
        "uniform vec3 uColor;",
        "uniform vec3 uFondo;",
        "uniform float uPresencia;",
        "varying vec3 vNor;",
        "varying vec3 vPos;",
        "void main() {",
        "  vec3 n = normalize(vNor);",
        "  vec3 luz = normalize(vec3(-0.55, 0.7, 0.75));",
        "  vec3 ojo = normalize(-vPos);",
        "  float difusa = max(dot(n, luz), 0.0);",
        "  float especular = pow(max(dot(reflect(-luz, n), ojo), 0.0), 36.0);",
        "  float borde = pow(1.0 - max(dot(n, ojo), 0.0), 3.0);",
        "  vec3 c = uColor * (0.38 + 0.7 * difusa) + vec3(0.55) * especular + uColor * 0.25 * borde;",
        // Atenuar = mezclar con el fondo (opaco): sin transparencias que ordenar
        "  gl_FragColor = vec4(mix(uFondo, c, uPresencia), 1.0);",
        "}"
    ].join("\n");

    function compilar(tipo, codigo) {
        var s = gl.createShader(tipo);
        gl.shaderSource(s, codigo); gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { throw new Error(gl.getShaderInfoLog(s)); }
        return s;
    }

    var prog = gl.createProgram();
    gl.attachShader(prog, compilar(gl.VERTEX_SHADER, VS));
    gl.attachShader(prog, compilar(gl.FRAGMENT_SHADER, FS));
    gl.linkProgram(prog);
    gl.useProgram(prog);

    var loc = {
        pos: gl.getAttribLocation(prog, "aPos"),
        nor: gl.getAttribLocation(prog, "aNor"),
        modelo: gl.getUniformLocation(prog, "uModelo"),
        proy: gl.getUniformLocation(prog, "uProyeccion"),
        desp: gl.getUniformLocation(prog, "uDesplazamiento"),
        color: gl.getUniformLocation(prog, "uColor"),
        fondo: gl.getUniformLocation(prog, "uFondo"),
        presencia: gl.getUniformLocation(prog, "uPresencia")
    };

    var mallas = [0, 1, 2].map(function (i) {
        var m = mallaTubo(i);
        var b = { pos: gl.createBuffer(), nor: gl.createBuffer(), idx: gl.createBuffer(), n: m.idx.length };
        gl.bindBuffer(gl.ARRAY_BUFFER, b.pos); gl.bufferData(gl.ARRAY_BUFFER, m.pos, gl.STATIC_DRAW);
        gl.bindBuffer(gl.ARRAY_BUFFER, b.nor); gl.bufferData(gl.ARRAY_BUFFER, m.nor, gl.STATIC_DRAW);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, b.idx); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, m.idx, gl.STATIC_DRAW);
        return b;
    });

    gl.enable(gl.DEPTH_TEST);

    // ---------- Matrices (por columnas, como espera WebGL) ----------
    function perspectiva(fov, aspecto, cerca, lejos) {
        var f = 1 / Math.tan(fov / 2), r = 1 / (cerca - lejos);
        return new Float32Array([f / aspecto, 0, 0, 0, 0, f, 0, 0, 0, 0, (cerca + lejos) * r, -1, 0, 0, 2 * cerca * lejos * r, 0]);
    }

    // Rotacion en Y, luego en X, y la escena alejada en -Z
    function modelo(ax, ay, distancia) {
        var cx = Math.cos(ax), sx = Math.sin(ax), cy = Math.cos(ay), sy = Math.sin(ay);
        return new Float32Array([
            cy, sx * sy, -cx * sy, 0,
            0, cx, sx, 0,
            sy, -sx * cy, cx * cy, 0,
            0, 0, -distancia, 1
        ]);
    }

    // ---------- Colores del tema ----------
    function rgb(color) {
        var m = (color || "").trim().match(/^#([0-9a-f]{6})$/i);
        if (!m) { return [0.8, 0.8, 0.8]; }
        var n = parseInt(m[1], 16);
        return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
    }

    var portada = lienzo.closest(".portada") || document.documentElement;
    function colores() {
        var e = getComputedStyle(portada);
        return {
            anillos: [rgb(e.getPropertyValue("--anillo-0")), rgb(e.getPropertyValue("--anillo-1")), rgb(e.getPropertyValue("--anillo-2"))],
            fondo: rgb(getComputedStyle(document.documentElement).getPropertyValue("--fondo"))
        };
    }

    // ---------- Estado ----------
    var giro = { x: 0.45, y: 0.6 };
    var velocidad = { x: 0, y: sinMovimiento ? 0 : 0.0035 };
    var arrastre = null;
    var inicio = performance.now();
    var resaltado = -1, quitado = -1;
    var desp = [0, 0, 0], despMeta = [0, 0, 0];
    var pres = [1, 1, 1], presMeta = [1, 1, 1];
    var sacudida = 0;

    function suavizar(t) { return 1 - Math.pow(1 - t, 3); }

    // ---------- Tamano ----------
    function medir() {
        var r = lienzo.getBoundingClientRect();
        var dpr = Math.min(window.devicePixelRatio || 1, 2);
        lienzo.width = Math.max(1, Math.round(r.width * dpr));
        lienzo.height = Math.max(1, Math.round(r.height * dpr));
        gl.viewport(0, 0, lienzo.width, lienzo.height);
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
            var meta = presMeta[k] * (resaltado === -1 || resaltado === k ? 1 : 0.35);
            pres[k] += (meta - pres[k]) * 0.15;
        }

        if (!arrastre) {
            giro.y += velocidad.y; giro.x += velocidad.x;
            velocidad.x *= 0.95;
            if (!sinMovimiento) { velocidad.y += (0.0035 - velocidad.y) * 0.02; }
        }
        sacudida *= 0.92;

        var col = colores();
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        gl.uniformMatrix4fv(loc.proy, false, perspectiva(0.62, lienzo.width / lienzo.height, 0.1, 20));
        gl.uniform3fv(loc.fondo, col.fondo);

        for (var i = 0; i < 3; i++) {
            if (pres[i] < 0.02 && presMeta[i] === 0) { continue; }
            var bamboleo = Math.sin(ahora / 90 + i * 2) * sacudida * 0.25;
            gl.uniformMatrix4fv(loc.modelo, false, modelo(giro.x + bamboleo, giro.y + entrada * 2.2, 4.2));
            var lejos = entrada * 2.4 + desp[i];
            var e = NORMAL_PLANO[i];
            gl.uniform3f(loc.desp, e[0] * lejos, e[1] * lejos, e[2] * lejos);
            gl.uniform3fv(loc.color, col.anillos[i]);
            gl.uniform1f(loc.presencia, Math.max(0, Math.min(1, pres[i])));

            var m = mallas[i];
            gl.bindBuffer(gl.ARRAY_BUFFER, m.pos);
            gl.enableVertexAttribArray(loc.pos); gl.vertexAttribPointer(loc.pos, 3, gl.FLOAT, false, 0, 0);
            gl.bindBuffer(gl.ARRAY_BUFFER, m.nor);
            gl.enableVertexAttribArray(loc.nor); gl.vertexAttribPointer(loc.nor, 3, gl.FLOAT, false, 0, 0);
            gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, m.idx);
            gl.drawElements(gl.TRIANGLES, m.n, gl.UNSIGNED_SHORT, 0);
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
            presMeta[k] = k === quitado ? 0 : 1;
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

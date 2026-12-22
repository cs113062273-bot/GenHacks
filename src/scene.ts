import * as T from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";

// Model units are CSS pixels on the image plane. Only Y encodes queue depth.
const slope = 0.53,
  lift = Math.sqrt(1 - slope * slope);
export type Point = { x: number; y: number };
export function createScene(el: HTMLCanvasElement) {
  const renderer = new T.WebGLRenderer({
    canvas: el,
    alpha: true,
    antialias: true,
    powerPreference: "low-power",
  });
  const scene = new T.Scene();
  const camera = new T.OrthographicCamera(-1, 1, 1, -1, 1, 5000);
  camera.position.set(0, slope * 2100, lift * 2100);
  camera.lookAt(0, 0, 0);
  const sun = new T.DirectionalLight(0xfff6e6, 2.36);
  sun.position.set(-5, 8, 3);
  const rim = new T.DirectionalLight(0xe3f1ff, 1.18);
  rim.position.set(3, 2, -5);
  scene.add(new T.HemisphereLight(0xf7fbff, 0xbad2ef, 1.36), sun, rim);
  const resources = new Set<T.BufferGeometry | T.Material>();
  const surfaces = new Map<string, T.Material>();
  function mat(hex: string, basic = false) {
    const k = hex + basic;
    if (!surfaces.has(k)) {
      const m = basic
        ? new T.MeshBasicMaterial({ color: hex })
        : new T.MeshStandardMaterial({
            color: hex,
            roughness: 0.48,
            metalness: 0.08,
          });
      resources.add(m);
      surfaces.set(k, m);
    }
    return surfaces.get(k)!;
  }
  const geo = new Map<string, T.BufferGeometry>();
  function piece(
    parent: T.Group,
    w: number,
    h: number,
    d: number,
    r: number,
    y: number,
    c: string,
    x = 0,
    z = 0,
    lit = true,
  ) {
    const key = [w, h, d, r].join();
    if (!geo.has(key)) {
      let g: T.BufferGeometry;
      if (r === -1) g = new T.CylinderGeometry(w / 2, w / 2, h, 80);
      else if (r > h / 2) {
        const b = w / 2,
          f = d / 2,
          s = new T.Shape();
        s.moveTo(-b + r, -f);
        s.lineTo(b - r, -f);
        s.quadraticCurveTo(b, -f, b, -f + r);
        s.lineTo(b, f - r);
        s.quadraticCurveTo(b, f, b - r, f);
        s.lineTo(-b + r, f);
        s.quadraticCurveTo(-b, f, -b, f - r);
        s.lineTo(-b, -f + r);
        s.quadraticCurveTo(-b, -f, -b + r, -f);
        const t = Math.min(h * 0.24, 1.6);
        g = new T.ExtrudeGeometry(s, {
          depth: h - 2 * t,
          bevelSize: t,
          bevelThickness: t,
          bevelSegments: 3,
          curveSegments: 8,
        });
        g.rotateX(-Math.PI / 2);
        g.center();
      } else g = new RoundedBoxGeometry(w, h, d, 2, r);
      resources.add(g);
      geo.set(key, g);
    }
    const mesh = new T.Mesh(geo.get(key), mat(c, !lit));
    mesh.position.set(x, y, z);
    parent.add(mesh);
    return mesh;
  }
  function unit(i: number) {
    const base = new T.Group(),
      deck = new T.Group(),
      cap = new T.Group();
    base.add(deck);
    deck.rotation.y = Math.PI / 4;
    deck.add(cap);
    scene.add(base);
    const db = i >= 4;
    piece(deck, 99, 6, 99, 14, 3, "#a6b6c7");
    piece(deck, 100, 6, 100, 14, 7, "#e1e9f0");
    piece(deck, 87, 5, 87, 11, 11, "#7c93ac");
    const pads = [0, 1].map((side) => {
      const plane = new T.Group();
      plane.rotation.y = (side * Math.PI) / 2;
      deck.add(plane);
      for (let n = 0; n < 7; n++)
        piece(plane, 3, 1.8, 8, 0.5, 7.5, "#90a4b4", n * 6 - 18, 53);
      return plane;
    });
    const layers = Array.from({ length: 6 }, (_, k) => {
      const g = new T.Group();
      deck.add(g);
      piece(
        g,
        db ? 90 : 91,
        8,
        91,
        db ? -1 : 12,
        16 + k * 10,
        ["#ffb440", "#ffa32b", "#ff8721", "#ff6515", "#ff5315", "#ff4020"][k],
      );
      piece(g, db ? 87 : 86, 2, 86, db ? -1 : 11, 21 + k * 10, "#ac3416");
      return g;
    });
    const plate = (w: number, h: number, y: number, col: string) =>
      piece(cap, w, h, w, db ? -1 : 12, y, col);
    if (db) {
      for (let j = 0; j < 3; j++) {
        plate(87, 4, 14 + j * 12, "#4e637e");
        plate(92, 9, 20 + j * 12, "#9db6d1");
        plate(92.5, 1, 24 + j * 12, "#eff8ff");
      }
    } else {
      plate(91, 16, 20, "#2f435a");
      for (const m of [0, 1]) {
        const side = new T.Group();
        side.rotation.y = (m * Math.PI) / 2;
        cap.add(side);
        for (let k = 0; k < 6; k++)
          piece(side, 2.3, 6, 1.6, 0.7, 20, "#12273e", -28 + k * 5, 46);
        for (let k = 0; k < 3; k++)
          piece(
            side,
            4,
            3,
            1.8,
            0.6,
            20,
            k === 2 ? "#eefffa" : "#3ae1b5",
            17 + k * 6,
            46,
            false,
          );
      }
    }
    const h = db ? 51 : 31;
    const lid = plate(db ? 93 : 97, 10, h, "#e4edf3");
    const enamel = plate(db ? 89 : 93, 3, h + 5, "#f6faff");
    // Small physical props identify each service from its silhouette.
    const prop = new T.Group();
    cap.add(prop);
    prop.position.y = h + 7;
    const navy = "#193048",
      milk = "#f5fbff",
      blue = "#177fce",
      mint = "#0cc8a1";
    const box = (
      w: number,
      height: number,
      d: number,
      x: number,
      y: number,
      z: number,
      color: string,
      r = 1.2,
      group = prop,
    ) => piece(group, w, height, d, r, y, color, x, z);
    const disc = (width: number, y: number, color: string, height = 2) =>
      box(width, height, width, 0, y, 0, color, -1);
    if (i === 0) {
      // Entry gate, with a packet crossing the scanner.
      prop.rotation.y = -1.42;
      box(68, 4, 77, 0, 2, 0, navy);
      for (const k of [-1, 1]) {
        box(9, 41, 19, 31 * k, 22, 0, navy, 2);
        box(4, 30, 2, 31 * k, 23, 10, mint);
        box(3, 1, 70, 25 * k, 4, 0, "#6e94ae");
      }
      box(71, 10, 21, 0, 45, 0, blue, 3);
      box(30, 3, 1, 0, 45, 11, "#82ffee");
      for (const z of [11, -24]) {
        for (const k of [-1, 1])
          box(19, 3, 5, 7 * k, 5, z, milk).rotation.y = -k * 0.58;
      }
      box(25, 15, 17, 0, 12, 25, "#248ee7", 3);
      box(7, 1, 18, 0, 20, 25, "#80ceff");
    } else if (i === 1) {
      // Checkout terminal with a recessed screen, keypad and receipt.
      prop.rotation.y = -0.18;
      box(69, 10, 62, 0, 6, 3, navy, 4);
      box(66, 5, 58, 0, 12, 3, "#b0c6d7", 3);
      box(11, 27, 10, 0, 24, -13, navy);
      const screen = new T.Group();
      prop.add(screen);
      screen.position.set(0, 37, -13);
      screen.rotation.x = -0.22;
      box(67, 42, 8, 0, 0, 0, "#102941", 3, screen);
      box(59, 34, 1, 0, 0, 4.3, "#155881", 0.45, screen);
      for (const [j, len] of [26, 19, 24].entries()) {
        box(len, 3, 1, -21 + len / 2, 10 - j * 7, 5, milk, 0.4, screen);
        box(9, 3, 1, 19, 10 - j * 7, 5, "#7bd6ff", 0.4, screen);
      }
      box(46, 4, 1, 0, -11, 5, mint, 0.5, screen);
      for (let k = 0; k < 8; k++)
        box(
          7,
          3,
          6,
          -23 + (k % 4) * 9,
          16,
          10 + Math.floor(k / 4) * 9,
          k === 7 ? mint : navy,
        );
      box(18, 3, 4, 19, 15, 15, navy);
      box(15, 18, 1, 19, 24, 15, milk).rotation.x = 0.25;
    } else if (i === 2) {
      for (const [x, y, z] of [
        [-19, 0, -16],
        [18, 0, -16],
        [-19, 0, 18],
        [18, 0, 18],
        [1, 28, -9],
      ]) {
        box(35, 28, 32, x, y + 14, z, "#e69a45", 1.8);
        box(8, 1, 32, x, y + 28, z, "#ffe2a5", 0.4);
        box(8, 7, 1, x, y + 25, z + 16, "#ffde9e", 0.4);
        box(13, 8, 1, x - 6, y + 10, z + 16, milk, 0.3);
        box(11, 8, 1, x + 17.5, y + 12, z, navy, 0.3).rotation.y = Math.PI / 2;
      }
    } else if (i === 3) {
      // The card sits proud of its slot even when the stack drains.
      prop.rotation.y = -0.22;
      box(80, 6, 22, 0, 4, 2, navy, 3);
      const card = new T.Group();
      prop.add(card);
      card.position.set(0, 27, 1);
      card.rotation.x = -0.25;
      box(74, 45, 5, 0, 0, 0, "#133751", 2.4, card);
      box(15, 11, 1, -20, 7, 3, "#ffcc56", 0.45, card);
      for (const x of [-24, -16])
        box(1, 10, 1, x, 7, 3.5, "#d48c1b", 0.4, card);
      for (const x of [-23, -8, 7, 22])
        box(11, 2, 1, x, -5, 3, milk, 0.45, card);
      box(22, 2, 1, -18, -13, 3, "#a6bbce", 0.4, card);
      for (const k of [0, 1])
        box(
          12,
          1,
          12,
          16 + 8 * k,
          10,
          3 + k,
          k ? "#ffb623" : "#ff542b",
          -1,
          card,
        ).rotation.x = Math.PI / 2;
    } else if (i === 4) {
      disc(66, 1, "#6485a6");
      disc(60, 2.5, navy);
      for (let k = 0; k < 3; k++) {
        box(24, 2.5, 4, 5, 4, k * 11 - 11, "#c9efff");
        box(5, 3, 5, -14, 4, k * 11 - 11, mint, -1);
      }
    } else {
      disc(65, 2, navy, 4);
      disc(52, 5, "#dd8b1a", 4);
      disc(49, 8, "#ffc248", 3);
      disc(41, 10, "#f3a428");
      for (const k of [-1, 1]) {
        box(21, 3, 4, 0, 12, k * 10, milk);
        box(4, 3, 12, k * 9, 12, -k * 5, milk);
      }
      box(20, 3, 4, 0, 12, 0, milk);
      box(3, 3, 31, 0, 12, 0, milk);
    }
    function update(
      p: Point,
      w: number,
      h: number,
      size: number,
      depth: number,
      focus: boolean,
      hot: boolean,
    ) {
      base.position.set(p.x - w / 2, 0, (p.y - h / 2) / slope);
      base.scale.setScalar(size);
      layers.forEach((l, j) => {
        l.visible = j < depth;
        l.scale.y = Math.min(1, Math.max(0.001, depth - j));
        l.position.y = (12 + j * 10) * (1 - l.scale.y);
      });
      cap.position.y = depth * 10;
      lid.material = mat(hot ? "#ff521b" : focus ? "#459ada" : "#c0d1e1");
      enamel.material = mat(hot ? "#ff7735" : focus ? "#c8eaff" : "#f5faff");
      pads.forEach((g) => (g.visible = !db));
    }
    return update;
  }
  const models = Array.from({ length: 6 }, (_, i) => unit(i));
  let oldW = 0,
    oldH = 0;
  let shown: number[] = [],
    animation = 0;
  return {
    draw(
      w: number,
      h: number,
      points: Point[],
      size: number,
      depths: number[],
      focus: number | null,
    ) {
      if (oldW !== w || oldH !== h) {
        renderer.setPixelRatio(Math.min(2, Math.max(1.5, devicePixelRatio)));
        renderer.setSize(w, h, false);
        Object.assign(camera, {
          left: -w / 2,
          right: w / 2,
          top: h / 2,
          bottom: -h / 2,
        });
        camera.updateProjectionMatrix();
        oldW = w;
        oldH = h;
      }
      cancelAnimationFrame(animation);
      const from = shown.length ? shown : depths;
      const duration = window.matchMedia("(prefers-reduced-motion: reduce)")
        .matches
        ? 0
        : Math.max(...depths.map((d, i) => Math.abs(from[i] - d))) * 85;
      const start = performance.now();
      function paint(time: number) {
        const t = duration
          ? Math.max(0, Math.min(1, (time - start) / duration))
          : 1;
        shown = depths.map((d, i) => d + (from[i] - d) * (1 - t) ** 3);
        models.forEach((m, i) =>
          m(points[i], w, h, size, shown[i], i === focus, depths[i] >= 4),
        );
        renderer.render(scene, camera);
        if (t < 1) animation = requestAnimationFrame(paint);
      }
      paint(start);
    },
    dispose() {
      cancelAnimationFrame(animation);
      resources.forEach((r) => r.dispose());
      renderer.dispose();
    },
  };
}

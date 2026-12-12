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
  const sun = new T.DirectionalLight(0xfff8f0, 2.18);
  sun.position.set(-4, 9, 1);
  const rim = new T.DirectionalLight(0xe3f1ff, 1.18);
  rim.position.set(3, 2, -5);
  scene.add(new T.HemisphereLight(0xf7fbff, 0xc1cde4, 1.64), sun, rim);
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
      plane.rotation.y = (-side * Math.PI) / 2;
      deck.add(plane);
      for (let n = 0; n < 7; n++)
        piece(plane, 3, 1.8, 8, 0.5, 7.5, "#90a4b4", n * 6 - 18, 53);
      return plane;
    });
    const layers = Array.from({ length: 6 }, (_, k) => {
      const g = new T.Group();
      deck.add(g);
      piece(g, db ? 90 : 91, 8, 91, db ? -1 : 12, 16 + k * 10, "#ff7738");
      piece(g, db ? 87 : 86, 2, 86, db ? -1 : 11, 21 + k * 10, "#c24318");
      return g;
    });
    const plate = (w: number, h: number, y: number, col: string) =>
      piece(cap, w, h, w, db ? -1 : 12, y, col);
    if (db) {
      for (let j = 0; j < 3; j++) {
        plate(87, 4, 14 + j * 12, "#4e637e");
        plate(92, 9, 20 + j * 12, "#bed0df");
        plate(92.5, 1, 24 + j * 12, "#eff8ff");
      }
    } else {
      plate(91, 16, 20, "#2f435a");
      for (const m of [0, 1]) {
        const side = new T.Group();
        side.rotation.y = (-m * Math.PI) / 2;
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
    const glyph = new T.Group();
    cap.add(glyph);
    glyph.position.y = h + 7;
    const ink = "#273b51";
    const line = (x: number, z: number, w: number, d: number, ang = 0) => {
      const p = piece(glyph, w, 2.6, d, 1.2, 1, ink, x, z);
      p.rotation.y = ang;
      return p;
    };
    const dot = (x: number, z: number, d = 6) =>
      piece(glyph, d, 3, d, -1, 1, ink, x, z);
    if (i === 0) {
      for (const j of [-1, 1]) {
        const z = j * 9;
        line(0, z, 36, 5);
        line(j * 14, z - 5, 15, 5, (-j * Math.PI) / 4);
        line(j * 14, z + 5, 15, 5, (j * Math.PI) / 4);
      }
    } else if (i === 1) {
      line(-18, -13, 10, 4);
      line(-11, -1, 4, 27, 0.19);
      line(3, 9, 26, 4);
      line(17, 0, 4, 20, -0.17);
      line(2, -8, 32, 4);
      dot(-6, 17);
      dot(13, 17);
    } else if (i === 2) {
      for (let k = 0; k < 6; k++) {
        const a = (k * Math.PI) / 3;
        line(17 * Math.sin(a), 17 * Math.cos(a), 22, 4, a);
      }
      line(0, 9, 4, 18);
      line(-9, -5, 20, 4, -0.5);
      line(9, -5, 20, 4, 0.5);
    } else if (i === 3) {
      line(0, 14, 40, 4);
      line(0, -14, 40, 4);
      line(-19, 0, 4, 29);
      line(19, 0, 4, 29);
      line(0, -5, 37, 5);
      line(-9, 6, 9, 3);
    } else {
      for (let k = 0; k < 3; k++) {
        line(4, k * 11 - 11, 24, 4);
        dot(-14, k * 11 - 11, 4.5);
      }
    }
    // Light and dark decks share geometry. Amber marks pending work, vermilion saturation.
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
      layers.forEach((l, j) => (l.visible = j < depth));
      cap.position.y = depth * 10;
      lid.material = mat(hot ? "#ff551e" : focus ? "#8fc1e1" : "#d2dfec");
      enamel.material = mat(hot ? "#ff743a" : focus ? "#d2eaff" : "#f5faff");
      glyph.children.forEach(
        (m) => ((m as T.Mesh).material = mat(hot ? "#fff9ec" : ink)),
      );
      pads.forEach((g) => (g.visible = !db));
    }
    return update;
  }
  const models = Array.from({ length: 6 }, (_, i) => unit(i));
  let oldW = 0,
    oldH = 0;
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
      models.forEach((m, i) =>
        m(points[i], w, h, size, depths[i], i === focus, depths[i] >= 4),
      );
      renderer.render(scene, camera);
    },
    dispose() {
      resources.forEach((r) => r.dispose());
      renderer.dispose();
    },
  };
}

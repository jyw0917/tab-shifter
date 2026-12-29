"use strict";
// 브라우저 안에서 파이썬 변환 엔진을 돌린다(GitHub Pages용). 화면이 멈추지 않게 따로 돌고, 악보는 이 기기 밖으로 나가지 않는다.
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.29.3/full/";
const VERSION = new URL(self.location).search; // 배포할 때마다 바뀌는 값. 옛 엔진이 캐시에서 나오지 않게 한다
const FILES = ["service.py", "browser.py", "engine/__init__.py", "engine/transpose.py", "engine/notation.py", "engine/relocate.py",
  "engine/image_read.py", "engine/image_chords.py", "engine/image_score.py", "engine/photo.py"];

let call, current; // current: 지금 하는 일의 번호
const ready = (async () => {
  importScripts(PYODIDE + "pyodide.js");
  const [py, ...sources] = await Promise.all([
    loadPyodide({ indexURL: PYODIDE }).then(async (p) => { await p.loadPackage("pymupdf"); return p; }),
    ...FILES.map(async (f) => {
      const r = await fetch(`py/${f}${VERSION}`);
      if (!r.ok) throw new Error(`${f} ${r.status}`);
      return r.text();
    }),
  ]);
  py.FS.mkdirTree("/lib/tabshift/app/engine");
  py.FS.writeFile("/lib/tabshift/app/__init__.py", "");
  FILES.forEach((f, i) => py.FS.writeFile(`/lib/tabshift/app/${f}`, sources[i]));
  py.runPython("import sys; sys.path.insert(0, '/lib/tabshift')");
  call = py.runPython("from app.browser import call; call");
  const engine = py.pyimport("app.browser");
  engine.on_progress = (done, total) => postMessage({ id: current, progress: done / total });
  engine.destroy();
})();
ready.then(() => postMessage({ ready: true }), (e) => { console.error(e); postMessage({ ready: false }); });

self.onmessage = async ({ data: { id, op, args, data } }) => {
  try { await ready; } catch { return; } // 준비 실패는 위에서 한 번에 알린다
  current = id;
  try {
    const r = data ? call(op, JSON.stringify(args), data) : call(op, JSON.stringify(args));
    const ok = r.get(0);
    let value = r.get(1);
    if (value && value.toJs) { const p = value; value = p.toJs(); p.destroy(); }
    r.destroy();
    postMessage({ id, ok, value });
  } catch (e) {
    console.error(e);
    postMessage({ id, ok: false, value: "이 기기에서 처리하지 못했습니다. 새로고침하거나 컴퓨터에서 다시 시도해 주세요." });
  }
};

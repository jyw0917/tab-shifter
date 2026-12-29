"use strict";
// 화면(app.js)이 변환 엔진을 부르는 창구. 배포판은 브라우저 안의 worker.js, 개발 서버는 /api를 쓴다.
const inBrowser = document.documentElement.dataset.engine === "browser";

async function api(path, options) {
  const res = await fetch(path, options);
  if (res.ok) return res.json();
  let detail;
  try { detail = (await res.json()).detail; } catch { detail = `서버 오류 (${res.status})`; }
  throw new Error(typeof detail === "string" ? detail : "알 수 없는 오류");
}

const serverBackend = {
  start() {},
  analyze(file) {
    const fd = new FormData();
    fd.append("file", file);
    return api("/api/analyze", { method: "POST", body: fd });
  },
  transpose: (req) => api("/api/transpose", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(req) }),
  preview: async (job, which, page) => `/api/preview/${job}/${which}/${page}`,
  file: async (job, marked) => ({ url: `/api/jobs/${job}/download${marked ? "?marked=1" : ""}`, name: "" }),
};

const LOAD_FAILED = "변환 도구를 내려받지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요.";
let worker = null, nextId = 0;
const waiting = new Map();

function startWorker() {
  if (worker) return;
  const w = worker = new Worker("worker.js" + new URL(SCRIPT_URL).search);
  const fail = () => { // 다음에 다시 시도할 수 있게 비운다
    if (worker !== w) return;
    w.terminate();
    worker = null;
    for (const { reject } of waiting.values()) reject(new Error(LOAD_FAILED));
    waiting.clear();
  };
  w.onerror = fail;
  w.onmessage = ({ data }) => {
    if (data.ready === false) return fail();
    if (data.ready) { browserBackend.ready = true; return; }
    const p = waiting.get(data.id);
    if (data.progress !== undefined) { if (p && p.progress) p.progress(data.progress); return; }
    waiting.delete(data.id);
    if (p) data.ok ? p.resolve(data.value) : p.reject(new Error(data.value));
  };
}
const SCRIPT_URL = document.currentScript.src;

function ask(op, args, data, progress) {
  startWorker();
  return new Promise((resolve, reject) => {
    const id = ++nextId;
    waiting.set(id, { resolve, reject, progress });
    worker.postMessage({ id, op, args, data }, data ? [data.buffer] : []);
  });
}

const browserBackend = {
  ready: false,
  start: startWorker,
  analyze: async (file) => JSON.parse(await ask("analyze", { filename: file.name }, new Uint8Array(await file.arrayBuffer()))),
  transpose: async (req, progress) => JSON.parse(await ask("transpose", req, undefined, progress)),
  preview: async (job, which, page) => URL.createObjectURL(new Blob([await ask("preview", { job_id: job, which, page })], { type: "image/png" })),
  async file(job, marked) {
    const name = JSON.parse(await ask("name", { job_id: job, marked }));
    return { url: URL.createObjectURL(new Blob([await ask("file", { job_id: job, marked })], { type: "application/pdf" })), name };
  },
};

const backend = inBrowser ? browserBackend : serverBackend;

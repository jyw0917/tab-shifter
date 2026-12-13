"use strict";
const $ = (s) => document.querySelector(s);

const state = { upload: null, semi: 0, job: null, which: "result", page: 1, converted: null };

// ---------------------------------------------------------------- 키 이름 (화면 표시용 추정, 실제 결과는 서버 기준)
const SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
const FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"];
const FLAT_MAJORS = new Set([0, 1, 3, 5, 6, 8, 10]);
const pcOf = (n) => { const i = SHARP.indexOf(n); return i >= 0 ? i : FLAT.indexOf(n); };

function shiftKey(name, n) {
  const minor = name.endsWith("m");
  const root = minor ? name.slice(0, -1) : name;
  const pc = pcOf(root);
  if (pc < 0) return null;
  const t = (((pc + n) % 12) + 12) % 12;
  const majorPc = minor ? (t + 3) % 12 : t;
  return (FLAT_MAJORS.has(majorPc) ? FLAT : SHARP)[t] + (minor ? "m" : "");
}
const pretty = (k) => k ? k.replace(/#/g, "♯").replace(/([A-G])b/g, "$1♭") : k;

// ---------------------------------------------------------------- 업로드
const dz = $("#dropzone");
const input = $("#file-input");

["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("drag"); }));
["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("drag"); }));
dz.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) upload(f); });
dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
input.addEventListener("change", () => { if (input.files[0]) upload(input.files[0]); input.value = ""; });
// 창 다른 곳에 떨어뜨려도 브라우저가 PDF를 열지 않게
["dragover", "drop"].forEach((ev) => window.addEventListener(ev, (e) => e.preventDefault()));

function showError(el, msg) { el.textContent = msg; el.hidden = !msg; }

async function apiError(res) {
  try { const j = await res.json(); return j.detail || "알 수 없는 오류"; } catch { return `서버 오류 (${res.status})`; }
}

async function upload(file) {
  showError($("#upload-error"), "");
  if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") {
    showError($("#upload-error"), "PDF 파일만 올릴 수 있습니다.");
    return;
  }
  if (file.size > 20 * 1024 * 1024) {
    showError($("#upload-error"), "파일이 너무 큽니다. 최대 20MB까지 올릴 수 있습니다.");
    return;
  }
  dz.classList.add("busy");
  $(".dz-main").textContent = "분석하는 중…";
  resetResult();
  state.upload = null;
  updateOptions();
  try {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch("/api/analyze", { method: "POST", body: fd });
    if (!res.ok) throw new Error(await apiError(res));
    const info = await res.json();
    renderFileInfo(info);
    if (info.reason) {
      showError($("#upload-error"), info.reason);
    } else {
      state.upload = info;
    }
  } catch (err) {
    $("#file-info").hidden = true;
    showError($("#upload-error"), err.message || "업로드에 실패했습니다.");
  } finally {
    dz.classList.remove("busy");
    $(".dz-main").innerHTML = "다른 PDF를 끌어다 놓거나 <u>클릭해서 고르세요</u>";
    updateOptions();
  }
}

function renderFileInfo(info) {
  const el = $("#file-info");
  el.innerHTML = "";
  const name = document.createElement("span");
  name.className = "name";
  name.textContent = `📄 ${info.filename}.pdf`;
  el.append(name);
  const tags = [`${info.pages}페이지`, `타브 ${info.tab_staves}줄`, `숫자 ${info.frets}개`, `코드 ${info.chords}개`];
  if (info.key) tags.push(`원키(추정) ${pretty(info.key)}`);
  for (const t of tags) {
    const s = document.createElement("span");
    s.className = "tag";
    s.textContent = t;
    el.append(s);
  }
  el.hidden = false;
}

// ---------------------------------------------------------------- 키 선택
function setSemi(v) {
  state.semi = Math.max(-6, Math.min(6, v));
  updateOptions();
  updateStale();
}
function updateStale() {
  if (state.job) $("#stale").hidden = settingsKey() === state.converted;
}
const useCapo = () => state.semi > 0 && $("#capo").checked;
const settingsKey = () => [state.semi, $("#max-fret").value, useCapo() ? "capo" : $("#notation").checked].join();
["#notation", "#capo", "#max-fret"].forEach((id) => $(id).addEventListener("change", () => { updateOptions(); updateStale(); }));
$("#minus").addEventListener("click", () => setSemi(state.semi - 1));
$("#plus").addEventListener("click", () => setSemi(state.semi + 1));
document.querySelectorAll("#quick button").forEach((b) => b.addEventListener("click", () => setSemi(+b.dataset.v)));

function updateOptions() {
  const ready = !!state.upload;
  $("#option-card").setAttribute("aria-disabled", String(!ready));
  const s = state.semi;
  $("#semi").textContent = s > 0 ? `+${s}` : String(s);
  $("#semi-text").textContent = s === 0 ? "키를 골라 주세요" : `${Math.abs(s)}키(반음 ${Math.abs(s)}개) ${s > 0 ? "올리기" : "내리기"}`;
  const key = state.upload && state.upload.key;
  const kt = $("#key-text");
  if (key && s !== 0) {
    kt.innerHTML = "";
    const a = document.createElement("b"); a.textContent = pretty(key);
    const b = document.createElement("b"); b.textContent = pretty(shiftKey(key, s));
    kt.append(a, " → ", b);
  } else {
    kt.textContent = key ? `원키(추정) ${pretty(key)}` : "";
  }
  document.querySelectorAll("#quick button").forEach((b) => b.classList.toggle("on", +b.dataset.v === s));
  $("#capo").disabled = s < 0;
  const at = s + ((state.upload && state.upload.capo) || 0);
  $("#capo-hint").textContent = s > 0 ? `— ${at}프렛에 끼우고 원래 운지 그대로` : s < 0 ? "— 키를 내릴 때는 쓸 수 없습니다" : "— 키를 올릴 때, 원래 운지 그대로";
  $("#notation").disabled = useCapo();
  $("#convert").disabled = !ready || s === 0;
}

// ---------------------------------------------------------------- 변환
$("#convert").addEventListener("click", convert);

async function convert() {
  const st = $("#convert-status");
  st.hidden = false;
  st.innerHTML = '<span class="spinner"></span> 악보를 분석하고 운지를 다시 잡는 중… <span class="muted">(다른 사람이 변환 중이면 조금 더 걸립니다)</span>';
  $("#convert").disabled = true;
  const key = settingsKey();
  try {
    const res = await fetch("/api/transpose", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ upload_id: state.upload.upload_id, semitones: state.semi, max_fret: +$("#max-fret").value, notation: $("#notation").checked, capo: useCapo() }),
    });
    if (!res.ok) throw new Error(await apiError(res));
    const job = await res.json();
    state.job = job;
    state.converted = key;
    state.page = 1;
    st.hidden = true;
    renderResult(job);
  } catch (err) {
    st.textContent = "⚠ " + (err.message || "변환에 실패했습니다.");
  } finally {
    updateOptions();
  }
}

const KIND_LABEL = {
  relocated: "다른 줄로 옮김", octave: "옥타브 변경", filled: "빈 줄 채움",
  harmonic: "하모닉스 자리 이동", harm_plain: "하모닉스 → 일반음", dropped: "음 삭제", failed: "배치 불가",
};

function renderResult(job) {
  $("#result-card").hidden = false;
  $("#stale").hidden = true;
  const sign = job.semitones > 0 ? `+${job.semitones}` : String(job.semitones);
  $("#result-title").textContent = job.key
    ? `${pretty(job.key.original)} → ${pretty(job.key.target)} (${sign}키)`
    : `${sign}키 변환 완료`;
  if (job.capo) $("#result-title").textContent += ` · 카포 ${job.capo}프렛`;
  $("#result-sub").textContent = `${job.filename} · ${job.pages}페이지 · ${job.elapsed}초`;
  $("#dl-result").href = `/api/jobs/${job.job_id}/download`;
  $("#dl-marked").href = `/api/jobs/${job.job_id}/download?marked=1`;

  const c = job.counts;
  const chips = job.capo ? [["카포", `${job.capo}프렛`]] : [["숫자", c.frets || 0], ["코드", c.chords || 0]];
  if (job.notation.status === "done") chips.push(["오선보 음표", job.notation.notes]);
  for (const k of ["relocated", "octave", "filled", "harmonic", "harm_plain", "dropped", "failed"]) {
    if (c[k]) chips.push([KIND_LABEL[k], c[k]]);
  }
  const box = $("#chips");
  box.innerHTML = "";
  for (const [label, n] of chips) {
    const s = document.createElement("span");
    s.className = "chip";
    s.append(label + " ");
    const b = document.createElement("b"); b.textContent = n;
    s.append(b);
    box.append(s);
  }

  // 확인이 필요한 항목
  const warns = job.issues.filter((i) => ["harm_plain", "failed", "dropped"].includes(i.kind));
  const w = $("#warnings");
  w.innerHTML = "";
  const note = {
    unsupported: "이 악보의 오선보는 아직 변환할 수 없어서 원래 키 그대로 두었습니다. 타브와 코드만 바뀌었습니다.",
    capo: `카포를 ${job.capo}프렛에 끼우고 치세요. 타브 숫자는 카포에서부터 센 프렛이고, 코드와 오선보는 원래 악보 그대로(카포를 낀 손 모양 기준)입니다.`
      + (job.counts.frets ? ` 카포 때문에 기타 끝 프렛을 넘는 음 ${job.counts.frets}개는 다른 자리로 옮겼습니다.` : ""),
    off: "오선보는 원래 키 그대로입니다. 타브와 코드만 바뀌었습니다.",
  }[job.notation.status] || (job.notation.warnings ? `오선보에서 옮기지 못한 임시표(♯ ♭ ♮)가 ${job.notation.warnings}개 있습니다. 원본과 비교해 확인해 주세요.` : "");
  if (note) {
    const div = document.createElement("div");
    div.className = "alert warn";
    div.textContent = note;
    w.append(div);
  }
  if (warns.length) {
    const div = document.createElement("div");
    div.className = "alert warn";
    div.append(`확인이 필요한 곳 ${warns.length}개 — 변경 표시본에서 빨간색으로 보입니다.`);
    const ul = document.createElement("ul");
    ul.className = "warn-list";
    for (const i of warns.slice(0, 8)) {
      const li = document.createElement("li");
      li.textContent = `${i.page}페이지 ${i.text}`;
      ul.append(li);
    }
    div.append(ul);
    w.append(div);
  }

  // 코드 목록
  const cl = $("#chord-list");
  cl.innerHTML = "";
  const entries = Object.entries(job.chords);
  $("#chord-box").hidden = !entries.length;
  for (const [a, b] of entries) {
    const s = document.createElement("span");
    s.textContent = `${pretty(a)} → ${pretty(b)}`;
    cl.append(s);
  }

  // 옮긴 음 목록
  const list = $("#change-list");
  list.innerHTML = "";
  $("#change-summary").textContent = `옮긴 음 목록 (${job.issues_total}개)`;
  $("#change-box").hidden = !job.issues_total;
  for (const i of job.issues) {
    const li = document.createElement("li");
    li.className = "k-" + i.kind;
    li.textContent = `${i.page}페이지 · ${i.text}`;
    list.append(li);
  }
  if (job.issues_total > job.issues.length) {
    const li = document.createElement("li");
    li.textContent = `… 외 ${job.issues_total - job.issues.length}개`;
    list.append(li);
  }
  showPage();
  $("#result-card").scrollIntoView({ behavior: "smooth", block: "start" });
}

function resetResult() {
  state.job = null;
  state.converted = null;
  $("#result-card").hidden = true;
}

// ---------------------------------------------------------------- 미리보기
document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => {
  state.which = b.dataset.which;
  document.querySelectorAll(".seg button").forEach((x) => x.classList.toggle("on", x === b));
  showPage();
}));
$("#prev").addEventListener("click", () => { state.page--; showPage(); });
$("#next").addEventListener("click", () => { state.page++; showPage(); });

function showPage() {
  const job = state.job;
  if (!job) return;
  state.page = Math.max(1, Math.min(job.pages, state.page));
  $("#page-label").textContent = `${state.page} / ${job.pages}`;
  $("#prev").disabled = state.page <= 1;
  $("#next").disabled = state.page >= job.pages;
  $("#legend").hidden = state.which !== "marked";
  $("#page-img").src = `/api/preview/${job.job_id}/${state.which}/${state.page}`;
}

updateOptions();

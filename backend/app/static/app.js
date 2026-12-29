"use strict";
const $ = (s) => document.querySelector(s);

const state = { kind: null, upload: null, semi: 0, job: null, which: "result", page: 1, converted: null };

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

// ---------------------------------------------------------------- 악보 종류
const kinds = document.querySelectorAll('input[name="kind"]');
kinds.forEach((r) => r.addEventListener("change", () => setKind(r.value)));

const KIND_NAME = { tab: "기타 타브", bass: "베이스 타브", keys: "건반 오선지" };
const NECK = {
  tab: { label: "내 기타 프렛 수", tuning: "표준(EADGBE), 드롭 D (악보를 보고 자동으로 알아봅니다)", frets: [21, 22, 24], base: 22 },
  bass: { label: "내 베이스 프렛 수", tuning: "표준(EADG)", frets: [20, 21, 22, 24], base: 20 },
};

function setKind(kind) {
  const neck = NECK[kind];
  if (neck && kind !== state.neck) {
    state.neck = kind;
    $("#fret-label").textContent = neck.label;
    $("#tuning").textContent = neck.tuning;
    $("#max-fret").replaceChildren(...neck.frets.map((f) => new Option(`${f}프렛${f === neck.base ? " (기본)" : ""}`, f, f === neck.base, f === neck.base)));
  }
  $("#capo-row").hidden = kind !== "tab";
  state.kind = kind;
  kinds.forEach((r) => { r.checked = r.value === kind; });
  $("#upload-card").setAttribute("aria-disabled", "false");
  input.disabled = false;
  backend.start(); // 악보를 고르는 동안 미리 준비한다
  $("#guitar-options").hidden = kind === "keys";
  resetResult();
  showReason();
  updateOptions();
}

// 올린 악보가 고른 종류와 맞는지. 다른 종류로는 되는 악보면 바로 바꿀 수 있게 한다
const reasonNow = () => state.upload && state.kind ? state.upload.reasons[state.kind] : null;
function showReason() {
  const el = $("#upload-error"), reason = reasonNow();
  if (!state.upload) return;
  showError(el, reason || "");
  const other = Object.keys(KIND_NAME).find((k) => !state.upload.reasons[k]);
  if (reason && other) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "switch";
    b.textContent = `${KIND_NAME[other]}로 바꾸기`;
    b.addEventListener("click", () => setKind(other));
    el.append(b);
  }
}

// ---------------------------------------------------------------- 업로드
const dz = $("#dropzone");
const input = $("#file-input");
input.disabled = true; // 악보 종류를 먼저 고른다
kinds.forEach((r) => { r.checked = false; });

["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("drag"); }));
["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("drag"); }));
dz.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f && state.kind) upload(f); });
dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
input.addEventListener("change", () => { if (input.files[0]) upload(input.files[0]); input.value = ""; });
// 창 다른 곳에 떨어뜨려도 브라우저가 PDF를 열지 않게
["dragover", "drop"].forEach((ev) => window.addEventListener(ev, (e) => e.preventDefault()));

function showError(el, msg) { el.textContent = msg; el.hidden = !msg; }

async function upload(file) {
  showError($("#upload-error"), "");
  if (!/\.(pdf|jpe?g|png)$/i.test(file.name) && !["application/pdf", "image/jpeg", "image/png"].includes(file.type)) {
    showError($("#upload-error"), "PDF나 사진(JPG, PNG) 파일만 올릴 수 있습니다.");
    return;
  }
  if (file.size > 20 * 1024 * 1024) {
    showError($("#upload-error"), "파일이 너무 큽니다. 최대 20MB까지 올릴 수 있습니다.");
    return;
  }
  dz.classList.add("busy");
  $(".dz-main").textContent = inBrowser && !backend.ready ? "변환 도구를 준비하는 중… (처음 한 번만, 조금 걸립니다)" : "분석하는 중…";
  resetResult();
  state.upload = null;
  updateOptions();
  try {
    const info = await backend.analyze(file);
    renderFileInfo(info, file.name);
    state.upload = info;
    showReason();
  } catch (err) {
    $("#file-info").hidden = true;
    showError($("#upload-error"), err.message || "업로드에 실패했습니다.");
  } finally {
    dz.classList.remove("busy");
    $(".dz-main").innerHTML = "다른 파일을 끌어다 놓거나 <u>클릭해서 고르세요</u>";
    updateOptions();
  }
}

function renderFileInfo(info, original) {
  const el = $("#file-info");
  el.innerHTML = "";
  const name = document.createElement("span");
  name.className = "name";
  name.textContent = `📄 ${original}`;
  el.append(name);
  const tags = [`${info.pages}페이지`];
  if (info.frets) tags.push(`타브 ${info.tab_staves}줄`, `숫자 ${info.frets}개`);
  else if (info.note_staves) tags.push(`오선 ${info.note_staves}줄`);
  if (info.image) tags.push("그림 악보");
  else tags.push(`코드 ${info.chords}개`);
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
const useCapo = () => state.kind === "tab" && state.semi > 0 && $("#capo").checked;
const settingsKey = () => (state.kind === "keys" ? ["keys", state.semi] : [state.kind, state.semi, $("#max-fret").value, useCapo()]).join();
["#capo", "#max-fret"].forEach((id) => $(id).addEventListener("change", () => { updateOptions(); updateStale(); }));
$("#minus").addEventListener("click", () => setSemi(state.semi - 1));
$("#plus").addEventListener("click", () => setSemi(state.semi + 1));
document.querySelectorAll("#quick button").forEach((b) => b.addEventListener("click", () => setSemi(+b.dataset.v)));

function updateOptions() {
  const ready = !!state.upload && !!state.kind && !reasonNow();
  $("#option-card").setAttribute("aria-disabled", String(!ready));
  const s = state.semi;
  $("#semi").textContent = s > 0 ? `+${s}` : String(s);
  $("#semi-text").textContent = s === 0 ? "키를 골라 주세요" : `${Math.abs(s)}키(반음 ${Math.abs(s)}개) ${s > 0 ? "올리기" : "내리기"}`;
  const key = state.upload && state.upload.key;
  const kt = $("#key-text");
  if (key && s !== 0) {
    kt.innerHTML = "";
    const a = document.createElement("b"); a.textContent = pretty(key);
    const b = document.createElement("b"); b.textContent = pretty(state.upload.targets ? state.upload.targets[s] : shiftKey(key, s));
    kt.append(a, " → ", b);
  } else {
    kt.textContent = key ? `원키(추정) ${pretty(key)}` : "";
  }
  document.querySelectorAll("#quick button").forEach((b) => b.classList.toggle("on", +b.dataset.v === s));
  $("#capo").disabled = s < 0;
  const at = s + ((state.upload && state.upload.capo) || 0);
  $("#capo-hint").textContent = s > 0 ? `— ${at}프렛에 끼우고 원래 운지 그대로` : s < 0 ? "— 키를 내릴 때는 쓸 수 없습니다" : "— 키를 올릴 때, 원래 운지 그대로";
  $("#convert").disabled = !ready || s === 0 || state.converting;
}

// ---------------------------------------------------------------- 변환
$("#convert").addEventListener("click", convert);

async function convert() {
  const st = $("#convert-status");
  st.hidden = false;
  const image = state.upload.image;
  st.innerHTML = '<span class="spinner"></span> 악보를 바꾸는 중… <span class="muted" id="convert-note">' + (image ? "(그림 악보는 한 음씩 읽어야 해서 한 쪽에 몇 초씩 걸립니다)" : inBrowser ? "(휴대폰에서는 조금 더 걸립니다)" : "(다른 사람이 변환 중이면 조금 더 걸립니다)") + "</span>";
  const key = settingsKey(), kind = state.kind, uploadId = state.upload.upload_id;
  const changed = () => kind !== state.kind || !state.upload || uploadId !== state.upload.upload_id; // 그 사이 종류나 악보를 바꿨다
  state.converting = true;
  updateOptions();
  try {
    const job = await backend.transpose({ upload_id: uploadId, kind, semitones: state.semi, max_fret: kind === "keys" ? null : +$("#max-fret").value, capo: useCapo() },
      (p) => { const el = $("#convert-note"); if (el) el.textContent = `(${Math.round(p * 100)}%${image ? " · 그림 악보를 한 음씩 읽고 있습니다" : ""})`; });
    if (changed()) { st.hidden = true; return; }
    state.job = job;
    state.converted = key;
    state.page = 1;
    st.hidden = true;
    renderResult(job);
  } catch (err) {
    if (changed()) st.hidden = true;
    else st.textContent = "⚠ " + (err.message || "변환에 실패했습니다.");
  } finally {
    state.converting = false;
    updateOptions();
  }
}

async function setDownload(a, job, marked) {
  a.removeAttribute("href");
  if (a.dataset.blob) URL.revokeObjectURL(a.dataset.blob);
  delete a.dataset.blob;
  try {
    const f = await backend.file(job.job_id, marked);
    if (job !== state.job) return;
    a.href = f.url;
    a.download = f.name;
    if (f.url.startsWith("blob:")) a.dataset.blob = f.url;
  } catch (err) { console.error(err); }
}

const sigText = (f) => f === 0 ? "조표 없음" : `${f > 0 ? "♯" : "♭"} ${Math.abs(f)}개`;

const KIND_LABEL = {
  relocated: "다른 줄로 옮김", octave: "옥타브 변경", filled: "빈 줄 채움",
  harmonic: "하모닉스 자리 이동", harm_plain: "하모닉스 → 일반음", dropped: "음 삭제", failed: "배치 불가", unsure: "확인할 곳",
};

function renderResult(job) {
  const keys = job.kind === "keys";
  const image = !!job.notation.image, plain = keys && !(image && job.issues_total); // 건반 악보는 모든 음이 똑같이 움직여서 표시할 것이 없다
  $("#dl-marked").hidden = plain;
  $("#dl-marked").textContent = image ? "확인할 곳 표시본" : "변경 표시본";
  $('.seg [data-which="marked"]').hidden = plain;
  $('.seg [data-which="marked"]').textContent = image ? "확인할 곳" : "변경 표시";
  if (plain && state.which === "marked") selectView("result");
  $("#result-card").hidden = false;
  $("#stale").hidden = true;
  const sign = job.semitones > 0 ? `+${job.semitones}` : String(job.semitones);
  $("#result-title").textContent = job.key
    ? `${pretty(job.key.original)} → ${pretty(job.key.target)} (${sign}키)`
    : `${sign}키 변환 완료`;
  if (job.capo) $("#result-title").textContent += ` · 카포 ${job.capo}프렛`;
  $("#result-sub").textContent = `${job.filename} · ${job.pages}페이지 · ${job.elapsed}초`;
  setDownload($("#dl-result"), job, false);
  if (!plain) setDownload($("#dl-marked"), job, true);

  const c = job.counts;
  const chips = keys ? [["코드", c.chords || 0], ["조표", `${sigText(job.notation.sig[0])} → ${sigText(job.notation.sig[1])}`]] : job.capo ? [["카포", `${job.capo}프렛`]] : [["숫자", c.frets || 0], ["코드", c.chords || 0]];
  if (job.notation.status === "done") chips.unshift(["음표", job.notation.notes]);
  for (const k of ["relocated", "octave", "filled", "harmonic", "harm_plain", "dropped", "failed", "unsure"]) {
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
  const warns = job.issues.filter((i) => ["harm_plain", "failed", "dropped", "unsure"].includes(i.kind));
  const w = $("#warnings");
  w.innerHTML = "";
  const note = {
    unsupported: "이 악보의 오선보는 아직 변환할 수 없어서 원래 키 그대로 두었습니다. 타브와 코드만 바뀌었습니다.",
    capo: `카포를 ${job.capo}프렛에 끼우고 치세요. 타브 숫자는 카포에서부터 센 프렛이고, 코드와 오선보는 원래 악보 그대로(카포를 낀 손 모양 기준)입니다.`
      + (job.counts.frets ? ` 카포 때문에 기타 끝 프렛을 넘는 음 ${job.counts.frets}개는 다른 자리로 옮겼습니다.` : ""),
  }[job.notation.status] || (job.notation.warnings ? `오선보에서 옮기지 못한 임시표(♯ ♭ ♮)가 ${job.notation.warnings}개 있습니다. 원본과 비교해 확인해 주세요.` : "");
  const missing = [];
  if (image) missing.push("그림 악보를 눈으로 읽듯이 바꾼 결과라서 틀린 곳이 있을 수 있습니다. 쓰기 전에 원본과 한 번 비교해 주세요.");
  if (image && job.notation.coarse) missing.push("원본 그림의 해상도가 낮습니다. 표시되지 않은 곳도 틀렸을 수 있으니 꼼꼼히 확인해 주세요. 더 선명한 파일이 있으면 그걸로 바꾸는 편이 좋습니다.");
  if (image && job.notation.unread.length) missing.push(`오선을 찾지 못해 원본 그대로 둔 페이지: ${job.notation.unread.join(", ")}`);
  if (keys && job.notation.missed) missing.push(`옮기지 못하고 원래 자리에 남은 음표가 ${job.notation.missed}개 있습니다. 원본과 비교해 확인해 주세요.`);
  if (keys && job.notation.chords_lost) missing.push(`바꾸지 못한 코드가 ${job.notation.chords_lost}개 있을 수 있습니다. 원본과 비교해 확인해 주세요.`);
  for (const text of missing) {
    const div = document.createElement("div");
    div.className = "alert warn";
    div.textContent = text;
    w.append(div);
  }
  if (note) {
    const div = document.createElement("div");
    div.className = "alert warn";
    div.textContent = note;
    w.append(div);
  }
  if (warns.length) {
    const div = document.createElement("div");
    div.className = "alert warn";
    div.append(`확인이 필요한 곳 ${warns.length}개 — ${image ? "‘확인할 곳’ 화면에서 빨간 동그라미로 보입니다. 이곳은 읽지 못해 바꾸지 않았을 수 있습니다." : "변경 표시본에서 빨간색으로 보입니다."}`);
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
  $("#change-box").hidden = image || !job.issues_total;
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
  selectView(b.dataset.which);
  showPage();
}));
function selectView(which) {
  state.which = which;
  document.querySelectorAll(".seg button").forEach((x) => x.classList.toggle("on", x.dataset.which === which));
}
$("#prev").addEventListener("click", () => { state.page--; showPage(); });
$("#next").addEventListener("click", () => { state.page++; showPage(); });

let shown = 0;
async function showPage() {
  const job = state.job;
  if (!job) return;
  state.page = Math.max(1, Math.min(job.pages, state.page));
  $("#page-label").textContent = `${state.page} / ${job.pages}`;
  $("#prev").disabled = state.page <= 1;
  $("#next").disabled = state.page >= job.pages;
  $("#legend").hidden = state.which !== "marked" || !!job.notation.image;
  const img = $("#page-img"), turn = ++shown;
  try {
    const url = await backend.preview(job.job_id, state.which, state.page);
    if (turn !== shown) { if (url.startsWith("blob:")) URL.revokeObjectURL(url); return; } // 그 사이 다른 쪽을 눌렀다
    if (img.src.startsWith("blob:")) URL.revokeObjectURL(img.src);
    img.src = url;
  } catch (err) { console.error(err); }
}

// ---------------------------------------------------------------- 배포판(브라우저 변환) 안내
if (inBrowser) {
  document.querySelectorAll("[data-server]").forEach((e) => { e.hidden = true; });
  document.querySelectorAll("[data-browser]").forEach((e) => { e.hidden = false; });
  // 카카오톡 같은 앱 안의 브라우저는 PDF 저장이 막혀 있는 경우가 많다
  $("#in-app").hidden = !/KAKAOTALK|Instagram|FBAN|FBAV|NAVER\(|\bLine\//i.test(navigator.userAgent);
}

updateOptions();

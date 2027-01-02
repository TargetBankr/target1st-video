/* "Clips" tab: pick a JSON, attach your own start / middle / end videos from Google Drive, press Build. */
(() => {
const REPO = "TargetBankr/target1st-video", API = "https://api.github.com/repos/" + REPO;
const box = document.getElementById("clipsView");
const save = (k, v) => { try { localStorage.setItem("clips_" + k, v); } catch (e) {} };
const load = k => { try { return localStorage.getItem("clips_" + k) || ""; } catch (e) { return ""; } };
box.innerHTML = `
<div class="card"><div class="ttl">1 · Video JSON</div>
  <select id="cJson" class="full"><option value="">Loading…</option></select>
  <div class="meta">or upload a new one from your phone:</div><input type="file" id="cUp" accept=".json,application/json" class="full">
  <div class="meta" id="cInfo"></div></div>
<div class="card"><div class="ttl">2 · Your clips</div>
  <button class="btn" id="cRefresh">⟳ Refresh from Drive</button>
  <div class="meta">Start clip (replaces the AI intro)</div><select id="cStart" class="full"></select>
  <div class="meta">Middle clips</div><div id="cMids"></div><button class="btn" id="cAdd">＋ Add middle clip</button>
  <div class="meta">End clip (replaces the AI outro)</div><select id="cEnd" class="full"></select></div>
<button class="btn main full" id="cBuild">▶ Build video</button>
<div class="meta" id="cMsg"></div>
<details class="card" id="cSet"><summary class="ttl">Settings (once)</summary>
  <div class="meta">Drive script link (ends in /exec)</div><input id="sUrl" class="full" type="url">
  <div class="meta">Script password</div><input id="sKey" class="full" type="password">
  <div class="meta">GitHub token (fine-grained, only this repo: Contents + Actions = Read and write)</div><input id="sTok" class="full" type="password">
  <div class="meta">Saved only in this browser.</div></details>`;
const q = s => box.querySelector(s);
const msg = (t, bad) => { q("#cMsg").textContent = t; q("#cMsg").style.color = bad ? "#c0392b" : ""; };
[["#sUrl", "url"], ["#sKey", "key"], ["#sTok", "tok"]].forEach(([s, k]) => {
  q(s).value = load(k); q(s).addEventListener("change", () => save(k, q(s).value.trim()));
});
if (!load("tok") || !load("url")) q("#cSet").open = true;

let files = [], upload = null, questions = 0, started = false;

async function gh(path, opt = {}){
  const tok = q("#sTok").value.trim();
  const head = {Accept: "application/vnd.github+json"};
  if (tok) head.Authorization = "Bearer " + tok;
  const r = await fetch(API + path, {...opt, headers: head, cache: "no-store"});
  if (!r.ok){ const e = new Error("GitHub " + r.status + (r.status === 401 ? ": token is wrong or expired" : r.status === 403 ? ": token has no permission (Contents + Actions, Read and write)" : "")); e.status = r.status; throw e; }
  return r.status === 204 ? null : r.json();
}
const b64 = s => btoa(String.fromCharCode(...new TextEncoder().encode(s)));
async function putFile(path, text, message){
  let sha;
  try { sha = (await gh("/contents/" + path)).sha; } catch (e) { if (e.status !== 404) throw e; }
  await gh("/contents/" + path, {method: "PUT", body: JSON.stringify({message, content: b64(text), sha})});
}
const stem = p => p.split("/").pop().replace(/\.json$/, "").replace(/\.done.*$/, "");

async function listJsons(){
  try {
    const t = await gh("/git/trees/main?recursive=1");
    const list = t.tree.map(x => x.path)
      .filter(p => /^(jsons\/|series\/ready\/)?[^/]+\.json$/.test(p) && (p.includes("/") || p.includes(".done")))
      .sort((a, b) => a.localeCompare(b, undefined, {numeric: true}));
    q("#cJson").innerHTML = '<option value="">— pick a JSON —</option>' + list.map(p => `<option>${esc(p)}</option>`).join("");
  } catch (e) { q("#cJson").innerHTML = '<option value="">Could not load</option>'; msg(e.message, true); }
}
function info(data){
  questions = (data.questions || []).length;
  q("#cInfo").textContent = questions + " questions" + ((data.meta || {}).aspect === "reel" ? " · this is a reel JSON, clips work only on long videos" : "");
}
q("#cJson").addEventListener("change", async () => {
  upload = null; q("#cUp").value = ""; questions = 0; q("#cInfo").textContent = "";
  const p = q("#cJson").value; if (!p) return;
  try { const f = await gh("/contents/" + p); info(JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(f.content.replace(/\n/g, "")), c => c.charCodeAt(0))))); }
  catch (e) { msg("Could not read that JSON: " + e.message, true); }
});
q("#cUp").addEventListener("change", async () => {
  const f = q("#cUp").files[0]; if (!f) return;
  try {
    const text = await f.text(), data = JSON.parse(text);
    if (!data.meta || !(data.questions || []).length) throw new Error("no questions in it");
    // ".done" is removed on purpose: a .done name would start building before your clips are attached
    const name = stem(f.name).replace(/[^\w-]+/g, "-").replace(/^-+|-+$/g, "") || "video";
    upload = {path: "jsons/" + name + ".json", text}; q("#cJson").value = ""; info(data); msg("");
  } catch (e) { upload = null; q("#cUp").value = ""; msg("That file is not a video JSON: " + e.message, true); }
});

const opts = (none, keep) => `<option value="">${none}</option>` +
  files.map(f => `<option value="${esc(f.id)}" ${f.id === keep ? "selected" : ""}>${esc(f.name)} (${f.mb} MB)</option>`).join("");
function fill(){
  q("#cStart").innerHTML = opts("No start clip (AI intro)", q("#cStart").value);
  q("#cEnd").innerHTML = opts("No end clip (AI outro)", q("#cEnd").value);
  box.querySelectorAll(".mid select").forEach(s => s.innerHTML = opts("— pick clip —", s.value));
}
async function refresh(){
  const url = q("#sUrl").value.trim(), key = q("#sKey").value.trim();
  if (!url || !key){ q("#cSet").open = true; return msg("Fill the Drive script link and password in Settings.", true); }
  msg("Reading your Drive folder…");
  try {
    const d = await (await fetch(url + "?key=" + encodeURIComponent(key))).json();
    if (d.error) throw new Error(d.error);
    files = d.files; fill();
    msg(files.length ? files.length + " video(s) found." : "The folder 'Target1st Clips' has no videos yet.");
  } catch (e) { msg("Could not read Drive: " + e.message + " (check the script link, and that access is 'Anyone')", true); }
}
q("#cRefresh").addEventListener("click", refresh);
q("#cAdd").addEventListener("click", () => {
  const d = document.createElement("div"); d.className = "row mid";
  d.innerHTML = `<select>${opts("— pick clip —")}</select><span>after Q</span><input type="number" min="1" inputmode="numeric"><button class="btn">✕</button>`;
  d.querySelector("button").addEventListener("click", () => d.remove());
  q("#cMids").appendChild(d);
});

q("#cBuild").addEventListener("click", async () => {
  if (!q("#sTok").value.trim()){ q("#cSet").open = true; return msg("Add your GitHub token in Settings.", true); }
  const path = upload ? upload.path : q("#cJson").value;
  if (!path) return msg("Pick or upload a JSON first.", true);
  const clip = id => { const f = files.find(x => x.id === id); return f ? {id: f.id, name: f.name} : null; };
  const spec = {start: clip(q("#cStart").value), end: clip(q("#cEnd").value), mid: []};
  for (const row of box.querySelectorAll(".mid")){
    const c = clip(row.querySelector("select").value), n = parseInt(row.querySelector("input").value, 10);
    if (!c || !(n >= 1) || (questions && n > questions)) return msg(`Every middle clip needs a clip and a question number from 1 to ${questions || "the last"}.`, true);
    spec.mid.push({after: n, ...c});
  }
  const none = !spec.start && !spec.end && !spec.mid.length;
  if (!confirm((none ? "No clips picked. Build with the normal AI intro and outro?" : "Build " + stem(path) + " with your clips?") + "\nThis uses voice credits.")) return;
  q("#cBuild").disabled = true; msg("Starting…");
  try {
    if (upload) await putFile(upload.path, upload.text, "Add " + upload.path + " [clips page]");
    // always written, so clips from an earlier build of this JSON are cleared too
    await putFile("clips/" + stem(path) + ".clips.json", JSON.stringify(spec, null, 1), "Clips for " + stem(path));
    await gh("/actions/workflows/video.yml/dispatches", {method: "POST",
      body: JSON.stringify({ref: "main", inputs: {file: path, delay: "after"}})});
    msg("Started. You can close the phone. The video will be in GitHub Releases.");
    const a = document.createElement("a"); a.href = "https://github.com/" + REPO + "/releases"; a.textContent = " Open Releases"; q("#cMsg").appendChild(a);
  } catch (e) { msg(e.message, true); }
  q("#cBuild").disabled = false;
});

function show(tab){
  const clips = tab === "clips";
  box.hidden = !clips;
  document.getElementById("list").hidden = clips;
  document.getElementById("reelTools").hidden = clips;
  document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.t === tab));
  if (clips && !started){ started = true; fill(); listJsons(); if (load("url")) refresh(); }
  save("tab", tab);
}
document.getElementById("tabs").addEventListener("click", e => { const b = e.target.closest("button"); if (b) show(b.dataset.t); });
show(location.hash === "#clips" || load("tab") === "clips" ? "clips" : "reels");
})();

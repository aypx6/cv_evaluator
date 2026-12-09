const form = document.getElementById("cv-form");
const statusEl = document.getElementById("status");
const results = document.getElementById("results");
let customMatrix = null;
let latestEvaluation = null;
let adjustedScores = [];
let savedRoles = [];
let activeRoleId = "";
let pipelineItems = [];
let parameterNames = [
  "Practical Experience and Applied Work",
  "Skills and Competencies",
  "Education, Credentials and Continuous Learning",
  "Achievements and Demonstrated Impact",
  "Leadership, Collaboration and Initiative",
  "CV Quality and Parseability"
];

function readMinScoresFromForm() {
  const vals = [1, 2, 3, 4, 5, 6].map(i => {
    const raw = document.getElementById(`min-p${i}`)?.value || "";
    return raw ? Number(raw) : null;
  });
  return vals.some(v => v !== null) ? vals : null;
}

function applyMinScoresToForm(minScores) {
  [1, 2, 3, 4, 5, 6].forEach((i, idx) => {
    const el = document.getElementById(`min-p${i}`);
    if (el) el.value = Array.isArray(minScores) && minScores[idx] ? String(minScores[idx]) : "";
  });
}

function setStatusState(el, message, state = "") {
  if (!el) return;
  el.textContent = message;
  el.classList.remove("is-working", "is-success", "is-error");
  if (state) el.classList.add(`is-${state}`);
}

async function parseApiResponse(response) {
  const contentType = response.headers.get("content-type") || "";
  let payload = null;
  if (contentType.includes("application/json")) {
    payload = await response.json();
  } else {
    const raw = await response.text();
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}: ${raw.slice(0, 180) || response.statusText}`);
    }
    throw new Error(`Server returned a non-JSON response (HTTP ${response.status}). Make sure you started the FastAPI app.`);
  }
  if (!response.ok) {
    const detail = payload && typeof payload.detail === "string"
      ? payload.detail
      : JSON.stringify((payload && payload.detail) || payload || response.statusText);
    throw new Error(`HTTP ${response.status}: ${detail}`);
  }
  return payload;
}

function animateScoreNumber(el, targetScore, durationMs = 520) {
  if (!el) return;
  const target = Number(targetScore);
  if (!Number.isFinite(target)) {
    el.textContent = "—";
    return;
  }
  if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    el.textContent = target.toFixed(2);
    return;
  }
  const start = performance.now();
  const step = (now) => {
    const progress = Math.min(1, (now - start) / durationMs);
    const eased = 1 - Math.pow(1 - progress, 3);
    el.textContent = (target * eased).toFixed(2);
    if (progress < 1) requestAnimationFrame(step);
    else el.textContent = target.toFixed(2);
  };
  requestAnimationFrame(step);
}

function updateHeaderModePill() {
  const pill = document.getElementById("header-mode-pill");
  const blind = isBlindMode();
  const activeRole = savedRoles.find(r => r.id === activeRoleId);
  if (pill) {
    const roleLabel = activeRole ? `Role: ${activeRole.title}` : "Ad-hoc";
    const viewLabel = blind ? "Blind Review" : "Standard View";
    pill.textContent = `${roleLabel} · ${viewLabel}`;
    pill.classList.toggle("is-blind", blind);
    pill.classList.toggle("is-role", Boolean(activeRole) && !blind);
  }
  document.getElementById("pipeline-blind-banner")?.classList.toggle("hidden", !blind);
  if (!latestEvaluation) {
    document.getElementById("blind-mode-banner")?.classList.toggle("hidden", !blind);
  }
}

fetch("/api/config/rubrics")
  .then(r => (r.ok ? r.json() : null))
  .then(cfg => {
    if (cfg && Array.isArray(cfg.parameters) && cfg.parameters.length === 6) {
      parameterNames = cfg.parameters.map(p => p.name);
    }
  })
  .catch(() => {});

document.getElementById("file")?.addEventListener("change", (e) => {
  const hint = document.getElementById("single-file-hint");
  const file = e.target.files && e.target.files[0];
  if (!hint) return;
  hint.textContent = file
    ? `Ready to evaluate: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`
    : "Drop a resume here or click to browse · PDF, DOCX, TXT, or TEXT · Max 15 MB";
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const fileInput = document.getElementById("file");
  const file = fileInput.files && fileInput.files[0];
  const group = document.getElementById("group").value;
  const submitButton = form.querySelector('button[type="submit"]');
  if (!file) {
    setStatusState(statusEl, "Please choose a CV file first.", "error");
    fileInput.focus();
    return;
  }
  const allowed = /\.(pdf|docx|txt|text)$/i.test(file.name);
  if (!allowed) {
    setStatusState(statusEl, "Unsupported file type. Please choose a PDF, DOCX, TXT, or TEXT file.", "error");
    return;
  }
  if (file.size === 0) {
    setStatusState(statusEl, "The selected file is empty. Please choose another file.", "error");
    return;
  }
  const data = new FormData();
  data.append("file", file, file.name);
  data.append("group", group);
  data.append("domain", document.getElementById("domain-select").value);
  const jdText = (document.getElementById("job-description")?.value || "").trim();
  if (jdText) data.append("job_description", jdText);
  const reqText = (document.getElementById("required-terms")?.value || "").trim();
  if (reqText) data.append("required_terms", reqText);
  if (activeRoleId) data.append("role_id", activeRoleId);
  if (customMatrix) data.append("custom_matrix", JSON.stringify(customMatrix));
  const verifyLinks = Boolean(document.getElementById("verify-links-toggle")?.checked);
  const useSemantic = document.getElementById("use-semantic-toggle")?.checked !== false;
  data.append("verify_links", String(verifyLinks));
  data.append("use_semantic", String(useSemantic));
  const minScores = readMinScoresFromForm();
  if (minScores) data.append("min_scores", JSON.stringify(minScores));
  data.append("require_all_must_have", String(Boolean(document.getElementById("require-all-must-have-toggle")?.checked)));
  submitButton.disabled = true;
  submitButton.classList.add("is-loading");
  submitButton.textContent = "Uploading & evaluating…";
  setStatusState(statusEl, `Selected: ${file.name} (${(file.size / 1024).toFixed(1)} KB). Evaluating evidence…`, "working");
  results.classList.add("hidden");
  try {
    const response = await fetch("/api/evaluate", { method: "POST", body: data });
    const payload = await parseApiResponse(response);
    if (!Array.isArray(payload.parameter_details) || !Array.isArray(payload.weights_percent)) {
      throw new Error("The server response is missing expected scoring fields. Restart the server from the updated project folder.");
    }
    const customNote = payload.custom_weights_used ? " Custom AHP weights applied." : "";
    renderSingleEvaluation(payload, group);
    loadPipeline();
    setStatusState(statusEl, `Evaluation complete for ${file.name}. Review the extracted evidence and warnings.${customNote}`, "success");
  } catch (err) {
    setStatusState(statusEl, `Evaluation failed: ${err.message}`, "error");
  } finally {
    submitButton.disabled = false;
    submitButton.classList.remove("is-loading");
    submitButton.textContent = "Evaluate CV";
  }
});

document.getElementById("load-weights").addEventListener("click", async () => {
  const group = document.getElementById("group").value;
  const target = document.getElementById("weights-result");
  target.textContent = "Loading…";
  try {
    const r = await fetch(`/api/weights/${group}`);
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "Could not load weights");
    renderWeights(data);
  } catch (err) {
    target.textContent = err.message;
  }
});


function humanizeKey(key) {
  return String(key)
    .replace(/_detected$/i, "")
    .replace(/_like_strings$/i, "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, ch => ch.toUpperCase());
}

function renderEvidence(evidence, group) {
  const root = document.getElementById("evidence");
  root.replaceChildren();
  if (!evidence || typeof evidence !== "object" || Object.keys(evidence).length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No evidence details were returned.";
    root.append(empty);
    return;
  }

  const hiddenEvidenceKeys = new Set([
    "dates_detected",
    "metric_like_strings_detected",
    "line_count",
    "character_count",
    "heading_count",
    "evidence_ledger",
    "education_taxonomy"
  ]);
  Object.entries(evidence).forEach(([key, value], cardIdx) => {
    // Keep these extraction diagnostics in the API/JSON for debugging, but never render them in the UI.
    if (hiddenEvidenceKeys.has(key)) return;
    const card = document.createElement("section");
    card.className = "evidence-card stagger-in";
    card.style.setProperty("--stagger-idx", String(cardIdx));
    const heading = document.createElement("h4");
    heading.textContent = humanizeKey(key);
    card.append(heading);

    if (key === "sections_detected" && value && typeof value === "object" && !Array.isArray(value)) {
      const list = document.createElement("ul");
      list.className = "section-status-list";
      Object.entries(value).forEach(([section, detected]) => {
        if (group === "fresher" && section === "experience") return;
        const item = document.createElement("li");
        item.className = "section-status";
        const name = document.createElement("span");
        name.textContent = humanizeKey(section);
        let sectionDetected = detected;
        if (group === "fresher" && section === "projects") {
          name.textContent = "Projects / Applied Work";
          sectionDetected = Boolean(value.projects || value.experience);
        }
        const badge = document.createElement("span");
        badge.className = `status-badge ${sectionDetected ? "is-detected" : "not-detected"}`;
        badge.textContent = sectionDetected ? "Detected" : "Not detected";
        item.append(name, badge);
        list.append(item);
      });
      card.append(list);
    } else if (Array.isArray(value)) {
      if (value.length === 0) {
        const empty = document.createElement("p");
        empty.className = "muted";
        empty.textContent = "None detected";
        card.append(empty);
      } else {
        const list = document.createElement("ul");
        list.className = "evidence-list";
        value.forEach(entry => {
          const item = document.createElement("li");
          if (entry && typeof entry === "object") item.append(renderJsonTree(entry));
          else item.textContent = String(entry);
          list.append(item);
        });
        card.append(list);
      }
    } else if (key === "project_quality_signals" && value && typeof value === "object") {
      const list = document.createElement("ul");
      list.className = "section-status-list";
      const labels = {
        project_section_or_applied_work: "Project or applied-work evidence",
        multiple_project_mentions: "Multiple project mentions",
        technical_or_method_detail: "Technical or method detail",
        implementation_detail: "Implementation detail",
        outcome_or_metric_evidence: "Outcome or metric evidence"
      };
      Object.entries(value).forEach(([signal, detected]) => {
        const item = document.createElement("li");
        item.className = "section-status";
        const name = document.createElement("span");
        name.textContent = labels[signal] || humanizeKey(signal);
        const badge = document.createElement("span");
        badge.className = `status-badge ${detected ? "is-detected" : "not-detected"}`;
        badge.textContent = detected ? "Found" : "Not found";
        item.append(name, badge);
        list.append(item);
      });
      card.append(list);
    } else if (value && typeof value === "object") {
      const list = document.createElement("ul");
      list.className = "evidence-list";
      Object.entries(value).forEach(([childKey, childValue]) => {
        const item = document.createElement("li");
        if (childValue && typeof childValue === "object") {
          const label = document.createElement("strong");
          label.textContent = `${humanizeKey(childKey)}: `;
          item.append(label, renderJsonTree(childValue));
        } else {
          item.textContent = `${humanizeKey(childKey)}: ${childValue === null || childValue === undefined ? "—" : String(childValue)}`;
        }
        list.append(item);
      });
      card.append(list);
    } else {
      const text = document.createElement("p");
      text.textContent = value === null || value === undefined ? "—" : String(value);
      card.append(text);
    }
    root.append(card);
  });
}


const comparisonPairs = [];
for (let i = 0; i < parameterNames.length; i++) {
  for (let j = i + 1; j < parameterNames.length; j++) comparisonPairs.push([i, j]);
}
const editor = document.getElementById("pairwise-editor");
const pairwiseStatus = document.getElementById("pairwise-status");
function closestOptionValue(options, target) {
  const num = Number(target);
  if (!Number.isFinite(num) || num <= 0) return "1";
  let bestVal = "1";
  let bestDiff = Infinity;
  options.forEach(([value]) => {
    const diff = Math.abs(Number(value) - num);
    if (diff < bestDiff) {
      bestDiff = diff;
      bestVal = value;
    }
  });
  return bestDiff < 1e-3 ? bestVal : "1";
}

function buildPairwiseEditor(seedMatrix) {
  editor.replaceChildren();
  comparisonPairs.forEach(([i, j]) => {
    const row = document.createElement("div"); row.className = "pair-row";
    const left = document.createElement("span"); left.textContent = `P${i+1}. ${parameterNames[i].replace(/^P\d+\s*/, "")}`;
    const select = document.createElement("select"); select.setAttribute("aria-label", `Importance comparison P${i+1} versus P${j+1}`);
    const options = [["1", "Equal importance (1)"]];
    for (let n=2;n<=9;n++) options.push([String(n), `Left is ${n}× more important (${n})`]);
    for (let n=2;n<=9;n++) options.push([String(1/n), `Right is ${n}× more important (1/${n})`]);
    options.forEach(([value,label])=>{const o=document.createElement("option");o.value=value;o.textContent=label;select.append(o)});
    const initial = Array.isArray(seedMatrix) && Array.isArray(seedMatrix[i]) ? seedMatrix[i][j] : 1;
    select.value = closestOptionValue(options, initial);
    select.dataset.i = i; select.dataset.j = j;
    const right = document.createElement("span"); right.textContent = `P${j+1}. ${parameterNames[j].replace(/^P\d+\s*/, "")}`;
    row.append(left, select, right); editor.append(row);
  });
  const apply = document.createElement("button"); apply.type="button"; apply.textContent="Apply preferences";
  apply.addEventListener("click", async ()=>{
    const matrix=Array.from({length:6},(_,i)=>Array.from({length:6},(_,j)=>i===j?1:1));
    editor.querySelectorAll("select").forEach(sel=>{const i=Number(sel.dataset.i),j=Number(sel.dataset.j),v=Number(sel.value);matrix[i][j]=v;matrix[j][i]=1/v;});
    try {
      const res=await fetch("/api/ahp/weights",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({group:document.getElementById("group").value,matrix})});
      const payload=await res.json(); if(!res.ok) throw new Error(payload.detail||"Invalid matrix");
      customMatrix=matrix;
      pairwiseStatus.textContent=`Custom matrix applied. Consistency ratio: ${payload.consistency_ratio.toFixed(3)} (${payload.consistency_acceptable?"within common guideline":"high—review your judgments"}). It will be used on the next CV evaluation.`;
      renderWeights(payload);
    } catch(err){pairwiseStatus.textContent=`Could not apply matrix: ${err.message}`;}
  });
  editor.append(apply);
}
async function openPairwiseEditor() {
  let seed = customMatrix;
  if (!seed) {
    try {
      const group = document.getElementById("group").value;
      const res = await fetch(`/api/weights/${group}`);
      if (res.ok) {
        const data = await res.json();
        seed = data.provisional_matrix;
      }
    } catch (_) {}
  }
  buildPairwiseEditor(seed);
  editor.classList.remove("hidden");
}
document.getElementById("show-pairwise").addEventListener("click", async () => {
  if (editor.classList.contains("hidden")) {
    await openPairwiseEditor();
  } else {
    editor.classList.add("hidden");
  }
});
document.getElementById("reset-pairwise").addEventListener("click",()=>{customMatrix=null;editor.classList.add("hidden");pairwiseStatus.textContent="Using provisional AHP matrix.";document.getElementById("weights-result").replaceChildren();});

document.getElementById("group").addEventListener("change", async () => {
  if(customMatrix){
    pairwiseStatus.textContent="Custom pairwise matrix remains active; it will apply to the selected group until reset.";
  } else if (!editor.classList.contains("hidden")) {
    await openPairwiseEditor();
  }
});
function renderWeights(data){
  const target=document.getElementById("weights-result");target.replaceChildren();
  data.parameters.forEach((name,i)=>{const p=document.createElement("p");p.textContent=`${name}: ${Number(data.weights_percent[i]).toFixed(2)}%`;target.append(p);});
  const cr=document.createElement("p");cr.className="muted";cr.textContent=`Consistency ratio: ${Number(data.consistency_ratio).toFixed(4)} (${data.consistency_acceptable?"within common guideline":"review matrix"}).`;target.append(cr);
}
function renderEducation(data){
  const root=document.getElementById("education-result");root.replaceChildren();
  const degree=document.createElement("p");degree.textContent=`Degree family detected: ${(data.degree_family||"unknown").replace(/_/g," ")}`;root.append(degree);
  const inst=data.institution||{};const uni=document.createElement("p");uni.textContent=inst.institution_match?`Institution name match: ${inst.institution_match}. This contextual lookup does not add points to P3.`:"Institution classification: unclassified (not found in the starter taxonomy); no penalty applied.";root.append(uni);
  const note=document.createElement("p");note.className="tier-note";note.textContent=data.caution||"Taxonomy match is approximate; unknown does not mean low quality.";root.append(note);
}
function renderPersona(data){
  const root=document.getElementById("persona-result");root.replaceChildren();
  const suggestions=data.suggestions||[];
  if(!suggestions.length){const p=document.createElement("p");p.className="muted";p.textContent="Not enough matching skill signals to suggest a department.";root.append(p);}
  suggestions.forEach((item,index)=>{const card=document.createElement("div");card.className="persona-card stagger-in";card.style.setProperty("--stagger-idx", String(index));const h=document.createElement("h4");h.textContent=`${index+1}. ${item.department}`;card.append(h);const count=document.createElement("p");count.className="muted";count.textContent=`${item.signal_count} matched CV signals`;card.append(count);(item.matched_signals||[]).forEach(signal=>{const pill=document.createElement("span");pill.className="signal-pill";pill.textContent=signal;card.append(pill)});root.append(card);});
  const note=document.createElement("p");note.className="muted";note.textContent=data.note||"Exploratory keyword suggestion only; not a validated assignment.";root.append(note);
}



// Multi-CV & folder/ZIP evaluation: filters non-CV files, chunks >25 files, and merges results.
let latestBatch = null;
let selectedBatchFiles = [];
let skippedLocalFiles = [];
const BATCH_CHUNK_SIZE = 25;
const MAX_CV_BYTES = 15 * 1024 * 1024;
const MAX_ZIP_BYTES = 50 * 1024 * 1024;
const batchForm = document.getElementById("batch-form");
const batchInput = document.getElementById("batch-files");
const batchFolderInput = document.getElementById("batch-folder");

function isSupportedBatchFile(file) {
  return /\.(pdf|docx|txt|text|zip)$/i.test(file.name);
}

function setBatchSelection(rawFiles, sourceLabel) {
  const valid = [];
  const skipped = [];
  rawFiles.forEach(file => {
    const displayName = file.webkitRelativePath || file.name;
    const baseName = file.name || "";
    if (baseName.startsWith(".") || displayName.includes("__MACOSX/")) {
      skipped.push({ filename: displayName, reason: "Hidden or system metadata file" });
      return;
    }
    if (!isSupportedBatchFile(file)) {
      skipped.push({ filename: displayName, reason: "Unsupported file type (skipped non-CV file)" });
      return;
    }
    valid.push(file);
  });
  selectedBatchFiles = valid;
  skippedLocalFiles = skipped;
  const listEl = document.getElementById("batch-file-list");
  if (!valid.length && !skipped.length) {
    listEl.textContent = "No files selected.";
    return;
  }
  const preview = valid.slice(0, 8).map(f => `${f.webkitRelativePath || f.name} (${(f.size / 1024).toFixed(1)} KB)`).join(" · ");
  const extra = valid.length > 8 ? ` … +${valid.length - 8} more` : "";
  const skipNote = skipped.length ? ` · ${skipped.length} non-CV file(s) will be skipped` : "";
  listEl.textContent = `${sourceLabel}: ${valid.length} supported file(s)${skipNote}${valid.length ? ` — ${preview}${extra}` : ""}`;
}

batchInput.addEventListener("change", () => {
  if (batchFolderInput) batchFolderInput.value = "";
  setBatchSelection(Array.from(batchInput.files || []), "Selected files");
});

batchFolderInput?.addEventListener("change", () => {
  batchInput.value = "";
  setBatchSelection(Array.from(batchFolderInput.files || []), "Selected folder");
});

batchForm.addEventListener("submit", async event => {
  event.preventDefault();
  const files = selectedBatchFiles.slice();
  const status = document.getElementById("batch-status");
  if (!files.length) {
    status.textContent = skippedLocalFiles.length
      ? `No supported CV or ZIP files found (${skippedLocalFiles.length} non-CV file(s) skipped).`
      : "Choose at least one CV file, ZIP archive, or folder.";
    return;
  }
  const invalid = files.find(f => {
    const isZip = /\.zip$/i.test(f.name);
    const maxBytes = isZip ? MAX_ZIP_BYTES : MAX_CV_BYTES;
    return f.size === 0 || f.size > maxBytes;
  });
  if (invalid) {
    const limitLabel = /\.zip$/i.test(invalid.name) ? "50 MB" : "15 MB";
    status.textContent = `${invalid.webkitRelativePath || invalid.name}: empty or larger than ${limitLabel}.`;
    return;
  }

  const group = document.getElementById("group").value;
  const domain = document.getElementById("domain-select").value;
  const jdText = (document.getElementById("job-description")?.value || "").trim();
  const reqText = (document.getElementById("required-terms")?.value || "").trim();
  const chunks = [];
  for (let i = 0; i < files.length; i += BATCH_CHUNK_SIZE) {
    chunks.push(files.slice(i, i + BATCH_CHUNK_SIZE));
  }

  const button = batchForm.querySelector('button[type="submit"]');
  button.disabled = true;
  button.classList.add("is-loading");
  button.textContent = "Evaluating batch…";
  setStatusState(status, "Preparing batch upload…", "working");

  const mergedResults = [];
  const mergedSkipped = [...skippedLocalFiles];
  let noteText = "";

  try {
    for (let c = 0; c < chunks.length; c++) {
      const chunk = chunks[c];
      setStatusState(
        status,
        chunks.length > 1
          ? `Uploading batch ${c + 1} of ${chunks.length} (${chunk.length} file(s))…`
          : `Uploading ${chunk.length} file(s). Each CV is evaluated independently…`,
        "working"
      );
      const data = new FormData();
      chunk.forEach(f => data.append("files", f, f.webkitRelativePath || f.name));
      data.append("group", group);
      data.append("domain", domain);
      if (jdText) data.append("job_description", jdText);
      if (reqText) data.append("required_terms", reqText);
      if (activeRoleId) data.append("role_id", activeRoleId);
      if (customMatrix) data.append("custom_matrix", JSON.stringify(customMatrix));
      data.append("verify_links", String(Boolean(document.getElementById("verify-links-toggle")?.checked)));
      data.append("use_semantic", String(document.getElementById("use-semantic-toggle")?.checked !== false));
      const minScores = readMinScoresFromForm();
      if (minScores) data.append("min_scores", JSON.stringify(minScores));
      data.append("require_all_must_have", String(Boolean(document.getElementById("require-all-must-have-toggle")?.checked)));

      const response = await fetch("/api/evaluate/batch", { method: "POST", body: data });
      const payload = await parseApiResponse(response);
      if (Array.isArray(payload.results)) mergedResults.push(...payload.results);
      if (Array.isArray(payload.skipped_files)) mergedSkipped.push(...payload.skipped_files);
      if (payload.note) noteText = payload.note;
    }

    const seenFp = new Map();
    mergedResults.forEach(item => {
      if (item.status !== "success" || !item.content_fingerprint) return;
      if (seenFp.has(item.content_fingerprint)) {
        item.duplicate_warning = true;
        item.duplicate_of = seenFp.get(item.content_fingerprint);
      } else {
        seenFp.set(item.content_fingerprint, item.filename);
        item.duplicate_warning = false;
        item.duplicate_of = null;
      }
    });
    const successfulItems = mergedResults.filter(x => x.status === "success");
    const rankedItems = successfulItems.slice().sort((a, b) => (b.score ?? -1) - (a.score ?? -1));
    const mergedPayload = {
      group,
      count: mergedResults.length,
      successful: successfulItems.length,
      failed: mergedResults.length - successfulItems.length,
      skipped_count: mergedSkipped.length,
      skipped_files: mergedSkipped,
      duplicate_count: successfulItems.filter(x => x.duplicate_warning).length,
      results: mergedResults,
      ranking: rankedItems.map((x, idx) => ({
        rank: idx + 1,
        filename: x.filename,
        candidate_name: x.candidate_name || null,
        candidate_email: x.candidate_email || null,
        duplicate_warning: Boolean(x.duplicate_warning),
        duplicate_of: x.duplicate_of || null,
        score: x.score,
        ratings: x.ratings,
      })),
      note: noteText || "Scores rank extracted CV evidence under the selected common rubric; they are not hiring recommendations.",
    };
    latestBatch = mergedPayload;
    renderBatch(mergedPayload);
    loadPipeline();
    const skippedSuffix = mergedSkipped.length ? `, ${mergedSkipped.length} skipped` : "";
    const dupSuffix = mergedPayload.duplicate_count ? `, ${mergedPayload.duplicate_count} duplicate(s)` : "";
    setStatusState(status, `Batch complete: ${mergedPayload.successful} successful, ${mergedPayload.failed} failed${skippedSuffix}${dupSuffix}.`, "success");
  } catch (err) {
    setStatusState(status, `Batch evaluation failed: ${err.message}`, "error");
  } finally {
    button.disabled = false;
    button.classList.remove("is-loading");
    button.textContent = "Evaluate all CVs";
  }
});
function renderJsonTree(value) {
  if (value === null || typeof value !== "object") {
    const span = document.createElement("span");
    span.className = "json-value";
    span.textContent = value === null ? "Not available" : String(value);
    return span;
  }
  const list = document.createElement("ul");
  list.className = "json-tree";
  const entries = Array.isArray(value) ? value.map((v, i) => [String(i + 1), v]) : Object.entries(value);
  if (!entries.length) { const li = document.createElement("li"); li.textContent = "No items"; list.append(li); return list; }
  entries.forEach(([key, child]) => {
    const li = document.createElement("li");
    const label = document.createElement("strong");
    label.className = "json-key";
    label.textContent = Array.isArray(value) ? `Item ${key}` : humanizeKey(key);
    li.append(label);
    if (child && typeof child === "object") li.append(renderJsonTree(child));
    else { const val = document.createElement("span"); val.className = "json-value"; val.textContent = child === null ? "Not available" : String(child); li.append(val); }
    list.append(li);
  });
  return list;
}

function computeWeightedScore(scores, weights) {
  let numerator = 0;
  let denominator = 0;
  for (let i = 0; i < scores.length; i++) {
    const s = scores[i];
    const w = Number(weights[i] || 0);
    if (s === null || s === undefined || !Number.isFinite(w) || w <= 0) continue;
    numerator += w * (Number(s) / 5);
    denominator += w;
  }
  if (denominator <= 0) return null;
  return Math.round((100 * numerator / denominator) * 100) / 100;
}

function updateReviewerScoreBanner() {
  if (!latestEvaluation) return;
  const orig = latestEvaluation.scores || [];
  const modified = adjustedScores.some((val, idx) => val !== orig[idx]);
  const box = document.getElementById("reviewer-score-box");
  const controls = document.getElementById("reviewer-controls");
  const out = document.getElementById("reviewer-overall");
  if (!modified) {
    box.classList.add("hidden");
    controls.classList.add("hidden");
    return;
  }
  const recalculated = computeWeightedScore(adjustedScores, latestEvaluation.weights || []);
  out.textContent = recalculated === null ? "N/A" : recalculated.toFixed(2);
  box.classList.remove("hidden");
  controls.classList.remove("hidden");
}

function renderParameterResults(payload) {
  const container = document.getElementById("parameter-results");
  container.replaceChildren();
  payload.parameter_details.forEach((item, i) => {
    const weight = Number(payload.weights_percent[i] || 0);
    const heuristicScore = Number(item.score_1_to_5);
    const div = document.createElement("div");
    div.className = "parameter stagger-in";
    div.style.setProperty("--stagger-idx", String(i));
    const top = document.createElement("div");
    top.className = "parameter-top";
    const name = document.createElement("strong");
    name.textContent = item.parameter || parameterNames[i] || `Parameter ${i + 1}`;
    const value = document.createElement("span");
    const updateLabel = (scoreVal) => {
      const display = scoreVal === null ? "N/A" : `${scoreVal}/5`;
      const suffix = scoreVal !== heuristicScore ? ` (heuristic ${heuristicScore}/5)` : "";
      value.textContent = `${display}${suffix} · AHP ${weight.toFixed(1)}%`;
    };
    updateLabel(adjustedScores[i]);
    top.append(name, value);

    const bar = document.createElement("div");
    bar.className = "bar";
    const fill = document.createElement("span");
    fill.style.width = "0%";
    const updateBar = (scoreVal) => {
      fill.style.width = scoreVal === null ? "0%" : `${Math.max(0, Math.min(100, Number(scoreVal) * 20))}%`;
      fill.classList.remove("tier-high", "tier-mid", "tier-low");
      if (scoreVal !== null) {
        const n = Number(scoreVal);
        fill.classList.add(n >= 4 ? "tier-high" : n === 3 ? "tier-mid" : "tier-low");
      }
    };
    requestAnimationFrame(() => updateBar(adjustedScores[i]));
    bar.append(fill);

    const adjustDetails = document.createElement("details");
    adjustDetails.className = "options-drawer param-drawer";
    const adjustSummary = document.createElement("summary");
    const excerptCount = Array.isArray(item.evidence_excerpts) ? item.evidence_excerpts.length : 0;
    adjustSummary.textContent = excerptCount
      ? `Adjust rating & inspect ${excerptCount} excerpt(s)`
      : "Adjust rating & review notes";
    const adjustBody = document.createElement("div");
    adjustBody.className = "options-drawer-body";

    const explanation = document.createElement("p");
    explanation.className = "muted";
    explanation.textContent = item.rule_description || "Heuristic evidence score; review manually.";

    const adjustRow = document.createElement("div");
    adjustRow.className = "reviewer-adjust-row";
    const adjLabel = document.createElement("label");
    adjLabel.setAttribute("for", `reviewer-rating-${i}`);
    adjLabel.textContent = "Override rating";
    const adjSelect = document.createElement("select");
    adjSelect.id = `reviewer-rating-${i}`;
    [
      [String(heuristicScore), `Heuristic (${heuristicScore}/5)`],
      ["1", "1 — Very weak evidence"],
      ["2", "2 — Limited evidence"],
      ["3", "3 — Satisfactory evidence"],
      ["4", "4 — Strong evidence"],
      ["5", "5 — Excellent evidence"],
      ["na", "N/A (exclude & renormalize)"]
    ].forEach(([val, text]) => {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = text;
      adjSelect.append(opt);
    });
    adjSelect.value = adjustedScores[i] === null ? "na" : String(adjustedScores[i]);
    adjSelect.addEventListener("change", () => {
      adjustedScores[i] = adjSelect.value === "na" ? null : Number(adjSelect.value);
      updateLabel(adjustedScores[i]);
      updateBar(adjustedScores[i]);
      updateReviewerScoreBanner();
    });
    adjustRow.append(adjLabel, adjSelect);

    adjustBody.append(explanation, adjustRow);
    if (excerptCount) {
      const list = document.createElement("ul"); list.className = "evidence-list";
      item.evidence_excerpts.forEach(excerpt => { const li = document.createElement("li"); li.textContent = excerpt; list.append(li); });
      adjustBody.append(list);
    } else {
      const absent = document.createElement("p"); absent.className = "muted";
      absent.textContent = "No matching excerpt detected after text extraction; this is not proof that the capability is absent.";
      adjustBody.append(absent);
    }
    const uncertainty = document.createElement("p"); uncertainty.className = "muted helper-note";
    uncertainty.textContent = `Confidence: ${item.confidence || "low"}. ${item.uncertainty || "Heuristic extraction is uncertain."}`;
    adjustBody.append(uncertainty);
    adjustDetails.append(adjustSummary, adjustBody);

    div.append(top, bar, adjustDetails);
    container.append(div);
  });
  updateReviewerScoreBanner();
}

document.getElementById("reset-reviewer-ratings")?.addEventListener("click", () => {
  if (!latestEvaluation) return;
  adjustedScores = (latestEvaluation.scores || []).slice();
  renderParameterResults(latestEvaluation);
});

function populateJdOverlapCard(overlap, container, requiredCheck = null) {
  container.replaceChildren();
  if (requiredCheck) {
    const reqHead = document.createElement("p");
    const reqStrong = document.createElement("strong");
    reqStrong.textContent = requiredCheck.all_required_matched
      ? `Must-have criteria: all ${requiredCheck.required_count} matched`
      : `Must-have criteria: ${requiredCheck.matched_required.length} of ${requiredCheck.required_count} matched`;
    reqHead.append(reqStrong);
    container.append(reqHead);
    const pillsWrap = document.createElement("div");
    (requiredCheck.matched_required || []).forEach(term => {
      const s = document.createElement("span");
      s.className = "status-badge is-detected";
      s.style.margin = "3px";
      s.textContent = `✓ ${term}`;
      pillsWrap.append(s);
    });
    (requiredCheck.missing_required || []).forEach(term => {
      const s = document.createElement("span");
      s.className = "status-badge not-detected";
      s.style.margin = "3px";
      s.textContent = `✕ ${term}`;
      pillsWrap.append(s);
    });
    (requiredCheck.taxonomy_related_matches || []).forEach(rel => {
      const s = document.createElement("span");
      s.className = "signal-pill";
      s.textContent = `≈ ${rel.term} (${rel.via})`;
      pillsWrap.append(s);
    });
    container.append(pillsWrap);
  }
  if (overlap) {
    const headline = document.createElement("p");
    const strong = document.createElement("strong");
    strong.textContent = `${Number(overlap.overlap_percent).toFixed(1)}% token overlap`;
    headline.append(strong, ` (${overlap.matched_count} of ${overlap.jd_unique_term_count} unique JD terms matched)`);
    container.append(headline);
    if (Array.isArray(overlap.matched_terms) && overlap.matched_terms.length) {
      const matchedWrap = document.createElement("div");
      overlap.matched_terms.forEach(term => {
        const pill = document.createElement("span");
        pill.className = "signal-pill";
        pill.textContent = term;
        matchedWrap.append(pill);
      });
      container.append(matchedWrap);
    }
    if (Array.isArray(overlap.taxonomy_related_matches) && overlap.taxonomy_related_matches.length) {
      const taxP = document.createElement("p");
      taxP.className = "muted helper-note";
      taxP.textContent = `Taxonomy-related capabilities: ${overlap.taxonomy_related_matches.join(" · ")}`;
      container.append(taxP);
    }
    const note = document.createElement("p");
    note.className = "muted";
    note.textContent = overlap.note || "Reported separately from the general AHP score.";
    container.append(note);
  }
}

function renderSingleJdOverlap(overlap, requiredCheck = null) {
  const section = document.getElementById("jd-overlap-section");
  const container = document.getElementById("jd-overlap-result");
  if (!overlap && !requiredCheck) {
    section.classList.add("hidden");
    container.replaceChildren();
    return;
  }
  populateJdOverlapCard(overlap, container, requiredCheck);
  section.classList.remove("hidden");
}

function createEvidenceLedgerTable(rows) {
  const table = document.createElement("table");
  table.className = "comparison-table";
  const head = document.createElement("tr");
  ["Claim ID", "Source section (heuristic)", "Parameter mapping", "Overlap", "Evidence excerpt"].forEach(x => {
    const th = document.createElement("th");
    th.textContent = x;
    head.append(th);
  });
  const thead = document.createElement("thead");
  thead.append(head);
  table.append(thead);
  const body = document.createElement("tbody");
  rows.forEach(row => {
    const tr = document.createElement("tr");
    [row.claim_id, row.source_section, (row.parameter_ids || []).join(", "), row.overlap_warning ? "Review overlap" : "No overlap flagged", row.text].forEach(v => {
      const td = document.createElement("td");
      td.textContent = String(v ?? "");
      tr.append(td);
    });
    body.append(tr);
  });
  table.append(body);
  return table;
}

function renderCandidateMeta(meta) {
  const root = document.getElementById("candidate-meta");
  if (!root) return;
  root.replaceChildren();
  if (!meta || (!meta.name && !meta.email && !meta.phone && !(meta.links || []).length)) {
    root.classList.add("hidden");
    return;
  }
  const heading = document.createElement("h4");
  heading.textContent = "Extracted candidate contact header (for HR identification only)";
  root.append(heading);
  const parts = [];
  if (meta.name) parts.push(`Name: ${meta.name}`);
  if (meta.email) parts.push(`Email: ${meta.email}`);
  if (meta.phone) parts.push(`Phone: ${meta.phone}`);
  if (parts.length) {
    const p = document.createElement("p");
    p.textContent = parts.join(" · ");
    root.append(p);
  }
  if (Array.isArray(meta.links) && meta.links.length) {
    const lp = document.createElement("p");
    lp.className = "muted";
    lp.textContent = `Links: ${meta.links.join(" · ")}`;
    root.append(lp);
  }
  root.classList.remove("hidden");
}

function renderBatch(payload) {
  document.getElementById("batch-results").classList.remove("hidden");
  const skippedCount = Number(payload.skipped_count || (payload.skipped_files || []).length || 0);
  const skippedSummary = skippedCount ? ` · ${skippedCount} non-CV skipped` : "";
  const dupCount = Number(payload.duplicate_count || 0);
  const dupSummary = dupCount ? ` · ${dupCount} duplicate(s) flagged` : "";
  document.getElementById("batch-summary").textContent = `${payload.count} CV(s) processed · ${payload.successful} evaluated · ${payload.failed} failed${skippedSummary}${dupSummary}. ${payload.note}`;

  const skippedBox = document.getElementById("batch-skipped");
  if (skippedBox) {
    skippedBox.replaceChildren();
    const skippedList = payload.skipped_files || [];
    if (skippedList.length) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = `Skipped non-CV files (${skippedList.length})`;
      const ul = document.createElement("ul");
      skippedList.slice(0, 50).forEach(entry => {
        const li = document.createElement("li");
        li.textContent = `${entry.filename}: ${entry.reason || "Skipped"}`;
        ul.append(li);
      });
      details.append(summary, ul);
      skippedBox.append(details);
      skippedBox.classList.remove("hidden");
    } else {
      skippedBox.classList.add("hidden");
    }
  }

  const rankMap = new Map((payload.ranking || []).map(r => [r.filename, r.rank]));
  const orderedResults = payload.results.slice().sort((a, b) => {
    const ra = rankMap.has(a.filename) ? rankMap.get(a.filename) : Infinity;
    const rb = rankMap.has(b.filename) ? rankMap.get(b.filename) : Infinity;
    return ra !== rb ? ra - rb : (b.score ?? -1) - (a.score ?? -1);
  });
  const table = document.createElement("table"); table.className = "comparison-table";
  const thead = document.createElement("thead"), hr = document.createElement("tr");
  ["Rank", "Candidate", "CV filename", "AHP / 100", "TOPSIS", "Gates", "P1", "P2", "P3", "P4", "P5", "P6", "Status"].forEach(t=>{const th=document.createElement("th");th.textContent=t;hr.append(th);}); thead.append(hr); table.append(thead);
  const tbody=document.createElement("tbody");
  orderedResults.forEach(item => {
    const tr=document.createElement("tr");
    const rankLabel = item.status === "success" ? (rankMap.get(item.filename) ?? "—") : "—";
    const candLabel = item.candidate_name || "—";
    const topsisLabel = item.status === "success" && item.topsis_score !== undefined ? Number(item.topsis_score).toFixed(1) : "—";
    const gateLabel = item.status === "success" ? (item.hurdle_passed === false ? "Review Gaps" : "Pass") : "—";
    const statusText = item.status === "success"
      ? (item.duplicate_warning ? `Duplicate of ${item.duplicate_of}` : "Evaluated")
      : (item.error || "Failed");
    const vals=[rankLabel,candLabel,item.filename,item.status==="success"?Number(item.score).toFixed(2):"—",topsisLabel,gateLabel,...(item.ratings||["—","—","—","—","—","—"]),statusText];
    vals.forEach(v=>{const td=document.createElement("td");td.textContent=String(v);tr.append(td);});
    tbody.append(tr);
  });
  table.append(tbody); const ranking=document.getElementById("batch-ranking");ranking.replaceChildren(table);
  const cards=document.getElementById("batch-details");cards.replaceChildren();
  orderedResults.forEach((item, cardIdx)=>{
    const card=document.createElement("article");card.className="batch-candidate-card stagger-in";card.style.setProperty("--stagger-idx", String(Math.min(cardIdx, 10)));
    const head=document.createElement("div");head.className="batch-candidate-head";
    const titleWrap=document.createElement("div");
    const h=document.createElement("h3");h.textContent=item.candidate_name ? `${item.candidate_name} (${item.filename})` : item.filename;titleWrap.append(h);
    const contactParts = [item.candidate_email, item.candidate_phone].filter(Boolean);
    if (contactParts.length) {
      const cp = document.createElement("p");
      cp.className = "muted";
      cp.textContent = contactParts.join(" · ");
      titleWrap.append(cp);
    }
    head.append(titleWrap);
    const badge=document.createElement("span");badge.className=`status-badge ${item.status==="success"?"is-detected":"not-detected"}`;badge.textContent=item.status==="success"?(item.duplicate_warning?"Duplicate CV":"Evaluated"):"Failed";head.append(badge);card.append(head);
    if(item.status!=="success") {const err=document.createElement("p");err.textContent=item.error||"Evaluation failed.";card.append(err);cards.append(card);return;}
    if(item.duplicate_warning){const dw=document.createElement("p");dw.className="muted";dw.textContent=`Duplicate warning: identical text content to ${item.duplicate_of}.`;card.append(dw);}
    const summary=document.createElement("div");summary.className="batch-score-summary";
    const score=document.createElement("div");score.className="batch-score-number";score.textContent=`${Number(item.score).toFixed(1)}`;const scoreLabel=document.createElement("span");scoreLabel.textContent=" / 100 AHP evidence score";score.append(scoreLabel);summary.append(score);
    const group=document.createElement("p");group.className="muted";group.textContent=`Candidate group: ${payload.group||"selected group"} · Scores describe CV evidence, not hiring probability.`;summary.append(group);card.append(summary);
    const result=item.result||{}; const params=Array.isArray(result.parameter_details)?result.parameter_details:[]; const weightsPct=Array.isArray(result.weights_percent)?result.weights_percent:[];
    if(params.length){const title=document.createElement("h4");title.textContent="Six parameter ratings";card.append(title);const grid=document.createElement("div");grid.className="batch-parameter-grid";
      params.forEach((param,i)=>{const pc=document.createElement("section");pc.className="batch-parameter-card";const ph=document.createElement("div");ph.className="batch-parameter-title";const name=document.createElement("strong");name.textContent=param.parameter||`P${i+1}`;const rating=document.createElement("span");rating.className="rating-pill";const wSuffix=weightsPct[i]!==undefined?` · ${Number(weightsPct[i]).toFixed(1)}%`:"";rating.textContent=`${param.score_1_to_5??item.ratings?.[i]??"—"}/5${wSuffix}`;ph.append(name,rating);pc.append(ph);
        const desc=document.createElement("p");desc.className="muted";desc.textContent=param.rule_description||"Rule-based evidence rating; manual review recommended.";pc.append(desc);
        const ev=Array.isArray(param.evidence_excerpts)?param.evidence_excerpts:[];if(ev.length){const ul=document.createElement("ul");ev.slice(0,3).forEach(t=>{const li=document.createElement("li");li.textContent=t;ul.append(li)});pc.append(ul)}else{const no=document.createElement("p");no.className="muted";no.textContent="No supporting excerpt surfaced by the current rules.";pc.append(no)}
        const missing=Array.isArray(param.missing_information)?param.missing_information:[];if(missing.length){const d=document.createElement("details");const sm=document.createElement("summary");sm.textContent="Review gaps and rubric";const ul=document.createElement("ul");missing.forEach(t=>{const li=document.createElement("li");li.textContent=t;ul.append(li)});d.append(sm,ul);pc.append(d)}grid.append(pc)});card.append(grid)}
    const evidence=result.evidence||{};const signals=evidence.project_quality_signals;
    if(signals&&typeof signals==="object"){const title=document.createElement("h4");title.textContent="Project quality signals";card.append(title);const ul=document.createElement("ul");ul.className="batch-signal-list";const labels={project_section_or_applied_work:"Project or applied-work evidence",multiple_project_mentions:"Multiple project mentions",technical_or_method_detail:"Technical or method detail",implementation_detail:"Implementation detail",outcome_or_metric_evidence:"Outcome or metric evidence"};Object.entries(signals).forEach(([k,v])=>{const li=document.createElement("li");const label=document.createElement("span");label.textContent=labels[k]||humanizeKey(k);const state=document.createElement("span");state.className=`status-badge ${v?"is-detected":"not-detected"}`;state.textContent=v?"Found":"Not found";li.append(label,state);ul.append(li)});card.append(ul)}
    const edu=result.education_taxonomy||{};
    const eduLine=document.createElement("p");eduLine.textContent=`Education context: ${(edu.degree_family||"unknown").replace(/_/g," ")} (${edu.institution_taxonomy_status||"unclassified"})`;card.append(eduLine);
    if(result.job_description_overlap || result.required_criteria_check){const jdTitle=document.createElement("h4");jdTitle.textContent="Job-description & must-have fit";card.append(jdTitle);const jdBox=document.createElement("div");jdBox.className="evidence-card";populateJdOverlapCard(result.job_description_overlap,jdBox,result.required_criteria_check);card.append(jdBox);}
    const persona=(result.department_persona||{}).suggestions||item.persona||[];const personaLine=document.createElement("p");personaLine.textContent="Suggested career families: "+(persona.map(x=>x.department||x.name||String(x)).join(", ")||"No suggestions");card.append(personaLine);
    const ledgerRows=Array.isArray(evidence.evidence_ledger)?evidence.evidence_ledger:[];
    if(ledgerRows.length){const ld=document.createElement("details");ld.className="batch-raw-details";const lsum=document.createElement("summary");lsum.textContent=`Evidence ledger (${ledgerRows.length} claims surfaced)`;const wrap=document.createElement("div");wrap.className="table-wrap";wrap.append(createEvidenceLedgerTable(ledgerRows));ld.append(lsum,wrap);card.append(ld);}
    const warnRows=Array.isArray(result.warnings)?result.warnings:[];
    if(warnRows.length){const wd=document.createElement("details");wd.className="batch-raw-details";const wsum=document.createElement("summary");wsum.textContent=`Warnings (${warnRows.length})`;const wul=document.createElement("ul");warnRows.forEach(w=>{const li=document.createElement("li");li.textContent=w;wul.append(li)});wd.append(wsum,wul);card.append(wd);}
    const full=document.createElement("details");full.className="batch-raw-details";const sum=document.createElement("summary");sum.textContent="View detailed evaluation data";full.append(sum);full.append(renderJsonTree(result));card.append(full);cards.append(card);
  });
}
function downloadText(filename,text,type){const blob=new Blob([text],{type});const url=URL.createObjectURL(blob);const a=document.createElement("a");a.href=url;a.download=filename;a.click();URL.revokeObjectURL(url);}
document.getElementById("download-batch-json").addEventListener("click",()=>{if(latestBatch)downloadText("cv_batch_evaluation.json",JSON.stringify(latestBatch,null,2),"application/json");});
document.getElementById("download-batch-csv").addEventListener("click",()=>{if(!latestBatch)return;const rows=[["Rank","Candidate Name","Email","Phone","Filename","Score","P1","P2","P3","P4","P5","P6","Status","Error"],...latestBatch.results.slice().sort((a,b)=>(b.score??-1)-(a.score??-1)).map((x,i)=>[x.status==="success"?i+1:"",x.candidate_name||"",x.candidate_email||"",x.candidate_phone||"",x.filename,x.score??"",...(x.ratings||["","","","","",""]),x.status,x.error||""])];const csv=rows.map(row=>row.map(v=>'"'+String(v).replace(/"/g,'""')+'"').join(",")).join("\r\n");downloadText("cv_batch_comparison.csv",csv,"text/csv;charset=utf-8");});


function renderEvidenceLedger(rows){
  let root=document.getElementById("evidence-ledger");
  const warningsEl = document.getElementById("warnings");
  if(!root && warningsEl && warningsEl.parentElement){
    root=document.createElement("section");
    root.id="evidence-ledger";
    root.className="evidence-card";
    warningsEl.parentElement.insertBefore(root, warningsEl);
  }
  if(!root) return;
  root.replaceChildren();const h=document.createElement("h3");h.textContent=`Evidence ledger (${rows.length} claims surfaced)`;root.append(h);
  const note=document.createElement("p");note.className="muted";note.textContent="Claim mappings are heuristic. Claims mapped to multiple parameters are flagged for reviewer attention; this does not automatically mean the claim is invalid.";root.append(note);
  if(!rows.length){const p=document.createElement("p");p.textContent="No claims surfaced by the current evidence rules.";root.append(p);return;}
  root.append(createEvidenceLedgerTable(rows));
}

function updateScoreRing(score) {
  const ring = document.getElementById("score-ring-circle");
  if (!ring) return;
  const radius = 50;
  const circumference = 2 * Math.PI * radius;
  const clamped = Math.max(0, Math.min(100, Number(score) || 0));
  ring.style.strokeDasharray = `${circumference}`;
  ring.style.strokeDashoffset = `${circumference * (1 - clamped / 100)}`;
  ring.style.stroke = clamped >= 75 ? "#10b981" : clamped >= 50 ? "#38bdf8" : "#f59e0b";
}

function setActiveTab(tabName) {
  document.querySelectorAll(".nav-tab").forEach(btn => {
    btn.classList.toggle("is-active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll("[data-tab-group]").forEach(section => {
    if (tabName === "all") {
      section.classList.remove("tab-hidden");
      return;
    }
    const groups = (section.dataset.tabGroup || "").split(/\s+/);
    section.classList.toggle("tab-hidden", !groups.includes(tabName));
  });
}

document.querySelectorAll(".nav-tab").forEach(btn => {
  btn.addEventListener("click", () => setActiveTab(btn.dataset.tab || "single"));
});

document.querySelectorAll(".dropzone").forEach(zone => {
  zone.addEventListener("dragenter", () => zone.classList.add("is-dragover"));
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("is-dragover"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("is-dragover"));
  zone.addEventListener("drop", () => zone.classList.remove("is-dragover"));
});

setActiveTab("single");

function renderProjectVerification(verification) {
  const section = document.getElementById("verification-section");
  const root = document.getElementById("verification-result");
  const verifyBtn = document.getElementById("verify-links-btn");
  if (!section || !root) return;
  root.replaceChildren();
  if (!verification) {
    section.classList.add("hidden");
    if (verifyBtn) verifyBtn.classList.remove("hidden");
    return;
  }
  section.classList.remove("hidden");
  if (verification.links_found_count === 0) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = verification.note || "No GitHub or project URLs were detected in this CV.";
    root.append(p);
    return;
  }

  const head = document.createElement("p");
  const strong = document.createElement("strong");
  strong.textContent = `Verification indicator: ${verification.verification_score ?? 0}/100`;
  head.append(
    strong,
    ` · ${verification.verified_repo_count || 0} repo(s) verified (${verification.original_repo_count || 0} original) · ${verification.reachable_live_count || 0} live link(s) reachable`
  );
  root.append(head);

  if ((verification.corroborated_skills || []).length || (verification.uncorroborated_claimed_skills || []).length) {
    const pills = document.createElement("div");
    (verification.corroborated_skills || []).forEach(sk => {
      const b = document.createElement("span");
      b.className = "status-badge is-detected";
      b.style.margin = "3px";
      b.textContent = `✓ ${sk} (repo verified)`;
      pills.append(b);
    });
    (verification.uncorroborated_claimed_skills || []).slice(0, 8).forEach(sk => {
      const b = document.createElement("span");
      b.className = "signal-pill";
      b.textContent = `${sk} (not in public repo)`;
      pills.append(b);
    });
    root.append(pills);
  }

  (verification.github_repos || []).forEach(repo => {
    const card = document.createElement("div");
    card.className = "repo-card";
    const row = document.createElement("div");
    row.className = "repo-card-head";
    const title = document.createElement("strong");
    title.textContent = repo.full_name || repo.url;
    const badge = document.createElement("span");
    badge.className = `status-badge ${repo.verified ? "is-detected" : "not-detected"}`;
    badge.textContent = repo.verified ? (repo.is_fork ? "Verified (Fork)" : "Verified (Original)") : (repo.status || "Unverified");
    row.append(title, badge);
    card.append(row);
    if (repo.verified) {
      const sig = repo.signals || {};
      const flags = [
        repo.languages?.length ? `Languages: ${repo.languages.slice(0, 4).join(", ")}` : null,
        `★ ${repo.stars ?? 0}`,
        sig.has_readme ? "README ✓" : null,
        sig.has_tests ? "Tests ✓" : null,
        sig.has_ci ? "CI ✓" : null,
        repo.recent_commits_sampled ? `${repo.recent_commits_sampled}+ commits` : null,
        repo.author_match_hint === "matched_name_or_handle" ? "Author matched" : null,
      ].filter(Boolean);
      const metaP = document.createElement("p");
      metaP.className = "muted";
      metaP.textContent = flags.join(" · ");
      card.append(metaP);
    } else if (repo.error) {
      const errP = document.createElement("p");
      errP.className = "muted";
      errP.textContent = repo.error;
      card.append(errP);
    }
    root.append(card);
  });

  (verification.live_urls || []).forEach(u => {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = `Live link ${u.url}: ${u.reachable ? `Reachable (HTTP ${u.http_status})` : (u.reason || u.status)}`;
    root.append(p);
  });

  const note = document.createElement("p");
  note.className = "muted helper-note";
  note.textContent = verification.note || "";
  root.append(note);
}

function renderSemanticAnalysis(semantic) {
  const card = document.getElementById("semantic-score-card");
  const scoreEl = document.getElementById("semantic-overall");
  const section = document.getElementById("semantic-section");
  const root = document.getElementById("semantic-result");
  if (!section || !root) return;
  root.replaceChildren();
  if (!semantic) {
    card?.classList.add("hidden");
    section.classList.add("hidden");
    return;
  }
  if (card && scoreEl && semantic.advisory_semantic_score !== null && semantic.advisory_semantic_score !== undefined) {
    scoreEl.textContent = Number(semantic.advisory_semantic_score).toFixed(1);
    card.classList.remove("hidden");
  }
  section.classList.remove("hidden");

  const topLine = document.createElement("p");
  const jdPart = semantic.jd_semantic_match
    ? ` · Semantic JD similarity: ${Number(semantic.jd_semantic_match.semantic_similarity_percent).toFixed(1)}%`
    : "";
  topLine.innerHTML = "";
  const strong = document.createElement("strong");
  strong.textContent = `Advisory neural alignment: ${Number(semantic.advisory_semantic_score ?? 0).toFixed(1)}/100`;
  topLine.append(strong, `${jdPart} (${semantic.engine || "subword-neural"})`);
  root.append(topLine);

  (semantic.criterion_alignment || []).forEach(item => {
    const row = document.createElement("div");
    row.className = "semantic-row";
    const left = document.createElement("span");
    left.textContent = `${item.parameter}. ${item.name}`;
    const right = document.createElement("span");
    right.className = "rating-pill";
    right.textContent = `${Number(item.alignment_percent).toFixed(0)}% match`;
    row.append(left, right);
    root.append(row);
  });

  const note = document.createElement("p");
  note.className = "muted helper-note";
  note.textContent = semantic.note || "";
  root.append(note);
}

function renderStructuredInsights(evidence) {
  const section = document.getElementById("insights-section");
  const root = document.getElementById("insights-result");
  if (!section || !root) return;
  root.replaceChildren();
  const car = evidence?.car_bullet_quality;
  const tl = evidence?.timeline_summary;
  const stax = evidence?.skill_taxonomy;
  if (!car && !tl && !stax) {
    section.classList.add("hidden");
    return;
  }
  section.classList.remove("hidden");

  if (car) {
    const card = document.createElement("section");
    card.className = "evidence-card";
    const h = document.createElement("h4");
    h.textContent = "CAR / STAR Bullet Quality";
    const p = document.createElement("p");
    p.textContent = `${car.full_car_count} Full CAR · ${car.action_result_count} Action+Result · ${car.duty_only_count} Duty-only (${Math.round((car.car_quality_ratio || 0) * 100)}% impact-oriented)`;
    card.append(h, p);
    if ((car.strong_examples || []).length) {
      const ul = document.createElement("ul");
      ul.className = "evidence-list";
      car.strong_examples.slice(0, 2).forEach(ex => {
        const li = document.createElement("li");
        li.textContent = ex;
        ul.append(li);
      });
      card.append(ul);
    }
    root.append(card);
  }

  if (tl) {
    const card = document.createElement("section");
    card.className = "evidence-card";
    const h = document.createElement("h4");
    h.textContent = "Timeline & Skill Recency";
    const p = document.createElement("p");
    p.textContent = tl.dated_blocks_count
      ? `${tl.dated_blocks_count} dated block(s) · ${tl.net_dated_years} net yrs (${tl.net_dated_months} mos merged) · Most recent: ${tl.most_recent_year || "—"}`
      : "No dated experience blocks detected.";
    card.append(h, p);
    const pills = document.createElement("div");
    (tl.recent_skills || []).slice(0, 8).forEach(sk => {
      const s = document.createElement("span");
      s.className = "status-badge is-detected";
      s.style.margin = "3px";
      s.textContent = `${sk} (recent)`;
      pills.append(s);
    });
    (tl.older_skills || []).slice(0, 5).forEach(sk => {
      const s = document.createElement("span");
      s.className = "signal-pill";
      s.textContent = `${sk} (>5y)`;
      pills.append(s);
    });
    card.append(pills);
    root.append(card);
  }

  if (stax && (stax.parent_categories || []).length) {
    const card = document.createElement("section");
    card.className = "evidence-card";
    const h = document.createElement("h4");
    h.textContent = "Inferred Capability Hierarchy";
    card.append(h);
    const ul = document.createElement("ul");
    ul.className = "evidence-list";
    stax.parent_categories.slice(0, 6).forEach(node => {
      const li = document.createElement("li");
      li.textContent = `${node.capability}: ${node.provenance}`;
      ul.append(li);
    });
    card.append(ul);
    root.append(card);
  }
}

function renderHurdleStatus(hurdleCheck) {
  const card = document.getElementById("hurdle-status-card");
  const out = document.getElementById("hurdle-overall");
  const alertBox = document.getElementById("hurdle-alert-box");
  if (!card || !out || !alertBox) return;
  alertBox.replaceChildren();
  if (!hurdleCheck) {
    card.classList.add("hidden");
    alertBox.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  out.textContent = hurdleCheck.passed ? "Pass" : `${(hurdleCheck.failed_gates || []).length} Gap(s)`;
  if (hurdleCheck.passed) {
    alertBox.classList.add("hidden");
    return;
  }
  const h = document.createElement("h4");
  h.textContent = "Minimum Hurdle Gates Flagged for Review";
  const ul = document.createElement("ul");
  ul.className = "evidence-list";
  (hurdleCheck.failed_gates || []).forEach(g => {
    const li = document.createElement("li");
    li.textContent = g.type === "criterion_minimum"
      ? `${g.parameter}: scored ${g.actual ?? "N/A"}/5 (minimum ${g.minimum}/5)`
      : `Missing required keywords: ${(g.missing_terms || []).join(", ")}`;
    ul.append(li);
  });
  alertBox.append(h, ul);
  alertBox.classList.remove("hidden");
}

function renderSingleEvaluation(payload, group, savedMeta = null) {
  latestEvaluation = payload;
  const savedAdjusted = savedMeta && Array.isArray(savedMeta.adjusted_scores) ? savedMeta.adjusted_scores : null;
  adjustedScores = (savedAdjusted || payload.scores || []).slice();
  const isBlind = Boolean((savedMeta && savedMeta.blind_mode) || isBlindMode());
  document.getElementById("blind-mode-banner")?.classList.toggle("hidden", !isBlind);
  animateScoreNumber(document.getElementById("overall"), payload.overall_ahp_score);
  updateScoreRing(0);
  requestAnimationFrame(() => updateScoreRing(payload.overall_ahp_score));
  document.getElementById("result-group").textContent = group === "fresher" ? "Fresher" : "Experienced";

  const topsisCard = document.getElementById("topsis-score-card");
  const topsisOut = document.getElementById("topsis-overall");
  if (topsisCard && topsisOut) {
    if (payload.topsis_score !== undefined && payload.topsis_score !== null) {
      topsisOut.textContent = Number(payload.topsis_score).toFixed(1);
      topsisCard.classList.remove("hidden");
    } else {
      topsisCard.classList.add("hidden");
    }
  }
  renderHurdleStatus(payload.hurdle_check);

  renderCandidateMeta(payload.candidate_metadata);
  renderParameterResults(payload);
  renderStructuredInsights(payload.evidence);
  renderProjectVerification(payload.project_verification);
  renderSemanticAnalysis(payload.semantic_analysis);
  renderSingleJdOverlap(payload.job_description_overlap, payload.required_criteria_check);
  renderEvidence(payload.evidence || {}, group);
  renderEvidenceLedger(payload.evidence?.evidence_ledger || []);
  renderEducation(payload.education_taxonomy || (payload.evidence || {}).education_taxonomy || {});
  renderPersona(payload.department_persona || {});

  const verifyBtn = document.getElementById("verify-links-btn");
  if (verifyBtn) {
    const linksObj = payload.project_links_detected || {};
    const hasAnyLink = Boolean(
      (linksObj.github_repos || []).length ||
      (linksObj.github_profiles || []).length ||
      (linksObj.live_urls || []).length ||
      ((payload.candidate_metadata || {}).links || []).length
    );
    verifyBtn.classList.toggle("hidden", isBlind || !payload.review_id || !hasAnyLink);
  }

  const warnings = document.getElementById("warnings");
  warnings.replaceChildren();
  (payload.warnings || []).forEach(w => { const li = document.createElement("li"); li.textContent = w; warnings.append(li); });

  const saveBox = document.getElementById("reviewer-save-box");
  if (saveBox && payload.review_id) {
    document.getElementById("reviewer-pipeline-status").value = (savedMeta && savedMeta.pipeline_status) || payload.pipeline_status || "new";
    document.getElementById("reviewer-notes").value = (savedMeta && savedMeta.reviewer_notes) || "";
    setStatusState(document.getElementById("review-save-status"), "", "");
    saveBox.classList.remove("hidden");
    loadCalibration(payload.review_id);
    loadAuditTrail(payload.review_id);
  }

  let printButton = document.getElementById("print-report");
  if (!printButton) {
    printButton = document.createElement("button");
    printButton.id = "print-report";
    printButton.type = "button";
    printButton.textContent = "Print / Save report as PDF";
    printButton.className = "secondary";
    printButton.addEventListener("click", () => window.print());
    results.append(printButton);
  }
  results.classList.remove("hidden");
}

async function loadRoles() {
  const select = document.getElementById("saved-role-select");
  const filterSelect = document.getElementById("pipeline-role-filter");
  if (!select || !filterSelect) return;
  try {
    const res = await fetch("/api/roles");
    if (!res.ok) return;
    const data = await res.json();
    savedRoles = data.roles || [];
    const currentVal = select.value;
    const filterVal = filterSelect.value;
    select.replaceChildren();
    const blank = document.createElement("option");
    blank.value = "";
    blank.textContent = "— None (ad-hoc evaluation) —";
    select.append(blank);

    filterSelect.replaceChildren();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "All roles";
    filterSelect.append(allOpt);

    savedRoles.forEach(role => {
      const opt = document.createElement("option");
      opt.value = role.id;
      opt.textContent = `${role.title} (${role.group})`;
      select.append(opt);

      const fopt = document.createElement("option");
      fopt.value = role.id;
      fopt.textContent = role.title;
      filterSelect.append(fopt);
    });
    if (savedRoles.some(r => r.id === currentVal)) select.value = currentVal;
    if (savedRoles.some(r => r.id === filterVal)) filterSelect.value = filterVal;
  } catch (_) {}
}

document.getElementById("saved-role-select")?.addEventListener("change", (e) => {
  activeRoleId = e.target.value || "";
  const roleStatus = document.getElementById("role-status");
  if (!activeRoleId) {
    setStatusState(roleStatus, "Ad-hoc evaluation mode (no role preset active).", "");
    updateHeaderModePill();
    return;
  }
  const role = savedRoles.find(r => r.id === activeRoleId);
  if (!role) return;
  document.getElementById("group").value = role.group;
  document.getElementById("domain-select").value = role.domain || "general";
  document.getElementById("job-description").value = role.job_description || "";
  document.getElementById("required-terms").value = role.required_terms || "";
  applyMinScoresToForm(role.min_scores);
  if (role.custom_matrix) {
    customMatrix = role.custom_matrix;
    setStatusState(pairwiseStatus, `Loaded custom AHP weights from role "${role.title}".`, "success");
  } else {
    customMatrix = null;
    setStatusState(pairwiseStatus, "Using provisional AHP matrix.", "");
  }
  setStatusState(roleStatus, `Loaded role preset "${role.title}".`, "success");
  updateHeaderModePill();
});

document.getElementById("save-role-btn")?.addEventListener("click", async () => {
  const titleEl = document.getElementById("new-role-title");
  const roleStatus = document.getElementById("role-status");
  const title = (titleEl.value || "").trim();
  if (!title) {
    setStatusState(roleStatus, "Enter a role title before saving.", "error");
    titleEl.focus();
    return;
  }
  const payload = {
    title,
    group: document.getElementById("group").value,
    domain: document.getElementById("domain-select").value,
    job_description: document.getElementById("job-description").value || "",
    required_terms: document.getElementById("required-terms").value || "",
    custom_matrix: customMatrix,
    min_scores: readMinScoresFromForm(),
  };
  try {
    const res = await fetch("/api/roles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await parseApiResponse(res);
    titleEl.value = "";
    activeRoleId = data.id;
    await loadRoles();
    document.getElementById("saved-role-select").value = data.id;
    setStatusState(roleStatus, `Saved role preset "${data.title}".`, "success");
    updateHeaderModePill();
  } catch (err) {
    setStatusState(roleStatus, `Save failed: ${err.message}`, "error");
  }
});

document.getElementById("delete-role-btn")?.addEventListener("click", async () => {
  const roleStatus = document.getElementById("role-status");
  if (!activeRoleId) {
    setStatusState(roleStatus, "Select a saved role to delete.", "error");
    return;
  }
  if (!window.confirm("Delete the selected job role preset? Existing candidate evaluations will be kept.")) return;
  try {
    const res = await fetch(`/api/roles/${activeRoleId}`, { method: "DELETE" });
    await parseApiResponse(res);
    activeRoleId = "";
    await loadRoles();
    document.getElementById("saved-role-select").value = "";
    setStatusState(roleStatus, "Role preset deleted.", "success");
    updateHeaderModePill();
  } catch (err) {
    setStatusState(roleStatus, `Delete failed: ${err.message}`, "error");
  }
});

document.getElementById("save-review-btn")?.addEventListener("click", async () => {
  if (!latestEvaluation || !latestEvaluation.review_id) return;
  const statusOut = document.getElementById("review-save-status");
  const orig = latestEvaluation.scores || [];
  const modified = adjustedScores.some((v, idx) => v !== orig[idx]);
  const body = {
    pipeline_status: document.getElementById("reviewer-pipeline-status").value,
    reviewer_notes: document.getElementById("reviewer-notes").value || "",
  };
  if (modified) body.adjusted_scores = adjustedScores;
  else body.clear_adjusted_scores = true;
  try {
    const res = await fetch(`/api/evaluations/${latestEvaluation.review_id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await parseApiResponse(res);
    setStatusState(statusOut, `Saved (${data.pipeline_status}, effective score ${Number(data.effective_overall).toFixed(2)}/100).`, "success");
    loadPipeline();
    loadAuditTrail(latestEvaluation.review_id);
  } catch (err) {
    setStatusState(statusOut, `Save failed: ${err.message}`, "error");
  }
});

async function loadCalibration(reviewId) {
  const root = document.getElementById("calibration-summary");
  if (!root || !reviewId) return;
  try {
    const res = await fetch(`/api/evaluations/${reviewId}/reviews`);
    if (!res.ok) { root.replaceChildren(); return; }
    const data = await res.json();
    root.replaceChildren();
    if (!data.review_count) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "No calibration reviews submitted yet.";
      root.append(p);
      return;
    }
    const summary = document.createElement("p");
    summary.textContent = `${data.review_count} reviewer(s) · Mean ${Number(data.overall_mean).toFixed(2)}/100 · Spread ${Number(data.overall_spread).toFixed(2)} (${Number(data.overall_min).toFixed(2)}–${Number(data.overall_max).toFixed(2)})`;
    root.append(summary);
    const flagged = (data.parameter_spread || []).filter(p => p.high_disagreement).map(p => `P${p.parameter_index} (spread ${p.spread})`);
    if (flagged.length) {
      const warn = document.createElement("p");
      warn.className = "muted";
      warn.textContent = `High disagreement (>=2 pts): ${flagged.join(", ")}`;
      root.append(warn);
    }
    const ul = document.createElement("ul");
    ul.className = "evidence-list";
    data.reviews.forEach(rev => {
      const li = document.createElement("li");
      li.textContent = `${rev.reviewer_name}: ${Number(rev.overall_score).toFixed(2)}/100 [${rev.adjusted_scores.map(s => s ?? "N/A").join(", ")}]${rev.notes ? ` — ${rev.notes}` : ""}`;
      ul.append(li);
    });
    root.append(ul);
  } catch (_) {}
}

async function loadAuditTrail(reviewId) {
  const body = document.getElementById("audit-trail-body");
  if (!body || !reviewId) return;
  try {
    const blindQuery = isBlindMode() ? "?blind=true" : "";
    const res = await fetch(`/api/evaluations/${reviewId}/audit${blindQuery}`);
    if (!res.ok) return;
    const data = await res.json();
    const logs = data.logs || [];
    body.replaceChildren();
    if (!logs.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "No audit events recorded.";
      body.append(p);
      return;
    }
    const table = document.createElement("table");
    table.className = "comparison-table";
    const thead = document.createElement("thead");
    const hr = document.createElement("tr");
    ["Time (UTC)", "Actor", "Action", "Details"].forEach(t => {
      const th = document.createElement("th");
      th.textContent = t;
      hr.append(th);
    });
    thead.append(hr);
    table.append(thead);
    const tbody = document.createElement("tbody");
    logs.forEach(log => {
      const tr = document.createElement("tr");
      [log.created_at, log.actor, log.action, log.details ? JSON.stringify(log.details) : "—"].forEach(v => {
        const td = document.createElement("td");
        td.textContent = String(v);
        tr.append(td);
      });
      tbody.append(tr);
    });
    table.append(tbody);
    body.append(table);
  } catch (_) {}
}

document.getElementById("submit-calibration-btn")?.addEventListener("click", async () => {
  if (!latestEvaluation || !latestEvaluation.review_id) return;
  const nameEl = document.getElementById("calibration-reviewer-name");
  const statusOut = document.getElementById("review-save-status");
  const reviewerName = (nameEl.value || "").trim();
  if (!reviewerName) {
    setStatusState(statusOut, "Enter your reviewer name before submitting calibration.", "error");
    nameEl.focus();
    return;
  }
  try {
    const res = await fetch(`/api/evaluations/${latestEvaluation.review_id}/reviews`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        reviewer_name: reviewerName,
        adjusted_scores: adjustedScores,
        notes: document.getElementById("reviewer-notes").value || "",
      }),
    });
    await parseApiResponse(res);
    setStatusState(statusOut, `Calibration review recorded for ${reviewerName}.`, "success");
    loadCalibration(latestEvaluation.review_id);
    loadAuditTrail(latestEvaluation.review_id);
  } catch (err) {
    setStatusState(statusOut, `Calibration failed: ${err.message}`, "error");
  }
});

function isBlindMode() {
  return Boolean(document.getElementById("blind-review-toggle")?.checked);
}

async function loadPipeline() {
  const wrap = document.getElementById("pipeline-table-wrap");
  const pStatus = document.getElementById("pipeline-status");
  if (!wrap) return;
  const params = new URLSearchParams();
  const roleId = document.getElementById("pipeline-role-filter")?.value || "";
  const status = document.getElementById("pipeline-status-filter")?.value || "";
  const q = (document.getElementById("pipeline-search")?.value || "").trim();
  if (roleId) params.set("role_id", roleId);
  if (status) params.set("status", status);
  if (q) params.set("q", q);
  if (isBlindMode()) params.set("blind", "true");
  try {
    const res = await fetch(`/api/evaluations?${params.toString()}`);
    if (!res.ok) return;
    const data = await res.json();
    pipelineItems = data.evaluations || [];
    pStatus.textContent = `${pipelineItems.length} saved evaluation(s) shown.`;
    const navCount = document.getElementById("nav-pipeline-count");
    if (navCount) navCount.textContent = String(pipelineItems.length);
    const hdrPill = document.getElementById("header-pipeline-pill");
    if (hdrPill) hdrPill.textContent = `${pipelineItems.length} Saved Review${pipelineItems.length === 1 ? "" : "s"}`;
    renderPipelineTable(pipelineItems, wrap);
  } catch (_) {}
}

function renderPipelineTable(items, wrap) {
  wrap.replaceChildren();
  if (!items.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No saved evaluations match the current filter.";
    wrap.append(p);
    return;
  }
  const table = document.createElement("table");
  table.className = "comparison-table";
  const thead = document.createElement("thead");
  const hr = document.createElement("tr");
  ["Candidate", "File", "Role", "Score", "Status", "Notes", "Actions"].forEach(h => {
    const th = document.createElement("th");
    th.textContent = h;
    hr.append(th);
  });
  thead.append(hr);
  table.append(thead);

  const tbody = document.createElement("tbody");
  items.forEach(item => {
    const tr = document.createElement("tr");
    const candTd = document.createElement("td");
    candTd.textContent = item.candidate_name ? `${item.candidate_name}${item.candidate_email ? ` (${item.candidate_email})` : ""}` : "—";

    const fileTd = document.createElement("td");
    fileTd.textContent = item.filename;

    const roleTd = document.createElement("td");
    roleTd.textContent = item.role_title || item.group;

    const scoreTd = document.createElement("td");
    const eff = Number(item.effective_overall).toFixed(2);
    const heur = Number(item.heuristic_overall).toFixed(2);
    scoreTd.textContent = item.adjusted_scores ? `${eff} (heur ${heur})` : eff;

    const statusTd = document.createElement("td");
    const statusWrap = document.createElement("div");
    statusWrap.className = "pipeline-status-wrap";
    const statusDot = document.createElement("span");
    const currentStatus = item.pipeline_status || "new";
    statusDot.className = `pipeline-dot st-${currentStatus}`;
    statusDot.setAttribute("aria-hidden", "true");
    const sel = document.createElement("select");
    sel.className = "inline-status-select";
    sel.setAttribute("aria-label", `Pipeline status for ${item.filename}`);
    [
      ["new", "New"],
      ["shortlisted", "Shortlisted"],
      ["interview", "Interview"],
      ["hold", "On Hold"],
      ["rejected", "Rejected"],
    ].forEach(([st, label]) => {
      const opt = document.createElement("option");
      opt.value = st;
      opt.textContent = label;
      sel.append(opt);
    });
    sel.value = currentStatus;
    sel.addEventListener("change", async () => {
      const pStatus = document.getElementById("pipeline-status");
      try {
        const r = await fetch(`/api/evaluations/${item.review_id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pipeline_status: sel.value }),
        });
        await parseApiResponse(r);
        setStatusState(pStatus, `Updated status for ${item.filename}.`, "success");
        loadPipeline();
      } catch (err) {
        setStatusState(pStatus, `Status update failed: ${err.message}`, "error");
        sel.value = currentStatus;
      }
    });
    statusWrap.append(statusDot, sel);
    statusTd.append(statusWrap);

    const notesTd = document.createElement("td");
    notesTd.textContent = (item.reviewer_notes || "").slice(0, 80) || "—";

    const actTd = document.createElement("td");
    const actWrap = document.createElement("div");
    actWrap.className = "inline-actions";
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "secondary";
    openBtn.textContent = "Open";
    openBtn.addEventListener("click", async () => {
      const pStatus = document.getElementById("pipeline-status");
      try {
        const blindQuery = isBlindMode() ? "?blind=true" : "";
        const r = await fetch(`/api/evaluations/${item.review_id}${blindQuery}`);
        const full = await parseApiResponse(r);
        if (full && full.result) {
          setActiveTab("single");
          renderSingleEvaluation(full.result, full.group, full);
          results.scrollIntoView({ behavior: "smooth" });
        }
      } catch (err) {
        setStatusState(pStatus, `Could not open record: ${err.message}`, "error");
      }
    });
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "secondary";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", async () => {
      const pStatus = document.getElementById("pipeline-status");
      if (!window.confirm(`Delete saved evaluation for ${item.filename}?`)) return;
      try {
        const r = await fetch(`/api/evaluations/${item.review_id}`, { method: "DELETE" });
        await parseApiResponse(r);
        setStatusState(pStatus, `Deleted evaluation for ${item.filename}.`, "success");
        loadPipeline();
      } catch (err) {
        setStatusState(pStatus, `Delete failed: ${err.message}`, "error");
      }
    });
    actWrap.append(openBtn, delBtn);
    actTd.append(actWrap);

    tr.append(candTd, fileTd, roleTd, scoreTd, statusTd, notesTd, actTd);
    tbody.append(tr);
  });
  table.append(tbody);
  wrap.append(table);
}

document.getElementById("refresh-pipeline-btn")?.addEventListener("click", loadPipeline);
document.getElementById("pipeline-role-filter")?.addEventListener("change", loadPipeline);
document.getElementById("pipeline-status-filter")?.addEventListener("change", loadPipeline);
document.getElementById("pipeline-search")?.addEventListener("input", loadPipeline);
document.getElementById("blind-review-toggle")?.addEventListener("change", () => {
  updateHeaderModePill();
  loadPipeline();
});
document.getElementById("export-pipeline-csv")?.addEventListener("click", () => {
  if (!pipelineItems.length) return;
  const rows = [
    ["Review ID", "Candidate Name", "Email", "Phone", "Filename", "Role", "Group", "Effective Score", "Heuristic Score", "Status", "Notes"],
    ...pipelineItems.map(x => [
      x.review_id, x.candidate_name || "", x.candidate_email || "", x.candidate_phone || "",
      x.filename, x.role_title || "", x.group, x.effective_overall, x.heuristic_overall,
      x.pipeline_status, x.reviewer_notes || "",
    ]),
  ];
  const csv = rows.map(r => r.map(v => '"' + String(v).replace(/"/g, '""') + '"').join(",")).join("\r\n");
  downloadText("cv_pipeline_export.csv", csv, "text/csv;charset=utf-8");
});

document.getElementById("redact-pii-btn")?.addEventListener("click", async () => {
  if (!latestEvaluation || !latestEvaluation.review_id) return;
  if (!window.confirm("Permanently redact stored candidate PII (name, email, phone, links, filename) from this record? This cannot be undone.")) return;
  const statusOut = document.getElementById("review-save-status");
  try {
    const res = await fetch(`/api/evaluations/${latestEvaluation.review_id}/redact-pii`, { method: "POST" });
    const data = await parseApiResponse(res);
    renderSingleEvaluation(data.result, data.group, data);
    setStatusState(statusOut, "Stored PII redacted permanently.", "success");
    loadPipeline();
  } catch (err) {
    setStatusState(statusOut, `Redaction failed: ${err.message}`, "error");
  }
});

document.getElementById("purge-retention-btn")?.addEventListener("click", async () => {
  const pStatus = document.getElementById("pipeline-status");
  if (!window.confirm("Purge all saved evaluation records older than 90 days? This cannot be undone.")) return;
  try {
    const res = await fetch("/api/admin/purge?older_than_days=90", { method: "POST" });
    const data = await parseApiResponse(res);
    setStatusState(pStatus, `Purged ${data.deleted_count} record(s) older than 90 days.`, "success");
    loadPipeline();
  } catch (err) {
    setStatusState(pStatus, `Retention purge failed: ${err.message}`, "error");
  }
});

let authMode = "login";
async function initAuthPanel() {
  const panel = document.getElementById("auth-panel");
  if (!panel) return;
  try {
    const res = await fetch("/api/auth/status");
    if (!res.ok) return;
    const data = await res.json();
    if (!data.auth_enabled) {
      panel.classList.add("hidden");
      loadRoles();
      loadPipeline();
      return;
    }
    panel.classList.remove("hidden");
    const formEl = document.getElementById("auth-form");
    const signedBox = document.getElementById("auth-signed-in");
    const heading = document.getElementById("auth-heading");
    const submitBtn = document.getElementById("auth-submit-btn");
    if (data.user) {
      formEl.classList.add("hidden");
      signedBox.classList.remove("hidden");
      document.getElementById("auth-user-badge").textContent = `Signed in as ${data.user.username} (${data.user.role})`;
      loadRoles();
      loadPipeline();
    } else {
      signedBox.classList.add("hidden");
      formEl.classList.remove("hidden");
      authMode = data.has_users ? "login" : "bootstrap";
      heading.textContent = authMode === "bootstrap" ? "Create Initial HR Admin Account" : "HR Workspace Sign In";
      submitBtn.textContent = authMode === "bootstrap" ? "Create admin & sign in" : "Sign in";
    }
  } catch (_) {}
}

document.getElementById("auth-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const statusElAuth = document.getElementById("auth-status");
  const endpoint = authMode === "bootstrap" ? "/api/auth/bootstrap" : "/api/auth/login";
  try {
    const res = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: document.getElementById("auth-username").value,
        password: document.getElementById("auth-password").value,
      }),
    });
    await parseApiResponse(res);
    setStatusState(statusElAuth, "", "");
    initAuthPanel();
  } catch (err) {
    setStatusState(statusElAuth, err.message || "Authentication failed", "error");
  }
});

document.getElementById("auth-logout-btn")?.addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST" });
  initAuthPanel();
});

document.getElementById("verify-links-btn")?.addEventListener("click", async () => {
  if (!latestEvaluation || !latestEvaluation.review_id) return;
  const btn = document.getElementById("verify-links-btn");
  const statusOut = document.getElementById("review-save-status");
  btn.disabled = true;
  btn.classList.add("is-loading");
  btn.textContent = "Verifying links…";
  try {
    const blindQuery = isBlindMode() ? "?blind=true" : "";
    const res = await fetch(`/api/evaluations/${latestEvaluation.review_id}/verify-links${blindQuery}`, { method: "POST" });
    const updated = await parseApiResponse(res);
    if (updated && updated.result) {
      latestEvaluation = updated.result;
      renderProjectVerification(updated.result.project_verification);
      loadAuditTrail(latestEvaluation.review_id);
      setStatusState(statusOut, "Project link verification complete.", "success");
    }
  } catch (err) {
    setStatusState(statusOut, `Link verification failed: ${err.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.classList.remove("is-loading");
    btn.textContent = "Verify Project Links";
  }
});

updateHeaderModePill();
initAuthPanel();


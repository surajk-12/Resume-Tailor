const form = document.getElementById("tailor-form");
const companyInput = document.getElementById("company-name");
const jdUrlInput = document.getElementById("jd-url");
const jdTextInput = document.getElementById("jd-text");
const clearJdBtn = document.getElementById("clear-jd-btn");
const submitBtn = document.getElementById("submit-btn");
const btnLabel = submitBtn.querySelector(".btn-label");
const btnSpinner = submitBtn.querySelector(".btn-spinner");
const loadingStatus = document.getElementById("loading-status");
const loadingStepText = document.getElementById("loading-step-text");

const emptyState = document.getElementById("empty-state");
const resultsView = document.getElementById("results-view");
const scoreRing = document.getElementById("score-ring");
const scoreValue = document.getElementById("score-value");
const resultMeta = document.getElementById("result-meta");
const savedPathPill = document.getElementById("saved-path-pill");
const openPdfBtn = document.getElementById("open-pdf-btn");
const downloadPdfBtn = document.getElementById("download-pdf-btn");
const historyStackSection = document.getElementById("history-stack-section");
const historyCountBadge = document.getElementById("history-count-badge");
const historyStackList = document.getElementById("history-stack-list");
const matchedKeywordsEl = document.getElementById("matched-keywords");
const missingKeywordsEl = document.getElementById("missing-keywords");
const tailoringNotesEl = document.getElementById("tailoring-notes");
const resumePreviewEl = document.getElementById("resume-preview");

const viewMasterBtn = document.getElementById("view-master-btn");
const masterModal = document.getElementById("master-modal");
const closeModalBtn = document.getElementById("close-modal-btn");
const masterJsonPre = document.getElementById("master-json-pre");
const modalTitleEl = masterModal.querySelector(".modal-header h3");
const toastContainer = document.getElementById("toast-container");

const activeSourcePill = document.getElementById("active-source-pill");
const activeSourceLabel = document.getElementById("active-source-label");
const resumeUploadInput = document.getElementById("resume-upload-input");
const uploadResumeBtn = document.getElementById("upload-resume-btn");
const resetSourceBtn = document.getElementById("reset-source-btn");
const sourceResumeNameEl = document.getElementById("source-resume-name");
const sourceResumeSubEl = document.getElementById("source-resume-sub");

const UPLOADED_STORAGE_KEY = "rt_active_uploaded_resume";
let activeUploadedResume = null;
let historyStack = [];
let activePdfFilename = null;

function setUploadedResumeState(info) {
  activeUploadedResume = info;
  if (info && info.resume_id) {
    localStorage.setItem(UPLOADED_STORAGE_KEY, JSON.stringify(info));
    activeSourcePill.classList.add("uploaded");
    activeSourceLabel.textContent = `${info.filename} (Uploaded)`;
    sourceResumeNameEl.textContent = `Uploaded: ${info.filename}`;
    sourceResumeSubEl.textContent = info.candidate_name
      ? `Candidate: ${info.candidate_name}`
      : "Ready to tailor against JD";
    resetSourceBtn.hidden = false;
  } else {
    localStorage.removeItem(UPLOADED_STORAGE_KEY);
    activeSourcePill.classList.remove("uploaded");
    activeSourceLabel.textContent = "data/master_resume.json";
    sourceResumeNameEl.textContent = "Default: data/master_resume.json";
    sourceResumeSubEl.textContent = "Or upload any resume to tailor it directly";
    resetSourceBtn.hidden = true;
  }
}

function restoreUploadedResumeState() {
  try {
    const raw = localStorage.getItem(UPLOADED_STORAGE_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (parsed && parsed.resume_id && parsed.filename) {
      setUploadedResumeState(parsed);
    }
  } catch {
    localStorage.removeItem(UPLOADED_STORAGE_KEY);
  }
}

function showToast(title, message, variant = "error", durationMs = 6500) {
  const toast = document.createElement("div");
  toast.className = `toast toast-${variant}`;

  const body = document.createElement("div");
  const titleEl = document.createElement("div");
  titleEl.className = "toast-title";
  titleEl.textContent = title;

  const msgEl = document.createElement("div");
  msgEl.className = "toast-msg";
  msgEl.textContent = message;

  body.appendChild(titleEl);
  body.appendChild(msgEl);

  const closeBtn = document.createElement("button");
  closeBtn.className = "toast-close";
  closeBtn.type = "button";
  closeBtn.textContent = "×";
  closeBtn.addEventListener("click", () => toast.remove());

  toast.appendChild(body);
  toast.appendChild(closeBtn);
  toastContainer.appendChild(toast);

  if (durationMs > 0) {
    setTimeout(() => toast.remove(), durationMs);
  }
}

function setLoading(isLoading, stepMessage = "") {
  submitBtn.disabled = isLoading;
  btnSpinner.hidden = !isLoading;
  btnLabel.textContent = isLoading ? "Tailoring Resume..." : "Tailor & Generate PDF";
  loadingStatus.hidden = !isLoading;
  if (stepMessage) {
    loadingStepText.textContent = stepMessage;
  }
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function renderChips(container, items, chipClass, emptyText) {
  container.innerHTML = "";
  if (!items || items.length === 0) {
    const empty = document.createElement("span");
    empty.className = "chip-empty";
    empty.textContent = emptyText;
    container.appendChild(empty);
    return;
  }
  items.forEach((kw) => {
    const chip = document.createElement("span");
    chip.className = `chip ${chipClass}`;
    chip.textContent = kw;
    container.appendChild(chip);
  });
}

function renderResumePreview(resume) {
  const basics = resume.basics || {};
  const links = basics.links || {};
  const contactParts = [
    basics.location,
    basics.phone,
    basics.email,
    links.linkedin ? links.linkedin.replace(/^https?:\/\//, "") : "",
    links.github ? links.github.replace(/^https?:\/\//, "") : "",
    links.portfolio ? links.portfolio.replace(/^https?:\/\//, "") : "",
  ].filter(Boolean);

  const skillsHtml = (resume.skill_groups || [])
    .map(
      (g) =>
        `<div><strong>${escapeHtml(g.category)}:</strong> ${escapeHtml((g.skills || []).join(", "))}</div>`
    )
    .join("");

  const expHtml = (resume.experiences || [])
    .map((exp) => {
      const dateStr = exp.duration || [exp.start_date, exp.end_date].filter(Boolean).join(" – ");
      const directBullets = (exp.bullets || []).length
        ? `<ul class="pv-bullets">${exp.bullets.map((b) => `<li>${escapeHtml(b)}</li>`).join("")}</ul>`
        : "";
      const workProjects = (exp.projects || [])
        .map(
          (wp) => `
          <div class="pv-entry" style="margin-top:6px;">
            <div class="pv-entry-top">
              <span>${escapeHtml(wp.name)}${wp.role ? ` (${escapeHtml(wp.role)})` : ""}</span>
              <span class="pv-meta">${escapeHtml((wp.tech_stack || []).join(", "))}</span>
            </div>
            <ul class="pv-bullets">
              ${(wp.bullets || []).map((b) => `<li>${escapeHtml(b)}</li>`).join("")}
            </ul>
          </div>`
        )
        .join("");

      return `
      <div class="pv-entry">
        <div class="pv-entry-top">
          <span>${escapeHtml(exp.role)} — ${escapeHtml(exp.company)}</span>
          <span class="pv-meta">${escapeHtml(exp.location ? `${exp.location} · ` : "")}${escapeHtml(dateStr)}</span>
        </div>
        ${directBullets}
        ${workProjects}
      </div>`;
    })
    .join("");

  const projSectionHtml = (resume.projects || []).length
    ? `<div class="pv-section">
        <h5>Projects</h5>
        ${resume.projects
          .map(
            (proj) => `
            <div class="pv-entry">
              <div class="pv-entry-top">
                <span>${escapeHtml(proj.name)} <span class="pv-meta">(${escapeHtml((proj.tech_stack || []).join(", "))})</span></span>
                <span class="pv-meta">${escapeHtml(proj.date || "")}</span>
              </div>
              <ul class="pv-bullets">
                ${(proj.bullets || []).map((b) => `<li>${escapeHtml(b)}</li>`).join("")}
              </ul>
            </div>`
          )
          .join("")}
      </div>`
    : "";

  const achievementsSectionHtml = (resume.achievements || []).length
    ? `<div class="pv-section">
        <h5>Key Achievements</h5>
        <ul class="pv-bullets">
          ${resume.achievements.map((a) => `<li>${escapeHtml(a)}</li>`).join("")}
        </ul>
      </div>`
    : "";

  const eduHtml = (resume.education || [])
    .map((edu) => {
      const dateStr = edu.duration || edu.graduation_date || "";
      return `
      <div class="pv-entry">
        <div class="pv-entry-top">
          <span>${escapeHtml(edu.degree)} — ${escapeHtml(edu.institution)}${edu.score ? ` <span class="pv-meta">(${escapeHtml(edu.score)})</span>` : ""}</span>
          <span class="pv-meta">${escapeHtml(edu.location ? `${edu.location} · ` : "")}${escapeHtml(dateStr)}</span>
        </div>
      </div>`;
    })
    .join("");

  resumePreviewEl.innerHTML = `
    <div class="pv-header">
      <div class="pv-name">${escapeHtml(basics.name)}</div>
      ${basics.title ? `<div class="pv-title">${escapeHtml(basics.title)}</div>` : ""}
      <div class="pv-contact">${escapeHtml(contactParts.join(" | "))}</div>
    </div>
    <div class="pv-section">
      <h5>Summary</h5>
      <p>${escapeHtml(resume.summary)}</p>
    </div>
    <div class="pv-section">
      <h5>Technical Skills</h5>
      ${skillsHtml}
    </div>
    <div class="pv-section">
      <h5>Experience</h5>
      ${expHtml}
    </div>
    ${projSectionHtml}
    ${achievementsSectionHtml}
    <div class="pv-section">
      <h5>Education</h5>
      ${eduHtml}
    </div>
  `;
}

function formatTimestamp(isoString) {
  if (!isoString) return "";
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return "";
  return dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function renderHistoryStack() {
  if (!historyStack.length) {
    historyStackSection.hidden = true;
    historyStackList.innerHTML = "";
    return;
  }

  historyStackSection.hidden = false;
  historyCountBadge.textContent = `${historyStack.length} saved`;
  historyStackList.innerHTML = "";

  historyStack.forEach((item) => {
    const card = document.createElement("div");
    card.className = "stack-card" + (item.pdf_filename === activePdfFilename ? " active" : "");

    const main = document.createElement("div");
    main.className = "stack-card-main";

    const titleRow = document.createElement("div");
    titleRow.className = "stack-card-title";

    const labelSpan = document.createElement("span");
    labelSpan.textContent = item.company_name || "General";

    const scoreSpan = document.createElement("span");
    if (item.has_preview && item.match_score !== null && item.match_score !== undefined) {
      scoreSpan.className = "stack-score-pill";
      scoreSpan.textContent = `${item.match_score}%`;
    } else {
      scoreSpan.className = "stack-score-pill pdf-only";
      scoreSpan.textContent = "PDF";
    }

    titleRow.appendChild(labelSpan);
    titleRow.appendChild(scoreSpan);

    const metaRow = document.createElement("div");
    metaRow.className = "stack-card-meta";
    const timeText = formatTimestamp(item.created_at);
    metaRow.textContent = [item.pdf_filename, item.resume_source, timeText]
      .filter(Boolean)
      .join(" · ");

    main.appendChild(titleRow);
    main.appendChild(metaRow);

    const actions = document.createElement("div");
    actions.className = "stack-card-actions";

    const viewLink = document.createElement("a");
    viewLink.className = "stack-action-link";
    viewLink.href = item.view_url || `${item.download_url}?inline=true`;
    viewLink.target = "_blank";
    viewLink.rel = "noopener";
    viewLink.textContent = "Open PDF";
    viewLink.addEventListener("click", (e) => e.stopPropagation());

    const dlLink = document.createElement("a");
    dlLink.className = "stack-action-link";
    dlLink.href = item.download_url;
    dlLink.setAttribute("download", item.pdf_filename);
    dlLink.textContent = "Download";
    dlLink.addEventListener("click", (e) => e.stopPropagation());

    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "stack-delete-btn";
    deleteBtn.textContent = "Delete";
    deleteBtn.title = `Delete ${item.pdf_filename}`;
    deleteBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      await deleteHistoryItem(item.pdf_filename, deleteBtn);
    });

    actions.appendChild(viewLink);
    actions.appendChild(dlLink);
    actions.appendChild(deleteBtn);

    card.appendChild(main);
    card.appendChild(actions);

    card.addEventListener("click", () => {
      if (item.has_preview && item.tailored_resume) {
        renderResults(item);
      } else {
        window.open(viewLink.href, "_blank", "noopener");
      }
    });

    historyStackList.appendChild(card);
  });
}

function renderResults(data) {
  emptyState.hidden = true;
  resultsView.hidden = false;
  activePdfFilename = data.pdf_filename;

  const score = Math.max(0, Math.min(100, Number(data.match_score) || 0));
  scoreRing.style.setProperty("--score", String(score));
  scoreValue.textContent = `${score}%`;

  const sourceLabel = data.jd_source === "url" ? "Scraped from URL" : "From pasted JD";
  resultMeta.textContent = `${data.company_name || "General"} · ${sourceLabel} · ${data.jd_word_count} words · ${data.model_used}`;

  savedPathPill.textContent = data.pdf_relative_path;
  openPdfBtn.href = data.view_url || `${data.download_url}?inline=true`;
  downloadPdfBtn.href = data.download_url;
  downloadPdfBtn.setAttribute("download", data.pdf_filename);

  renderChips(
    matchedKeywordsEl,
    data.matched_keywords,
    "chip-matched",
    "No matched keywords extracted."
  );
  renderChips(
    missingKeywordsEl,
    data.missing_keywords,
    "chip-missing",
    "No major missing keywords detected."
  );

  tailoringNotesEl.innerHTML = "";
  (data.tailoring_notes || []).forEach((note) => {
    const li = document.createElement("li");
    li.textContent = note;
    tailoringNotesEl.appendChild(li);
  });

  renderResumePreview(data.tailored_resume);
  renderHistoryStack();
}

async function deleteHistoryItem(filename, buttonEl) {
  if (buttonEl) {
    buttonEl.disabled = true;
    buttonEl.textContent = "...";
  }

  try {
    const res = await fetch(`/api/history/${encodeURIComponent(filename)}`, {
      method: "DELETE",
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `Delete failed (HTTP ${res.status})`);
    }

    historyStack = Array.isArray(data.items)
      ? data.items
      : historyStack.filter((item) => item.pdf_filename !== filename);

    if (activePdfFilename === filename) {
      activePdfFilename = null;
      const nextPreview = historyStack.find((item) => item.has_preview && item.tailored_resume);
      if (nextPreview) {
        renderResults(nextPreview);
      } else {
        resultsView.hidden = true;
        emptyState.hidden = false;
        renderHistoryStack();
      }
    } else {
      renderHistoryStack();
    }

    showToast("Resume Deleted", `Removed ${filename}`, "success", 3500);
  } catch (err) {
    if (buttonEl) {
      buttonEl.disabled = false;
      buttonEl.textContent = "Delete";
    }
    showToast("Delete Failed", err.message, "error");
  }
}

async function loadHistoryStack() {
  try {
    const res = await fetch("/api/history");
    if (!res.ok) return;
    const data = await res.json();
    historyStack = Array.isArray(data.items) ? data.items : [];
    const latestPreview = historyStack.find((item) => item.has_preview && item.tailored_resume);
    if (latestPreview) {
      renderResults(latestPreview);
    } else {
      renderHistoryStack();
    }
  } catch {
    // Non-blocking on startup
  }
}

clearJdBtn.addEventListener("click", () => {
  jdTextInput.value = "";
  jdTextInput.focus();
});

uploadResumeBtn.addEventListener("click", () => {
  resumeUploadInput.click();
});

resetSourceBtn.addEventListener("click", () => {
  setUploadedResumeState(null);
  resumeUploadInput.value = "";
  showToast("Switched to Master JSON", "Now tailoring from data/master_resume.json.", "success", 3000);
});

resumeUploadInput.addEventListener("change", async () => {
  const file = resumeUploadInput.files && resumeUploadInput.files[0];
  if (!file) return;

  uploadResumeBtn.disabled = true;
  uploadResumeBtn.textContent = "Parsing...";
  submitBtn.disabled = true;

  try {
    const formData = new FormData();
    formData.append("file", file);

    const res = await fetch("/api/upload-resume", {
      method: "POST",
      body: formData,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = data.detail || `Upload failed (HTTP ${res.status})`;
      showToast(
        res.status === 429 ? "Gemini Quota Hit (429)" : "Resume Upload Failed",
        detail,
        res.status === 429 ? "warn" : "error",
        8000
      );
      return;
    }

    setUploadedResumeState({
      resume_id: data.resume_id,
      filename: data.filename,
      candidate_name: data.candidate_name,
    });
    showToast(
      "Resume Uploaded & Parsed",
      `${data.filename} (${data.candidate_name}) is active for tailoring.`,
      "success",
      4500
    );
  } catch (err) {
    showToast("Upload Error", err.message, "error");
  } finally {
    uploadResumeBtn.disabled = false;
    uploadResumeBtn.textContent = "Upload Resume";
    submitBtn.disabled = false;
    resumeUploadInput.value = "";
  }
});

viewMasterBtn.addEventListener("click", async () => {
  try {
    const query = activeUploadedResume && activeUploadedResume.resume_id
      ? `?resume_id=${encodeURIComponent(activeUploadedResume.resume_id)}`
      : "";
    const res = await fetch(`/api/master-resume${query}`);
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      if (res.status === 404 && activeUploadedResume) {
        setUploadedResumeState(null);
      }
      throw new Error(errData.detail || "Could not load active resume JSON");
    }
    const json = await res.json();
    modalTitleEl.textContent = activeUploadedResume
      ? `Uploaded Resume: ${activeUploadedResume.filename}`
      : "data/master_resume.json";
    masterJsonPre.textContent = JSON.stringify(json, null, 2);
    masterModal.showModal();
  } catch (err) {
    showToast("Failed to load Resume JSON", err.message, "error");
  }
});

closeModalBtn.addEventListener("click", () => masterModal.close());
masterModal.addEventListener("click", (e) => {
  if (e.target === masterModal) masterModal.close();
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();

  const companyName = companyInput.value.trim();
  const jdUrl = jdUrlInput.value.trim();
  const jdText = jdTextInput.value.trim();

  if (!jdUrl && !jdText) {
    showToast(
      "Job Description Required",
      "Enter a Job Description URL or paste the raw JD text.",
      "warn"
    );
    return;
  }

  const initialMsg = !jdText && jdUrl
    ? "Fetching JD URL, tailoring with Gemini, and rendering 1-page ATS PDF..."
    : "Tailoring resume with Gemini and rendering 1-page ATS PDF...";

  setLoading(true, initialMsg);

  try {
    const response = await fetch("/api/tailor", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        company_name: companyName || null,
        jd_url: jdUrl || null,
        jd_text: jdText || null,
        resume_id: activeUploadedResume ? activeUploadedResume.resume_id : null,
      }),
    });

    const payload = await response.json().catch(() => ({}));

    if (!response.ok) {
      const detail = payload.detail || `Request failed (HTTP ${response.status})`;
      if (response.status === 404 && activeUploadedResume) {
        setUploadedResumeState(null);
      }
      if (response.status === 429) {
        showToast("Gemini API Quota / Rate Limit Hit (429)", detail, "warn", 9000);
      } else if (response.status === 422) {
        showToast("URL Scraping Blocked", detail, "warn", 8500);
        jdTextInput.focus();
      } else {
        showToast("Tailoring Failed", detail, "error", 8000);
      }
      return;
    }

    historyStack = [payload, ...historyStack.filter((item) => item.pdf_filename !== payload.pdf_filename)];
    renderResults(payload);
    showToast(
      "Tailored PDF Ready",
      `Saved to ${payload.pdf_relative_path}`,
      "success",
      4500
    );
  } catch (err) {
    showToast(
      "Network Error",
      `Could not reach the local server: ${err.message}`,
      "error"
    );
  } finally {
    setLoading(false);
  }
});

restoreUploadedResumeState();
loadHistoryStack();

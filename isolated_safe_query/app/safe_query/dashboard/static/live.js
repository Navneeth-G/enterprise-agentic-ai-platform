// The dashboard follows requests live by asking the dashboard itself every few seconds.
// Text from the server is always set as text, never as HTML.
const SafeQuery = (() => {
  const get = (url) => fetch(url, { credentials: "same-origin" }).then((r) => (r.ok ? r.json() : null));

  function cell(row, text, cls) {
    const td = row.insertCell();
    td.textContent = text == null ? "" : String(text);
    if (cls) td.className = cls;
    return td;
  }

  function reloadWhileRunning() {
    const status = document.querySelector("[data-status]");
    if (status && status.dataset.status === "running") setTimeout(() => location.reload(), 3000);
  }

  function copyButtons() {
    document.querySelectorAll("[data-copy]").forEach(button => button.addEventListener("click", () => {
      navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent)
        .then(() => { button.textContent = "Copied"; }, () => { button.textContent = "Select the text and copy it"; });
    }));
  }

  function liveOverview() {
    const tick = async () => {
      const d = await get("/api/overview");
      if (!d) return;
      for (const [id, key] of [["n-answered", "answered"], ["n-refused", "refused"], ["n-failed", "failed"],
                                ["n-stopped", "stopped"], ["n-wrong", "reported_wrong"]]) {
        const el = document.getElementById(id);
        if (el) el.textContent = d.numbers[key];
      }
      const body = document.querySelector("#requests tbody");
      body.textContent = "";
      for (const r of d.requests) {
        const row = body.insertRow();
        const a = document.createElement("a");
        a.href = "/jobs/" + encodeURIComponent(r.job_id);
        a.textContent = r.job_id;
        row.insertCell().appendChild(a);
        cell(row, r.agent_name);
        cell(row, r.request);
        const st = row.insertCell();
        const badge = document.createElement("span");
        badge.className = "status s-" + r.status;
        badge.textContent = r.status_words;
        st.appendChild(badge);
        if (r.reason_words) st.append(" " + r.reason_words);
        if (r.reported) st.append(" (reported wrong)");
        cell(row, r.started_words);
        cell(row, r.finished_words);
      }
      const wasStopped = document.getElementById("stopbar").classList.contains("is-stopped");
      if (wasStopped !== Boolean(d.stopped_everything)) location.reload();
    };
    setInterval(tick, 3000);
  }

  function liveJob(jobId) {
    const tick = async () => {
      const j = await get("/api/jobs/" + encodeURIComponent(jobId));
      if (!j) return;
      for (const s of j.steps.steps) {
        const box = document.querySelector(`.step[data-step="${s.step}"]`);
        if (box) box.className = "step st-" + s.state;
      }
      const tries = document.getElementById("tries");
      tries.textContent = `Sent back to step 2: try ${j.steps.tries} of ${j.steps.max_tries}.`;
      tries.classList.toggle("hidden", !j.steps.sent_back);
      const status = document.getElementById("job-status");
      if (status.dataset.status !== j.status) {  // the raw status; the text shown is in plain words
        location.reload(); // the request moved on: show its outcome and buttons
      } else if (j.status === "running") {
        setTimeout(tick, 2000);
      }
    };
    if (document.getElementById("job-status").dataset.status === "running") setTimeout(tick, 2000);

    // The story is asked for after the page is up, so a slow AI model never holds the page back.
    if (document.getElementById("job-status").dataset.status !== "running") {
      const story = document.getElementById("story");
      get("/api/jobs/" + encodeURIComponent(jobId) + "/story").then((out) => {
        story.textContent = out && out.text ? out.text : "The story could not be written right now.";
        story.classList.remove("muted");
      });
    }

    document.querySelectorAll("button.plain").forEach((b) =>
      b.addEventListener("click", async () => {
        b.disabled = true;
        b.textContent = "…";
        const out = await get(`/api/steps/${b.dataset.event}/plain`);
        b.nextElementSibling.textContent = out ? out.text : "Could not explain right now.";
        b.remove();
      }));
  }

  return { liveOverview, liveJob, reloadWhileRunning, copyButtons };
})();

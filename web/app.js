(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const canvas = $("canvas"), ctx = canvas.getContext("2d");
  const state = {
    me: null, projectName: "demo", project: null, classes: [], images: [],
    current: null, label: null, selected: -1, filter: "all", sort: "name", settings: null,
    mode: null, drag: null, drawing: null, handle: -1, dirty: false,
  };
  const COLORS = ["#4f8cff", "#37c98b", "#f5a524", "#ff5d6c", "#a06bff", "#25c2c2", "#ff8f3f", "#e85d9e"];
  const HANDLES = 8; // 0-3 四角, 4-7 四边中点

  function api(path, opts) {
    opts = opts || {}; opts.headers = opts.headers || {};
    if (state.me && state.me.token) opts.headers["Authorization"] = "Bearer " + state.me.token;
    return fetch(path, opts).then((r) => r.json());
  }
  function post(path, data) {
    return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data || {}) });
  }
  function toast(msg) {
    const t = $("toast"); t.textContent = msg; t.classList.add("show");
    clearTimeout(t._t); t._t = setTimeout(() => t.classList.remove("show"), 2200);
  }
  function colorOf(name) {
    const i = state.classes.indexOf(name);
    return COLORS[(i < 0 ? 0 : i) % COLORS.length];
  }

  // ── 登录门禁 ─────────────────────────────────────────
  function checkLogin() {
    const token = sessionStorage.getItem("al_token");
    if (!token) { showLogin(); return; }
    api("/api/me", { headers: { Authorization: "Bearer " + token } }).then((d) => {
      if (d.ok) {
        state.me = { name: d.name, role: d.role, token: token };
        enterApp();
      } else showLogin();
    }).catch(() => showLogin());
  }
  function showLogin() {
    $("loginMask").classList.remove("hidden");
    $("userChip").innerHTML = "";
  }
  function applySettingThresholds() {
    const cfg = (state.settings && state.settings.autolabel) || {};
    if (cfg.conf !== undefined) {
      $("confRange").value = cfg.conf;
      $("confVal").textContent = (+cfg.conf).toFixed(2);
    }
    if (cfg.iou !== undefined) {
      $("iouRange").value = cfg.iou;
      $("iouVal").textContent = (+cfg.iou).toFixed(2);
    }
  }
  function enterApp() {
    $("loginMask").classList.add("hidden");
    $("userChip").innerHTML = `当前用户：<b>${state.me.name}</b>`;
    api("/api/settings").then((s) => { state.settings = s; applySettingThresholds(); }).catch(() => {});
    loadProjects().then(() => refreshAll());
  }

  // ── 项目与上传 ───────────────────────────────────────
  function loadProjects() {
    return api("/api/projects").then((d) => {
      const sel = $("projectSelect");
      sel.innerHTML = d.projects.map((p) =>
        `<option value="${p.name}" ${p.name === d.current ? "selected" : ""}>${p.name}（${p.images} 图）</option>`).join("");
      state.projectName = d.current;
      return d;
    });
  }
  function switchProject(name) {
    if (state.dirty) saveLabel(false);
    post("/api/project/switch", { name: name }).then((d) => {
      if (!d.ok) return toast(d.error || "切换失败");
      state.projectName = name; state.project = d.project;
      state.classes = d.project.classes || [];
      $("classSelect").innerHTML = state.classes.map((c) =>
        `<option value="${c}">${c} (id ${state.classes.indexOf(c)})</option>`).join("");
      state.current = null; state.selected = -1;
      refreshAll(); toast("已切换到项目：" + name);
    });
  }
  function uploadFiles(files) {
    let done = 0;
    Array.from(files).forEach((f) => {
      const reader = new FileReader();
      reader.onload = () => {
        const b64 = String(reader.result).split(",")[1] || "";
        post("/api/project/upload", { name: f.name, data: b64 }).then((d) => {
          if (d.ok) { done++; if (done === files.length) { refreshAll(); toast(`已上传 ${done} 张图片`); } }
          else toast(d.error || "上传失败");
        });
      };
      reader.readAsDataURL(f);
    });
  }

  // ── 数据加载 ─────────────────────────────────────────
  function refreshAll() {
    Promise.all([api("/api/project"), api("/api/overview"), api("/api/stats")]).then(([p, images, stats]) => {
      state.project = p; state.classes = p.classes || [];
      const sel = $("classSelect");
      sel.innerHTML = state.classes.map((c) => `<option value="${c}">${c} (id ${state.classes.indexOf(c)})</option>`).join("");
      state.images = images; renderStats(stats); renderList();
      if (!state.current && images.length) selectImage(images[0].name);
      else if (state.current) { refreshCurrentMeta(); draw(); }
    });
  }
  function renderStats(s) {
    $("stats").innerHTML =
      `图像 <b>${s.total_images}</b>` +
      `<span>已标注 <b>${s.labeled_images}</b></span>` +
      `<span>标注框 <b>${s.total_boxes}</b></span>` +
      `<span>待确认 <b style="color:#f5a524">${s.pending_boxes}</b></span>` +
      `<span>进度 <b style="color:#37c98b">${s.progress}%</b></span>`;
    $("imgCount").textContent = state.images.length;
  }
  function renderList() {
    const list = state.images.filter((r) => {
      if (state.filter === "pending") return r.pending > 0 || r.status === "empty";
      if (state.filter === "done") return r.status === "done";
      return true;
    });
    // 与桌面版一致：按置信度降序（低分排后），同分按文件名稳定排序
    list.sort((a, b) => state.sort === "confidence"
      ? ((b.score || 0) - (a.score || 0)) || a.name.localeCompare(b.name)
      : a.name.localeCompare(b.name));
    $("imageList").innerHTML = list.map((r) => {
      const label = r.status === "done" ? "已完成" : r.status === "pending" ? `待确认 ${r.pending}` : "未标注";
      const badge = r.total ? `<span class="score-badge" title="图像级置信度（未确认框的最小值）">${(r.score || 0).toFixed(2)}</span>` : "";
      return `<div class="img-item ${r.name === state.current ? "active" : ""}" data-name="${r.name}">
        <img class="img-thumb" src="/api/image/${encodeURIComponent(r.name)}">
        <div class="img-meta"><div class="img-name">${r.name}</div>
        <div class="img-status"><span class="dot ${r.status}"></span>${label} · ${r.total} 框${badge}</div></div></div>`;
    }).join("");
    document.querySelectorAll(".img-item").forEach((el) => el.onclick = () => selectImage(el.dataset.name));
  }
  function selectImage(name) {
    if (state.dirty) saveLabel(false).then(() => load(name)); else load(name);
  }
  function load(name) {
    state.current = name; state.selected = -1; state.dirty = false;
    api("/api/label?name=" + encodeURIComponent(name)).then((lab) => {
      state.label = lab; renderList(); draw(); updateSel();
    });
  }
  function refreshCurrentMeta() {
    if (!state.current) return;
    api("/api/label?name=" + encodeURIComponent(state.current)).then((lab) => { state.label = lab; draw(); });
  }
  function saveLabel(notify) {
    if (!state.current || !state.label) return Promise.resolve();
    return post("/api/label", { name: state.current, label: state.label }).then((r) => {
      state.dirty = false;
      if (notify) { toast("已保存 " + state.current); refreshAll(); }
      return r;
    });
  }

  // ── 绘制 ─────────────────────────────────────────────
  function annRect(a) {
    const [x, y, w, h] = a.bbox;
    return { x: x * canvas.width, y: y * canvas.height, w: w * canvas.width, h: h * canvas.height };
  }
  function handlePos(r, i) {
    const cx = r.x + r.w / 2, cy = r.y + r.h / 2;
    const pts = [
      [r.x, r.y], [r.x + r.w, r.y], [r.x + r.w, r.y + r.h], [r.x, r.y + r.h],
      [cx, r.y], [r.x + r.w, cy], [cx, r.y + r.h], [r.x, cy],
    ];
    return { x: pts[i][0], y: pts[i][1] };
  }
  function draw() {
    if (!state.current || !state.label) {
      canvas.style.display = "none"; $("emptyTip").style.display = "block"; return;
    }
    canvas.style.display = "block"; $("emptyTip").style.display = "none";
    const img = new Image();
    img.onload = () => {
      const maxW = $("canvasWrap").clientWidth - 40, maxH = $("canvasWrap").clientHeight - 40;
      const sc = Math.min(maxW / img.width, maxH / img.height, 1.5);
      canvas.width = Math.round(img.width * sc); canvas.height = Math.round(img.height * sc);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      (state.label.annotations || []).forEach((a, i) => {
        const r = annRect(a), col = colorOf(a.class_name);
        ctx.lineWidth = i === state.selected ? 3 : 2;
        ctx.strokeStyle = col; ctx.fillStyle = col + "22";
        if (!a.confirmed) ctx.setLineDash([7, 4]); else ctx.setLineDash([]);
        ctx.fillRect(r.x, r.y, r.w, r.h); ctx.strokeRect(r.x, r.y, r.w, r.h);
        ctx.setLineDash([]);
        const tag = `${a.class_name} ${Math.round((a.confidence || 0) * 100)}%${a.confirmed ? "" : " ?"}`;
        ctx.font = "12px Microsoft YaHei";
        const tw = ctx.measureText(tag).width;
        ctx.fillStyle = col; ctx.fillRect(r.x, Math.max(0, r.y - 18), tw + 10, 17);
        ctx.fillStyle = "#fff"; ctx.fillText(tag, r.x + 5, Math.max(12, r.y - 5));
        if (a.description) {
          ctx.fillStyle = "#111"; ctx.font = "11px Microsoft YaHei";
          ctx.fillText(a.description, r.x + 3, r.y + r.h + 14);
        }
        if (i === state.selected) {
          ctx.fillStyle = "#fff"; ctx.strokeStyle = col; ctx.lineWidth = 1.5;
          for (let k = 0; k < HANDLES; k++) {
            const p = handlePos(r, k);
            ctx.fillRect(p.x - 4, p.y - 4, 8, 8); ctx.strokeRect(p.x - 4, p.y - 4, 8, 8);
          }
        }
      });
      if (state.drawing) {
        const d = state.drawing;
        ctx.strokeStyle = "#fff"; ctx.lineWidth = 1; ctx.setLineDash([4, 3]);
        ctx.strokeRect(Math.min(d.x0, d.x1), Math.min(d.y0, d.y1), Math.abs(d.x1 - d.x0), Math.abs(d.y1 - d.y0));
        ctx.setLineDash([]);
      }
    };
    img.src = "/api/image/" + encodeURIComponent(state.current);
  }

  function hitHandle(mx, my) {
    if (state.selected < 0) return -1;
    const a = (state.label.annotations || [])[state.selected];
    if (!a) return -1;
    const r = annRect(a);
    for (let k = 0; k < HANDLES; k++) {
      const p = handlePos(r, k);
      if (Math.abs(mx - p.x) <= 6 && Math.abs(my - p.y) <= 6) return k;
    }
    return -1;
  }
  function hitTest(mx, my) {
    const anns = state.label.annotations || [];
    for (let i = anns.length - 1; i >= 0; i--) {
      const r = annRect(anns[i]);
      if (mx >= r.x && mx <= r.x + r.w && my >= r.y && my <= r.y + r.h) return i;
    }
    return -1;
  }
  function updateSel() {
    const a = (state.label && state.label.annotations || [])[state.selected];
    if (a) {
      const r = annRect(a);
      $("selInfo").textContent =
        `#${state.selected} ${a.class_name} · 置信 ${Math.round((a.confidence || 0) * 100)}% · ` +
        `${a.confirmed ? "已确认" : "待确认"} · 来源 ${a.source} · ` +
        `位置(${Math.round(r.x)},${Math.round(r.y)}) 尺寸(${Math.round(r.w)}×${Math.round(r.h)})`;
      $("classSelect").value = a.class_name;
      $("noteInput").value = a.description || "";
    } else {
      $("selInfo").textContent = "未选中标注";
      $("noteInput").value = "";
    }
  }

  // ── 鼠标交互：画框 / 移动 / 缩放 ────────────────────
  function toCanvas(e) {
    const r = canvas.getBoundingClientRect();
    return { x: (e.clientX - r.left) * canvas.width / r.width, y: (e.clientY - r.top) * canvas.height / r.height };
  }
  function bindCanvas() {
    canvas.onmousedown = (e) => {
      const m = toCanvas(e);
      const h = hitHandle(m.x, m.y);
      if (h >= 0) {
        const a = state.label.annotations[state.selected], r = annRect(a);
        state.mode = "resize"; state.handle = h;
        state.drag = { r: { x: r.x, y: r.y, w: r.w, h: r.h } };
        return;
      }
      const hit = hitTest(m.x, m.y);
      if (hit >= 0) {
        state.selected = hit; state.mode = "move";
        const r = annRect(state.label.annotations[hit]);
        state.drag = { sx: m.x, sy: m.y, x: r.x, y: r.y, w: r.w, h: r.h };
        draw(); updateSel(); return;
      }
      state.selected = -1; state.mode = "draw";
      state.drawing = { x0: m.x, y0: m.y, x1: m.x, y1: m.y };
      draw(); updateSel();
    };
    canvas.onmousemove = (e) => {
      const m = toCanvas(e);
      if (state.mode === "draw" && state.drawing) {
        state.drawing.x1 = m.x; state.drawing.y1 = m.y; draw(); return;
      }
      if (state.mode === "move" && state.drag) {
        const d = state.drag;
        d.x += m.x - d.sx; d.y += m.y - d.sy; d.sx = m.x; d.sy = m.y;
        applyRect(d.x, d.y, d.w, d.h); draw(); updateSel(); return;
      }
      if (state.mode === "resize" && state.drag) {
        const d = state.drag, r = { ...d.r };
        let x1 = r.x, y1 = r.y, x2 = r.x + r.w, y2 = r.y + r.h;
        if (state.handle === 0) { x1 = m.x; y1 = m.y; }
        if (state.handle === 1) { x2 = m.x; y1 = m.y; }
        if (state.handle === 2) { x2 = m.x; y2 = m.y; }
        if (state.handle === 3) { x1 = m.x; y2 = m.y; }
        if (state.handle === 4) { y1 = m.y; }
        if (state.handle === 5) { x2 = m.x; }
        if (state.handle === 6) { y2 = m.y; }
        if (state.handle === 7) { x1 = m.x; }
        const nx = Math.min(x1, x2), ny = Math.min(y1, y2);
        applyRect(nx, ny, Math.abs(x2 - x1), Math.abs(y2 - y1)); draw(); updateSel();
      }
    };
    canvas.onmouseup = () => {
      if (state.mode === "draw" && state.drawing) {
        const d = state.drawing; state.drawing = null; state.mode = null;
        const w = Math.abs(d.x1 - d.x0), h = Math.abs(d.y1 - d.y0);
        if (w > 8 && h > 8 && state.label) {
          const name = $("classSelect").value;
          state.label.annotations.push({
            schema_version: 1, id: "manual-" + Date.now(), class_name: name,
            class_id: state.classes.indexOf(name),
            bbox: [Math.min(d.x0, d.x1) / canvas.width, Math.min(d.y0, d.y1) / canvas.height, w / canvas.width, h / canvas.height],
            keypoints: [], polygon: null, confidence: 1.0, confirmed: true, source: "manual",
            model_scores: {}, description: "",
          });
          state.selected = state.label.annotations.length - 1; state.dirty = true;
          updateSel(); saveLabel(true);
        } else draw();
      } else if (state.mode === "move" || state.mode === "resize") {
        state.mode = null; state.drag = null; state.dirty = true; saveLabel(true);
      } else state.mode = null;
    };
  }
  function applyRect(x, y, w, h) {
    const a = state.label.annotations[state.selected];
    if (!a) return;
    w = Math.max(6, w); h = Math.max(6, h);
    a.bbox = [x / canvas.width, y / canvas.height, w / canvas.width, h / canvas.height];
    state.dirty = true;
  }

  // ── 新建项目弹窗 ─────────────────────────────────────
  function openProjectModal() {
    $("newProjectName").value = "";
    $("newProjectClasses").value = "";
    $("newProjectError").textContent = "";
    $("projectModal").classList.remove("hidden");
    $("newProjectName").focus();
  }
  function closeProjectModal() {
    $("projectModal").classList.add("hidden");
  }
  function submitNewProject() {
    const name = $("newProjectName").value.trim();
    const error = $("newProjectError");
    if (!name) { error.textContent = "请填写项目名称"; return; }
    if (name === "demo" || name.includes("/") || name.includes("\\") || name.includes("..")) {
      error.textContent = "项目名称不能为 demo，也不能包含 / 或 ..";
      return;
    }
    const classes = $("newProjectClasses").value.split(",")
      .map((x) => x.trim()).filter(Boolean);
    const payload = { name: name };
    if (classes.length) payload.classes = classes;
    post("/api/project/create", payload).then((d) => {
      if (!d.ok) { error.textContent = d.error || "创建失败"; return; }
      closeProjectModal();
      toast("已创建项目：" + name);
      loadProjects().then(() => { $("projectSelect").value = name; switchProject(name); });
    });
  }

  // ── 导入 / 导出 / 视频帧弹窗 ─────────────────────────
  function showModal(id) { $(id).classList.remove("hidden"); }
  function hideModal(id) { $(id).classList.add("hidden"); }
  function fileBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve({
        name: file.name, data: String(reader.result).split(",")[1] || "",
      });
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
  }
  function openImportModal() {
    $("importResult").textContent = "";
    showModal("importAnnModal");
  }
  function submitImport() {
    const file = $("importFile").files[0];
    const out = $("importResult");
    if (!file) { out.textContent = "请先选择文件"; return; }
    out.textContent = "正在导入…";
    fileBase64(file).then((upload) => post("/api/import/annotations", {
      format: $("importFormat").value, conflict_mode: $("importConflict").value,
      filename: upload.name, data: upload.data, token: state.me.token,
    })).then((d) => {
      if (!d.ok) { out.textContent = d.error || "导入失败"; return; }
      out.textContent = `导入 ${d.imported} 张，新增 ${d.annotations} 个标注，跳过 ${d.skipped} 张。`;
      toast("标注导入完成"); refreshAll();
    });
  }
  function openExportModal() {
    const out = $("exportResult");
    out.textContent = ""; $("exportLink").classList.add("hidden");
    api("/api/settings").then((s) => {
      const e = s.export || {};
      $("exportFormat").value = e.format || "yolo";
      $("exportDir").value = e.output_dir || "exports";
      $("exportConfirmed").checked = !!e.confirmed_only;
      $("exportApproved").checked = !!e.approved_only;
      $("exportConfidence").checked = !!e.include_confidence;
    });
    showModal("exportAnnModal");
  }
  function submitExport() {
    const out = $("exportResult");
    out.textContent = "正在导出…";
    post("/api/export/annotations", {
      format: $("exportFormat").value, output_dir: $("exportDir").value,
      confirmed_only: $("exportConfirmed").checked,
      approved_only: $("exportApproved").checked,
      include_confidence: $("exportConfidence").checked,
      token: state.me.token,
    }).then((d) => {
      if (!d.ok) { out.textContent = d.error || "导出失败"; return; }
      out.textContent = `已导出 ${d.count} 个文件。`;
      const link = $("exportLink");
      link.href = d.download + "&token=" + encodeURIComponent(state.me.token);
      link.classList.remove("hidden");
      toast("导出完成");
    });
  }
  function openVideoModal() {
    $("videoResult").textContent = "";
    showModal("videoModal");
  }
  function submitVideo() {
    const files = Array.from($("videoFiles").files);
    const out = $("videoResult");
    if (!files.length) { out.textContent = "请先选择视频"; return; }
    out.textContent = "正在抽帧…";
    Promise.all(files.map(fileBase64)).then((videos) =>
      post("/api/video/import", {
        videos: videos, mode: $("videoMode").value,
        interval: +$("videoInterval").value, target_fps: +$("videoFps").value,
        max_frames: +$("videoMax").value, token: state.me.token,
      })).then((d) => {
        if (!d.ok) { out.textContent = d.error || "抽帧失败"; return; }
        out.textContent = `已写入 ${d.written} 帧，跳过 ${d.skipped} 帧，失败 ${d.failed} 个视频。`;
        toast("视频帧导入完成"); refreshAll();
      });
  }
  function openHighConfirmModal() {
    const def = (state.settings && state.settings.high_confidence_threshold) || 0.9;
    $("highConfirmThreshold").value = String(def);
    $("highConfirmScope").value = "all";
    $("highConfirmScope").querySelector('option[value="current"]').disabled = !state.current;
    $("highConfirmResult").textContent = "";
    showModal("highConfirmModal");
  }
  function submitHighConfirm() {
    const out = $("highConfirmResult");
    const threshold = Number($("highConfirmThreshold").value);
    if (!Number.isFinite(threshold) || threshold < 0 || threshold > 1) {
      out.textContent = "阈值须为 0~1 之间的数字";
      return;
    }
    out.textContent = "正在确认…";
    const payload = { threshold: threshold };
    if ($("highConfirmScope").value === "current" && state.current) payload.name = state.current;
    post("/api/high_confirm", payload).then((r) => {
      if (r.error) { out.textContent = r.error; return; }
      const skipHint = r.skipped && r.skipped.length ? `，跳过 ${r.skipped.length} 张（阶段/权限限制）` : "";
      out.textContent = `已确认 ${r.images} 张图 / ${r.confirmed_boxes} 个框（阈值 ${r.threshold}）${skipHint}`;
      toast(`高置信直确：${r.images} 张图 / ${r.confirmed_boxes} 个框`);
      refreshAll();
    });
  }

  // ── 事件绑定 ─────────────────────────────────────────
  function bind() {
    $("btnLogin").onclick = () => {
      fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: $("loginName").value, password: $("loginPwd").value }) })
        .then((r) => r.json()).then((d) => {
          if (!d.ok) return toast(d.error || "登录失败");
          state.me = { name: d.name, role: d.role, token: d.token };
          sessionStorage.setItem("al_token", d.token);
          $("loginPwd").value = ""; enterApp();
        });
    };
    $("btnLogout").onclick = () => {
      if (state.me.token) post("/api/logout", { token: state.me.token });
      sessionStorage.removeItem("al_token"); state.me = null;
      $("loginPwd").value = ""; showLogin();
    };
    $("projectSelect").onchange = (e) => switchProject(e.target.value);
    $("btnNewProject").onclick = openProjectModal;
    $("btnCancelProject").onclick = closeProjectModal;
    $("btnConfirmProject").onclick = submitNewProject;
    $("newProjectName").onkeydown = (e) => { if (e.key === "Enter") submitNewProject(); };
    $("btnImportAnn").onclick = openImportModal;
    $("btnCancelImport").onclick = () => hideModal("importAnnModal");
    $("btnConfirmImport").onclick = submitImport;
    $("btnExportAnn").onclick = openExportModal;
    $("btnCancelExport").onclick = () => hideModal("exportAnnModal");
    $("btnConfirmExport").onclick = submitExport;
    $("btnImportVideo").onclick = openVideoModal;
    $("btnCancelVideo").onclick = () => hideModal("videoModal");
    $("btnConfirmVideo").onclick = submitVideo;
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      ["projectModal", "importAnnModal", "exportAnnModal", "videoModal", "highConfirmModal"].forEach((id) => {
        if (!$(id).classList.contains("hidden")) hideModal(id);
      });
    });
    $("btnUpload").onclick = () => $("fileInput").click();
    $("fileInput").onchange = (e) => { if (e.target.files.length) uploadFiles(e.target.files); e.target.value = ""; };

    document.querySelectorAll(".fbtn").forEach((b) => b.onclick = () => {
      document.querySelectorAll(".fbtn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active"); state.filter = b.dataset.filter; renderList();
    });
    $("sortSelect").onchange = (e) => { state.sort = e.target.value; renderList(); };
    $("btnHighConfirm").onclick = openHighConfirmModal;
    $("btnCancelHighConfirm").onclick = () => hideModal("highConfirmModal");
    $("btnConfirmHighConfirm").onclick = submitHighConfirm;
    $("confRange").oninput = (e) => $("confVal").textContent = (+e.target.value).toFixed(2);
    $("iouRange").oninput = (e) => $("iouVal").textContent = (+e.target.value).toFixed(2);
    $("classSelect").onchange = (e) => {
      const a = (state.label && state.label.annotations || [])[state.selected];
      if (a) { a.class_name = e.target.value; a.class_id = state.classes.indexOf(e.target.value); state.dirty = true; draw(); updateSel(); }
    };
    $("noteInput").oninput = (e) => {
      const a = (state.label && state.label.annotations || [])[state.selected];
      if (a) { a.description = e.target.value; state.dirty = true; }
    };
    $("noteInput").onchange = () => { if (state.dirty) saveLabel(true); };
    $("btnNew").onclick = () => toast("在图像空白处按住鼠标拖拽绘制新框");
    $("btnAuto").onclick = () => {
      if (!state.current) return toast("请先选择图像");
      toast("正在自动标注…");
      post("/api/autolabel", { name: state.current, conf: +$("confRange").value, iou: +$("iouRange").value }).then((r) => {
        toast(`检测 ${r.detected} 个，新增 ${r.added} 个预标注（${r.backend}）`);
        state.label = r.label; state.dirty = true; refreshListOnly(); draw(); refreshStatsOnly();
      });
    };
    $("btnAutoAll").onclick = () => {
      if (!confirm("对全部图像执行自动预标注？已确认的框不会被覆盖。")) return;
      toast("批量标注中…");
      post("/api/autolabel_all", { conf: +$("confRange").value, iou: +$("iouRange").value }).then((r) => {
        toast(`批量完成，共新增 ${r.added} 个预标注`); refreshAll();
      });
    };
    $("btnConfirmSel").onclick = () => {
      const a = state.label && state.label.annotations[state.selected];
      if (!a) return toast("请先选中一个标注");
      a.confirmed = true; a.source = "manual"; a.confidence = 1.0; state.dirty = true;
      draw(); updateSel(); saveLabel(true);
    };
    $("btnDelSel").onclick = () => {
      if (state.selected < 0) return toast("请先选中一个标注");
      state.label.annotations.splice(state.selected, 1); state.selected = -1; state.dirty = true;
      draw(); updateSel(); saveLabel(true);
    };
    $("btnConfirmAll").onclick = () => {
      if (!state.label) return;
      state.label.annotations.forEach((a) => { a.confirmed = true; a.source = "manual"; a.confidence = 1.0; });
      state.dirty = true; draw(); updateSel(); saveLabel(true);
    };
    $("btnSave").onclick = () => saveLabel(true);
    bindCanvas();
    window.addEventListener("resize", () => draw());
    window.addEventListener("beforeunload", () => { if (state.dirty) saveLabel(false); });
  }
  function refreshListOnly() { api("/api/overview").then((imgs) => { state.images = imgs; renderList(); }); }
  function refreshStatsOnly() { api("/api/stats").then(renderStats); }

  bind();
  checkLogin();
})();

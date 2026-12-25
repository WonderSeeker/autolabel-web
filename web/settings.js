(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let token = sessionStorage.getItem("al_token") || "";
  let me = null, settings = null;

  function api(path, opts) {
    opts = opts || {}; opts.headers = opts.headers || {};
    if (token) opts.headers["Authorization"] = "Bearer " + token;
    return fetch(path, opts).then((r) => r.json());
  }
  function post(path, body) {
    return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  }
  function toast(msg) {
    const t = $("toast"); t.textContent = msg; t.classList.add("show");
    clearTimeout(t._t); t._t = setTimeout(() => t.classList.remove("show"), 2200);
  }
  function parseJson(text, label) {
    try {
      return JSON.parse(text || "{}");
    } catch (e) {
      toast(label + " 不是合法 JSON");
      return null;
    }
  }
  function pretty(obj) {
    return JSON.stringify(obj == null ? {} : obj, null, 2);
  }

  function init() {
    api("/api/me").then((d) => {
      if (!d.ok) { location.href = "/"; return; }
      me = d; $("userChip").textContent = "当前用户：" + d.name;
      loadAll();
    });
    document.querySelectorAll(".set-nav .n").forEach((n) => n.onclick = () => {
      document.querySelectorAll(".set-nav .n").forEach((x) => x.classList.remove("active"));
      n.classList.add("active");
      ["models","autolabel","training","auth","export","project","general"].forEach((s) =>
        $("sec-" + s).classList.toggle("hidden", s !== n.dataset.sec));
    });
    document.querySelectorAll("button[data-save]").forEach((b) => b.onclick = () => saveSection(b.dataset.save));
    bindModels();
    bindTemplates();
    bindAccount();
  }

  function loadAll() {
    Promise.all([api("/api/settings"), api("/api/settings/models")]).then(([s, m]) => {
      settings = s; fill(); renderModels(m.models || []);
    });
  }
  function fill() {
    const a = settings.autolabel || {};
    $("alConf").value = a.conf; $("alIou").value = a.iou; $("alOverlap").value = a.overlap_iou;
    $("alMatch").value = a.class_match_mode; $("hiConf").value = settings.high_confidence_threshold;
    const t = settings.training || {};
    $("trTask").value = t.task; $("trBase").value = t.base_model; $("trDevice").value = t.device;
    $("trPreset").value = t.preset; $("trEpochs").value = t.epochs; $("trBatch").value = t.batch;
    $("trImgsz").value = t.imgsz; $("trLr").value = t.lr0; $("trOpt").value = t.optimizer; $("trFreeze").value = t.freeze;
    const aug = t.augment || {};
    $("augRows").innerHTML = Object.entries(aug).map(([k, v]) =>
      `<div class="row"><label>${k}</label><input type="number" step="0.05" data-aug="${k}" value="${v}"></div>`).join("");
    const advanced = Object.assign({}, t);
    ["task", "base_model", "device", "preset", "epochs", "batch", "imgsz", "lr0", "optimizer", "freeze", "augment"]
      .forEach((k) => delete advanced[k]);
    $("trAdvanced").value = pretty(advanced);
    renderTemplates(settings.train_templates || []);
    const au = settings.auth || {};
    $("authMode").value = au.mode; $("authUrl").value = au.server_url;
    const e = settings.export || {};
    $("expFormat").value = e.format; $("expDir").value = e.output_dir || "";
    $("expConfirmed").checked = !!e.confirmed_only;
    $("expApproved").checked = !!e.approved_only; $("expConf").checked = !!e.include_confidence;
    const p = settings.project || {};
    $("prTask").value = p.task_type; $("prClasses").value = (p.classes || []).join(",");
    $("prTags").value = (p.tags || []).join(","); $("prImageDir").value = p.image_dir || "";
    $("prColors").value = pretty(p.class_colors || {}); $("prAutoClasses").checked = !!p.auto_register_classes;
    const g = settings.general || {};
    $("genLocate").checked = g.enable_locateanything !== false;
    $("genDetectSort").value = g.detect_pose_sort || "filename";
    $("genScore").value = g.score_strategy || "min";
    $("genGridDensity").value = g.classify_grid_density; $("genPreviewWidth").value = g.classify_preview_width;
    $("genPreviewVisible").checked = g.classify_preview_visible !== false;
    $("genClassSort").value = g.classify_grid_sort || "filename";
    $("genRecent").value = (g.recent_projects || []).join(",");
    $("genGeometry").value = pretty(g.window_geometry);
    $("genSplitter").value = pretty(g.annotation_panel_splitter_sizes || []);
    $("genCollapsed").value = pretty(g.annotation_panel_collapsed || {});
    $("genScripts").value = pretty(g.script_tools || {});
  }

  function saveSection(sec) {
    let values = {};
    if (sec === "autolabel") values = {
      conf: +$("alConf").value, iou: +$("alIou").value, overlap_iou: +$("alOverlap").value,
      class_match_mode: $("alMatch").value,
    };
    if (sec === "training") {
      const advanced = parseJson($("trAdvanced").value, "高级训练参数");
      if (advanced === null || typeof advanced !== "object" || Array.isArray(advanced)) return;
      const aug = {};
      document.querySelectorAll("[data-aug]").forEach((i) => aug[i.dataset.aug] = +i.value);
      values = Object.assign(advanced, {
        task: $("trTask").value, base_model: $("trBase").value, device: $("trDevice").value,
        preset: $("trPreset").value, epochs: +$("trEpochs").value, batch: +$("trBatch").value,
        imgsz: +$("trImgsz").value, lr0: +$("trLr").value, optimizer: $("trOpt").value,
        freeze: +$("trFreeze").value, augment: aug,
      });
    }
    if (sec === "auth") values = { mode: $("authMode").value, server_url: $("authUrl").value };
    if (sec === "export") values = { format: $("expFormat").value, output_dir: $("expDir").value,
      confirmed_only: $("expConfirmed").checked, approved_only: $("expApproved").checked,
      include_confidence: $("expConf").checked };
    if (sec === "project") {
      const colors = parseJson($("prColors").value, "类别颜色");
      if (colors === null || typeof colors !== "object" || Array.isArray(colors)) return;
      values = { task_type: $("prTask").value, image_dir: $("prImageDir").value, class_colors: colors,
        auto_register_classes: $("prAutoClasses").checked,
        classes: $("prClasses").value.split(",").map((x) => x.trim()).filter(Boolean),
        tags: $("prTags").value.split(",").map((x) => x.trim()).filter(Boolean) };
    }
    if (sec === "general") {
      const geometry = parseJson($("genGeometry").value, "窗口布局");
      const splitter = parseJson($("genSplitter").value, "面板分隔");
      const collapsed = parseJson($("genCollapsed").value, "折叠状态");
      const scripts = parseJson($("genScripts").value, "脚本清单");
      if ([geometry, splitter, collapsed, scripts].some((v) => v === null)) return;
      values = {
        enable_locateanything: $("genLocate").checked,
        detect_pose_sort: $("genDetectSort").value, score_strategy: $("genScore").value,
        classify_grid_density: +$("genGridDensity").value,
        classify_grid_sort: $("genClassSort").value,
        classify_preview_width: +$("genPreviewWidth").value,
        classify_preview_visible: $("genPreviewVisible").checked,
        recent_projects: $("genRecent").value.split(",").map((x) => x.trim()).filter(Boolean),
        window_geometry: geometry, annotation_panel_splitter_sizes: splitter,
        annotation_panel_collapsed: collapsed, script_tools: scripts,
      };
    }
    post("/api/settings/update", { section: sec, values: values, token: token }).then((d) => {
      if (d.ok) { toast("已保存 " + sec); loadAll(); }
      else toast(d.error || "保存失败");
    });
    // 高置信阈值单独存根级
    if (sec === "autolabel") {
      post("/api/settings/update", { section: "high_confidence_threshold", values: +$("hiConf").value, token: token });
    }
  }

  function bindModels() {
    $("btnAddModel").onclick = () => {
      post("/api/settings/model/import", { name: $("modelName").value, path: $("modelPath").value,
        task: $("modelTask").value, token: token }).then((d) => {
        if (d.ok) { toast("已注册模型"); $("modelName").value = ""; $("modelPath").value = ""; loadAll(); }
        else toast(d.error || "注册失败");
      });
    };
    $("btnUploadModel").onclick = () => $("modelFile").click();
    $("modelFile").onchange = (e) => {
      const f = e.target.files[0]; if (!f) return;
      const reader = new FileReader();
      reader.onload = () => {
        const b64 = String(reader.result).split(",")[1] || "";
        post("/api/settings/model/upload", { name: f.name, data: b64, token: token }).then((d) => {
          if (d.ok) { $("modelPath").value = "models/" + d.filename; toast("已上传：" + d.filename); }
          else toast(d.error || "上传失败");
        });
      };
      reader.readAsDataURL(f); e.target.value = "";
    };
    $("btnInspect").onclick = () => {
      const id = $("structureModel").value;
      if (!id) return toast("请先选择模型");
      api("/api/settings/model/structure?id=" + encodeURIComponent(id)).then((d) => {
        if (d.error) return toast(d.error);
        $("structureOut").innerHTML = (d.layers || []).map((l) =>
          `#${l.index} ${l.type} ${l.name} · params=${l.params} · out=${l.output_shape || "-"}`).join("<br>") || "无层信息";
      });
    };
    $("btnResetSettings").onclick = () => {
      if (!confirm("确定恢复全部默认设置？")) return;
      post("/api/settings/reset", { token: token }).then((d) => {
        if (d.ok) { toast("已恢复默认"); loadAll(); }
      });
    };
  }

  function renderTemplates(items) {
    $("tplList").innerHTML = items.map((x) =>
      `<tr><td>${x.name}</td><td>${x.task}</td><td class="code">${JSON.stringify(x.params || {}).slice(0, 80)}…</td>
      <td><button class="danger" data-del-tpl="${encodeURIComponent(x.name)}">删除</button></td></tr>`).join("") ||
      `<tr><td colspan="4">暂无保存的模板。可在上方保存当前配置。</td></tr>`;
    document.querySelectorAll("[data-del-tpl]").forEach((b) =>
      b.onclick = () => deleteTemplate(decodeURIComponent(b.dataset.delTpl)));
  }

  function bindTemplates() {
    $("btnTplSave").onclick = () => {
      const params = parseJson($("tplParams").value, "模板参数");
      if (params === null || typeof params !== "object" || Array.isArray(params)) return;
      const name = $("tplName").value.trim();
      if (!name) return toast("请填写模板名称");
      post("/api/settings/template/save", {
        name: name, task: $("tplTask").value, params: params, token: token,
      }).then((d) => {
        if (d.ok) {
          toast("已保存模板"); $("tplName").value = ""; $("tplParams").value = ""; loadAll();
        } else toast(d.error || "保存失败");
      });
    };
  }

  function deleteTemplate(name) {
    if (!confirm("删除模板 " + name + "？")) return;
    post("/api/settings/template/delete", { name: name, token: token }).then((d) => {
      if (d.ok) { toast("已删除模板"); loadAll(); } else toast("删除失败");
    });
  }

  function bindAccount() {
    $("btnChangePwd").onclick = () => {
      const old_password = $("pwdOld").value, new_password = $("pwdNew").value;
      if (!old_password || !new_password) return toast("请填写原密码和新密码");
      post("/api/change_password", {
        old_password: old_password, new_password: new_password, token: token,
      }).then((d) => {
        if (d.ok) {
          toast("密码已修改，请重新登录");
          sessionStorage.removeItem("al_token");
          setTimeout(() => { location.href = "/"; }, 1200);
        } else toast(d.error || "修改失败");
      });
    };
  }

  function renderModels(models) {
    $("modelList").innerHTML = models.map((m) =>
      `<tr><td>${m.name}${m.is_current ? ' <span class="cur">●当前</span>' : ""}</td>
      <td>${m.task}</td><td>${m.model_format || "-"}</td><td class="code">${m.path}</td>
      <td>${m.trained_at || "-"}</td><td>
      <button onclick='setCur("${m.id}","${m.name}")'>设为当前</button>
      <button onclick='ren("${m.id}","${m.name}")'>重命名</button>
      <button class="danger" onclick='del("${m.id}")'>删除</button></td></tr>`).join("") ||
      `<tr><td colspan="6">暂无注册模型。上传权重后点击"注册模型"。</td></tr>`;
    $("structureModel").innerHTML = models.map((m) => `<option value="${m.id}">${m.name}</option>`).join("");
  }
  window.setCur = (id, name) => post("/api/settings/model/current", { name: name, token: token }).then(() => { toast("已设为当前模型"); loadAll(); });
  window.ren = (id, name) => { const n = prompt("新名称：", name); if (n) post("/api/settings/model/rename", { id: id, name: n, token: token }).then(() => loadAll()); };
  window.del = (id) => { if (confirm("从注册表删除该模型？（不删文件）")) post("/api/settings/model/delete", { id: id, token: token }).then(() => loadAll()); };

  init();
})();

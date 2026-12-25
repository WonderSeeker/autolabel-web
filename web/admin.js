(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let token = sessionStorage.getItem("al_token") || "";
  let me = null;
  let meta = null;
  let selected = null;

  function api(path, opts) {
    opts = opts || {};
    opts.headers = opts.headers || {};
    if (token) opts.headers["Authorization"] = "Bearer " + token;
    return fetch(path, opts).then((r) => r.json().then((j) => ({ status: r.status, data: j })));
  }
  function post(path, body) {
    return api(path, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  }
  function toast(msg) {
    const t = $("toast"); t.textContent = msg; t.classList.add("show");
    clearTimeout(t._t); t._t = setTimeout(() => t.classList.remove("show"), 2400);
  }

  function showLogin() {
    $("loginView").classList.remove("hidden");
    $("adminView").classList.add("hidden");
    $("userBox").innerHTML = "未登录";
  }
  function showAdmin() {
    $("loginView").classList.add("hidden");
    $("adminView").classList.remove("hidden");
    $("userBox").innerHTML = `当前用户：<b>${me.name}</b> <span class="role-chip">${((meta && meta.roles) || {})[me.role] || me.role}</span>`;
  }

  function init() {
    $("btnLogin").onclick = () => {
      fetch("/api/login", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: $("loginName").value, password: $("loginPwd").value }),
      }).then((r) => r.json()).then((d) => {
        if (!d.ok) return toast(d.error || "登录失败");
        token = d.token; sessionStorage.setItem("al_token", token);
        me = { name: d.name, role: d.role };
        showAdmin(); refresh();
      });
    };
    const afterMeta = () => {
      if (token) {
        api("/api/me").then((r) => {
          if (r.status === 200) { me = { name: r.data.name, role: r.data.role }; showAdmin(); refresh(); }
          else showLogin();
        });
      } else showLogin();
    };
    api("/api/roles").then((r) => {
      meta = r.data;
      afterMeta();
    }, () => {
      meta = { roles: {}, stages: {}, actions: {} };
      afterMeta();
    });

    document.querySelectorAll(".tab").forEach((tab) => tab.onclick = () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      ["queue", "audit", "users"].forEach((n) =>
        $("tab" + n[0].toUpperCase() + n.slice(1)).classList.toggle("hidden", n !== tab.dataset.tab));
      refresh();
    });
    $("btnAddUser").onclick = () => {
      post("/api/users", { name: $("newUser").value, password: $("newPwd").value, role: $("newRole").value, token })
        .then((r) => { if (r.data.ok) { toast("已新增用户"); loadUsers(); } else toast(r.data.error); });
    };
  }

  function refresh() {
    const active = document.querySelector(".tab.active").dataset.tab;
    if (active === "queue") loadQueue();
    else if (active === "audit") loadAudit();
    else if (active === "users") loadUsers();
  }

  function loadQueue() {
    api("/api/workflow/queue").then((r) => {
      if (r.status === 401) return showLogin();
      const rows = r.data.queue || [];
      window._queueRows = rows;
      $("queueBody").innerHTML = rows.map((x) => {
        const stageText = ((meta && meta.stages) || {})[x.stage] || x.stage;
        return `<tr data-name="${x.name}">
          <td>${x.name}</td>
          <td><span class="stage stage-${x.stage}">${stageText}</span></td>
          <td>${x.score}</td><td>${x.assignee || "—"}</td><td>${x.reviewer || "—"}</td>
          <td>${x.version}</td><td>${x.updated_at || "—"}</td></tr>`;
      }).join("");
      document.querySelectorAll("#queueBody tr").forEach((tr) => tr.onclick = () => {
        document.querySelectorAll("#queueBody tr").forEach((x) => x.style.background = "");
        tr.style.background = "#243350";
        selected = tr.dataset.name;
        renderActions();
      });
      renderActions();
    });
  }

  function may(stage, action) {
    // 与后端权限矩阵保持一致的前端预判断
    const matrix = {
      initial_reviewer: {
        unlabeled: ["auto_label", "initial_submit"], ai_pending: ["edit", "initial_submit"],
        initial_editing: ["edit", "high_confirm", "initial_submit", "rollback"],
        initial_submitted: ["rollback"], rejected: ["edit", "initial_submit"],
      },
      reviewer: {
        initial_submitted: ["claim_review", "rollback"],
        reviewing: ["approve", "reject", "rollback"],
      },
      admin: {
        unlabeled: ["auto_label", "initial_submit"], ai_pending: ["edit", "initial_submit"],
        initial_editing: ["edit", "high_confirm", "initial_submit", "rollback"],
        initial_submitted: ["claim_review", "rollback"], reviewing: ["approve", "reject", "rollback"],
        rejected: ["edit", "initial_submit"], approved: ["reopen"],
      },
    };
    return ((matrix[me.role] || {})[stage] || []).includes(action);
  }

  function renderActions() {
    const btns = [
      ["initial_submit", "提交初审"], ["high_confirm", "高置信确认"], ["claim_review", "领取复核"],
      ["approve", "复核通过"], ["reject", "驳回"], ["rollback", "版本回退"], ["reopen", "重新打开"],
    ];
    let stage = "";
    if (selected) {
      const row = (document.querySelectorAll("#queueBody tr") || []).length &&
        Array.from(document.querySelectorAll("#queueBody tr")).find((tr) => tr.dataset.name === selected);
      if (row) stage = row.children[1].textContent.trim();
    }
    // 用英文 stage 更可靠：从队列数据缓存取
    stage = (window._queueRows || []).find((r) => r.name === selected)?.stage || "";
    $("actbtns").innerHTML = btns.map(([a, label]) =>
      `<button data-act="${a}" ${(!selected || !may(stage, a)) ? "disabled" : ""}>${label}</button>`).join("") +
      `<span class="msg" id="msg"></span>`;
    document.querySelectorAll("#actbtns button").forEach((b) => b.onclick = () => doAction(b.dataset.act));
  }

  function doAction(action) {
    const payload = { name: selected, action, token };
    if (action === "reject") {
      const reason = prompt("请输入驳回原因：", "");
      if (reason === null) return;
      payload.reason = reason;
    }
    post("/api/workflow/action", payload).then((r) => {
      const d = r.data;
      if (d.ok) {
        toast(`已执行：${((meta && meta.actions) || {})[action]} → ${((meta && meta.stages) || {})[d.stage]}`);
        loadQueue();
      } else toast(d.error || "操作失败");
    });
  }

  function loadAudit() {
    api("/api/workflow/events").then((r) => {
      const chain = r.data.chain || {};
      $("chainBox").innerHTML = `审核记录共 <b>${chain.count || 0}</b> 条，` +
        (chain.valid ? `<span class="chain-ok">✓ 哈希链完整，未被篡改</span>`
                     : `<span class="chain-bad">✗ 哈希链异常：${(chain.problems || []).length} 处</span>`);
      $("auditBody").innerHTML = (r.data.events || []).slice().reverse().map((e) =>
        `<tr class="event-row"><td>${e.ts}</td><td>${e.actor}</td><td>${meta.roles[e.role] || e.role}</td>
        <td>${meta.actions[e.action] || e.action}</td>
        <td>${meta.stages[e.from_stage] || e.from_stage} → ${meta.stages[e.to_stage] || e.to_stage}</td>
        <td>${e.image}</td><td>v${e.version}</td>
        <td><code>${(e.hash || "").slice(0, 12)}…</code></td></tr>`).join("");
    });
  }

  function loadUsers() {
    api("/api/users").then((r) => {
      if (r.status !== 200) { $("usersBody").innerHTML = `<tr><td colspan="3">${r.data.error || "无权查看"}</td></tr>`; return; }
      $("usersBody").innerHTML = (r.data.users || []).map((u) =>
        `<tr><td>${u.name}</td><td>${meta.roles[u.role] || u.role}</td>
        <td><button onclick="alert('演示环境不提供删除')">删除</button></td></tr>`).join("");
    });
  }

  init();
})();

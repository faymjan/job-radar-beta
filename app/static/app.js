// job-radar-beta v4.1.1 · 前端交互。CSRF 取自服务端注入的 <meta name="csrf-token">。
(function () {
  const meta = document.querySelector('meta[name="csrf-token"]');
  const CSRF = (meta && meta.content) || "";
  function api(path, method, body) {
    return fetch(path, {
      method, headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF },
      credentials: "include", body: body ? JSON.stringify(body) : undefined
    }).then(async r => {
      let data = {}; try { data = await r.json(); } catch (e) {}
      return { ok: r.ok, status: r.status, data };
    });
  }
  function qs(form) {
    const o = {}; new FormData(form).forEach((v, k) => o[k] = v); return o;
  }
  function msg(t) { const m = document.getElementById("msg"); if (m) m.textContent = t; }
  function toast(t) {
    const el = document.getElementById("toast"); if (!el) return;
    el.textContent = t; el.hidden = false; clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { el.hidden = true; }, 3200);
  }

  const themeButton = document.getElementById("theme-toggle");
  function syncThemeButton() {
    if (!themeButton) return;
    const dark = document.documentElement.dataset.theme === "dark";
    themeButton.setAttribute("aria-label", dark ? "切换到亮色主题" : "切换到暗色主题");
    themeButton.title = dark ? "切换到亮色主题" : "切换到暗色主题";
    const icon = themeButton.querySelector("span");
    if (icon) icon.textContent = dark ? "☾" : "☀";
  }
  syncThemeButton();
  if (themeButton) themeButton.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("theme", next);
    syncThemeButton();
  });

  const account = document.querySelector(".account-trigger");
  if (account) account.addEventListener("click", () => {
    const menu = document.getElementById("account-menu"), open = account.getAttribute("aria-expanded") === "true";
    account.setAttribute("aria-expanded", String(!open)); if (menu) menu.hidden = open;
  });
  document.addEventListener("click", e => {
    if (!account || account.parentElement.contains(e.target)) return;
    const menu = document.getElementById("account-menu");
    account.setAttribute("aria-expanded", "false");
    if (menu) menu.hidden = true;
  });

  // 标签页切换(登录/注册)
  const activateAuthTab = tab => {
    document.querySelectorAll(".tab").forEach(x => x.classList.remove("active"));
    const active = document.querySelector(`.tab[data-tab="${tab}"]`);
    if (active) active.classList.add("active");
    const fl = document.getElementById("f-login"), fr = document.getElementById("f-reg");
    if (fl) fl.style.display = tab === "login" ? "" : "none";
    if (fr) fr.style.display = tab === "reg" ? "" : "none";
  };
  document.querySelectorAll(".tab").forEach(t => t.addEventListener("click", () => activateAuthTab(t.dataset.tab)));
  const loginParams = new URLSearchParams(location.search);
  if (loginParams.get("tab") === "reg") activateAuthTab("reg");
  const authNext = () => {
    const candidate = loginParams.get("next") || "/jobs-next";
    return candidate.startsWith("/") && !candidate.startsWith("//") && !candidate.startsWith("/login") ? candidate : "/jobs-next";
  };
  // 登录
  const fl = document.getElementById("f-login");
  if (fl) fl.addEventListener("submit", async e => {
    e.preventDefault();
    const { ok, status, data } = await api("/api/login", "POST", qs(fl));
    if (ok) location.href = authNext();
    else if (status === 429) {
      const seconds = Number(data.retry_after || 60);
      msg(`登录尝试过于频繁，请在 ${Math.max(1, Math.ceil(seconds / 60))} 分钟后再试`);
    } else if (status === 403) {
      msg((data.error && data.error.message) || "该账号当前不可登录，请联系管理员");
    } else if (status === 401) {
      msg("邮箱或密码错误，请检查后重试");
    } else {
      msg("登录失败，请确认邮箱和密码均已填写");
    }
  });
  // 注册
  const fr = document.getElementById("f-reg");
  if (fr) fr.addEventListener("submit", async e => {
    e.preventDefault();
    const { ok, data } = await api("/api/register", "POST", qs(fr));
    if (ok) location.href = authNext();
    else if (data.error === "registration_closed") msg("当前暂不开放新账号注册");
    else if (data.error === "invite_invalid") msg("邀请码无效，请检查后重试");
    else if (data.error === "email_taken") msg("该邮箱已注册，请直接登录");
    else msg("注册失败，请检查填写内容后重试");
  });
  // 退出
  const lo = document.getElementById("logout");
  if (lo) lo.addEventListener("click", async e => {
    e.preventDefault(); await api("/api/logout", "POST", {}); location.href = "/login";
  });
  // 保存画像(直接)
  const fp = document.getElementById("f-profile");
  if (fp) fp.addEventListener("submit", async e => {
    e.preventDefault();
    const { ok, data } = await api("/api/profile", "PUT", qs(fp));
    msg(ok ? "画像已保存,推荐已更新" : "保存失败:" + (data.error || ""));
    if (ok) setTimeout(() => location.reload(), 600);
  });
  // 生成画像草稿(验收 #四)
  let DRAFT = null; // { id, structured }
  const bd = document.getElementById("btn-draft");
  if (bd) bd.addEventListener("click", async () => {
    bd.disabled = true; msg("正在生成画像草稿…");
    const { ok, data } = await api("/api/profile/draft", "POST", qs(fp));
    bd.disabled = false;
    const panel = document.getElementById("draft-panel");
    if (!ok) { msg("草稿生成失败:" + (data.error || "")); return; }
    DRAFT = { id: data.draft_id, structured: data.draft.structured || {} };
    panel.innerHTML = renderDraft(data.draft);
    panel.style.display = "";
    bindConfirmDraft();
    msg("");
  });
  const LABELS = {
    grad_year: "毕业年份", degree: "学历", school_ug: "本科院校", major_ug: "本科专业",
    school_grad: "硕士院校", major_grad: "硕士专业", intent_positions: "意向岗位",
    intent_industries: "意向行业", intent_cities: "意向城市", career_direction: "职业方向",
    tech_tolerance: "技术接受度", excluded_positions: "排除岗位", languages: "语言能力",
    experiences: "项目/实习经历", salary_floor: "薪资底线"
  };
  function friendlyVal(v) {
    if (v == null) return "";
    if (typeof v === "string") return v;
    return JSON.stringify(v, null, 0);
  }
  function renderDraft(d) {
    const mode = d.mode === "deepseek" ? "DeepSeek 生成" : "规则推断";
    const ul = arr => (arr && arr.length) ? arr.map(x => `<li>${esc(x)}</li>`).join("") : "<li class='muted'>无</li>";
    const keys = Object.keys(d.structured || {});
    const rows = keys.map(k => {
      const v = d.structured[k];
      const label = LABELS[k] || k;
      const valStr = friendlyVal(v);
      return `<tr>
        <td><input type='checkbox' class='cf' data-k='${esc(k)}' checked></td>
        <td class='k'>${esc(label)}</td>
        <td><input type='text' class='cv' data-k='${esc(k)}' value='${esc(valStr)}' style='width:100%'></td>
      </tr>`;
    }).join("");
    return `<h2>画像草稿 <span class='tag'>${mode}</span></h2>
      <p class='muted'>以下为草稿,请逐项核对/编辑,勾选后确认才写入正式画像(未勾选项不入库)。</p>
      <table class='draft-tbl'><thead><tr><th>确认</th><th>字段</th><th>值(可编辑)</th></tr></thead>
        <tbody>${rows || "<tr><td colspan=3 class='muted'>无结构化候选字段</td></tr>"}</tbody></table>
      <h3>① 用户确认的事实</h3><ul class='draft'>${ul(d.confirmed_facts)}</ul>
      <h3>② 用户偏好</h3><ul class='draft'>${ul(d.preferences)}</ul>
      <h3>③ AI 推断 ${d.mode === "deepseek" ? "(DeepSeek)" : "(规则)"}</h3><ul class='draft'>${ul(d.ai_inference)}</ul>
      <h3>④ 待你确认</h3><ul class='draft warn'>${ul(d.pending_confirmation)}</ul>
      <div class='row'>
        <button class='btn' type='button' id='btn-confirm-draft'>确认勾选项并保存为正式画像</button>
        <button class='btn ghost' type='button' id='btn-cancel-draft'>取消草稿</button>
      </div>`;
  }
  function collectConfirmed() {
    const confirmed = {};
    if (!DRAFT) return confirmed;
    document.querySelectorAll(".cf").forEach(cb => {
      if (!cb.checked) return;
      const k = cb.dataset.k;
      const input = document.querySelector(`.cv[data-k='${CSS.escape(k)}']`);
      let val = input ? input.value : (DRAFT.structured[k] == null ? "" : friendlyVal(DRAFT.structured[k]));
      const orig = DRAFT.structured[k];
      if (Array.isArray(orig) || (orig && typeof orig === "object")) {
        try { val = JSON.parse(val); } catch (e) { val = orig; }
      }
      confirmed[k] = val;
    });
    return confirmed;
  }
  function bindConfirmDraft() {
    const bc = document.getElementById("btn-confirm-draft");
    if (bc) bc.addEventListener("click", async () => {
      bc.disabled = true; msg("正在保存正式画像…");
      const confirmed = collectConfirmed();
      const { ok, data } = await api("/api/profile/draft/confirm", "POST",
        { draft_id: DRAFT.id, confirmed_fields: confirmed });
      if (ok) location.reload();
      else { msg("保存失败:" + (data.error || "")); bc.disabled = false; }
    });
    const bx = document.getElementById("btn-cancel-draft");
    if (bx) bx.addEventListener("click", async () => {
      bx.disabled = true;
      const { ok } = await api("/api/profile/draft/cancel", "POST", { draft_id: DRAFT.id });
      if (ok) location.reload();
      else { msg("取消失败"); bx.disabled = false; }
    });
  }
  function esc(x) {
    const d = document.createElement("div"); d.textContent = x == null ? "" : String(x); return d.innerHTML;
  }
  // 岗位卡片: 标记投递状态
  document.querySelectorAll(".app-sel").forEach(sel => {
    sel.addEventListener("change", async () => {
      const job_id = sel.dataset.job; const status = sel.value;
      if (!status) return;
      const { ok } = await api("/api/applications", "POST", { job_id, status });
      if (ok) { msg("投递状态已更新"); toast("投递状态已更新"); }
      else { msg("标记失败"); toast("状态更新失败，请重试"); }
    });
  });
  // 详情页: 备注保存
  const bn = document.getElementById("btn-app-note");
  if (bn) bn.addEventListener("click", async () => {
    const sel = document.querySelector(".app-sel");
    const job_id = sel && sel.dataset.job;
    const note = document.getElementById("app-note").value;
    const status = sel ? sel.value : "";
    const { ok } = await api("/api/applications", "PUT", { job_id, status: status || undefined, note });
    msg(ok ? "备注已保存" : "保存失败"); toast(ok ? "备注已保存" : "保存失败，请重试");
  });

  document.querySelectorAll(".quick-intend").forEach(btn => btn.addEventListener("click", async () => {
    btn.disabled = true; const { ok } = await api("/api/applications", "POST", { job_id: btn.dataset.job, status: "intended" });
    btn.disabled = false; if (ok) { btn.textContent = "已加入想投"; toast("已加入想投"); } else toast("操作失败，请重试");
  }));
  document.querySelectorAll(".external-apply").forEach(link => link.addEventListener("click", () => {
    sessionStorage.setItem("jobradarApply", link.dataset.job || "1");
  }));
  if (sessionStorage.getItem("jobradarApply")) {
    const jobId = sessionStorage.getItem("jobradarApply"); sessionStorage.removeItem("jobradarApply");
    setTimeout(() => {
      const el = document.getElementById("toast"); if (!el) return;
      el.innerHTML = "刚才是否完成了投递？ <button class='btn sm' id='confirm-applied'>标记为已投递</button> <button class='btn sm ghost' id='dismiss-applied'>稍后处理</button>"; el.hidden = false;
      document.getElementById("dismiss-applied").onclick = () => { el.hidden = true; };
      document.getElementById("confirm-applied").onclick = async () => { const {ok}=await api("/api/applications","POST",{job_id:jobId,status:"applied"}); el.hidden=true; if(ok) toast("已标记为已投递"); };
    }, 250);
  }
  const openFilter = document.querySelector(".filter-open"), panel = document.querySelector(".filter-panel"), closeFilter = document.querySelector(".filter-close");
  if (openFilter && panel) openFilter.addEventListener("click", () => panel.classList.add("open"));
  if (closeFilter && panel) closeFilter.addEventListener("click", () => panel.classList.remove("open"));
  const sort = document.getElementById("sort-select");
  if (sort) sort.addEventListener("change", () => { const u=new URL(location.href); u.searchParams.set("sort",sort.value); u.searchParams.delete("page"); location.href=u; });
  document.querySelectorAll(".page-size").forEach(s => s.addEventListener("change",()=>{const u=new URL(location.href);u.searchParams.set("page_size",s.value);u.searchParams.delete("page");location.href=u;}));
  document.querySelectorAll(".job-card .c-main").forEach(link => link.addEventListener("click", e => {
    if (matchMedia("(min-width: 1181px)").matches) { e.preventDefault(); const box=document.querySelector(".detail-preview"), frame=box&&box.querySelector("iframe"), empty=box&&box.querySelector(".preview-empty"); if(frame){frame.src=link.href;frame.hidden=false;if(empty)empty.hidden=true;} }
  }));
  window.addEventListener("pageshow", () => { const y=sessionStorage.getItem("jobsScroll"); if(y && location.pathname==="/jobs") scrollTo(0,Number(y)); });
  window.addEventListener("pagehide", () => { if(location.pathname==="/jobs") sessionStorage.setItem("jobsScroll",String(scrollY)); });
})();
